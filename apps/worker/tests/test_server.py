"""Offline server tests: real FastAPI app, WebSocket protocol, fake CRM and LLM."""

import base64
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from crm_agent.config import Settings
from crm_agent.seats import SeatPool
from crm_agent.server import create_app

from tests.fakes import FakeCRM, ScriptedToolLLM, tool_result


def make_client(tmp_path: Path, steps=(), crm: FakeCRM | None = None, max_seats: int = 1,
                idle_timeout_s: float = 30.0) -> TestClient:
    settings = Settings(
        max_seats=max_seats,
        idle_timeout_s=idle_timeout_s,
        max_session_s=60,
        frame_interval_s=0.05,
        data_dir=tmp_path,
    )
    shared_crm = crm or FakeCRM()
    app = create_app(
        settings,
        llm_factory=lambda: ScriptedToolLLM(*steps),
        crm_factory=lambda: shared_crm,
    )
    return TestClient(app)


def recv(ws, *types: str, limit: int = 50) -> dict:
    """Read messages until one of ``types`` arrives, skipping frames and others."""
    for _ in range(limit):
        message = ws.receive_json()
        if message["type"] in types:
            return message
    raise AssertionError(f"never received {types}")


def test_health_ready_and_index(tmp_path):
    client = make_client(tmp_path, max_seats=2)
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz").json()
    assert ready["ready"] is True
    assert ready["seats"] == {"max": 2, "active": 0, "queued": 0}
    page = client.get("/")
    assert page.status_code == 200
    assert "EspoCRM" in page.text
    assert client.get("/static/app.js").status_code == 200


def test_full_voice_turn_creates_contact_over_websocket(tmp_path):
    steps = [
        ("say", "Hi! I can create a contact or move an opportunity. Which one?"),
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("tool", "set_field", {"field": "first_name", "value": "Ada"}),
        ("tool", "set_field", {"field": "last_name", "value": "Lovelace"}),
        ("tool", "review_draft", {}),
        ("say", "I have Ada Lovelace. Shall I save it?"),
        ("tool", "confirm_draft", lambda m: {"review_token": tool_result(m, "review_draft")["review_token"]}),
        ("tool", "save_draft", {}),
        ("say", "Saved Ada Lovelace."),
    ]
    crm = FakeCRM()
    client = make_client(tmp_path, steps=steps, crm=crm)
    with client.websocket_connect("/ws") as ws:
        assert recv(ws, "ready")["session_id"]
        greeting = recv(ws, "agent_text")
        assert "create a contact" in greeting["text"]

        ws.send_json({"type": "user_text", "text": "Create a contact for Ada Lovelace"})
        assert recv(ws, "transcript")["text"] == "Create a contact for Ada Lovelace"
        assert "Shall I save" in recv(ws, "agent_text")["text"]
        assert crm.created == []  # not saved until the user confirms

        ws.send_json({"type": "user_text", "text": "Yes, save it"})
        final = recv(ws, "agent_text")
        assert final["text"] == "Saved Ada Lovelace."
        assert final["tools"][-1] == "save_draft"
        state = recv(ws, "state")
        assert state["phase"] == "saved"
        assert [e["action"] for e in state["ledger"]][-1] == "save"
        ws.send_json({"type": "end"})
        assert recv(ws, "ended")["reason"] == "user"

    assert crm.created[0]["last_name"] == "Lovelace"
    saved = json.loads((tmp_path / f"{_session_id_from_files(tmp_path)}.json").read_text())
    roles = [t["role"] for t in saved["transcript"]]
    assert roles.count("user") == 2
    assert saved["ledger"][-1]["action"] == "save"


def _session_id_from_files(tmp_path: Path) -> str:
    files = list(tmp_path.glob("*.json"))
    assert len(files) == 1, files
    return files[0].stem


def test_frames_stream_with_page_url(tmp_path):
    client = make_client(tmp_path, steps=[("say", "Hello.")])
    with client.websocket_connect("/ws") as ws:
        recv(ws, "ready")
        frame = recv(ws, "frame")
        assert base64.b64decode(frame["data"]) == b"\xff\xd8fake-jpeg"
        assert frame["url"].startswith("https://demo.us.espocrm.com/")
        ws.send_json({"type": "end"})
        recv(ws, "ended")


