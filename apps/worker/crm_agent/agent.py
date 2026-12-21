"""Voice agent runtime: tool schemas, dispatcher, and the turn loop.

The LLM never touches the browser directly. It calls tools; the dispatcher
checks the workflow state machine, runs the matching EspoCRM action under the
interruption controller, and returns grounded JSON the model must narrate.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from .interruption import TurnController
from .llm import LLM, LLMResponse, Message
from .results import ActionResult
from .workflow import OPTIONAL, WORKFLOWS, WorkflowEngine

ALL_FIELDS = sorted(set(sum(WORKFLOWS.values(), ())) | set(sum(OPTIONAL.values(), ())))

SYSTEM_PROMPT = """You are a friendly voice assistant that guides a person through EspoCRM, a CRM.
You speak out loud, so keep every reply to one or two short sentences, with no lists, markdown, or code.

Workflows you can run:
- create_contact: create a contact. Required: first_name, last_name. Optional: email, phone, description.
- move_opportunity_stage: move an opportunity to another pipeline stage. Use list_opportunities first,
  then set record_id to the opportunity the user means, and target_stage to the stage name.

Rules:
0. If the user's message is audio, FIRST call record_user_words with the exact words the user said,
   verbatim, then continue as normal. Never invent words the user did not say.
1. Start the workflow with start_workflow as soon as the user picks one.
2. Ask for one missing detail at a time. If a name is ambiguous, ask instead of guessing.
3. Before saving, call review_draft, read the values back to the user, and ask them to confirm.
   Call confirm_draft only after the user clearly says yes. Never call save_draft without a confirmation.
4. If the user changes anything after review, call set_field, then review_draft again, and read it back.
5. Only say something was saved if save_draft returned saved=true. Quote the record name it shows.
6. If a tool returns an error, explain it in plain words and ask how to proceed.
7. For questions like "what did you just do?" or "did you save it?", answer only from get_status.
   Never invent actions or values.
