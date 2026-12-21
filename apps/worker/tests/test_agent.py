"""Offline agent tests: scripted LLM + fake CRM. No browser, no network."""

import asyncio

from crm_agent.agent import AgentSession, ToolDispatcher
from crm_agent.interruption import TurnController
from crm_agent.workflow import Phase, WorkflowEngine

from tests.fakes import FakeCRM, ScriptedToolLLM, tool_result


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
    session, engine, crm, _ = build([
        ("tool", "start_workflow", {"workflow": "create_contact"}),
        ("tool", "set_field", {"field": "first_name", "value": "Ada"}),
        ("tool", "set_field", {"field": "last_name", "value": "Lovelce"}),  # typo heard by STT
        ("tool", "review_draft", {}),
        ("say", "I have Ada Lovelce. Is that right?"),
        ("tool", "set_field", {"field": "last_name", "value": "Lovelace"}),  # user corrects it
        ("tool", "review_draft", {}),
        ("say", "Corrected to Ada Lovelace. Confirm?"),
        ("tool", "confirm_draft", lambda m: {"review_token": tool_result(m, "review_draft")["review_token"]}),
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
    _, _, _, dispatcher = build([])
    unknown = await dispatcher.dispatch("launch_rocket", {})
    assert unknown["ok"] is False
    bad = await dispatcher.dispatch("set_field", {"nope": 1})
    assert bad["ok"] is False
    assert "Bad arguments" in bad["error"]
