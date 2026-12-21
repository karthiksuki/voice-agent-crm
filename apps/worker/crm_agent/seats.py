"""Seat pool: caps concurrent browser sessions and queues the rest in FIFO order."""

from __future__ import annotations


class SeatPool:
    def __init__(self, max_seats: int) -> None:
        if max_seats < 1:
            raise ValueError("max_seats must be at least 1")
        self.max_seats = max_seats
        self._active: list[str] = []
        self._queue: list[str] = []

    def join(self, session_id: str) -> int:
        """Claim a seat or join the queue. Returns the queue position (0 = seated)."""
        if session_id in self._active:
            return 0
        if session_id not in self._queue:
            self._queue.append(session_id)
        self._promote()
        return self.position(session_id)

    def position(self, session_id: str) -> int:
        if session_id in self._active:
            return 0
        if session_id in self._queue:
            return self._queue.index(session_id) + 1
        return -1

    def release(self, session_id: str) -> None:
        if session_id in self._active:
            self._active.remove(session_id)
        elif session_id in self._queue:
            self._queue.remove(session_id)
        self._promote()

    def _promote(self) -> None:
        while self._queue and len(self._active) < self.max_seats:
            self._active.append(self._queue.pop(0))

    def status(self) -> dict[str, int]:
        return {"max": self.max_seats, "active": len(self._active), "queued": len(self._queue)}
