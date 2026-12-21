"""Offline agent tests: scripted LLM + fake CRM. No browser, no network."""

import asyncio
from typing import Any, Callable

from crm_agent.agent import AgentSession, ToolDispatcher
from crm_agent.interruption import TurnController
from crm_agent.llm import LLMResponse, Message, ToolCall
from crm_agent.results import ActionResult
from crm_agent.workflow import Phase, WorkflowEngine

ArgsSpec = dict[str, Any] | Callable[[list[Message]], dict[str, Any]]


def tool_result(messages: list[Message], name: str) -> dict[str, Any]:
    """Latest result of a named tool call, so scripted steps can use real tokens."""
    for msg in reversed(messages):
        for result_name, result in msg.tool_results:
            if result_name == name:
                return result
    raise AssertionError(f"no result yet for {name}")


class ScriptedToolLLM:
    """Each step is ("tool", name, args_or_fn) or ("say", text). One step per model call."""

    def __init__(self, *steps: tuple) -> None:
        self.steps = list(steps)

    async def generate(self, system, messages, tools) -> LLMResponse:
        if not self.steps:
            return LLMResponse(text="done")
        step = self.steps.pop(0)
        if step[0] == "say":
            return LLMResponse(text=step[1])
        _, name, args = step
        resolved = args(messages) if callable(args) else args
        return LLMResponse(tool_calls=[ToolCall(name=name, args=resolved)])


class FakeCRM:
    def __init__(self, live_override: dict[str, str] | None = None,
                 cards: list[dict[str, str]] | None = None,
                 interrupt_during_save: TurnController | None = None) -> None:
        self.live_override = live_override or {}
        self.cards = cards or []
        self.created: list[dict[str, Any]] = []
        self.moved: list[dict[str, Any]] = []
        self.interrupt_during_save = interrupt_during_save

    async def list_opportunity_cards(self, limit: int = 10):
        return self.cards[:limit]

    async def create_contact(self, first_name, last_name, email=None, phone=None,
                             description=None, guard=None) -> ActionResult:
        draft = {"first_name": first_name, "last_name": last_name,
                 "email": email or "", "phone": phone or "", "description": description or ""}
        live = {**draft, **self.live_override}
        if guard:
            problem = guard(live)
            if problem:
                return ActionResult(ok=False, action="create_contact", error=problem, before=live)
        if self.interrupt_during_save:
            await asyncio.sleep(0)
            self.interrupt_during_save.interrupt()
            await asyncio.sleep(0.01)
        self.created.append(draft)
        return ActionResult(ok=True, action="create_contact", record_id="c1", url="#Contact/view/c1",
                            saved=True, before=draft, after={"name": f"{first_name} {last_name}"})

    async def move_opportunity_stage(self, record_id, target_stage, guard=None) -> ActionResult:
        if guard:
            problem = guard({"target_stage": target_stage})
            if problem:
                return ActionResult(ok=False, action="move_opportunity_stage", error=problem)
        self.moved.append({"record_id": record_id, "target_stage": target_stage})
        return ActionResult(ok=True, action="move_opportunity_stage", record_id=record_id,
                            saved=True, after={"stage": target_stage})


def build(llm_steps, crm: FakeCRM | None = None, turns: TurnController | None = None):
    engine = WorkflowEngine()
    crm = crm or FakeCRM()
    turns = turns or TurnController()
    dispatcher = ToolDispatcher(engine, crm, turns)
    session = AgentSession(ScriptedToolLLM(*llm_steps), dispatcher)
    return session, engine, crm, dispatcher


async def test_full_contact_flow_saves_only_after_confirmation():
    token = lambda m: {"review_token": tool_result(m, "review_draft")["review_token"]}
    session, engine, crm, _ = build([
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("tool", "set_field", {"field": "first_name", "value": "Ada"}),
        ("tool", "set_field", {"field": "last_name", "value": "Lovelace"}),
        ("tool", "review_draft", {}),
        ("say", "Should I save Ada Lovelace?"),
        ("tool", "confirm_draft", token),
        ("tool", "save_draft", {}),
        ("say", "Saved Ada Lovelace."),
    ])
    first = await session.respond("create a contact for Ada Lovelace")
    assert "save Ada Lovelace" in first.text
    assert crm.created == []  # nothing saved before the user said yes

    second = await session.respond("yes, save it")
    assert second.text == "Saved Ada Lovelace."
    assert crm.created == [{"first_name": "Ada", "last_name": "Lovelace",
                            "email": "", "phone": "", "description": ""}]
    assert engine.phase == Phase.SAVED
    assert [e.action for e in engine.ledger][-2:] == ["confirm", "save"]


async def test_save_without_confirmation_is_refused():
    session, engine, crm, _ = build([
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("tool", "set_field", {"field": "first_name", "value": "Ada"}),
        ("tool", "set_field", {"field": "last_name", "value": "Lovelace"}),
        ("tool", "save_draft", {}),
        ("say", "I still need your confirmation first."),
    ])
    turn = await session.respond("save it now")
    save_result = [t for t in turn.trace if t["tool"] == "save_draft"][0]["result"]
    assert save_result["saved"] is False
    assert "not been confirmed" in save_result["error"]
    assert crm.created == []


