"""Live tests against the public EspoCRM demo (network + Chromium required).

Run with:  .venv/bin/pytest -m live -v
These write real records to the shared demo, so each test uses a unique
name and the opportunity test restores the original stage afterwards.
"""

import time

import pytest

from crm_agent.espo_driver import EspoDriver

pytestmark = pytest.mark.live


async def test_create_contact_saves_and_reads_back():
    stamp = str(int(time.time()))[-6:]
    last = f"Smoke{stamp}"
    email = f"voice.smoke.{stamp}@example.com"
    async with EspoDriver(visual_delay_s=0) as driver:
        result = await driver.create_contact(
            first_name="Voice",
            last_name=last,
            email=email,
            phone="5551234567",
            description="Automated Phase 1 check",
        )

    assert result.error is None, result.error
    assert result.ok, result.after
    assert result.saved
    assert result.record_id, "saved contact should expose a record id"
    assert result.url.endswith(f"#Contact/view/{result.record_id}")
    assert f"Voice {last}" in result.after["name"]
    assert result.after["emailAddress"] == email


async def test_move_opportunity_stage_persists_and_restores():
    async with EspoDriver(visual_delay_s=0) as driver:
        ids = await driver.list_opportunity_ids(limit=1)
        assert ids, "demo should have at least one opportunity"
        record_id = ids[0]

        original = await driver.read_opportunity_stage(record_id)
        target = "Qualification" if original != "Qualification" else "Proposal"

        moved = await driver.move_opportunity_stage(record_id, target)
        assert moved.ok, moved.error
        assert moved.after["stage"] == target
        assert moved.before["stage"] == original

        # Put the shared demo record back the way we found it.
        restored = await driver.move_opportunity_stage(record_id, original)
        assert restored.ok, restored.error
        assert restored.after["stage"] == original


async def test_unknown_stage_is_rejected_without_saving():
    async with EspoDriver(visual_delay_s=0) as driver:
        ids = await driver.list_opportunity_ids(limit=1)
        record_id = ids[0]
        before = await driver.read_opportunity_stage(record_id)

        result = await driver.move_opportunity_stage(record_id, "Definitely Not A Stage")

        assert result.ok is False
        assert result.saved is False
        assert "Valid stages" in (result.error or "")
        assert await driver.read_opportunity_stage(record_id) == before


async def test_opportunity_cards_have_real_names_not_view_links():
    async with EspoDriver(visual_delay_s=0) as driver:
        cards = await driver.list_opportunity_cards(limit=5)
    assert len(cards) >= 2, "demo should show several opportunities"
    names = [c["name"] for c in cards]
    assert all(name.lower() != "view" for name in names), names
    assert len(set(names)) == len(names), f"names should be distinct: {names}"
    assert all(c["id"] and c["name"] for c in cards)
