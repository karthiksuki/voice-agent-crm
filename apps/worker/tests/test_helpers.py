"""Offline unit tests for pure helpers (no browser, no network)."""

from crm_agent.espo_driver import normalize_stage, parse_record_id
from crm_agent.results import ActionResult

STAGES = ["Prospecting", "Qualification", "Proposal", "Negotiation", "Closed Won"]


def test_parse_record_id_extracts_matching_entity():
    url = "https://demo.us.espocrm.com/#Contact/view/927009e2d76dec9bd"
    assert parse_record_id(url, "Contact") == "927009e2d76dec9bd"


def test_parse_record_id_rejects_other_entity():
    url = "https://demo.us.espocrm.com/#Opportunity/view/5f630682cd9da29ef"
    assert parse_record_id(url, "Contact") is None


def test_parse_record_id_none_for_create_route():
    assert parse_record_id("https://demo.us.espocrm.com/#Contact/create", "Contact") is None


def test_normalize_stage_is_case_and_spacing_insensitive():
    assert normalize_stage("closed won", STAGES) == "Closed Won"
    assert normalize_stage("  NEGOTIATION ", STAGES) == "Negotiation"
    assert normalize_stage("closedwon", STAGES) == "Closed Won"


def test_normalize_stage_unknown_returns_none():
    assert normalize_stage("Dreaming", STAGES) is None


def test_action_result_serialises():
    result = ActionResult(ok=True, action="create_contact", record_id="abc", saved=True)
    data = result.to_dict()
    assert data["ok"] is True
    assert data["record_id"] == "abc"
    assert data["pending_dialog"] is None