async def test_correction_after_review_invalidates_old_token():
    token_from_review = {}

    def remember_token(m):
        token_from_review["t"] = tool_result(m, "review_draft")["review_token"]
        return {"review_token": token_from_review["t"]}

    session, engine, crm, _ = build([
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("tool", "set_field", {"field": "first_name", "value": "Ada"}),
        ("tool", "set_field", {"field": "last_name", "value": "Lovelce"}),  # typo heard by STT
        ("tool", "review_draft", {}),
        ("say", "I have Ada Lovelce. Is that right?"),
        ("tool", "set_field", {"field": "last_name", "value": "Lovelace"}),  # user corrects it
        ("tool", "review_draft", {}),
        ("say", "Corrected to Ada Lovelace. Confirm?"),
        ("tool", "confirm_draft", remember_token),
        ("tool", "save_draft", {}),
        ("say", "Saved."),
    ])
    await session.respond("create a contact Ada Lovelce")
    await session.respond("no, it's Lovelace")
    assert crm.created == []  # the corrected draft is still waiting for a yes
    final = await session.respond("yes")
    save_trace = [t for t in final.trace if t["tool"] == "save_draft"][0]["result"]
    assert save_trace["saved"] is True
    assert crm.created[-1]["last_name"] == "Lovelace"


async def test_stale_token_after_edit_is_rejected():
    session, engine, crm, dispatcher = build([
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("tool", "set_field", {"field": "first_name", "value": "Ada"}),
        ("tool", "set_field", {"field": "last_name", "value": "Lovelace"}),
        ("tool", "review_draft", {}),
        ("tool", "set_field", {"field": "email", "value": "ada@example.com"}),
        ("tool", "confirm_draft", lambda m: {"review_token": tool_result(m, "review_draft")["review_token"]}),
        ("say", "The old review no longer matches. Let me review again."),
    ])
    turn = await session.respond("set it up")
    confirm = [t for t in turn.trace if t["tool"] == "confirm_draft"][0]["result"]
    assert confirm["ok"] is False
    assert engine.phase == Phase.COLLECTING


async def test_page_mismatch_blocks_save():
    crm = FakeCRM(live_override={"last_name": "Lovelce"})  # what the page actually holds
    session, engine, _, _ = build([
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("tool", "set_field", {"field": "first_name", "value": "Ada"}),
        ("tool", "set_field", {"field": "last_name", "value": "Lovelace"}),
        ("tool", "review_draft", {}),
        ("tool", "confirm_draft", lambda m: {"review_token": tool_result(m, "review_draft")["review_token"]}),
        ("tool", "save_draft", {}),
        ("say", "The page does not match what you confirmed, so I did not save."),
    ], crm=crm)
    turn = await session.respond("go")
    save = [t for t in turn.trace if t["tool"] == "save_draft"][0]["result"]
    assert save["saved"] is False
    assert "confirmed value is 'Lovelace'" in save["error"]
    assert crm.created == []


async def test_opportunity_name_resolves_and_ambiguity_is_reported():
    cards = [{"id": "o1", "name": "Laptop Bulk Purchase"}, {"id": "o2", "name": "Laptop Maintenance"},
             {"id": "o3", "name": "15 Tablets Purchase"}]
    session, engine, crm, dispatcher = build([
        ("tool", "start_workflow", {"workflow": "move_opportunity_stage"}),
        ("tool", "list_opportunities", {"limit": 5}),
        ("tool", "set_field", {"field": "record_id", "value": "Laptop"}),
        ("say", "Which laptop deal do you mean?"),
        ("tool", "set_field", {"field": "record_id", "value": "tablets"}),
        ("tool", "set_field", {"field": "target_stage", "value": "Proposal"}),
    ], crm=FakeCRM(cards=cards))
    turn = await session.respond("move the laptop deal")
    ambiguous = [t for t in turn.trace if t["tool"] == "set_field"][0]["result"]
    assert ambiguous["ok"] is False
    assert "Laptop Bulk Purchase" in ambiguous["error"] and "Laptop Maintenance" in ambiguous["error"]
    await session.respond("the tablets one")
    assert dispatcher.engine.fields["record_id"] == "o3"


async def test_interrupt_during_save_is_reported_honestly():
    turns = TurnController()
    crm = FakeCRM(interrupt_during_save=turns)
    session, engine, _, _ = build([
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("tool", "set_field", {"field": "first_name", "value": "Ada"}),
        ("tool", "set_field", {"field": "last_name", "value": "Lovelace"}),
        ("tool", "review_draft", {}),
        ("tool", "confirm_draft", lambda m: {"review_token": tool_result(m, "review_draft")["review_token"]}),
        ("tool", "save_draft", {}),
        ("say", "Saved Ada Lovelace. You interrupted, but the save finished first."),
    ], crm=crm, turns=turns)
    turn = await session.respond("save it")
    save = [t for t in turn.trace if t["tool"] == "save_draft"][0]["result"]
    assert save["saved"] is True
    assert "spoke during the save" in save["note"]


async def test_get_status_exposes_ledger_for_grounded_answers():
    session, engine, _, _ = build([
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("tool", "get_status", {}),
        ("say", "I started a contact draft and have not saved anything."),
    ])
    turn = await session.respond("what did you just do?")
    status = [t for t in turn.trace if t["tool"] == "get_status"][0]["result"]
    assert status["phase"] == "collecting"
    assert status["ledger"][0]["action"] == "start"


async def test_unknown_tool_and_bad_arguments_return_errors():
    session, _, _, dispatcher = build([])
    unknown = await dispatcher.dispatch("launch_rocket", {})
    assert unknown["ok"] is False
    bad = await dispatcher.dispatch("set_field", {"nope": 1})
    assert bad["ok"] is False
    assert "Bad arguments" in bad["error"]
