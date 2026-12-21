"""End-to-end against the public EspoCRM demo through the real WebSocket server.

  scripted agent  -> always runs (no API key needed): proves the full pipeline
  gemini agent    -> runs only when GEMINI_API_KEY is set (free AI Studio key)

Run with:  .venv/bin/pytest -m live -v
"""

import os
import time

import pytest
from fastapi.testclient import TestClient

from crm_agent.config import Settings
from crm_agent.espo_driver import EspoDriver
from crm_agent.llm import GeminiLLM
from crm_agent.server import create_app

from tests.fakes import ScriptedToolLLM, tool_result
from tests.test_server import recv

pytestmark = pytest.mark.live


def _live_client(tmp_path, llm_factory):
    settings = Settings(max_seats=1, idle_timeout_s=120, max_session_s=300,
                        frame_interval_s=2.0, headless=True, data_dir=tmp_path)
    app = create_app(settings, llm_factory=llm_factory,
                     crm_factory=lambda: EspoDriver(headless=True, visual_delay_s=0))
    return TestClient(app)


def test_scripted_agent_saves_a_real_contact_end_to_end(tmp_path):
    stamp = str(int(time.time()))[-6:]
    last = f"E2E{stamp}"
    steps = [
        ("say", "Hi, I can create a contact or move an opportunity."),
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("tool", "set_field", {"field": "first_name", "value": "Voice"}),
        ("tool", "set_field", {"field": "last_name", "value": last}),
        ("tool", "set_field", {"field": "email", "value": f"e2e.{stamp}@example.com"}),
        ("tool", "review_draft", {}),
        ("say", f"I have Voice {last}. Shall I save it?"),
        ("tool", "confirm_draft", lambda m: {"review_token": tool_result(m, "review_draft")["review_token"]}),
        ("tool", "save_draft", {}),
        ("say", f"Saved Voice {last} in EspoCRM."),
    ]
    client = _live_client(tmp_path, lambda: ScriptedToolLLM(*steps))
    with client.websocket_connect("/ws") as ws:
        recv(ws, "ready")
        recv(ws, "agent_text")  # greeting
        ws.send_json({"type": "user_text", "text": f"Create a contact Voice {last}"})
        recv(ws, "agent_text")  # asks to confirm, nothing saved yet
        ws.send_json({"type": "user_text", "text": "Yes"})
        saved = recv(ws, "agent_text", limit=200)
        assert saved["tools"][-1] == "save_draft"
        assert saved["text"] == f"Saved Voice {last} in EspoCRM."
        state = recv(ws, "state")
        assert state["phase"] == "saved"
        ws.send_json({"type": "end"})
        recv(ws, "ended")

    import json

    record = json.loads(next(tmp_path.glob("*.json")).read_text())
    save = [e for e in record["ledger"] if e["action"] == "save"][-1]
    assert save["ok"] is True
    assert save["after"]["name"].endswith(last)


@pytest.mark.skipif(not os.environ.get("GEMINI_API_KEY"), reason="GEMINI_API_KEY not set")
def test_gemini_agent_starts_a_workflow_from_speech(tmp_path):
    client = _live_client(tmp_path, GeminiLLM)
    with client.websocket_connect("/ws") as ws:
        recv(ws, "ready")
        recv(ws, "agent_text", limit=200)  # Gemini greeting
        ws.send_json({"type": "user_text", "text": "I want to create a new contact called Grace Hopper"})
        reply = recv(ws, "agent_text", limit=200)
        assert reply["text"]
        assert "start_workflow" in reply["tools"] or "set_field" in reply["tools"]
        ws.send_json({"type": "end"})
        recv(ws, "ended")
