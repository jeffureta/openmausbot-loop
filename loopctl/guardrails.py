"""Draft validation, idempotency, and execution guardrails for loopctl."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from typing import Any, Sequence

from loopctl.models import (
    ActionDraft,
    DraftActionType,
    DraftStatus,
    DutyRequestKind,
    GuardrailViolationError,
)


@dataclass(frozen=True)
class DraftValidation:
    idempotency_key: str
    preview: str


def _parse_iso_date(value: Any, field_name: str) -> date:
    if not isinstance(value, str) or not value.strip():
        raise GuardrailViolationError(
            f"Missing or invalid date for '{field_name}'.",
            hint="Use YYYY-MM-DD format.",
        )
    try:
        return date.fromisoformat(value.strip())
    except ValueError as exc:
        raise GuardrailViolationError(
            f"Invalid ISO date '{value}' for '{field_name}'.",
            hint="Use YYYY-MM-DD format.",
        ) from exc


def _require_non_empty(payload: dict[str, Any], field_name: str) -> str:
    val = payload.get(field_name)
    if not isinstance(val, str) or not val.strip():
        raise GuardrailViolationError(
            f"Required field '{field_name}' is missing or empty.",
        )
    return val.strip()


def _target_key(action_type: DraftActionType, payload: dict[str, Any]) -> tuple[str, ...]:
    if action_type == DraftActionType.LEAVE_REQUEST:
        return (action_type.value, str(payload.get("start_date", "")), str(payload.get("end_date", "")))
    if action_type == DraftActionType.LEAVE_CANCEL:
        return (action_type.value, str(payload.get("leave_id", "")))
    if action_type == DraftActionType.DUTY_REQUEST:
        return (
            action_type.value,
            str(payload.get("kind", "")),
            str(payload.get("start_date", "")),
            str(payload.get("end_date", "")),
        )
    if action_type == DraftActionType.BANK_BOOK:
        return (action_type.value, str(payload.get("bank_shift_id", "")))
    if action_type == DraftActionType.SWAP_REQUEST:
        return (
            action_type.value,
            str(payload.get("my_shift_id", "")),
            str(payload.get("target_shift_id", "")),
        )
    if action_type == DraftActionType.SWAP_RESPOND:
        return (action_type.value, str(payload.get("swap_id", "")))
    return (action_type.value,)


class DraftGuardrails:
    """Validates draft payloads and enforces Draft-First approval before execution."""

    def validate_draft(
        self,
        action_type: DraftActionType,
        payload: dict[str, Any],
        existing_pending_drafts: Sequence[ActionDraft],
    ) -> DraftValidation:
        preview = self._validate_and_preview(action_type, payload)

        canonical = json.dumps(
            {"action_type": action_type.value, "payload": payload},
            sort_keys=True,
            separators=(",", ":"),
        )
        idempotency_key = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

        candidate_target = _target_key(action_type, payload)
        for existing in existing_pending_drafts:
            if existing.status != DraftStatus.PENDING_APPROVAL:
                continue
            if existing.idempotency_key == idempotency_key:
                raise GuardrailViolationError(
                    f"Duplicate pending draft '{existing.draft_id}' already exists.",
                    hint=f"Approve, execute, or reject '{existing.draft_id}' first.",
                )
            if _target_key(existing.action_type, existing.payload) == candidate_target:
                raise GuardrailViolationError(
                    f"Pending draft '{existing.draft_id}' already targets the same item.",
                    hint=f"Resolve '{existing.draft_id}' before creating another draft.",
                )

        return DraftValidation(idempotency_key=idempotency_key, preview=preview)

    def _validate_and_preview(self, action_type: DraftActionType, payload: dict[str, Any]) -> str:
        if action_type == DraftActionType.LEAVE_REQUEST:
            start = _parse_iso_date(payload.get("start_date"), "start_date")
            end = _parse_iso_date(payload.get("end_date"), "end_date")
            if start > end:
                raise GuardrailViolationError(
                    f"start_date ({start}) must be on or before end_date ({end}).",
                )
            leave_type = str(payload.get("leave_type") or "Annual Leave")
            return f"Request {leave_type} from {start.isoformat()} to {end.isoformat()}"

        if action_type == DraftActionType.LEAVE_CANCEL:
            leave_id = _require_non_empty(payload, "leave_id")
            return f"Cancel leave request {leave_id}"

        if action_type == DraftActionType.DUTY_REQUEST:
            kind_raw = _require_non_empty(payload, "kind")
            try:
                kind = DutyRequestKind(kind_raw)
            except ValueError as exc:
                raise GuardrailViolationError(
                    f"Invalid duty request kind '{kind_raw}'.",
                    hint="Use PREFERRED_SHIFT, DAY_OFF, or UNAVAILABILITY.",
                ) from exc
            start = _parse_iso_date(payload.get("start_date"), "start_date")
            end = _parse_iso_date(payload.get("end_date", payload.get("start_date")), "end_date")
            if start > end:
                raise GuardrailViolationError(
                    f"start_date ({start}) must be on or before end_date ({end}).",
                )
            pref = str(payload.get("preference") or "").strip()
            suffix = f" ({pref})" if pref else ""
            return f"Duty request {kind.value}{suffix} for {start.isoformat()} to {end.isoformat()}"

        if action_type == DraftActionType.BANK_BOOK:
            bank_shift_id = _require_non_empty(payload, "bank_shift_id")
            return f"Book bank shift {bank_shift_id}"

        if action_type == DraftActionType.SWAP_REQUEST:
            my_shift_id = _require_non_empty(payload, "my_shift_id")
            target_shift_id = _require_non_empty(payload, "target_shift_id")
            if my_shift_id == target_shift_id:
                raise GuardrailViolationError("my_shift_id and target_shift_id must be different.")
            return f"Request shift swap: offer {my_shift_id} for {target_shift_id}"

        if action_type == DraftActionType.SWAP_RESPOND:
            swap_id = _require_non_empty(payload, "swap_id")
            decision = _require_non_empty(payload, "decision").lower()
            if decision not in ("accept", "decline"):
                raise GuardrailViolationError(
                    f"Invalid swap decision '{decision}'.",
                    hint="Use 'accept' or 'decline'.",
                )
            return f"Respond '{decision}' to shift swap {swap_id}"

        raise GuardrailViolationError(f"Unsupported draft action type: {action_type}")

    def assert_executable(self, draft: ActionDraft) -> None:
        if draft.status != DraftStatus.APPROVED:
            raise GuardrailViolationError(
                f"Draft '{draft.draft_id}' cannot be executed in status '{draft.status.value}'.",
                hint=f"Run 'loopctl drafts approve {draft.draft_id}' before executing.",
            )
