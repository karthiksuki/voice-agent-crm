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


DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


class GeminiLLM:
    """Gemini via google-genai. Requires GEMINI_API_KEY (free key from AI Studio)."""

    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        from google import genai
        from google.genai import types

        self._types = types
        key = api_key or os.environ.get("GEMINI_API_KEY")
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set (get a free key at aistudio.google.com)")
        self._client = genai.Client(api_key=key)
        self.model = model or os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)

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
        response = await self._client.aio.models.generate_content(
            model=self.model,
            contents=self._to_contents(messages),
            config=config,
        )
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
