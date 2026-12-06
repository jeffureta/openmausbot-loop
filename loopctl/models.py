"""Core domain models, enums, and structured errors for loopctl."""

from __future__ import annotations

from dataclasses import asdict, dataclass, is_dataclass
from enum import Enum
from typing import Any


def _serialize(value: Any) -> Any:
    """Recursively convert dataclasses and enums into JSON-serializable primitives."""
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value) and not isinstance(value, type):
        return {k: _serialize(v) for k, v in asdict(value).items()}
    if isinstance(value, list):
        return [_serialize(v) for v in value]
    if isinstance(value, tuple):
        return [_serialize(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _serialize(v) for k, v in value.items()}
    return value


class LoopError(Exception):
    """Base structured error for loopctl."""

    default_code = "LOOP_ERROR"
    default_message = "An unexpected loopctl error occurred."
    default_hint = ""

    def __init__(
        self,
        message: str | None = None,
        *,
        error_code: str | None = None,
        hint: str | None = None,
    ) -> None:
        self.error_code = error_code or self.default_code
        self.message = message if message is not None else self.default_message
        self.hint = hint if hint is not None else self.default_hint
        super().__init__(self.message)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error_code": self.error_code,
            "message": self.message,
            "hint": self.hint,
        }


class AuthRequiredError(LoopError):
    """Raised when the Allocate Loop session is missing or expired."""

    default_code = "AUTH_REQUIRED"
    default_message = "Allocate Loop authentication is required."
    default_hint = "Run 'loopctl auth login' in an interactive terminal to sign in."


class ConfigRequiredError(LoopError):
    """Raised when required configuration (such as LOOP_TENANT) is missing or invalid."""

    default_code = "CONFIG_REQUIRED"
    default_message = "Required loopctl configuration is missing or invalid."
    default_hint = "Set LOOP_TENANT or configure <data_dir>/config.json."


class GuardrailViolationError(LoopError):
    """Raised when a draft or execution violates safety guardrails."""

    default_code = "GUARDRAIL_VIOLATION"
    default_message = "Draft violates safety guardrails."
    default_hint = "Review draft fields and approval status before retrying."


class TransportError(LoopError):
    """Raised when browser/transport operations fail."""

    default_code = "TRANSPORT_ERROR"


class TransportTimeoutError(LoopError):
    """Raised when a browser or command operation exceeds its timeout."""

    default_code = "TRANSPORT_TIMEOUT"
    default_message = "Loop operation timed out."
    default_hint = "Retry the command or increase LOOP_COMMAND_TIMEOUT."


class ScrapeEmptyError(LoopError):
    """Raised when scraping a page returns zero expected rows."""

    default_code = "SCRAPE_EMPTY"
    default_message = "Scrape returned no rows."
    default_hint = "Selectors may need calibration via 'loopctl inspect'."


class NoRosterDataError(LoopError):
    """Raised when no upcoming shifts are available in the local store."""

    default_code = "NO_ROSTER_DATA"
    default_message = "No upcoming shifts found in local store."
    default_hint = "Run 'loopctl sync --scope roster --json' once and report to the user if it fails or returns empty."
    default_message = "Transport operation failed."
    default_hint = "Run 'loopctl inspect' or check selectors and network connectivity."


class DiffKind(str, Enum):
    ADDED = "ADDED"
    REMOVED = "REMOVED"
    MODIFIED = "MODIFIED"


class LeaveStatus(str, Enum):
    BOOKED = "BOOKED"
    PENDING = "PENDING"
    CANCELLED = "CANCELLED"
    REJECTED = "REJECTED"


class DutyRequestKind(str, Enum):
    PREFERRED_SHIFT = "PREFERRED_SHIFT"
    DAY_OFF = "DAY_OFF"
    UNAVAILABILITY = "UNAVAILABILITY"


class SwapStatus(str, Enum):
    OPEN = "OPEN"
    ACCEPTED = "ACCEPTED"
    DECLINED = "DECLINED"
    CANCELLED = "CANCELLED"


class DraftActionType(str, Enum):
    LEAVE_REQUEST = "LEAVE_REQUEST"
    LEAVE_CANCEL = "LEAVE_CANCEL"
    DUTY_REQUEST = "DUTY_REQUEST"
    BANK_BOOK = "BANK_BOOK"
    SWAP_REQUEST = "SWAP_REQUEST"
    SWAP_RESPOND = "SWAP_RESPOND"


class DraftStatus(str, Enum):
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    EXECUTED = "EXECUTED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class Shift:
    shift_id: str
    date: str
    start_time: str
    end_time: str
    title: str
    location: str = ""
    ward: str = ""
    role: str = ""
    hours: float = 0.0
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _serialize(self)


@dataclass(frozen=True)
class RosterDiff:
    kind: DiffKind
    shift_id: str
    date: str
    before: Shift | None = None
    after: Shift | None = None
    changed_fields: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return _serialize(self)


@dataclass(frozen=True)
class LeaveBalance:
    category: str
    entitlement_hours: float
    taken_hours: float
    remaining_hours: float
    unit: str = "hours"
    period: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _serialize(self)


@dataclass(frozen=True)
class LeaveRequest:
    leave_id: str
    start_date: str
    end_date: str
    status: LeaveStatus
    leave_type: str = "Annual Leave"
    hours: float = 0.0
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _serialize(self)


@dataclass(frozen=True)
class DutyRequest:
    request_id: str
    kind: DutyRequestKind
    start_date: str
    end_date: str
    preference: str = ""
    status: str = "PENDING"
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _serialize(self)


@dataclass(frozen=True)
class BankShift:
    bank_shift_id: str
    date: str
    start_time: str
    end_time: str
    ward: str
    role: str = ""
    rate: str = ""
    hours: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return _serialize(self)


@dataclass(frozen=True)
class ShiftSwap:
    swap_id: str
    my_shift_id: str
    target_shift_id: str
    status: SwapStatus
    peer_name: str = ""
    date: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _serialize(self)


@dataclass(frozen=True)
class Notice:
    notice_id: str
    title: str
    body: str
    published_at: str
    unread: bool = True

    def to_dict(self) -> dict[str, Any]:
        return _serialize(self)


@dataclass(frozen=True)
class ActionDraft:
    draft_id: str
    action_type: DraftActionType
    status: DraftStatus
    payload: dict[str, Any]
    preview: str
    idempotency_key: str
    created_at: str
    updated_at: str
    decision_reason: str = ""
    execution_result: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return _serialize(self)


@dataclass(frozen=True)
class AuditEntry:
    audit_id: int
    timestamp: str
    event_type: str
    actor: str
    detail: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return _serialize(self)
