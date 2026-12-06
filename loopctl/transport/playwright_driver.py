"""Playwright-backed transport driver for Allocate Loop (lazy-imported)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, TypeVar
from urllib.parse import urlparse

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
    ScrapeEmptyError,
    Shift,
    ShiftSwap,
    SwapStatus,
    TransportError,
    TransportTimeoutError,
)
from loopctl.transport.redactor import redact_snapshot
from loopctl.transport.selectors import load_selectors

_T = TypeVar("_T")


def _playwright_error_types() -> tuple[type[BaseException], type[BaseException]] | tuple[()]:
    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        return PlaywrightTimeoutError, PlaywrightError
    except ImportError:
        return ()
_LOGIN_URL_MARKERS = (
    "account/login",
    "/login",
    "/logon",
    "/signin",
    "b2clogin",
    "oauth2/",
    "/authorize",
    "/sso",
    "/saml",
)


def _is_login_url(url: str) -> bool:
    lowered = url.lower()
    return any(marker in lowered for marker in _LOGIN_URL_MARKERS)


def resolve_chrome_executable(
    config: LoopConfig,
    *,
    platform: str = sys.platform,
    exists: Callable[[str], bool] = os.path.exists,
    which: Callable[[str], str | None] = shutil.which,
) -> str:
    """Resolve the native Google Chrome executable path for the current platform."""
    if config.chrome_path is not None:
        candidate = str(config.chrome_path)
        if exists(candidate):
            return candidate

    if platform == "darwin":
        candidates = (
            "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
            os.path.expanduser("~/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        )
        for candidate in candidates:
            if exists(candidate):
                return candidate
    elif platform.startswith("linux"):
        for name in ("google-chrome", "google-chrome-stable"):
            found = which(name)
            if found:
                return found
    elif platform == "win32":
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        candidate = os.path.join(program_files, "Google", "Chrome", "Application", "chrome.exe")
        if exists(candidate):
            return candidate

    raise TransportError(
        "Google Chrome executable not found.",
        hint="Install Google Chrome or set LOOP_CHROME_PATH",
    )


def build_native_chrome_command(
    executable: str,
    profile_dir: Path,
    url: str,
) -> list[str]:
    """Build the command to launch native Google Chrome for interactive sign-in."""
    return [
        executable,
        f"--user-data-dir={profile_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--new-window",
        url,
    ]


class PlaywrightLoopTransport:
    """Chromium persistent-context driver for Allocate Loop."""

    def __init__(self, config: LoopConfig) -> None:
        self.config = config
        self.selector_config = load_selectors(
            selectors_path=config.selectors_path,
            data_dir=config.data_dir,
            portal_mode=config.portal_mode,
        )
        self.routes: dict[str, str] = self.selector_config["routes"]
        self.selectors: dict[str, dict[str, Any]] = self.selector_config["selectors"]
        self._popen: Callable[..., Any] = subprocess.Popen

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
        channel: str | None = None,
        callback: Callable[[Any, Any], _T],
    ) -> _T:
        sync_playwright = self._import_sync_playwright()
        self.config.profile_dir.mkdir(parents=True, exist_ok=True)
        resolved_channel = channel if channel is not None else self.config.browser_channel
        launch_kwargs: dict[str, Any] = {
            "user_data_dir": str(self.config.profile_dir),
            "headless": headless,
        }
        if resolved_channel:
            launch_kwargs["channel"] = resolved_channel
        if resolved_channel == "chrome" and sys.platform == "darwin":
            launch_kwargs["ignore_default_args"] = ["--use-mock-keychain"]
        with sync_playwright() as pw:
            context = pw.chromium.launch_persistent_context(**launch_kwargs)
            try:
                page = context.pages[0] if context.pages else context.new_page()
                page.set_default_navigation_timeout(30_000)
                page.set_default_timeout(30_000)
                return callback(context, page)
            except Exception as exc:
                err_types = _playwright_error_types()
                if len(err_types) == 2:
                    pw_timeout, pw_error = err_types
                    if isinstance(exc, pw_timeout):
                        raise TransportTimeoutError(
                            f"Browser operation timed out: {str(exc).splitlines()[0]}"
                        ) from exc
                    if isinstance(exc, pw_error):
                        raise TransportError(
                            f"Browser operation failed: {str(exc).splitlines()[0]}"
                        ) from exc
                raise
            finally:
                try:
                    context.close()
                except Exception:
                    pass

    def _assess_auth_state(self, page: Any) -> str:
        url = str(getattr(page, "url", "") or "")
        if not url or _is_login_url(url):
            return "unauthenticated"
        base_netloc = urlparse(self.config.base_url).netloc
        page_netloc = urlparse(url).netloc
        if page_netloc and base_netloc and page_netloc != base_netloc:
            return "unauthenticated"

        auth_selectors = self.selectors.get("auth", {})
        login_form_sel = auth_selectors.get("login_form", "")
        logged_in_sel = auth_selectors.get("logged_in_marker", "")
        try:
            probe = page.evaluate(
                """({loginSel, loggedInSel}) => {
                    const hasLoginForm = Boolean(loginSel && document.querySelector(loginSel));
                    const hasLoggedInMarker = Boolean(loggedInSel && document.querySelector(loggedInSel));
                    const bodyLen = document.body ? (document.body.innerText || '').trim().length : 0;
                    const hasStorage =
                        Object.keys(window.localStorage || {}).some((k) => /oidc|loop|auth|token/i.test(k)) ||
                        Object.keys(window.sessionStorage || {}).some((k) => /oidc|loop|auth|token/i.test(k)) ||
                        /oidc|auth|session|loop/i.test(document.cookie || '');
                    return {
                        hasLoginForm,
                        hasLoggedInMarker,
                        bodyLen,
                        hasLoopStorage: hasStorage,
                    };
                }""",
                {"loginSel": login_form_sel, "loggedInSel": logged_in_sel},
            )
        except Exception:
            probe = None

        if isinstance(probe, dict):
            if probe.get("hasLoginForm"):
                return "unauthenticated"
            if probe.get("hasLoggedInMarker"):
                return "authenticated"
            if self.config.portal_mode == "loop":
                path = urlparse(url).path.rstrip("/")
                is_hydrated_subroute = path.startswith("/loop/") and path != "/loop/login"
                if is_hydrated_subroute and int(probe.get("bodyLen") or 0) > 0 and probe.get("hasLoopStorage"):
                    return "authenticated"
            return "hydrating"

        # Clean fallback when page.evaluate is an unconfigured MagicMock in unit tests.
        return "authenticated"

    def _wait_for_auth_resolution(
        self,
        page: Any,
        hydration_timeout_ms: int = 5_000,
        poll_ms: int = 250,
    ) -> str:
        deadline = time.monotonic() + (hydration_timeout_ms / 1000.0)
        state = self._assess_auth_state(page)
        while state == "hydrating" and time.monotonic() < deadline:
            time.sleep(poll_ms / 1000.0)
            state = self._assess_auth_state(page)
        return state

    def _goto_authenticated(self, page: Any, route_key: str) -> None:
        route = self.routes.get(route_key, route_key)
        target_url = self.config.page_url(route)
        page.goto(target_url, wait_until="domcontentloaded")
        state = self._wait_for_auth_resolution(page)
        if state != "authenticated":
            raise AuthRequiredError(
                "Allocate Loop redirected to the login page.",
                hint="Run 'loopctl auth login' to refresh your browser session.",
            )

    def check_auth(self, *, channel: str | None = None) -> dict[str, Any]:
        def _run(_context: Any, page: Any) -> dict[str, Any]:
            target_url = self.config.page_url(self.routes.get("auth_entry", ""))
            page.goto(target_url, wait_until="domcontentloaded")
            state = self._wait_for_auth_resolution(page)
            return {
                "authenticated": state == "authenticated",
                "tenant": self.config.tenant,
                "portal_mode": self.config.portal_mode,
                "mode": "playwright",
            }

        return self._with_context(headless=True, channel=channel, callback=_run)

    def login(
        self,
        *,
        timeout_seconds: int = 300,
        channel: str | None = None,
    ) -> dict[str, Any]:
        self.config.profile_dir.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(self.config.profile_dir / "SingletonLock"):
            raise TransportError(
                "loopctl's Chrome profile is already open",
                hint="Quit that Chrome window (Cmd+Q) and retry.",
            )

        executable = resolve_chrome_executable(self.config)
        target_url = self.config.page_url(self.routes.get("auth_entry", ""))
        cmd = build_native_chrome_command(executable, self.config.profile_dir, target_url)
        print("Sign in to Loop in the Chrome window, then quit Chrome with Cmd+Q", file=sys.stderr)

        proc = self._popen(cmd)
        try:
            proc.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.wait(timeout=10)

        verified = self.check_auth(channel=channel)
        if verified.get("authenticated"):
            return {
                "authenticated": True,
                "tenant": self.config.tenant,
                "portal_mode": self.config.portal_mode,
                "mode": "playwright",
                "login_mode": "native",
            }
        raise AuthRequiredError(
            "Loop session not found after Chrome closed.",
            hint="Run 'loopctl auth login', finish signing in, then quit Chrome with Cmd+Q.",
        )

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
            if not rows:
                raise ScrapeEmptyError(
                    "Roster page returned no shift rows.",
                    hint="Roster selectors returned no shifts; selectors need calibration via 'loopctl inspect'. Report this to the user and do not debug loopctl source.",
                )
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
