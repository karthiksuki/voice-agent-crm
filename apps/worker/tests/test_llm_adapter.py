"""Checks the Gemini adapter builds valid SDK requests and parses replies.

No network: the SDK client is replaced with a stub that records the request.
"""

from types import SimpleNamespace

from crm_agent.agent import SYSTEM_PROMPT, TOOL_SPECS
from crm_agent.llm import DEFAULT_GEMINI_MODEL, GeminiLLM, Message, ToolCall


class _StubModels:
    def __init__(self, reply):
        self.reply = reply
        self.request = None

    async def generate_content(self, model, contents, config):
        self.request = {"model": model, "contents": contents, "config": config}
        return self.reply


def _adapter(reply):
    llm = GeminiLLM(api_key="test-key")
    stub = _StubModels(reply)
    llm._client = SimpleNamespace(aio=SimpleNamespace(models=stub))
    return llm, stub


async def test_request_declares_every_tool_with_schema():
    reply = SimpleNamespace(candidates=[], function_calls=None, text="ok")
    llm, stub = _adapter(reply)
    await llm.generate(SYSTEM_PROMPT, [Message(role="user", text="hi")], TOOL_SPECS)

    config = stub.request["config"]
    declared = {d.name for d in config.tools[0].function_declarations}
    assert declared == {spec["name"] for spec in TOOL_SPECS}
    assert config.system_instruction == SYSTEM_PROMPT
    assert stub.request["model"] == DEFAULT_GEMINI_MODEL


async def test_history_is_converted_to_sdk_contents():
    reply = SimpleNamespace(candidates=[], function_calls=None, text="ok")
    llm, stub = _adapter(reply)
    history = [
        Message(role="user", text="create a contact"),
        Message(role="model", tool_calls=[ToolCall("start_workflow", {"workflow": "create_contact"})]),
        Message(role="tool", tool_results=[("start_workflow", {"ok": True})]),
    ]
    await llm.generate(SYSTEM_PROMPT, history, TOOL_SPECS)
    contents = stub.request["contents"]
    assert [c.role for c in contents] == ["user", "model", "user"]
    assert contents[1].parts[0].function_call.name == "start_workflow"
    assert contents[2].parts[0].function_response.name == "start_workflow"


async def test_function_calls_are_parsed_into_tool_calls():
    call = SimpleNamespace(name="set_field", args={"field": "first_name", "value": "Ada"})
    reply = SimpleNamespace(candidates=[SimpleNamespace(content="RAW")], function_calls=[call], text=None)
    llm, _ = _adapter(reply)
    response = await llm.generate(SYSTEM_PROMPT, [Message(role="user", text="x")], TOOL_SPECS)
    assert response.tool_calls == [ToolCall("set_field", {"field": "first_name", "value": "Ada"})]
    assert response.text is None
    assert response.raw == "RAW"


async def test_plain_text_reply_has_no_tool_calls():
    reply = SimpleNamespace(candidates=[], function_calls=None, text="  Sure, let's do that.  ")
    llm, _ = _adapter(reply)
    response = await llm.generate(SYSTEM_PROMPT, [Message(role="user", text="x")], TOOL_SPECS)
    assert response.text == "Sure, let's do that."
    assert response.tool_calls == []


def test_missing_key_fails_fast(monkeypatch):
    import pytest

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="GEMINI_API_KEY"):
        GeminiLLM(api_key=None)


async def test_gemini_rotates_to_fallback_model_on_429_and_503():
    from types import SimpleNamespace
    from crm_agent.llm import GeminiLLM, Message

    llm = GeminiLLM(
        api_key="test-key",
        model="m-primary",
        fallback_models=("m-primary", "m-second", "m-third"),
    )
    tried: list[str] = []

    async def fake_generate(*, model, contents, config):
        tried.append(model)
        if model == "m-primary":
            raise RuntimeError("429 RESOURCE_EXHAUSTED")
        if model == "m-second":
            raise RuntimeError("503 UNAVAILABLE")
        return SimpleNamespace(candidates=[], function_calls=[], text="Fallback worked")

    llm._client = SimpleNamespace(aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate)))
    res = await llm.generate("sys", [Message(role="user", text="hi")], [])
    assert tried == ["m-primary", "m-second", "m-third"]
    assert res.text == "Fallback worked"
    assert llm.model == "m-third"
