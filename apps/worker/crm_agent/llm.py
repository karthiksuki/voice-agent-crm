"""Provider-neutral LLM interface with a Gemini adapter.

The agent loop only sees ``LLMResponse`` (text and/or tool calls). Gemini is
used on its free tier through the ``google-genai`` SDK. ``ScriptedLLM`` lets
tests drive the agent deterministically.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class ToolCall:
    name: str
    args: dict[str, Any]


@dataclass
class LLMResponse:
    text: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)
    # Provider-specific content to replay in history (Gemini needs the raw turn).
    raw: Any = None


@dataclass
class Message:
    """One entry in the conversation, independent of any provider."""

    role: str  # "user" | "model" | "tool"
    text: str | None = None
    audio: tuple[bytes, str] | None = None  # (raw_bytes, mime_type) for native voice input
    tool_calls: list[ToolCall] = field(default_factory=list)
    tool_results: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    raw: Any = None


class LLM(Protocol):
    async def generate(
        self, system: str, messages: list[Message], tools: list[dict[str, Any]]
    ) -> LLMResponse: ...


DEFAULT_GEMINI_MODEL = "gemini-3.1-flash-lite"
FALLBACK_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
    "gemini-3.6-flash",
)


def _is_retryable_model_error(exc: Exception) -> bool:
    """True for rate-limit (429) or transient overload (503/500) errors."""
    code = getattr(exc, "code", None)
    if code in (429, 500, 503):
        return True
    msg = str(exc)
    return any(tok in msg for tok in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE"))


class GeminiLLM:
    """Gemini via google-genai. Requires GEMINI_API_KEY (free key from AI Studio)."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        fallback_models: tuple[str, ...] | None = None,
    ) -> None:
        from google import genai
        from google.genai import types

        self._types = types
        key = api_key or os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set (get a free key at aistudio.google.com)")
        self._client = genai.Client(api_key=key)
        primary = model or os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)
        extras = fallback_models if fallback_models is not None else FALLBACK_GEMINI_MODELS
        # Deduplicate while keeping the configured primary model first.
        self.models: list[str] = list(dict.fromkeys([primary, *extras]))
        self.model = self.models[0]

    def _to_contents(self, messages: list[Message]) -> list[Any]:
        t = self._types
        contents = []
        for msg in messages:
            if msg.raw is not None:
                contents.append(msg.raw)
            elif msg.role == "user":
                parts = []
                if msg.text:
                    parts.append(t.Part(text=msg.text))
                if msg.audio is not None:
                    raw_audio, mime = msg.audio
                    parts.append(t.Part.from_bytes(data=raw_audio, mime_type=mime))
                if not parts:
                    parts.append(t.Part(text=""))
                contents.append(t.Content(role="user", parts=parts))
            elif msg.role == "model" and msg.tool_calls:
                parts = [t.Part(function_call=t.FunctionCall(name=c.name, args=c.args)) for c in msg.tool_calls]
                contents.append(t.Content(role="model", parts=parts))
            elif msg.role == "model":
                contents.append(t.Content(role="model", parts=[t.Part(text=msg.text or "")]))
            elif msg.role == "tool":
                parts = [
                    t.Part.from_function_response(name=name, response=result)
                    for name, result in msg.tool_results
                ]
                contents.append(t.Content(role="user", parts=parts))
        return contents

    async def generate(
        self, system: str, messages: list[Message], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        t = self._types
        declarations = [
            t.FunctionDeclaration(
                name=spec["name"],
                description=spec["description"],
                parameters_json_schema=spec["parameters"],
            )
            for spec in tools
        ]
        config = t.GenerateContentConfig(
            system_instruction=system,
            tools=[t.Tool(function_declarations=declarations)],
            temperature=0.3,
        )
        contents = self._to_contents(messages)
        # Try the active model first, then rotate through fallbacks on 429/503.
        start = self.models.index(self.model) if self.model in self.models else 0
        order = self.models[start:] + self.models[:start]
        last_err: Exception | None = None
        response = None
        for candidate_model in order:
            try:
                response = await self._client.aio.models.generate_content(
                    model=candidate_model,
                    contents=contents,
                    config=config,
                )
                self.model = candidate_model
                break
            except Exception as exc:
                last_err = exc
                if not _is_retryable_model_error(exc):
                    raise
        if response is None:
            assert last_err is not None
            raise last_err
        candidate = response.candidates[0].content if response.candidates else None
        calls = [
            ToolCall(name=c.name, args=dict(c.args or {}))
            for c in (response.function_calls or [])
        ]
        text = (response.text or "").strip() or None
        return LLMResponse(text=text, tool_calls=calls, raw=candidate)


class ScriptedLLM:
    """Replays prepared responses. Used by tests and offline demos."""

    def __init__(self, responses: list[LLMResponse]) -> None:
        self._responses = list(responses)
        self.calls: list[list[Message]] = []

    async def generate(
        self, system: str, messages: list[Message], tools: list[dict[str, Any]]
    ) -> LLMResponse:
        self.calls.append(list(messages))
        if not self._responses:
            return LLMResponse(text="(no more scripted replies)")
        return self._responses.pop(0)
