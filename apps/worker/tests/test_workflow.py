"""Offline tests for the workflow state machine and confirmation gate."""

from crm_agent.workflow import Phase, WorkflowEngine


def _ready_contact(engine: WorkflowEngine) -> str:
    engine.start("create_contact")
    engine.set_field("first_name", "Ada")
    engine.set_field("last_name", "Lovelace")
    review = engine.review()
    assert review["ok"], review
    return review["review_token"]


def test_review_requires_required_fields():
    engine = WorkflowEngine()
    engine.start("create_contact")
    engine.set_field("first_name", "Ada")
    review = engine.review()
    assert review["ok"] is False
    assert "last_name" in review["error"]
    assert engine.phase == Phase.COLLECTING


def test_full_happy_path_authorises_save():
    engine = WorkflowEngine()
    token = _ready_contact(engine)
    assert engine.confirm(token).ok
    assert engine.phase == Phase.CONFIRMED
    allowed, reason = engine.authorize_save()
    assert allowed, reason


def test_save_blocked_without_confirmation():
    engine = WorkflowEngine()
    _ready_contact(engine)
    allowed, reason = engine.authorize_save()
    assert not allowed
    assert "not been confirmed" in reason


def test_correction_after_review_clears_confirmation():
    engine = WorkflowEngine()
    token = _ready_contact(engine)
    engine.confirm(token)

    engine.set_field("last_name", "Lovelace-King")

    assert engine.phase == Phase.COLLECTING
    assert engine.confirmed_hash is None
    allowed, _ = engine.authorize_save()
    assert not allowed


def test_stale_review_token_is_rejected():
    engine = WorkflowEngine()
    token = _ready_contact(engine)
    engine.set_field("email", "ada@example.com")  # draft changed after review
    result = engine.confirm(token)
    assert result.ok is False
    assert engine.phase == Phase.COLLECTING


def test_live_page_mismatch_is_reported():
    engine = WorkflowEngine()
    token = _ready_contact(engine)
    engine.confirm(token)
    problem = engine.check_live({"last_name": "Lovelce"})
    assert problem is not None
    assert "confirmed value is 'Lovelace'" in problem


def test_live_page_match_is_ok_ignoring_case_and_punctuation():
    engine = WorkflowEngine()
    token = _ready_contact(engine)
    engine.confirm(token)
    assert engine.check_live({"first_name": "ADA", "last_name": "lovelace"}) is None


def test_unknown_field_is_refused():
    engine = WorkflowEngine()
    engine.start("create_contact")
    entry = engine.set_field("salary", "1000000")
    assert entry.ok is False


def test_stage_workflow_fields():
    engine = WorkflowEngine()
    engine.start("move_opportunity_stage")
    engine.set_field("record_id", "abc123")
    engine.set_field("target_stage", "Proposal")
    review = engine.review()
    assert review["ok"]
    assert engine.confirm(review["review_token"]).ok


def test_ledger_records_every_change_in_order():
    engine = WorkflowEngine()
    token = _ready_contact(engine)
    engine.confirm(token)
    engine.record_save(True, "saved", after={"name": "Ada Lovelace"})
    actions = [entry.action for entry in engine.ledger]
    assert actions == ["start", "set_field", "set_field", "review", "confirm", "save"]
    assert [entry.step for entry in engine.ledger] == list(range(1, 7))
    assert engine.phase == Phase.SAVED


def test_correction_after_save_reopens_collecting():
    engine = WorkflowEngine()
    token = _ready_contact(engine)
    engine.confirm(token)
    engine.record_save(True, "saved")
    engine.set_field("email", "ada@example.com")
    assert engine.phase == Phase.COLLECTING


def test_failed_save_can_be_corrected():
    engine = WorkflowEngine()
    token = _ready_contact(engine)
    engine.confirm(token)
    engine.record_save(False, "duplicate dialog")
    assert engine.phase == Phase.FAILED
    engine.reset_failed()
    assert engine.phase == Phase.COLLECTING
