"""Service façade coordinating LoopConfig, LoopStore, DraftGuardrails, Diff, ICS, and Transport."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

from loopctl.config import LoopConfig, load_config
from loopctl.diff import (
    build_morning_briefing,
    build_watch_briefing,
    build_weekly_briefing,
    compute_roster_diff,
)
from loopctl.guardrails import DraftGuardrails
from loopctl.ical import export_shifts_to_ics
from loopctl.models import (
    ActionDraft,
    ConfigRequiredError,
    DraftActionType,
    DraftStatus,
    DutyRequestKind,
    GuardrailViolationError,
    LoopError,
    NoRosterDataError,
)
from loopctl.store import LoopStore
from loopctl.transport import LoopTransport, create_transport

VALID_SYNC_SCOPES = frozenset({"all", "roster", "leave", "requests", "bank", "swaps", "notices"})


class LoopService:
    """High-level application service for Allocate Loop operations."""

    def __init__(
        self,
        config: LoopConfig | None = None,
        store: LoopStore | None = None,
        transport: LoopTransport | None = None,
        guardrails: DraftGuardrails | None = None,
    ) -> None:
        self.config = config or load_config()
        self.store = store or LoopStore(self.config.data_dir / "loop.db")
        self.transport = transport or create_transport(self.config)
        self.guardrails = guardrails or DraftGuardrails()

    def __enter__(self) -> LoopService:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        self.store.close()

    # -- Auth -----------------------------------------------------------------

    def auth_status(self) -> dict[str, Any]:
        return self.transport.check_auth()

    def auth_login(
        self, *, timeout_seconds: int = 300, channel: str | None = None
    ) -> dict[str, Any]:
        result = self.transport.login(timeout_seconds=timeout_seconds, channel=channel)
        self.store.record_audit(
            "AUTH_LOGIN",
            "user",
            {"tenant": self.config.tenant, "portal_mode": self.config.portal_mode},
        )
        return result

    def auth_logout(self) -> dict[str, Any]:
        result = self.transport.logout()
        self.store.record_audit("AUTH_LOGOUT", "user", {"tenant": self.config.tenant})
        return result

    # -- Sync -----------------------------------------------------------------

    def sync(self, scope: str = "all") -> dict[str, Any]:
        clean_scope = scope.strip().lower()
        if clean_scope not in VALID_SYNC_SCOPES:
            raise ConfigRequiredError(
                f"Invalid sync scope '{scope}'.",
                hint=f"Use one of: {', '.join(sorted(VALID_SYNC_SCOPES))}.",
            )

        counts: dict[str, int] = {}
        diffs_dicts: list[dict[str, Any]] = []

        if clean_scope in {"all", "roster"}:
            prev_shifts = self.store.list_shifts()
            new_shifts = self.transport.fetch_roster()
            diffs = compute_roster_diff(prev_shifts, new_shifts)
            diffs_dicts = [d.to_dict() for d in diffs]
            self.store.replace_shifts(new_shifts)
            counts["shifts"] = len(new_shifts)

        if clean_scope in {"all", "leave"}:
            balances = self.transport.fetch_leave_balance()
            requests = self.transport.fetch_leave_requests()
            self.store.replace_leave_balances(balances)
            self.store.replace_leave_requests(requests)
            counts["leave_balances"] = len(balances)
            counts["leave_requests"] = len(requests)

        if clean_scope in {"all", "requests"}:
            duty_reqs = self.transport.fetch_duty_requests()
            self.store.replace_duty_requests(duty_reqs)
            counts["duty_requests"] = len(duty_reqs)

        if clean_scope in {"all", "bank"}:
            bank_shifts = self.transport.fetch_bank_shifts()
            self.store.replace_bank_shifts(bank_shifts)
            counts["bank_shifts"] = len(bank_shifts)

        if clean_scope in {"all", "swaps"}:
            swaps = self.transport.fetch_shift_swaps()
            self.store.replace_shift_swaps(swaps)
            counts["shift_swaps"] = len(swaps)

        if clean_scope in {"all", "notices"}:
            notices = self.transport.fetch_notices()
            self.store.replace_notices(notices)
            counts["notices"] = len(notices)

        self.store.record_audit(
            "SYNC",
            "user",
            {"scope": clean_scope, "counts": counts, "diffs": diffs_dicts},
        )
        return {"scope": clean_scope, "counts": counts, "diffs": diffs_dicts}

    # -- Roster ---------------------------------------------------------------

    def roster_list(
        self, date_from: str | None = None, date_to: str | None = None
    ) -> list[dict[str, Any]]:
        return [s.to_dict() for s in self.store.list_shifts(date_from=date_from, date_to=date_to)]

    def roster_next(self, *, today: date | None = None) -> dict[str, Any]:
        """Return the earliest upcoming shift >= today from the local store."""
        ref_date = (today or date.today()).isoformat()
        shifts = self.store.list_shifts(date_from=ref_date)
        if not shifts:
            raise NoRosterDataError(
                f"No upcoming shifts found on or after {ref_date}.",
                hint="Run 'loopctl sync --scope roster --json' once and report to the user if it fails or returns empty.",
            )
        earliest = min(shifts, key=lambda s: (s.date, s.start_time, s.shift_id))
        last_synced_at: str | None = None
        for entry in self.store.list_audit(limit=50):
            if entry.event_type == "SYNC":
                counts = entry.detail.get("counts") if isinstance(entry.detail, dict) else None
                if isinstance(counts, dict) and int(counts.get("shifts") or 0) > 0:
                    last_synced_at = entry.timestamp
                    break
        return {"shift": earliest.to_dict(), "last_synced_at": last_synced_at}

    def roster_show(self, shift_id: str) -> dict[str, Any]:
        shift = self.store.get_shift(shift_id)
        if shift is None:
            raise LoopError(
                f"Shift '{shift_id}' not found.",
                error_code="NOT_FOUND",
                hint="Run 'loopctl sync --scope roster' and 'loopctl roster list'.",
            )
        return shift.to_dict()

    def roster_diff(self) -> list[dict[str, Any]]:
        for entry in self.store.list_audit(limit=50):
            if entry.event_type == "SYNC" and "diffs" in entry.detail:
                scope = entry.detail.get("scope")
                if scope in {"all", "roster"}:
                    return list(entry.detail["diffs"])
        return []

    def roster_export_ics(self, out_path: str | Path | None = None) -> dict[str, Any]:
        shifts = self.store.list_shifts()
        ics_text = export_shifts_to_ics(shifts)
        result: dict[str, Any] = {
            "format": "ics",
            "shift_count": len(shifts),
            "ics": ics_text,
        }
        if out_path is not None:
            target = Path(out_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(ics_text, encoding="utf-8")
            result["path"] = str(target)
        return result

    # -- Leave ----------------------------------------------------------------

    def leave_balance(self) -> list[dict[str, Any]]:
        return [b.to_dict() for b in self.store.list_leave_balances()]

    def leave_list(self) -> list[dict[str, Any]]:
        return [r.to_dict() for r in self.store.list_leave_requests()]

    def draft_leave_request(
        self,
        start_date: str,
        end_date: str,
        notes: str = "",
        leave_type: str = "Annual Leave",
    ) -> dict[str, Any]:
        return self._create_draft(
            DraftActionType.LEAVE_REQUEST,
            {
                "start_date": start_date,
                "end_date": end_date,
                "notes": notes,
                "leave_type": leave_type,
            },
        )

    def draft_leave_cancel(self, leave_id: str) -> dict[str, Any]:
        return self._create_draft(
            DraftActionType.LEAVE_CANCEL,
            {"leave_id": leave_id},
        )

    # -- Duty Requests --------------------------------------------------------

    def requests_list(self) -> list[dict[str, Any]]:
        return [r.to_dict() for r in self.store.list_duty_requests()]

    def draft_shift_request(
        self, date_str: str, preference: str, notes: str = ""
    ) -> dict[str, Any]:
        return self._create_draft(
            DraftActionType.DUTY_REQUEST,
            {
                "kind": DutyRequestKind.PREFERRED_SHIFT.value,
                "start_date": date_str,
                "end_date": date_str,
                "preference": preference,
                "notes": notes,
            },
        )

    def draft_unavailability(
        self, start_date: str, end_date: str, notes: str = ""
    ) -> dict[str, Any]:
        return self._create_draft(
            DraftActionType.DUTY_REQUEST,
            {
                "kind": DutyRequestKind.UNAVAILABILITY.value,
                "start_date": start_date,
                "end_date": end_date,
                "notes": notes,
            },
        )

    # -- Bank Shifts ----------------------------------------------------------

    def bank_list(
        self, date_from: str | None = None, date_to: str | None = None
    ) -> list[dict[str, Any]]:
        return [b.to_dict() for b in self.store.list_bank_shifts(date_from=date_from, date_to=date_to)]

    def draft_bank_book(self, bank_shift_id: str) -> dict[str, Any]:
        return self._create_draft(
            DraftActionType.BANK_BOOK,
            {"bank_shift_id": bank_shift_id},
        )

    # -- Shift Swaps ----------------------------------------------------------

    def swaps_list(self) -> list[dict[str, Any]]:
        return [s.to_dict() for s in self.store.list_shift_swaps()]

    def draft_swap_request(
        self, my_shift_id: str, target_shift_id: str, notes: str = ""
    ) -> dict[str, Any]:
        return self._create_draft(
            DraftActionType.SWAP_REQUEST,
            {
                "my_shift_id": my_shift_id,
                "target_shift_id": target_shift_id,
                "notes": notes,
            },
        )

    def draft_swap_respond(self, swap_id: str, decision: str) -> dict[str, Any]:
        return self._create_draft(
            DraftActionType.SWAP_RESPOND,
            {"swap_id": swap_id, "decision": decision.strip().lower()},
        )

    # -- Notices --------------------------------------------------------------

    def notices_list(self, unread_only: bool = False) -> list[dict[str, Any]]:
        return [n.to_dict() for n in self.store.list_notices(unread_only=unread_only)]

    def notices_show(self, notice_id: str) -> dict[str, Any]:
        notice = self.store.get_notice(notice_id)
        if notice is None:
            raise LoopError(
                f"Notice '{notice_id}' not found.",
                error_code="NOT_FOUND",
                hint="Run 'loopctl sync --scope notices' and 'loopctl notices list'.",
            )
        return notice.to_dict()

    # -- Drafts (2-step preview-then-approve) ---------------------------------

    def _create_draft(self, action_type: DraftActionType, payload: dict[str, Any]) -> dict[str, Any]:
        pending = self.store.list_drafts(status=DraftStatus.PENDING_APPROVAL)
        validation = self.guardrails.validate_draft(action_type, payload, pending)
        draft = self.store.create_draft(
            action_type=action_type,
            payload=payload,
            preview=validation.preview,
            idempotency_key=validation.idempotency_key,
        )
        self.store.record_audit(
            "DRAFT_CREATED",
            "agent",
            {"draft_id": draft.draft_id, "action_type": action_type.value, "preview": draft.preview},
        )
        return draft.to_dict()

    def _require_draft(self, draft_id: str) -> ActionDraft:
        draft = self.store.get_draft(draft_id)
        if draft is None:
            raise GuardrailViolationError(
                f"Draft '{draft_id}' not found.",
                hint="Run 'loopctl drafts list' to see valid draft IDs.",
            )
        return draft

    def drafts_list(self, status: str | None = None) -> list[dict[str, Any]]:
        parsed_status: DraftStatus | None = None
        if status:
            norm = status.strip().upper()
            if norm == "PENDING":
                parsed_status = DraftStatus.PENDING_APPROVAL
            else:
                try:
                    parsed_status = DraftStatus(norm)
                except ValueError as exc:
                    raise GuardrailViolationError(
                        f"Invalid draft status '{status}'.",
                        hint="Use pending, approved, executed, rejected, or failed.",
                    ) from exc
        return [d.to_dict() for d in self.store.list_drafts(status=parsed_status)]

    def drafts_show(self, draft_id: str) -> dict[str, Any]:
        return self._require_draft(draft_id).to_dict()

    def drafts_approve(self, draft_id: str) -> dict[str, Any]:
        draft = self._require_draft(draft_id)
        if draft.status != DraftStatus.PENDING_APPROVAL:
            raise GuardrailViolationError(
                f"Draft '{draft_id}' cannot be approved from status '{draft.status.value}'.",
            )
        updated = self.store.update_draft_status(draft_id, DraftStatus.APPROVED)
        self.store.record_audit("DRAFT_APPROVED", "user", {"draft_id": draft_id})
        return updated.to_dict()

    def drafts_reject(self, draft_id: str, reason: str = "") -> dict[str, Any]:
        draft = self._require_draft(draft_id)
        if draft.status not in {DraftStatus.PENDING_APPROVAL, DraftStatus.APPROVED}:
            raise GuardrailViolationError(
                f"Draft '{draft_id}' cannot be rejected from status '{draft.status.value}'.",
            )
        updated = self.store.update_draft_status(
            draft_id, DraftStatus.REJECTED, decision_reason=reason
        )
        self.store.record_audit(
            "DRAFT_REJECTED", "user", {"draft_id": draft_id, "reason": reason}
        )
        return updated.to_dict()

    def drafts_execute(self, draft_id: str) -> dict[str, Any]:
        draft = self._require_draft(draft_id)
        self.guardrails.assert_executable(draft)
        try:
            result = self._dispatch_draft(draft)
        except LoopError as exc:
            self.store.update_draft_status(
                draft_id, DraftStatus.FAILED, decision_reason=exc.message
            )
            self.store.record_audit(
                "DRAFT_FAILED",
                "system",
                {"draft_id": draft_id, "error_code": exc.error_code, "message": exc.message},
            )
            raise
        updated = self.store.update_draft_status(
            draft_id, DraftStatus.EXECUTED, execution_result=result
        )
        self.store.record_audit(
            "DRAFT_EXECUTED", "user", {"draft_id": draft_id, "action_type": draft.action_type.value}
        )
        return updated.to_dict()

    def _dispatch_draft(self, draft: ActionDraft) -> dict[str, Any]:
        p = draft.payload
        t = draft.action_type
        if t == DraftActionType.LEAVE_REQUEST:
            return self.transport.submit_leave_request(
                p["start_date"],
                p["end_date"],
                notes=p.get("notes", ""),
                leave_type=p.get("leave_type", "Annual Leave"),
            ).to_dict()
        if t == DraftActionType.LEAVE_CANCEL:
            return self.transport.cancel_leave_request(p["leave_id"])
        if t == DraftActionType.DUTY_REQUEST:
            return self.transport.submit_duty_request(
                p["kind"],
                p["start_date"],
                p["end_date"],
                preference=p.get("preference", ""),
                notes=p.get("notes", ""),
            ).to_dict()
        if t == DraftActionType.BANK_BOOK:
            return self.transport.book_bank_shift(p["bank_shift_id"])
        if t == DraftActionType.SWAP_REQUEST:
            return self.transport.request_shift_swap(
                p["my_shift_id"], p["target_shift_id"], notes=p.get("notes", "")
            ).to_dict()
        if t == DraftActionType.SWAP_RESPOND:
            return self.transport.respond_shift_swap(p["swap_id"], p["decision"]).to_dict()
        raise GuardrailViolationError(f"Unsupported draft action type: {t}")

    # -- Briefings ------------------------------------------------------------

    def briefing(self, kind: str, *, today: date | None = None) -> dict[str, Any]:
        clean = kind.strip().lower()
        if clean == "morning":
            return build_morning_briefing(
                self.store.list_shifts(),
                self.store.list_notices(),
                self.store.list_drafts(DraftStatus.PENDING_APPROVAL),
                today=today,
            )
        if clean == "weekly":
            return build_weekly_briefing(
                self.store.list_shifts(),
                self.store.list_leave_requests(),
                self.store.list_bank_shifts(),
                self.store.list_drafts(DraftStatus.PENDING_APPROVAL),
                start_date=today,
            )
        if clean == "watch":
            from loopctl.models import DiffKind, RosterDiff, Shift

            raw_diffs = self.roster_diff()
            diffs = [
                RosterDiff(
                    kind=DiffKind(d["kind"]),
                    shift_id=d["shift_id"],
                    date=d["date"],
                    before=Shift(**d["before"]) if d.get("before") else None,
                    after=Shift(**d["after"]) if d.get("after") else None,
                    changed_fields=tuple(d.get("changed_fields", ())),
                )
                for d in raw_diffs
            ]
            return build_watch_briefing(diffs, self.store.list_notices())
        raise ConfigRequiredError(
            f"Unknown briefing kind '{kind}'.",
            hint="Use 'morning', 'weekly', or 'watch'.",
        )

    # -- Audit & Inspect ------------------------------------------------------

    def audit_list(self, limit: int = 20) -> list[dict[str, Any]]:
        return [a.to_dict() for a in self.store.list_audit(limit=limit)]

    def inspect_pages(
        self, pages: str = "all", out_dir: str | Path = "./inspect_output"
    ) -> dict[str, Any]:
        page_list = None if pages.strip().lower() == "all" else [
            p.strip() for p in pages.split(",") if p.strip()
        ]
        result = self.transport.inspect_pages(pages=page_list, out_dir=out_dir)
        self.store.record_audit("INSPECT", "user", {"pages": result.get("pages", [])})
        return result
