"""Playwright driver for the EspoCRM public demo.

Each ``EspoDriver`` owns one isolated browser context (one "seat"). Actions
use EspoCRM's own DOM hooks (``data-name``, ``data-action``, route hashes)
and read values back after every write.
"""

from __future__ import annotations

import asyncio
import os
import re
from typing import Any, Callable

from playwright.async_api import Locator, Page, Playwright, async_playwright

from .overlay import OVERLAY_JS
from .results import ActionResult

BASE_URL = "https://demo.us.espocrm.com"
NAV_TIMEOUT_MS = 35_000
ACTION_TIMEOUT_MS = 12_000
# Pause after highlighting so a human can see what the agent is touching.
DEFAULT_VISUAL_DELAY_S = 0.35
# How long #main must stay unchanged before a view counts as rendered.
RENDER_QUIET_S = 0.8

# Called with the values on the page just before save; a string aborts the save.
Guard = Callable[[dict[str, str]], "str | None"]

_RECORD_ID_RE = re.compile(r"#(?P<entity>\w+)/view/(?P<id>[A-Za-z0-9]+)")


def parse_record_id(url: str, entity: str) -> str | None:
    """Return the record id from a ``#Entity/view/<id>`` URL, if it matches."""
    match = _RECORD_ID_RE.search(url)
    if match and match.group("entity") == entity:
        return match.group("id")
    return None


def _digits(value: str) -> str:
    return re.sub(r"\D", "", value)


def normalize_stage(requested: str, options: list[str]) -> str | None:
    """Match a spoken stage name (case/spacing-insensitive) to a real option."""

    def key(value: str) -> str:
        return re.sub(r"[^a-z0-9]", "", value.lower())

    wanted = key(requested)
    for option in options:
        if key(option) == wanted:
            return option
    return None


