"""One live voice session: an agent bound to one browser seat."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

from .agent import CRM, AgentSession, ToolDispatcher
from .config import Settings
from .interruption import TurnController
from .llm import LLM
from .workflow import WorkflowEngine

GREETING_PROMPT = (
    "The user just connected. Greet them in one short sentence and offer two options: "
    "create a contact, or move an opportunity to another pipeline stage."
)
AUDIO_PROMPT = "The user sent a voice message. Record their exact words, then respond naturally."


class LiveSession:
    def __init__(self, session_id: str, llm: LLM, crm: CRM, settings: Settings) -> None:
        self.session_id = session_id
        self.crm = crm
        self.settings = settings
        self.engine = WorkflowEngine()
        self.turns = TurnController()
        self.dispatcher = ToolDispatcher(self.engine, crm, self.turns)
        self.agent = AgentSession(llm, self.dispatcher)
        self.transcript: list[dict[str, Any]] = []
        # Serialises agent turns so two replies never race over the same draft.
        self._lock = asyncio.Lock()
        self._pending_note: str | None = None
        self.started_at = time.time()

    # ---- lifecycle -------------------------------------------------------

    async def open(self) -> None:
        await self.crm.start()

    async def close(self) -> None:
        try:
            await self.crm.close()
        finally:
            self.persist()

    def persist(self) -> Path | None:
        """Write the transcript and full audit ledger to disk for follow-up."""
        data_dir = self.settings.data_dir
        data_dir.mkdir(parents=True, exist_ok=True)
        path = data_dir / f"{self.session_id}.json"
        payload = {
            "session_id": self.session_id,
            "started_at": self.started_at,
            "ended_at": time.time(),
            "transcript": self.transcript,
            "ledger": [entry.__dict__ for entry in self.engine.ledger],
        }
        path.write_text(json.dumps(payload, indent=2, default=str))
        return path

    # ---- turns -----------------------------------------------------------

    async def speak(
        self,
        user_text: str | None = None,
        greet: bool = False,
        audio: tuple[bytes, str] | None = None,
    ) -> dict[str, Any]:
        """Run one agent turn (text or raw audio) and return the message to send to the browser."""
        async with self._lock:
            if greet:
                prompt: str | None = GREETING_PROMPT
            elif audio is not None:
                prompt = user_text or AUDIO_PROMPT
            else:
                prompt = user_text or ""
                self.transcript.append({"role": "user", "text": user_text, "ts": time.time()})
            if self._pending_note:
                prompt = f"{self._pending_note}\n{prompt or ''}".strip()
                self._pending_note = None
            turn = await self.agent.respond(user_text=prompt, audio=audio)
            heard = None
            for step in reversed(turn.trace):
                if step["tool"] == "record_user_words":
                    heard = str(step["args"].get("text", "")).strip() or None
                    break
            if audio is not None:
                self.transcript.append({"role": "user", "text": heard or "(unclear audio)", "ts": time.time()})
            self.transcript.append({"role": "agent", "text": turn.text, "ts": time.time()})
            return {
                "type": "agent_text",
                "text": turn.text,
                "heard": heard,
                "tools": [step["tool"] for step in turn.trace],
                "state": self.engine.summary(),
            }

    def interrupt(self, spoken: str | None) -> dict[str, Any]:
        """Barge-in: cancel cancellable browser work and remember what was cut off."""
        epoch = self.turns.interrupt()
        if spoken:
            self._pending_note = (
                f'(The user interrupted you while you were saying: "{spoken}". '
                "Acknowledge the interruption briefly and respond to what they said.)"
            )
        self.transcript.append({"role": "event", "text": "user interrupted", "ts": time.time()})
        return {"type": "interrupted", "epoch": epoch}

    def state_message(self) -> dict[str, Any]:
        return {"type": "state", **self.engine.summary()}

    async def frame(self) -> bytes | None:
        page = getattr(self.crm, "page", None)
        if page is None:
            return None
        return await page.screenshot(type="jpeg", quality=60)

    async def click_viewport(self, norm_x: float, norm_y: float) -> None:
        """Forward a normalized [0, 1] viewport click to the live Playwright page."""
        page = getattr(self.crm, "page", None)
        mouse = getattr(page, "mouse", None)
        if page is None or mouse is None:
            return
        vp = getattr(page, "viewport_size", None) or {"width": 1280, "height": 800}
        x = max(0.0, min(1.0, float(norm_x))) * vp["width"]
        y = max(0.0, min(1.0, float(norm_y))) * vp["height"]
        await mouse.click(x, y)

    @property
    def current_url(self) -> str:
        page = getattr(self.crm, "page", None)
        return getattr(page, "url", "") if page is not None else ""
