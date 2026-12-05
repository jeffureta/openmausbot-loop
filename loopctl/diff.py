"""Roster diffing and briefing builders for loopctl."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, Sequence

from loopctl.models import (
    ActionDraft,
    BankShift,
    DiffKind,
    DraftStatus,
    LeaveRequest,
    Notice,
    RosterDiff,
    Shift,
)

_COMPARED_SHIFT_FIELDS: tuple[str, ...] = (
    "date",
    "start_time",
    "end_time",
    "title",
    "location",
    "ward",
    "role",
    "hours",
    "notes",
)


def compute_roster_diff(previous: Sequence[Shift], current: Sequence[Shift]) -> list[RosterDiff]:
    """Compute ADDED, REMOVED, and MODIFIED RosterDiff items between two shift snapshots."""
    prev_by_id = {s.shift_id: s for s in previous}
    curr_by_id = {s.shift_id: s for s in current}
    all_ids = sorted(set(prev_by_id) | set(curr_by_id))

    diffs: list[RosterDiff] = []
    for shift_id in all_ids:
        prev_shift = prev_by_id.get(shift_id)
        curr_shift = curr_by_id.get(shift_id)
        if prev_shift is None and curr_shift is not None:
            diffs.append(
                RosterDiff(
                    kind=DiffKind.ADDED,
                    shift_id=shift_id,
                    date=curr_shift.date,
                    before=None,
                    after=curr_shift,
                    changed_fields=(),
                )
            )
            continue
        if curr_shift is None and prev_shift is not None:
            diffs.append(
                RosterDiff(
                    kind=DiffKind.REMOVED,
                    shift_id=shift_id,
                    date=prev_shift.date,
                    before=prev_shift,
                    after=None,
                    changed_fields=(),
                )
            )
            continue
        assert prev_shift is not None and curr_shift is not None
        changed = tuple(
            field
            for field in _COMPARED_SHIFT_FIELDS
            if getattr(prev_shift, field) != getattr(curr_shift, field)
        )
        if changed:
            diffs.append(
                RosterDiff(
                    kind=DiffKind.MODIFIED,
                    shift_id=shift_id,
                    date=curr_shift.date,
                    before=prev_shift,
                    after=curr_shift,
                    changed_fields=changed,
                )
            )
    return diffs


def build_morning_briefing(
    shifts: Sequence[Shift],
    notices: Sequence[Notice],
    pending_drafts: Sequence[ActionDraft],
    today: date | None = None,
) -> dict[str, Any]:
    """Build the daily morning briefing payload for today and tomorrow."""
    ref_day = today or date.today()
    today_str = ref_day.isoformat()
    tomorrow_str = (ref_day + timedelta(days=1)).isoformat()

    today_shifts = [s.to_dict() for s in shifts if s.date == today_str]
    tomorrow_shifts = [s.to_dict() for s in shifts if s.date == tomorrow_str]
    unread_notices = [n.to_dict() for n in notices if n.unread]
    pending = [
        d.to_dict() for d in pending_drafts if d.status == DraftStatus.PENDING_APPROVAL
    ]

    summary = (
        f"Today ({today_str}): {len(today_shifts)} shift(s); "
        f"Tomorrow ({tomorrow_str}): {len(tomorrow_shifts)} shift(s); "
        f"{len(unread_notices)} unread notice(s); "
        f"{len(pending)} pending draft(s)."
    )
    return {
        "kind": "morning",
        "date": today_str,
        "tomorrow_date": tomorrow_str,
        "today_shifts": today_shifts,
        "tomorrow_shifts": tomorrow_shifts,
        "unread_notices": unread_notices,
        "unread_notice_count": len(unread_notices),
        "pending_drafts": pending,
        "pending_draft_count": len(pending),
        "summary": summary,
    }


def build_weekly_briefing(
    shifts: Sequence[Shift],
    leave_requests: Sequence[LeaveRequest],
    bank_shifts: Sequence[BankShift],
    pending_drafts: Sequence[ActionDraft],
    start_date: date | None = None,
) -> dict[str, Any]:
    """Build a 7-day lookahead briefing payload."""
    ref_start = start_date or date.today()
    ref_end = ref_start + timedelta(days=6)
    start_str = ref_start.isoformat()
    end_str = ref_end.isoformat()

    upcoming_shifts = [s for s in shifts if start_str <= s.date <= end_str]
    total_hours = round(sum(s.hours for s in upcoming_shifts), 2)
    upcoming_leave = [
        lr.to_dict()
        for lr in leave_requests
        if lr.end_date >= start_str and lr.start_date <= end_str
    ]
    upcoming_bank = [
        b.to_dict() for b in bank_shifts if start_str <= b.date <= end_str
    ]
    pending = [
        d.to_dict() for d in pending_drafts if d.status == DraftStatus.PENDING_APPROVAL
    ]

    summary = (
        f"Week {start_str} to {end_str}: {len(upcoming_shifts)} shift(s) "
        f"({total_hours}h), {len(upcoming_leave)} leave item(s), "
        f"{len(upcoming_bank)} bank shift(s), {len(pending)} pending draft(s)."
    )
    return {
        "kind": "weekly",
        "start_date": start_str,
        "end_date": end_str,
        "shifts": [s.to_dict() for s in upcoming_shifts],
        "shift_count": len(upcoming_shifts),
        "total_hours": total_hours,
        "leave_requests": upcoming_leave,
        "bank_shifts": upcoming_bank,
        "pending_drafts": pending,
        "pending_draft_count": len(pending),
        "summary": summary,
    }


def build_watch_briefing(
    diffs: Sequence[RosterDiff],
    notices: Sequence[Notice],
) -> dict[str, Any]:
    """Build a change-watcher briefing that flags has_changes for quiet routines."""
    unread = [n for n in notices if n.unread]
    has_changes = bool(diffs) or bool(unread)
    summary = (
        f"Changes detected: {len(diffs)} roster diff(s), {len(unread)} unread notice(s)."
        if has_changes
        else "No roster changes or unread notices."
    )
    return {
        "kind": "watch",
        "has_changes": has_changes,
        "diff_count": len(diffs),
        "diffs": [d.to_dict() for d in diffs],
        "unread_notice_count": len(unread),
        "unread_notices": [n.to_dict() for n in unread],
        "summary": summary,
    }