def test_interrupt_is_acknowledged_and_persisted(tmp_path):
    client = make_client(tmp_path, steps=[("say", "Hello.")])
    with client.websocket_connect("/ws") as ws:
        recv(ws, "ready")
        recv(ws, "agent_text")
        ws.send_json({"type": "interrupt", "spoken": "Hello there, I can create a"})
        ack = recv(ws, "interrupted")
        assert ack["epoch"] == 1
        ws.send_json({"type": "end"})
        recv(ws, "ended")
    saved = json.loads((tmp_path / f"{_session_id_from_files(tmp_path)}.json").read_text())
    assert any(t["role"] == "event" and "interrupted" in t["text"] for t in saved["transcript"])


def test_second_visitor_waits_in_queue_then_gets_seat(tmp_path):
    client = make_client(tmp_path, steps=[("say", "Hello.")], max_seats=1)
    with client.websocket_connect("/ws") as first:
        recv(first, "ready")
        with client.websocket_connect("/ws") as second:
            queued = recv(second, "queued")
            assert queued["position"] == 1
            assert client.get("/readyz").json()["seats"] == {"max": 1, "active": 1, "queued": 1}
            first.send_json({"type": "end"})
            recv(first, "ended")
            recv(second, "ready")  # promoted into the freed seat
            second.send_json({"type": "end"})
            recv(second, "ended")
    assert client.get("/readyz").json()["seats"] == {"max": 1, "active": 0, "queued": 0}


def test_browser_open_failure_is_reported_and_seat_freed(tmp_path):
    class BrokenCRM(FakeCRM):
        async def start(self):
            raise RuntimeError("login page timed out")

    client = make_client(tmp_path, steps=[], crm=BrokenCRM())
    with client.websocket_connect("/ws") as ws:
        error = recv(ws, "error")
        assert "login page timed out" in error["message"]
    assert client.get("/readyz").json()["seats"]["active"] == 0


def test_seat_pool_fifo_and_promotion():
    pool = SeatPool(max_seats=2)
    assert pool.join("a") == 0
    assert pool.join("b") == 0
    assert pool.join("c") == 1
    assert pool.join("d") == 2
    pool.release("a")
    assert pool.position("c") == 0
    assert pool.position("d") == 1
    pool.release("d")  # leaving the queue must not disturb seated users
    assert pool.status() == {"max": 2, "active": 2, "queued": 0}


def test_seat_pool_rejects_zero_seats():
    with pytest.raises(ValueError):
        SeatPool(max_seats=0)


def test_browser_click_forwards_normalized_coordinates(tmp_path):
    crm = FakeCRM()
    client = make_client(tmp_path, steps=[("say", "Hello.")], crm=crm)
    with client.websocket_connect("/ws") as ws:
        recv(ws, "ready")
        ws.send_json({"type": "browser_click", "x": 0.5, "y": 0.25})
        ws.send_json({"type": "end"})
        recv(ws, "ended")
    assert crm.page.mouse.clicks == [(640.0, 200.0)]


def test_voice_clip_shows_the_words_heard_not_a_placeholder(tmp_path):
    import base64

    steps = [
        ("say", "Hi there."),
        ("tool", "record_user_words", {"text": "Create a contact for Ada"}),
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("say", "Great, what is her last name?"),
    ]
    client = make_client(tmp_path, steps=steps)
    audio = base64.b64encode(b"\x1a\x45\xdf\xa3" + b"0" * 1000).decode()
    with client.websocket_connect("/ws") as ws:
        recv(ws, "ready")
        recv(ws, "agent_text")  # greeting
        ws.send_json({"type": "user_audio", "data": audio, "mimeType": "audio/webm"})
        transcript = recv(ws, "transcript")
        assert transcript["text"] == "Create a contact for Ada"
        assert "Voice message" not in transcript["text"]
        reply = recv(ws, "agent_text")
        assert reply["tools"] == ["record_user_words", "start_workflow"]
        ws.send_json({"type": "end"})
        recv(ws, "ended")


def test_voice_clip_without_recorded_words_says_unclear(tmp_path):
    import base64

    client = make_client(tmp_path, steps=[("say", "Hi."), ("say", "Sorry, could you repeat that?")])
    audio = base64.b64encode(b"\x1a\x45\xdf\xa3" + b"0" * 1000).decode()
    with client.websocket_connect("/ws") as ws:
        recv(ws, "ready")
        recv(ws, "agent_text")
        ws.send_json({"type": "user_audio", "data": audio, "mimeType": "audio/webm"})
        assert recv(ws, "transcript")["text"] == "(couldn't make that out)"
        recv(ws, "agent_text")
        ws.send_json({"type": "end"})
        recv(ws, "ended")
