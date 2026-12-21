"""Offline tests for barge-in handling (no browser needed)."""

import asyncio

from crm_agent.interruption import TurnController


async def test_completed_action_returns_value():
    controller = TurnController()

    async def action():
        await asyncio.sleep(0)
        return "done"

    outcome = await controller.run(action)
    assert outcome.status == "completed"
    assert outcome.value == "done"
    assert outcome.applied


async def test_interrupt_cancels_a_cancellable_action():
    controller = TurnController()
    started = asyncio.Event()
    finished = []

    async def slow_fill():
        started.set()
        await asyncio.sleep(10)
        finished.append("filled")

    async def barge_in():
        await started.wait()
        controller.interrupt()

    outcome, _ = await asyncio.gather(controller.run(slow_fill), barge_in())
    assert outcome.status == "interrupted"
    assert not outcome.applied
    assert finished == []


async def test_shielded_save_finishes_and_is_reported_honestly():
    controller = TurnController()
    started = asyncio.Event()
    saved = []

    async def save():
        started.set()
        await asyncio.sleep(0.05)
        saved.append("saved")
        return "record-1"

    async def barge_in():
        await started.wait()
        controller.interrupt()

    outcome, _ = await asyncio.gather(controller.run(save, shield=True), barge_in())
    assert outcome.status == "completed_after_interrupt"
    assert outcome.value == "record-1"
    assert outcome.applied
    assert saved == ["saved"]


async def test_epoch_increments_on_each_interrupt():
    controller = TurnController()
    assert controller.epoch == 0
    controller.interrupt()
    controller.interrupt()
    assert controller.epoch == 2


async def test_interrupt_with_nothing_running_is_harmless():
    controller = TurnController()
    controller.interrupt()

    async def quick():
        return 1

    outcome = await controller.run(quick)
    assert outcome.status == "completed"
