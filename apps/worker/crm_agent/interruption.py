"""Barge-in handling for browser actions.

Every browser action runs under a ``TurnController``. When the user talks
over the agent, ``interrupt()`` bumps the epoch and cancels whatever is still
safe to cancel. Actions that must not be half-applied (a save click) are
``shield``ed: they finish, and the outcome says so, so the agent can report
exactly what happened.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class Outcome:
    status: str  # "completed" | "interrupted" | "completed_after_interrupt"
    value: Any = None

    @property
    def applied(self) -> bool:
        return self.status in ("completed", "completed_after_interrupt")


class TurnController:
    def __init__(self) -> None:
        self.epoch = 0
        self._current: asyncio.Task | None = None
        self._current_shielded = False

    async def run(self, action: Callable[[], Awaitable[T]], shield: bool = False) -> Outcome:
        epoch = self.epoch
        task = asyncio.ensure_future(action())
        self._current = task
        self._current_shielded = shield
        try:
            value = await asyncio.shield(task) if shield else await task
        except asyncio.CancelledError:
            if task.cancelled() or not task.done():
                return Outcome("interrupted")
            raise
        finally:
            if self._current is task:
                self._current = None
        if epoch != self.epoch:
            # A shielded action finished after the user spoke over it.
            return Outcome("completed_after_interrupt", value)
        return Outcome("completed", value)

    def interrupt(self) -> int:
        """Called on barge-in. Returns the new epoch."""
        self.epoch += 1
        task = self._current
        if task is not None and not task.done() and not self._current_shielded:
            task.cancel()
        return self.epoch