"""

TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "record_user_words",
        "description": "Record the exact words the user just spoke (verbatim transcription of their audio).",
        "parameters": {
            "type": "object",
            "properties": {"text": {"type": "string"}},
            "required": ["text"],
        },
    },
    {
        "name": "start_workflow",
        "description": "Begin a workflow. Clears any draft from a previous workflow.",
        "parameters": {
            "type": "object",
            "properties": {"workflow": {"type": "string", "enum": sorted(WORKFLOWS)}},
            "required": ["workflow"],
        },
    },
    {
        "name": "set_field",
        "description": "Set one value on the current draft. For record_id you may pass an opportunity name.",
        "parameters": {
            "type": "object",
            "properties": {
                "field": {"type": "string", "enum": ALL_FIELDS},
                "value": {"type": "string"},
            },
            "required": ["field", "value"],
        },
    },
    {
        "name": "list_opportunities",
        "description": "Read opportunity names and ids from the EspoCRM Opportunities page.",
        "parameters": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 20}},
        },
    },
    {
        "name": "review_draft",
        "description": "Check the draft is complete and return the values to read back for confirmation.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "confirm_draft",
        "description": "Record the user's explicit yes after review. Needs the review_token from review_draft.",
        "parameters": {
            "type": "object",
            "properties": {"review_token": {"type": "string"}},
            "required": ["review_token"],
        },
    },
    {
        "name": "save_draft",
        "description": "Save the confirmed draft in EspoCRM and read the saved record back.",
        "parameters": {"type": "object", "properties": {}},
    },
    {
        "name": "get_status",
        "description": "Return the current workflow phase, fields, and the audit ledger of actions taken.",
        "parameters": {"type": "object", "properties": {}},
    },
]


class CRM(Protocol):
    async def create_contact(self, **kwargs: Any) -> ActionResult: ...
    async def move_opportunity_stage(self, **kwargs: Any) -> ActionResult: ...
    async def list_opportunity_cards(self, limit: int = 10) -> list[dict[str, str]]: ...


class ToolDispatcher:
    def __init__(self, engine: WorkflowEngine, crm: CRM, turns: TurnController) -> None:
        self.engine = engine
        self.crm = crm
        self.turns = turns
        self.cards: list[dict[str, str]] = []

    async def dispatch(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return {"ok": False, "error": f"Unknown tool '{name}'"}
        try:
            return await handler(**args)
        except TypeError as exc:
            return {"ok": False, "error": f"Bad arguments for {name}: {exc}"}

    async def _tool_start_workflow(self, workflow: str) -> dict[str, Any]:
        entry = self.engine.start(workflow)
        return {"ok": entry.ok, "detail": entry.detail, "needs": list(WORKFLOWS.get(workflow, ()))}

    def _resolve_opportunity(self, value: str) -> tuple[str | None, str | None]:
        """Map a spoken opportunity name to its record id; report ambiguity instead of guessing."""
        if any(card["id"] == value for card in self.cards):
            return value, None
        needle = value.strip().lower()
        matches = [c for c in self.cards if needle and needle in c["name"].lower()]
        if len(matches) == 1:
            return matches[0]["id"], None
        if not self.cards:
            return None, "Read the opportunities list first with list_opportunities"
        if not matches:
            return None, f"No opportunity matches '{value}'"
        names = ", ".join(c["name"] for c in matches)
        return None, f"More than one opportunity matches '{value}': {names}. Ask which one."

    async def _tool_set_field(self, field: str, value: str) -> dict[str, Any]:
        if self.engine.workflow == "move_opportunity_stage" and field == "record_id":
            record_id, problem = self._resolve_opportunity(value)
            if problem:
                return {"ok": False, "error": problem}
            value = record_id or value
        entry = self.engine.set_field(field, value)
        return {"ok": entry.ok, "detail": entry.detail, "missing": self.engine.missing_fields()}

    async def _tool_list_opportunities(self, limit: int = 5) -> dict[str, Any]:
        outcome = await self.turns.run(lambda: self.crm.list_opportunity_cards(limit=limit))
        if not outcome.applied:
            return {"ok": False, "error": "Listing was interrupted; please ask again"}
        self.cards = outcome.value
        return {"ok": True, "opportunities": [c["name"] for c in self.cards]}

    async def _tool_review_draft(self) -> dict[str, Any]:
        return self.engine.review()

    async def _tool_confirm_draft(self, review_token: str) -> dict[str, Any]:
        entry = self.engine.confirm(review_token)
        return {"ok": entry.ok, "detail": entry.detail}

    async def _save(self) -> ActionResult:
        fields = self.engine.fields

        def guard(live: dict[str, str]) -> str | None:
            return self.engine.check_live(live)

        if self.engine.workflow == "create_contact":
            return await self.crm.create_contact(
                first_name=fields["first_name"],
                last_name=fields["last_name"],
                email=fields.get("email") or None,
                phone=fields.get("phone") or None,
                description=fields.get("description") or None,
                guard=guard,
            )
        return await self.crm.move_opportunity_stage(
            record_id=fields["record_id"], target_stage=fields["target_stage"], guard=guard
        )

    async def _tool_save_draft(self) -> dict[str, Any]:
        allowed, reason = self.engine.authorize_save()
        if not allowed:
            return {"ok": False, "saved": False, "error": reason}
        outcome = await self.turns.run(self._save, shield=True)
        result: ActionResult = outcome.value
        self.engine.record_save(result.ok, result.error or "saved", before=result.before, after=result.after)
        if not result.ok:
            self.engine.reset_failed()
        response: dict[str, Any] = {
            "ok": result.ok,
            "saved": result.saved,
            "record_id": result.record_id,
            "url": result.url,
            "after": result.after,
            "error": result.error,
            "pending_dialog": result.pending_dialog,
        }
        if outcome.status == "completed_after_interrupt":
            response["note"] = "The user spoke during the save; the save finished first."
        return response

    async def _tool_get_status(self) -> dict[str, Any]:
        return self.engine.summary()

    async def _tool_record_user_words(self, text: str) -> dict[str, Any]:
        # Pure bookkeeping: the session reads the words back from the trace for the chat log.
        return {"ok": True, "recorded": text.strip()}


@dataclass
class AgentTurn:
    text: str
    trace: list[dict[str, Any]] = field(default_factory=list)


class AgentSession:
    MAX_TOOL_ROUNDS = 8

    def __init__(self, llm: LLM, dispatcher: ToolDispatcher, system: str = SYSTEM_PROMPT) -> None:
        self.llm = llm
        self.dispatcher = dispatcher
        self.system = system
        self.messages: list[Message] = []

    async def respond(
        self,
        user_text: str | None = None,
        audio: tuple[bytes, str] | None = None,
    ) -> AgentTurn:
        self.messages.append(Message(role="user", text=user_text, audio=audio))
        trace: list[dict[str, Any]] = []
        for _ in range(self.MAX_TOOL_ROUNDS):
            response: LLMResponse = await self.llm.generate(self.system, self.messages, TOOL_SPECS)
            if not response.tool_calls:
                text = (response.text or "").strip()
                self.messages.append(Message(role="model", text=text, raw=response.raw))
                return AgentTurn(text=text or "Sorry, could you say that again?", trace=trace)

            self.messages.append(Message(role="model", tool_calls=response.tool_calls, raw=response.raw))
            results = []
            for call in response.tool_calls:
                result = await self.dispatcher.dispatch(call.name, call.args)
                trace.append({"tool": call.name, "args": call.args, "result": result})
                results.append((call.name, result))
            self.messages.append(Message(role="tool", tool_results=results))
        return AgentTurn(text="I got stuck on that step. Could you tell me again what you want to do?", trace=trace)