class EspoDriver:
    def __init__(
        self,
        base_url: str = BASE_URL,
        headless: bool = True,
        visual_delay_s: float = DEFAULT_VISUAL_DELAY_S,
        username: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headless = headless
        self.visual_delay_s = visual_delay_s
        self.username = username  # demo default (Administrator) when None
        self._pw: Playwright | None = None
        self._browser = None
        self._context = None
        self.page: Page | None = None

    # ---- lifecycle -------------------------------------------------------

    async def start(self) -> None:
        self._pw = await async_playwright().start()
        # Containers usually lack the user namespaces Chromium's sandbox needs.
        args = ["--no-sandbox", "--disable-dev-shm-usage"] if os.environ.get("CHROMIUM_NO_SANDBOX") == "1" else []
        self._browser = await self._pw.chromium.launch(headless=self.headless, args=args)
        self._context = await self._browser.new_context(
            viewport={"width": 1280, "height": 800}
        )
        await self._context.add_init_script(OVERLAY_JS)
        self.page = await self._context.new_page()
        self.page.set_default_timeout(ACTION_TIMEOUT_MS)
        await self.login()

    async def close(self) -> None:
        if self._context:
            await self._context.close()
        if self._browser:
            await self._browser.close()
        if self._pw:
            await self._pw.stop()
        self._context = self._browser = self._pw = self.page = None

    async def __aenter__(self) -> "EspoDriver":
        await self.start()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        await self.close()

    # ---- navigation & readiness -----------------------------------------

    async def login(self) -> None:
        page = self._page()
        last_exc: Exception | None = None
        for attempt in range(2):
            try:
                await page.goto(self.base_url + "/", wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                # Wait for whichever screen renders first: login form or the app itself.
                await page.wait_for_selector("#btn-login, #main", state="attached", timeout=NAV_TIMEOUT_MS)
                last_exc = None
                break
            except Exception as exc:
                last_exc = exc
                if attempt == 0:
                    await asyncio.sleep(1.5)
        if last_exc is not None:
            raise last_exc
        if await page.locator("#btn-login").count():
            if self.username:
                await self._set_login_user(self.username)
            await page.click("#btn-login")
            # EspoCRM reloads into the app after login; #main only exists there.
            await page.wait_for_selector("#main", state="attached", timeout=NAV_TIMEOUT_MS)
        await self.wait_ready()

    async def _set_login_user(self, username: str) -> None:
        page = self._page()
        await page.click(".selectize-input")
        await page.click(f'.selectize-dropdown .option:has-text("{username}")')

    async def ensure_logged_in(self) -> None:
        """Re-login if the public demo dropped the session mid-call."""
        if await self._page().locator("#btn-login").count():
            await self.login()

    async def navigate(self, route: str, ready_selector: str | None = None) -> None:
        """Go to a hash route such as ``Contact/create`` or ``Opportunity/list``.

        ``ready_selector`` is an element that must be visible before the
        route counts as rendered (e.g. the first field of a form).
        """
        await self.ensure_logged_in()
        page = self._page()
        target = f"{self.base_url}/#{route.lstrip('#')}"
        if page.url != target:
            await page.goto(target, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        await self.wait_ready(ready_selector)

    async def wait_ready(self, ready_selector: str | None = None) -> None:
        """Wait until EspoCRM has finished rendering the current view.

        EspoCRM is a Backbone SPA: the route changes before the view is drawn
        (~2s on the demo), and the demo keeps background polling open, so
        ``networkidle`` is unreliable. Instead we wait for an optional
        element to appear and for ``#main`` to stop changing.
        """
        page = self._page()
        if ready_selector:
            await page.wait_for_selector(ready_selector, state="visible", timeout=NAV_TIMEOUT_MS)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + NAV_TIMEOUT_MS / 1000
        last_size = -2
        stable_since = loop.time()
        while loop.time() < deadline:
            size = await page.evaluate("() => (document.querySelector('#main') || {innerHTML: ''}).innerHTML.length")
            busy = await page.evaluate(
                """() => [...document.querySelectorAll('.preloader, #loader, .loader')]
                        .some(el => el.offsetParent !== null)"""
            )
            if size != last_size:
                last_size = size
                stable_since = loop.time()
            elif size > 0 and not busy and loop.time() - stable_since >= RENDER_QUIET_S:
                return
            await asyncio.sleep(0.15)
        raise TimeoutError(f"EspoCRM view did not settle (url={page.url})")

    # ---- visual helpers --------------------------------------------------

    async def _show(self, locator: Locator) -> None:
        """Move the agent cursor and highlight ring to ``locator``."""
        box = await locator.bounding_box()
        if box:
            await self._page().evaluate("(r) => window.__agent && window.__agent.highlight(r)", box)
            if self.visual_delay_s:
                await asyncio.sleep(self.visual_delay_s)

    async def _click(self, locator: Locator) -> None:
        await self._show(locator)
        await locator.click()

    async def _fill(self, locator: Locator, value: str) -> None:
        await self._show(locator)
        await locator.click()
        await locator.fill(value)

    async def _read_value(self, locator: Locator) -> str:
        if await locator.count() == 0:
            return ""
        return (await locator.first.input_value()).strip()

    async def _read_text(self, locator: Locator) -> str:
        if await locator.count() == 0:
            return ""
        return (await locator.first.inner_text()).strip()

    async def _pending_dialog(self) -> str | None:
        """Return the text of a visible EspoCRM modal dialog, if any."""
        dialog = self._page().locator(".modal-dialog:visible, .modal:visible").first
        if await dialog.count() == 0:
            return None
        return (await dialog.inner_text()).strip()[:300]

    async def _field_errors(self) -> str | None:
        errors = self._page().locator(".field .invalid-feedback:visible, .field .text-danger:visible")
        if await errors.count() == 0:
            return None
        texts = [t.strip() for t in await errors.all_inner_texts() if t.strip()]
        return "; ".join(texts) or None

    def _page(self) -> Page:
        if self.page is None:
            raise RuntimeError("EspoDriver.start() has not been called")
        return self.page

    # ---- Workflow A: create a contact -----------------------------------

    async def create_contact(
        self,
        first_name: str,
        last_name: str,
        email: str | None = None,
        phone: str | None = None,
        description: str | None = None,
        guard: Guard | None = None,
    ) -> ActionResult:
        """Create a Contact through the form, save it, and read it back.

        ``guard`` receives the values as the page holds them *just before*
        save. Returning a string aborts the save with that message.
        """
        page = self._page()
        action = "create_contact"
        try:
            await self.navigate("Contact/create", ready_selector='input[data-name="firstName"]')
            await self._fill(page.locator('input[data-name="firstName"]'), first_name)
            await self._fill(page.locator('input[data-name="lastName"]'), last_name)
            if email:
                await self._fill(page.locator('.field[data-name="emailAddress"] input'), email)
            if phone:
                await self._fill(page.locator('.field[data-name="phoneNumber"] input.phone-number'), phone)
            if description:
                await self._fill(page.locator('.field[data-name="description"] textarea'), description)

            draft = await self._read_contact_form()
            if guard is not None:
                problem = guard(draft)
                if problem:
                    return ActionResult(ok=False, action=action, url=page.url, before=draft,
                                        error=problem)

            await self._click(page.locator('[data-action="save"]:visible').first)
            try:
                await page.wait_for_url(re.compile(r"#Contact/view/"), timeout=NAV_TIMEOUT_MS)
            except Exception:
                return ActionResult(
                    ok=False,
                    action=action,
                    url=page.url,
                    before=draft,
                    error=await self._field_errors() or "Save did not complete",
                    pending_dialog=await self._pending_dialog(),
                )

            record_id = parse_record_id(page.url, "Contact")
            await self.wait_ready()
            saved = await self._read_contact_detail()
            ok = (
                first_name in saved["name"]
                and last_name in saved["name"]
                and (not email or saved["emailAddress"] == email)
                and (not phone or _digits(phone) in _digits(saved["phoneNumber"]))
            )
            return ActionResult(
                ok=ok,
                action=action,
                record_id=record_id,
                url=page.url,
                before=draft,
                after=saved,
                saved=True,
                error=None if ok else "Saved record does not match the entered values",
            )
        except Exception as exc:  # surface any DOM/timeout problem to the agent
            return ActionResult(ok=False, action=action, url=page.url, error=str(exc))

    async def _read_contact_form(self) -> dict[str, str]:
        """Values currently in the Contact edit form, keyed like the workflow fields."""
        page = self._page()
        return {
            "first_name": await self._read_value(page.locator('input[data-name="firstName"]')),
            "last_name": await self._read_value(page.locator('input[data-name="lastName"]')),
            "email": await self._read_value(page.locator('.field[data-name="emailAddress"] input')),
            "phone": await self._read_value(page.locator('.field[data-name="phoneNumber"] input.phone-number')),
            "description": await self._read_value(page.locator('.field[data-name="description"] textarea')),
        }

    async def _read_contact_detail(self) -> dict[str, str]:
        """Read a saved Contact from view mode (what EspoCRM actually persisted)."""
        page = self._page()
        # In view mode the composite name renders as "Salutation First Last".
        name_text = await self._read_text(page.locator('.detail .field[data-name="name"]'))
        return {
            "name": name_text,
            "emailAddress": await self._read_text(page.locator('.detail .field[data-name="emailAddress"]')),
            "phoneNumber": await self._read_text(page.locator('.detail .field[data-name="phoneNumber"]')),
            "description": await self._read_text(page.locator('.detail .field[data-name="description"]')),
        }

    # ---- Workflow B: move an opportunity to another stage ---------------

    async def list_opportunity_ids(self, limit: int = 10) -> list[str]:
        """Return up to ``limit`` opportunity record ids from the list view."""
        await self.navigate("Opportunity/list")
        hrefs = await self._page().eval_on_selector_all(
            'a[href^="#Opportunity/view/"]',
            "els => els.map(e => e.getAttribute('href'))",
        )
        ids: list[str] = []
        for href in hrefs:
            record_id = parse_record_id(href, "Opportunity")
            if record_id and record_id not in ids:
                ids.append(record_id)
            if len(ids) >= limit:
                break
        return ids

    async def list_opportunity_cards(self, limit: int = 10) -> list[dict[str, str]]:
        """Return ``[{"id", "name"}]`` for visible opportunities, so the agent can match spoken names."""
        await self.navigate("Opportunity/list")
        links = await self._page().eval_on_selector_all(
            'a[href^="#Opportunity/view/"]',
            "els => els.map(e => ({href: e.getAttribute('href'), title: e.getAttribute('title') || '', text: (e.innerText || '').trim()}))",
        )
        seen: dict[str, str] = {}
        for link in links:
            record_id = parse_record_id(link["href"], "Opportunity")
            # Kanban cards carry the name in the link title; the "View" action link has no name.
            name = (link["title"] or link["text"]).strip()
            if not record_id or not name or name.lower() == "view" or record_id in seen:
                continue
            seen[record_id] = name
            if len(seen) >= limit:
                break
        return [{"id": rid, "name": name} for rid, name in seen.items()]

    async def read_opportunity_stage(self, record_id: str) -> str:
        await self.navigate(f"Opportunity/view/{record_id}", ready_selector=".detail")
        return await self._read_text(self._page().locator('.detail .field[data-name="stage"]'))

    async def move_opportunity_stage(
        self, record_id: str, target_stage: str, guard: Guard | None = None
    ) -> ActionResult:
        """Open an opportunity, switch its stage via the form, save, and verify."""
        page = self._page()
        action = "move_opportunity_stage"
        try:
            await self.navigate(f"Opportunity/view/{record_id}", ready_selector=".detail")
            name = await self._read_text(page.locator('.detail .field[data-name="name"]'))
            before_stage = await self._read_text(page.locator('.detail .field[data-name="stage"]'))

            await self._click(page.locator('[data-action="edit"]:visible').first)
            await page.wait_for_selector('.field[data-name="stage"] .selectize-input', timeout=NAV_TIMEOUT_MS)

            stage_input = page.locator('.field[data-name="stage"] .selectize-input')
            await self._click(stage_input)
            await page.wait_for_selector('.field[data-name="stage"] .selectize-dropdown .option', state="visible")
            options = await page.eval_on_selector_all(
                '.field[data-name="stage"] .selectize-dropdown .option',
                "els => els.map(e => e.getAttribute('data-value'))",
            )
            chosen = normalize_stage(target_stage, options)
            if chosen is None:
                await page.keyboard.press("Escape")
                return ActionResult(
                    ok=False,
                    action=action,
                    record_id=record_id,
                    url=page.url,
                    before={"name": name, "stage": before_stage},
                    error=f"Unknown stage '{target_stage}'. Valid stages: {', '.join(options)}",
                )

            if guard is not None:
                problem = guard({"target_stage": chosen})
                if problem:
                    await page.keyboard.press("Escape")
                    return ActionResult(
                        ok=False, action=action, record_id=record_id, url=page.url,
                        before={"name": name, "stage": before_stage}, error=problem,
                    )

            await self._click(page.locator(
                f'.field[data-name="stage"] .selectize-dropdown .option[data-value="{chosen}"]'
            ))
            await self._click(page.locator('[data-action="save"]:visible').first)
            await page.wait_for_selector('[data-action="edit"]:visible', timeout=NAV_TIMEOUT_MS)
            await self.wait_ready()

            # Hard reload to prove the stage persisted, not just the UI state.
            await page.reload(wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
            await self.wait_ready(".detail")
            after_stage = await self._read_text(page.locator('.detail .field[data-name="stage"]'))
            ok = after_stage == chosen
            return ActionResult(
                ok=ok,
                action=action,
                record_id=record_id,
                url=page.url,
                before={"name": name, "stage": before_stage},
                after={"name": name, "stage": after_stage},
                saved=ok,
                error=None if ok else f"Stage reads '{after_stage}' after save, expected '{chosen}'",
            )
        except Exception as exc:
            return ActionResult(ok=False, action=action, record_id=record_id, url=page.url, error=str(exc))
