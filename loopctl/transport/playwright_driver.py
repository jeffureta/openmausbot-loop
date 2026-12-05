"""Playwright-backed transport driver for Allocate Loop (lazy-imported)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, TypeVar

from loopctl.config import LoopConfig
from loopctl.models import (
    AuthRequiredError,
    BankShift,
    DutyRequest,
    DutyRequestKind,
    LeaveBalance,
    LeaveRequest,
    LeaveStatus,
    Notice,
    Shift,
    ShiftSwap,
    SwapStatus,
    TransportError,
)
from loopctl.transport.redactor import redact_snapshot
from loopctl.transport.selectors import load_selectors

_T = TypeVar("_T")
_LOGIN_URL_MARKERS = ("account/login", "/login", "/logon", "/signin", "b2clogin")


def _is_login_url(url: str) -> bool:
    lowered = url.lower()
    return any(marker in lowered for marker in _LOGIN_URL_MARKERS)


class PlaywrightLoopTransport:
    """Chromium persistent-context driver for Allocate Loop."""

    def __init__(self, config: LoopConfig) -> None:
        self.config = config
        self.selector_config = load_selectors(selectors_path=config.selectors_path)
        self.routes: dict[str, str] = self.selector_config["routes"]
        self.selectors: dict[str, dict[str, Any]] = self.selector_config["selectors"]

    def _import_sync_playwright(self) -> Callable[[], Any]:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise TransportError(
                "Playwright is required for live browser transport.",
                hint="Install optional browser dependencies: pip install 'loopctl[browser]' && playwright install chromium",
            ) from exc
        return sync_playwright

    def _with_context(
        self,
        *,
        headless: bool,
        callback: Callable[[Any, Any], _T],
    ) -> _T:
        sync_playwright = self._import_sync_playwright()
        self.config.profile_dir.mkdir(parents=True, exist_ok=True)
        with sync_playwright() as pw:
            context = pw.chromium.launch_persistent_context(
                user_data_dir=str(self.config.profile_dir),
                headless=headless,
            )
            try:
                page = context.pages[0] if context.pages else context.new_page()
                return callback(context, page)
            finally:
                context.close()

    def _goto_authenticated(self, page: Any, route_key: str) -> None:
        route = self.routes.get(route_key, route_key)
        target_url = self.config.page_url(route)
        page.goto(target_url, wait_until="domcontentloaded")
        if _is_login_url(str(page.url)):
            raise AuthRequiredError(
                "Allocate Loop redirected to the login page.",
                hint="Run 'loopctl auth login' to refresh your browser session.",
            )

    def check_auth(self) -> dict[str, Any]:
        def _run(_context: Any, page: Any) -> dict[str, Any]:
            target_url = self.config.page_url(self.routes["annual_leave"])
            page.goto(target_url, wait_until="domcontentloaded")
            authenticated = not _is_login_url(str(page.url))
            return {
                "authenticated": authenticated,
                "tenant": self.config.tenant,
                "mode": "playwright",
            }

        return self._with_context(headless=True, callback=_run)

    def login(self) -> dict[str, Any]:
        target_url = self.config.page_url(self.routes["annual_leave"])

        def _run(_context: Any, page: Any) -> dict[str, Any]:
            page.goto(target_url, wait_until="domcontentloaded")
            if _is_login_url(str(page.url)):
                marker = self.selectors["auth"]["logged_in_marker"]
                page.wait_for_selector(marker, timeout=300_000)
            if _is_login_url(str(page.url)):
                raise AuthRequiredError("Login did not complete before timeout.")
            return {
                "authenticated": True,
                "tenant": self.config.tenant,
                "mode": "playwright",
            }

        return self._with_context(headless=False, callback=_run)

    def logout(self) -> dict[str, Any]:
        def _run(context: Any, page: Any) -> dict[str, Any]:
            target_url = self.config.page_url(self.routes["annual_leave"])
            page.goto(target_url, wait_until="domcontentloaded")
            logout_sel = self.selectors["auth"]["logout_link"]
            locator = page.locator(logout_sel)
            if locator.count() > 0:
                locator.first.click()
            context.clear_cookies()
            return {
                "authenticated": False,
                "tenant": self.config.tenant,
                "mode": "playwright",
            }

        return self._with_context(headless=True, callback=_run)

    def _extract_rows(self, page: Any, selector: str) -> list[dict[str, str]]:
        rows = page.evaluate(
            """(sel) => Array.from(document.querySelectorAll(sel)).map((el, idx) => ({
                index: String(idx),
                id: el.getAttribute('data-id') || el.id || '',
                text: (el.innerText || el.textContent || '').trim(),
                date: el.getAttribute('data-date') || ''
            }))""",
            selector,
        )
        return rows if isinstance(rows, list) else []

    def fetch_roster(
        self, from_date: str | None = None, to_date: str | None = None
    ) -> list[Shift]:
        def _run(_context: Any, page: Any) -> list[Shift]:
            self._goto_authenticated(page, "roster")
            rows = self._extract_rows(page, self.selectors["roster"]["shift_row"])
            shifts: list[Shift] = []
            for idx, row in enumerate(rows, start=1):
                date_val = row.get("date") or ""
                if from_date and date_val and date_val < from_date:
                    continue
                if to_date and date_val and date_val > to_date:
                    continue
                shifts.append(
                    Shift(
                        shift_id=row.get("id") or f"SH-{idx:03d}",
                        date=date_val,
                        start_time="",
                        end_time="",
                        title=row.get("text") or "Shift",
                    )
                )
            return shifts

        return self._with_context(headless=True, callback=_run)

    def fetch_leave_balance(self) -> list[LeaveBalance]:
        def _run(_context: Any, page: Any) -> list[LeaveBalance]:
            self._goto_authenticated(page, "annual_leave")
            sel = self.selectors["annual_leave"]
            container = page.locator(sel["balance_container"])
            if container.count() == 0:
                return []
            return [
                LeaveBalance(
                    category="Annual Leave",
                    entitlement_hours=0.0,
                    taken_hours=0.0,
                    remaining_hours=0.0,
                )
            ]

        return self._with_context(headless=True, callback=_run)

    def fetch_leave_requests(self) -> list[LeaveRequest]:
        def _run(_context: Any, page: Any) -> list[LeaveRequest]:
            self._goto_authenticated(page, "annual_leave")
            rows = self._extract_rows(page, self.selectors["annual_leave"]["request_row"])
            return [
                LeaveRequest(
                    leave_id=row.get("id") or f"LR-{idx:03d}",
                    start_date=row.get("date") or "",
                    end_date=row.get("date") or "",
                    status=LeaveStatus.PENDING,
                    notes=row.get("text") or "",
                )
                for idx, row in enumerate(rows, start=1)
            ]

        return self._with_context(headless=True, callback=_run)

    def submit_leave_request(
        self,
        start_date: str,
        end_date: str,
        notes: str = "",
        leave_type: str = "Annual Leave",
    ) -> LeaveRequest:
        def _run(_context: Any, page: Any) -> LeaveRequest:
            self._goto_authenticated(page, "annual_leave")
            sel = self.selectors["annual_leave"]
            page.fill(sel["start_input"], start_date)
            page.fill(sel["end_input"], end_date)
            if notes:
                page.fill(sel["notes_input"], notes)
            page.click(sel["submit_button"])
            return LeaveRequest(
                leave_id="LR-LIVE",
                start_date=start_date,
                end_date=end_date,
                status=LeaveStatus.PENDING,
                leave_type=leave_type,
                notes=notes,
            )

        return self._with_context(headless=True, callback=_run)

    def cancel_leave_request(self, leave_id: str) -> dict[str, Any]:
        def _run(_context: Any, page: Any) -> dict[str, Any]:
            self._goto_authenticated(page, "annual_leave")
            sel = self.selectors["annual_leave"]
            target = page.locator(f"[data-id='{leave_id}'] {sel['cancel_button']}")
            if target.count() == 0:
                raise TransportError(f"Could not locate cancel button for leave '{leave_id}'.")
            target.first.click()
            return {"leave_id": leave_id, "status": LeaveStatus.CANCELLED.value}

        return self._with_context(headless=True, callback=_run)

    def fetch_duty_requests(self) -> list[DutyRequest]:
        def _run(_context: Any, page: Any) -> list[DutyRequest]:
            self._goto_authenticated(page, "requests")
            rows = self._extract_rows(page, self.selectors["requests"]["request_row"])
            return [
                DutyRequest(
                    request_id=row.get("id") or f"DR-{idx:03d}",
                    kind=DutyRequestKind.PREFERRED_SHIFT,
                    start_date=row.get("date") or "",
                    end_date=row.get("date") or "",
                    preference=row.get("text") or "",
                )
                for idx, row in enumerate(rows, start=1)
            ]

        return self._with_context(headless=True, callback=_run)

    def submit_duty_request(
        self,
        kind: DutyRequestKind | str,
        start_date: str,
        end_date: str,
        preference: str = "",
        notes: str = "",
    ) -> DutyRequest:
        parsed_kind = kind if isinstance(kind, DutyRequestKind) else DutyRequestKind(kind)

        def _run(_context: Any, page: Any) -> DutyRequest:
            self._goto_authenticated(page, "requests")
            sel = self.selectors["requests"]
            page.fill(sel["date_input"], start_date)
            if preference:
                page.fill(sel["preference_input"], preference)
            if notes:
                page.fill(sel["notes_input"], notes)
            page.click(sel["submit_button"])
            return DutyRequest(
                request_id="DR-LIVE",
                kind=parsed_kind,
                start_date=start_date,
                end_date=end_date,
                preference=preference,
                notes=notes,
            )

        return self._with_context(headless=True, callback=_run)

    def fetch_bank_shifts(
        self, from_date: str | None = None, to_date: str | None = None
    ) -> list[BankShift]:
        def _run(_context: Any, page: Any) -> list[BankShift]:
            self._goto_authenticated(page, "bank")
            rows = self._extract_rows(page, self.selectors["bank"]["shift_row"])
            shifts: list[BankShift] = []
            for idx, row in enumerate(rows, start=1):
                date_val = row.get("date") or ""
                if from_date and date_val and date_val < from_date:
                    continue
                if to_date and date_val and date_val > to_date:
                    continue
                shifts.append(
                    BankShift(
                        bank_shift_id=row.get("id") or f"BK-{idx:03d}",
                        date=date_val,
                        start_time="",
                        end_time="",
                        ward=row.get("text") or "",
                    )
                )
            return shifts

        return self._with_context(headless=True, callback=_run)

    def book_bank_shift(self, bank_shift_id: str) -> dict[str, Any]:
        def _run(_context: Any, page: Any) -> dict[str, Any]:
            self._goto_authenticated(page, "bank")
            sel = self.selectors["bank"]
            target = page.locator(f"[data-id='{bank_shift_id}'] {sel['book_button']}")
            if target.count() == 0:
                raise TransportError(f"Could not locate book button for bank shift '{bank_shift_id}'.")
            target.first.click()
            return {"bank_shift_id": bank_shift_id, "booked": True}

        return self._with_context(headless=True, callback=_run)

    def fetch_shift_swaps(self) -> list[ShiftSwap]:
        def _run(_context: Any, page: Any) -> list[ShiftSwap]:
            self._goto_authenticated(page, "swaps")
            rows = self._extract_rows(page, self.selectors["swaps"]["swap_row"])
            return [
                ShiftSwap(
                    swap_id=row.get("id") or f"SW-{idx:03d}",
                    my_shift_id="",
                    target_shift_id="",
                    status=SwapStatus.OPEN,
                    date=row.get("date") or "",
                    notes=row.get("text") or "",
                )
                for idx, row in enumerate(rows, start=1)
            ]

        return self._with_context(headless=True, callback=_run)

    def request_shift_swap(
        self, my_shift_id: str, target_shift_id: str, notes: str = ""
    ) -> ShiftSwap:
        def _run(_context: Any, page: Any) -> ShiftSwap:
            self._goto_authenticated(page, "swaps")
            sel = self.selectors["swaps"]
            page.select_option(sel["my_shift_select"], my_shift_id)
            page.select_option(sel["target_shift_select"], target_shift_id)
            if notes:
                page.fill(sel["notes_input"], notes)
            page.click(sel["submit_button"])
            return ShiftSwap(
                swap_id="SW-LIVE",
                my_shift_id=my_shift_id,
                target_shift_id=target_shift_id,
                status=SwapStatus.OPEN,
                notes=notes,
            )

        return self._with_context(headless=True, callback=_run)

    def respond_shift_swap(self, swap_id: str, decision: str) -> ShiftSwap:
        normalized = decision.strip().lower()
        if normalized not in {"accept", "decline"}:
            raise TransportError(f"Unsupported swap decision '{decision}'.")

        def _run(_context: Any, page: Any) -> ShiftSwap:
            self._goto_authenticated(page, "swaps")
            sel = self.selectors["swaps"]
            btn_key = "accept_button" if normalized == "accept" else "decline_button"
            target = page.locator(f"[data-id='{swap_id}'] {sel[btn_key]}")
            if target.count() == 0:
                raise TransportError(f"Could not locate {normalized} button for swap '{swap_id}'.")
            target.first.click()
            return ShiftSwap(
                swap_id=swap_id,
                my_shift_id="",
                target_shift_id="",
                status=SwapStatus.ACCEPTED if normalized == "accept" else SwapStatus.DECLINED,
            )

        return self._with_context(headless=True, callback=_run)

    def fetch_notices(self) -> list[Notice]:
        def _run(_context: Any, page: Any) -> list[Notice]:
            self._goto_authenticated(page, "notices")
            rows = self._extract_rows(page, self.selectors["notices"]["notice_row"])
            return [
                Notice(
                    notice_id=row.get("id") or f"NT-{idx:03d}",
                    title=row.get("text") or "Notice",
                    body="",
                    published_at=row.get("date") or "",
                    unread=True,
                )
                for idx, row in enumerate(rows, start=1)
            ]

        return self._with_context(headless=True, callback=_run)

    def inspect_pages(
        self,
        pages: list[str] | None = None,
        out_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        target_pages = pages or list(self.routes.keys())
        target_dir = Path(out_dir) if out_dir is not None else None
        if target_dir is not None:
            target_dir.mkdir(parents=True, exist_ok=True)

        def _run(_context: Any, page: Any) -> dict[str, Any]:
            snapshots: dict[str, Any] = {}
            xhr_log: list[dict[str, str]] = []

            def _on_request(req: Any) -> None:
                rtype = getattr(req, "resource_type", "")
                if rtype in {"xhr", "fetch"}:
                    xhr_log.append(
                        {
                            "method": str(getattr(req, "method", "")),
                            "url": str(getattr(req, "url", "")),
                        }
                    )

            page.on("request", _on_request)

            for page_key in target_pages:
                xhr_log.clear()
                self._goto_authenticated(page, page_key)
                dom_items = page.evaluate(
                    """() => Array.from(
                        document.querySelectorAll('main, table, form, section, [role], [data-testid], button, a, input, select')
                    ).slice(0, 120).map(el => ({
                        tag: el.tagName.toLowerCase(),
                        id: el.id || '',
                        classes: typeof el.className === 'string' ? el.className : '',
                        role: el.getAttribute('role') || '',
                        aria_label: el.getAttribute('aria-label') || '',
                        data_testid: el.getAttribute('data-testid') || '',
                        text: (el.innerText || '').trim().slice(0, 120)
                    }))"""
                )
                raw_snapshot = {
                    "page": page_key,
                    "url": str(page.url),
                    "title": str(page.title()),
                    "xhr": list(xhr_log),
                    "dom_items": dom_items if isinstance(dom_items, list) else [],
                }
                redacted = redact_snapshot(raw_snapshot, tenant=self.config.tenant)
                snapshots[page_key] = redacted
                if target_dir is not None:
                    (target_dir / f"{page_key}.json").write_text(
                        json.dumps(redacted, indent=2),
                        encoding="utf-8",
                    )

            return {
                "pages": list(snapshots.keys()),
                "out_dir": str(target_dir) if target_dir is not None else None,
                "snapshots": snapshots,
            }

        return self._with_context(headless=True, callback=_run)
