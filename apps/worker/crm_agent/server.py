"""FastAPI app: static UI, health checks, and the per-session WebSocket.

WebSocket protocol (JSON messages)
  server -> client: queued, status, ready, state, transcript, agent_text,
                    interrupted, frame, error, ended
  client -> server: user_text {text}, interrupt {spoken}, end
"""

from __future__ import annotations

import asyncio
import base64
import logging
import os
import time
import uuid
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .llm import LLM
from .seats import SeatPool
from .session import LiveSession

log = logging.getLogger("crm_agent")
STATIC_DIR = Path(__file__).parent / "static"


def _resolve_web_dist() -> Path | None:
    """Return the built React frontend directory if present."""
    candidates = [
        Path(os.environ["WEB_DIST_DIR"]) if os.environ.get("WEB_DIST_DIR") else None,
        Path(__file__).resolve().parents[2] / "web" / "dist",
        Path("/app/web_dist"),
    ]
    for path in candidates:
        if path is not None and (path / "index.html").is_file():
            return path
    return None


def create_app(
    settings: Settings,
    llm_factory: Callable[[], LLM],
    crm_factory: Callable[[], object],
) -> FastAPI:
    app = FastAPI(title="EspoCRM voice agent")
    pool = SeatPool(settings.max_seats)
    web_dist = _resolve_web_dist()
    if web_dist and (web_dist / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=web_dist / "assets"), name="assets")
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @app.get("/")
    async def index() -> FileResponse:
        if web_dist:
            return FileResponse(web_dist / "index.html")
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> dict[str, object]:
        return {
            "ready": settings.max_seats >= 1,
            "seats": pool.status(),
            "llm_configured": bool(os.environ.get("GEMINI_API_KEY")),
        }

    @app.websocket("/ws")
    async def session_socket(ws: WebSocket) -> None:
        await ws.accept()
        sid = uuid.uuid4().hex
        pool.join(sid)
        session: LiveSession | None = None
        frame_task: asyncio.Task | None = None
        turn_tasks: set[asyncio.Task] = set()
        try:
            # Waiting room: show position until a seat frees up.
            last_position = None
            while pool.position(sid) != 0:
                position = pool.position(sid)
                if position != last_position:
                    await ws.send_json({"type": "queued", "position": position, "session_id": sid})
                    last_position = position
                if await _client_said_end(ws, timeout=0.5):
                    return

            await ws.send_json({"type": "status", "message": "Opening EspoCRM"})
            session = LiveSession(sid, llm_factory(), crm_factory(), settings)
            try:
                await session.open()
            except Exception as exc:  # browser or login failure: tell the user, free the seat
                log.exception("failed to open browser for %s", sid)
                await ws.send_json({"type": "error", "message": f"Could not open EspoCRM: {exc}"})
                return

            await ws.send_json({"type": "ready", "session_id": sid})
            await ws.send_json(session.state_message())
            frame_task = asyncio.create_task(_stream_frames(ws, session, settings.frame_interval_s))
            turn_tasks.add(asyncio.create_task(_run_turn(ws, session, None, greet=True)))

            started = time.monotonic()
            last_activity = started
            while True:
                now = time.monotonic()
                remaining = min(
                    settings.idle_timeout_s - (now - last_activity),
                    settings.max_session_s - (now - started),
                )
                if remaining <= 0:
                    reason = "idle" if settings.idle_timeout_s - (now - last_activity) <= 0 else "time_limit"
                    await ws.send_json({"type": "ended", "reason": reason})
                    break
                try:
                    message = await asyncio.wait_for(ws.receive_json(), timeout=remaining)
                except asyncio.TimeoutError:
                    continue
                last_activity = time.monotonic()
                kind = message.get("type")
                if kind == "user_text":
                    text = str(message.get("text", "")).strip()
                    if not text:
                        continue
                    await ws.send_json({"type": "transcript", "role": "user", "text": text})
                    turn_tasks.add(asyncio.create_task(_run_turn(ws, session, text)))
                elif kind == "user_audio":
                    raw_b64 = message.get("data")
                    mime = str(message.get("mimeType") or "audio/webm").split(";")[0]
                    if not raw_b64:
                        continue
                    try:
                        raw_bytes = base64.b64decode(raw_b64)
                    except Exception:
                        continue
                    if len(raw_bytes) < 400:
                        continue
                    turn_tasks.add(
                        asyncio.create_task(_run_turn(ws, session, None, audio=(raw_bytes, mime)))
                    )
                elif kind == "interrupt":
                    await ws.send_json(session.interrupt(message.get("spoken")))
                elif kind == "browser_click":
                    try:
                        await session.click_viewport(message.get("x", 0), message.get("y", 0))
                    except Exception:
                        log.debug("browser_click ignored", exc_info=True)
                elif kind == "end":
                    await ws.send_json({"type": "ended", "reason": "user"})
                    break
        except WebSocketDisconnect:
            pass
        finally:
            if frame_task:
                frame_task.cancel()
            for task in turn_tasks:
                task.cancel()
            if session is not None:
                try:
                    await session.close()
                except Exception:
                    log.exception("error while closing session %s", sid)
            pool.release(sid)

    return app


async def _client_said_end(ws: WebSocket, timeout: float) -> bool:
    """While queued, wait briefly for a client message. True if the client ended."""
    try:
        message = await asyncio.wait_for(ws.receive_json(), timeout=timeout)
    except asyncio.TimeoutError:
        return False
    return message.get("type") == "end"


async def _run_turn(
    ws: WebSocket,
    session: LiveSession,
    text: str | None,
    greet: bool = False,
    audio: tuple[bytes, str] | None = None,
) -> None:
    try:
        payload = await session.speak(text, greet=greet, audio=audio)
        if audio is not None:
            # Show the words Gemini actually heard, not a placeholder.
            heard = payload.get("heard") or "(couldn't make that out)"
            await ws.send_json({"type": "transcript", "role": "user", "text": heard})
        await ws.send_json(payload)
        await ws.send_json(session.state_message())
    except asyncio.CancelledError:
        raise
    except WebSocketDisconnect:
        return
    except Exception as exc:
        log.exception("agent turn failed")
        await ws.send_json({"type": "error", "message": f"Agent error: {exc}"})


async def _stream_frames(ws: WebSocket, session: LiveSession, interval: float) -> None:
    while True:
        try:
            data = await session.frame()
            if data:
                await ws.send_json({
                    "type": "frame",
                    "data": base64.b64encode(data).decode("ascii"),
                    "url": session.current_url,
                })
        except asyncio.CancelledError:
            raise
        except Exception:
            # A transient screenshot failure should not kill the session.
            log.debug("frame capture skipped", exc_info=True)
        await asyncio.sleep(interval)
