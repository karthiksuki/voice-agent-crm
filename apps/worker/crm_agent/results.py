"""Structured results returned by every CRM action.

Each action reports what it *read back from the DOM* after the write, so the
voice agent can narrate facts instead of assumptions.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ActionResult:
    ok: bool
    action: str
    record_id: str | None = None
    url: str = ""
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)
    saved: bool = False
    error: str | None = None
    # A blocking dialog EspoCRM showed (e.g. duplicate check). Set when the
    # save did not complete so the agent can ask the user what to do.
    pending_dialog: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
