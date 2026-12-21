"""Test doubles shared by offline tests: scripted LLM, fake CRM, fake browser page."""

import asyncio
from typing import Any, Callable

from crm_agent.llm import LLMResponse, Message, ToolCall
from crm_agent.results import ActionResult

ArgsSpec = dict[str, Any] | Callable[[list[Message]], dict[str, Any]]


def tool_result(messages: list[Message], name: str) -> dict[str, Any]:
    """Latest result of a named tool call, so scripted steps can use real tokens."""
    for msg in reversed(messages):
        for result_name, result in msg.tool_results:
            if result_name == name:
                return result
    raise AssertionError(f"no result yet for {name}")


class ScriptedToolLLM:
    """Each step is ("tool", name, args_or_fn) or ("say", text). One step per model call."""

    def __init__(self, *steps: tuple) -> None:
        self.steps = list(steps)

    async def generate(self, system, messages, tools) -> LLMResponse:
        if not self.steps:
            return LLMResponse(text="done")
        step = self.steps.pop(0)
        if step[0] == "say":
            return LLMResponse(text=step[1])
        _, name, args = step
        resolved = args(messages) if callable(args) else args
        return LLMResponse(tool_calls=[ToolCall(name=name, args=resolved)])


class FakeMouse:
    def __init__(self) -> None:
        self.clicks: list[tuple[float, float]] = []

    async def click(self, x: float, y: float) -> None:
        self.clicks.append((x, y))


class FakePage:
    url = "https://demo.us.espocrm.com/#Contact/create"
    viewport_size = {"width": 1280, "height": 800}

    def __init__(self) -> None:
        self.mouse = FakeMouse()

    async def screenshot(self, **kwargs) -> bytes:
        return b"\xff\xd8fake-jpeg"


class FakeCRM:
    """Stands in for EspoDriver. Records saves and can simulate page drift or barge-in."""

    def __init__(self, live_override: dict[str, str] | None = None,
                 cards: list[dict[str, str]] | None = None,
                 interrupt_during_save: Any = None) -> None:
        self.live_override = live_override or {}
        self.cards = cards or []
        self.created: list[dict[str, Any]] = []
        self.moved: list[dict[str, Any]] = []
        self.interrupt_during_save = interrupt_during_save
        self.page = FakePage()
        self.started = False

    async def start(self) -> None:
        self.started = True

    async def close(self) -> None:
        self.started = False

    async def list_opportunity_cards(self, limit: int = 10):
        return self.cards[:limit]

    async def create_contact(self, first_name, last_name, email=None, phone=None,
                             description=None, guard=None) -> ActionResult:
        draft = {"first_name": first_name, "last_name": last_name,
                 "email": email or "", "phone": phone or "", "description": description or ""}
        live = {**draft, **self.live_override}
        if guard:
            problem = guard(live)
            if problem:
                return ActionResult(ok=False, action="create_contact", error=problem, before=live)
        if self.interrupt_during_save:
            await asyncio.sleep(0)
            self.interrupt_during_save.interrupt()
            await asyncio.sleep(0.01)
        self.created.append(draft)
        return ActionResult(ok=True, action="create_contact", record_id="c1", url="#Contact/view/c1",
                            saved=True, before=draft, after={"name": f"{first_name} {last_name}"})

    async def move_opportunity_stage(self, record_id, target_stage, guard=None) -> ActionResult:
        if guard:
            problem = guard({"target_stage": target_stage})
            if problem:
                return ActionResult(ok=False, action="move_opportunity_stage", error=problem)
        self.moved.append({"record_id": record_id, "target_stage": target_stage})
        return ActionResult(ok=True, action="move_opportunity_stage", record_id=record_id,
                            saved=True, after={"stage": target_stage})
