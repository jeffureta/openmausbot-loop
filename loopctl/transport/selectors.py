"""Default Allocate Loop / EmployeeOnlineHealth route and selector maps."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

DEFAULT_ROUTES: dict[str, str] = {
    "roster": "Roster/Roster",
    "annual_leave": "Roster/AnnualLeave",
    "requests": "Roster/Requests",
    "bank": "Bank/AvailableShifts",
    "swaps": "Roster/ShiftSwaps",
    "notices": "Home/Notices",
}

EOH_ROUTES: dict[str, str] = {
    **DEFAULT_ROUTES,
    "auth_entry": "Roster/AnnualLeave",
}

LOOP_SPA_ROUTES: dict[str, str] = {
    "auth_entry": "",
    "roster": "roster",
    "annual_leave": "leave",
    "requests": "requests",
    "bank": "bank",
    "swaps": "swaps",
    "notices": "newsfeed",
}

DEFAULT_SELECTORS: dict[str, dict[str, Any]] = {
    "auth": {
        "login_form": (
            "form#loginForm, form[action*='Login'], form[action*='Account'], "
            "input[type='password'], input[name='username'], input[autocomplete='username']"
        ),
        "username_input": "input[name='Username'], input[name='UserName'], input[type='email'], input#Username",
        "password_input": "input[name='Password'], input[type='password'], input#Password",
        "submit_button": "button[type='submit'], input[type='submit']",
        "logged_in_marker": (
            "[data-testid='user-menu'], [data-testid*='logout'], [data-testid*='avatar'], "
            ".user-profile, button[aria-label*='Sign out'], button[aria-label*='Log out'], "
            "a[href*='/loop/roster'], a[href*='LogOff'], a[href*='Logout']"
        ),
        "logout_link": "a[href*='LogOff'], a[href*='Logout'], button[aria-label*='Sign out']",
    },
    "roster": {
        "calendar_container": "[data-testid='roster-calendar'], .roster-calendar, table.roster, main",
        "shift_row": "[data-testid='shift-item'], .shift-card, tr.shift-row, .roster-day-shift",
        "date": "[data-testid='shift-date'], .shift-date, [data-date]",
        "shift_type": "[data-testid='shift-type'], .shift-name, .duty-name",
        "start_time": "[data-testid='shift-start'], .shift-start",
        "end_time": "[data-testid='shift-end'], .shift-end",
        "location": "[data-testid='shift-location'], .shift-ward, .unit-name",
    },
    "annual_leave": {
        "balance_container": "[data-testid='leave-balance'], .leave-balance-summary, .annual-leave-summary",
        "entitlement_hours": "[data-testid='entitlement-hours'], .entitlement-hours",
        "remaining_hours": "[data-testid='remaining-hours'], .remaining-hours",
        "taken_hours": "[data-testid='taken-hours'], .taken-hours",
        "booked_hours": "[data-testid='booked-hours'], .booked-hours",
        "request_row": "[data-testid='leave-request-row'], .leave-request-item, table.leave-requests tbody tr",
        "start_input": "input[name*='Start'], input[aria-label*='Start Date'], #StartDate",
        "end_input": "input[name*='End'], input[aria-label*='End Date'], #EndDate",
        "notes_input": "textarea[name*='Note'], textarea[name*='Reason'], #Notes",
        "submit_button": "button[type='submit'], button[aria-label*='Request Leave'], input[type='submit']",
        "cancel_button": "button[data-action='cancel'], button[aria-label*='Cancel']",
    },
    "requests": {
        "list_container": "[data-testid='duty-requests'], .duty-requests-list, table.requests",
        "request_row": "[data-testid='duty-request-row'], .duty-request-item, table.requests tbody tr",
        "date_input": "input[name*='Date'], input[aria-label*='Date']",
        "kind_select": "select[name*='RequestType'], select[aria-label*='Request Type']",
        "preference_input": "input[name*='Preference'], select[name*='Shift']",
        "notes_input": "textarea[name*='Note'], textarea[aria-label*='Notes']",
        "submit_button": "button[type='submit'], button[aria-label*='Submit Request']",
    },
    "bank": {
        "list_container": "[data-testid='bank-shifts'], .bank-shifts-list, table.bank-shifts",
        "shift_row": "[data-testid='bank-shift-row'], .bank-shift-card, table.bank-shifts tbody tr",
        "book_button": "button[data-action='book'], button[aria-label*='Book']",
    },
    "swaps": {
        "list_container": "[data-testid='shift-swaps'], .shift-swaps-list, table.swaps",
        "swap_row": "[data-testid='swap-row'], .swap-item, table.swaps tbody tr",
        "my_shift_select": "select[name*='MyShift'], select[aria-label*='Your Shift']",
        "target_shift_select": "select[name*='TargetShift'], select[aria-label*='Target Shift']",
        "notes_input": "textarea[name*='Note'], textarea[aria-label*='Notes']",
        "submit_button": "button[type='submit'], button[aria-label*='Request Swap']",
        "accept_button": "button[data-decision='accept'], button[aria-label*='Accept']",
        "decline_button": "button[data-decision='decline'], button[aria-label*='Decline']",
    },
    "notices": {
        "list_container": "[data-testid='notices-list'], .notices-list, table.notices",
        "notice_row": "[data-testid='notice-row'], .notice-item, table.notices tbody tr",
        "unread_badge": ".unread, [data-unread='true'], .badge-unread",
    },
}

DEFAULT_SELECTOR_CONFIG: dict[str, Any] = {
    "routes": DEFAULT_ROUTES,
    "selectors": DEFAULT_SELECTORS,
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return a new dict with ``override`` recursively merged into ``base``."""
    result: dict[str, Any] = copy.deepcopy(base)
    for key, value in override.items():
        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _read_json_if_exists(path: Path | str | None) -> dict[str, Any] | None:
    if path is None:
        return None
    resolved = Path(path)
    if not resolved.is_file():
        return None
    data = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return None
    return data


def load_selectors(
    selectors_path: Path | str | None = None,
    local_override_path: Path | str | None = Path("selectors.local.json"),
    *,
    portal_mode: str = "loop",
    data_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Load default routes/selectors and deep-merge any local override files."""
    routes = LOOP_SPA_ROUTES if portal_mode == "loop" else EOH_ROUTES
    merged: dict[str, Any] = {
        "routes": copy.deepcopy(routes),
        "selectors": copy.deepcopy(DEFAULT_SELECTORS),
    }
    data_dir_override = Path(data_dir) / "selectors.local.json" if data_dir is not None else None
    for candidate in (local_override_path, data_dir_override, selectors_path):
        override = _read_json_if_exists(candidate)
        if override:
            merged = deep_merge(merged, override)
    return merged
