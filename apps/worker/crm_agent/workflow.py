"""Workflow state machine, confirmation gate, and grounded audit ledger.

Phases move strictly forward for a save:

    IDLE -> COLLECTING -> REVIEW -> CONFIRMED -> SAVED
                 ^           |
                 +-----------+   (any field change after review/confirm
                                  invalidates the confirmation)

A save is only authorised when the draft was confirmed *and* the live page
still matches the confirmed values (checked by ``check_live``).
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

WORKFLOWS: dict[str, tuple[str, ...]] = {
    "create_contact": ("first_name", "last_name"),
    "move_opportunity_stage": ("record_id", "target_stage"),
}
OPTIONAL: dict[str, tuple[str, ...]] = {
    "create_contact": ("email", "phone", "description"),
    "move_opportunity_stage": (),
}


class Phase(str, Enum):
    IDLE = "idle"
    COLLECTING = "collecting"
    REVIEW = "review"
    CONFIRMED = "confirmed"
    SAVED = "saved"
    FAILED = "failed"


@dataclass(frozen=True)
class LedgerEntry:
    step: int
    action: str
    field: str | None
    before: Any
    after: Any
    ok: bool
    detail: str
    ts: float


@dataclass
class WorkflowEngine:
    clock: Callable[[], float] = time.time
    workflow: str | None = None
    phase: Phase = Phase.IDLE
    fields: dict[str, str] = field(default_factory=dict)
    confirmed_hash: str | None = None
    ledger: list[LedgerEntry] = field(default_factory=list)
    _step: int = 0

    # ---- helpers ---------------------------------------------------------

    def _record(self, action: str, ok: bool, detail: str, name: str | None = None,
                before: Any = None, after: Any = None) -> LedgerEntry:
        self._step += 1
        entry = LedgerEntry(self._step, action, name, before, after, ok, detail, self.clock())
        self.ledger.append(entry)
        return entry

    @staticmethod
    def _norm(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", value.lower())

    def draft_hash(self) -> str:
        payload = json.dumps({"workflow": self.workflow, "fields": self.fields}, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def missing_fields(self) -> list[str]:
        if self.workflow is None:
            return []
        return [name for name in WORKFLOWS[self.workflow] if not self.fields.get(name, "").strip()]

    # ---- transitions -----------------------------------------------------

    def start(self, workflow: str) -> LedgerEntry:
        if workflow not in WORKFLOWS:
            return self._record("start", False, f"Unknown workflow '{workflow}'")
        self.workflow = workflow
        self.fields = {}
        self.confirmed_hash = None
        self.phase = Phase.COLLECTING
        return self._record("start", True, f"Started {workflow}")

    def set_field(self, name: str, value: str) -> LedgerEntry:
        allowed = set(WORKFLOWS.get(self.workflow or "", ())) | set(OPTIONAL.get(self.workflow or "", ()))
        if self.workflow is None:
            return self._record("set_field", False, "No workflow is active")
        if name not in allowed:
            return self._record("set_field", False, f"'{name}' is not a field of {self.workflow}")
        value = value.strip()
        before = self.fields.get(name)
        if before == value:
            return self._record("set_field", True, f"{name} unchanged", name, before, value)
        self.fields[name] = value
        if self.phase in (Phase.REVIEW, Phase.CONFIRMED):
            # Any edit after review means the user has not seen the new draft.
            self.confirmed_hash = None
            self.phase = Phase.COLLECTING
            detail = f"{name} changed after review; confirmation cleared"
        else:
            if self.phase == Phase.SAVED:
                self.phase = Phase.COLLECTING
            detail = f"{name} set"
        return self._record("set_field", True, detail, name, before, value)

    def review(self) -> dict[str, Any]:
        """Move to REVIEW and return the snapshot the user must confirm."""
        if self.workflow is None:
            return {"ok": False, "error": "No workflow is active"}
        missing = self.missing_fields()
        if missing:
            self._record("review", False, f"Missing: {', '.join(missing)}")
            return {"ok": False, "error": f"Missing required fields: {', '.join(missing)}"}
        self.phase = Phase.REVIEW
        token = self.draft_hash()
        self._record("review", True, f"Draft ready for review ({token})")
        return {"ok": True, "workflow": self.workflow, "fields": dict(self.fields), "review_token": token}

    def confirm(self, review_token: str) -> LedgerEntry:
        if self.phase != Phase.REVIEW:
            return self._record("confirm", False, "Nothing has been reviewed yet")
        if review_token != self.draft_hash():
            self.phase = Phase.COLLECTING
            return self._record("confirm", False, "Draft changed since review; review again")
        self.confirmed_hash = review_token
        self.phase = Phase.CONFIRMED
        return self._record("confirm", True, "User confirmed the draft")

    def check_live(self, live_values: dict[str, str]) -> str | None:
        """Compare what the CRM page holds right before save against the confirmed draft.

        Returns an error message on mismatch, or None when the page matches.
        """
        for name, live in live_values.items():
            if name not in self.fields:
                continue
            if self._norm(live) != self._norm(self.fields[name]):
                return f"Page shows {name}='{live}' but confirmed value is '{self.fields[name]}'"
        return None

    def authorize_save(self) -> tuple[bool, str]:
        if self.phase != Phase.CONFIRMED:
            return False, "Save blocked: the draft has not been confirmed"
        if self.confirmed_hash != self.draft_hash():
            return False, "Save blocked: confirmed draft no longer matches"
        return True, "authorised"

    def record_save(self, ok: bool, detail: str, before: Any = None, after: Any = None) -> LedgerEntry:
        self.phase = Phase.SAVED if ok else Phase.FAILED
        return self._record("save", ok, detail, None, before, after)

    def reset_failed(self) -> None:
        """Allow the user to correct a failed save by collecting again."""
        if self.phase == Phase.FAILED:
            self.confirmed_hash = None
            self.phase = Phase.COLLECTING

    def summary(self) -> dict[str, Any]:
        return {
            "workflow": self.workflow,
            "phase": self.phase.value,
            "fields": dict(self.fields),
            "missing": self.missing_fields(),
            "confirmed": self.confirmed_hash is not None,
            "ledger": [entry.__dict__ for entry in self.ledger[-20:]],
        }
