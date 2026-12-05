"""Tests for roster diffing, briefings, and RFC 5545 iCal export."""

from __future__ import annotations

import unittest
from datetime import date, datetime, timezone

from loopctl.diff import (
    build_morning_briefing,
    build_watch_briefing,
    build_weekly_briefing,
    compute_roster_diff,
)
from loopctl.ical import export_shifts_to_ics
from loopctl.models import (
    ActionDraft,
    BankShift,
    DiffKind,
    DraftActionType,
    DraftStatus,
    LeaveRequest,
    LeaveStatus,
    Notice,
    RosterDiff,
    Shift,
)


def _make_shift(
    shift_id: str = "SH-1",
    shift_date: str = "2026-07-01",
    start_time: str = "07:30",
    end_time: str = "15:30",
    title: str = "Early",
    location: str = "Ward A",
    ward: str = "Ward A",
    role: str = "RN",
    hours: float = 7.5,
    notes: str = "",
) -> Shift:
    return Shift(
        shift_id=shift_id,
        date=shift_date,
        start_time=start_time,
        end_time=end_time,
        title=title,
        location=location,
        ward=ward,
        role=role,
        hours=hours,
        notes=notes,
    )


class TestRosterDiff(unittest.TestCase):
    def test_compute_roster_diff_detects_added_removed_modified(self) -> None:
        prev = [
            _make_shift("SH-1", "2026-07-01", "07:30", "15:30", "Early"),
            _make_shift("SH-2", "2026-07-02", "13:00", "21:00", "Late"),
            _make_shift("SH-3", "2026-07-03", "20:00", "08:30", "Night"),
        ]
        curr = [
            _make_shift("SH-1", "2026-07-01", "07:30", "15:30", "Early"),
            _make_shift("SH-2", "2026-07-02", "13:30", "21:30", "Late", ward="Ward B"),
            _make_shift("SH-4", "2026-07-04", "07:30", "15:30", "Early"),
        ]

        diffs = compute_roster_diff(prev, curr)
        by_id = {d.shift_id: d for d in diffs}

        self.assertEqual(set(by_id.keys()), {"SH-2", "SH-3", "SH-4"})
        self.assertEqual(by_id["SH-2"].kind, DiffKind.MODIFIED)
        self.assertEqual(
            set(by_id["SH-2"].changed_fields),
            {"start_time", "end_time", "ward"},
        )
        self.assertEqual(by_id["SH-3"].kind, DiffKind.REMOVED)
        self.assertIsNotNone(by_id["SH-3"].before)
        self.assertIsNone(by_id["SH-3"].after)
        self.assertEqual(by_id["SH-4"].kind, DiffKind.ADDED)
        self.assertIsNone(by_id["SH-4"].before)
        self.assertIsNotNone(by_id["SH-4"].after)

    def test_compute_roster_diff_empty_when_identical(self) -> None:
        shifts = [_make_shift("SH-1")]
        self.assertEqual(compute_roster_diff(shifts, shifts), [])


class TestBriefings(unittest.TestCase):
    def test_morning_briefing_filters_today_tomorrow_and_unread(self) -> None:
        shifts = [
            _make_shift("SH-1", "2026-07-01", "07:30", "15:30", "Early"),
            _make_shift("SH-2", "2026-07-02", "13:00", "21:00", "Late"),
            _make_shift("SH-3", "2026-07-05", "07:30", "15:30", "Early"),
        ]
        notices = [
            Notice("N-1", "Ward Update", "Handover at 07:30", "2026-07-01T06:00:00Z", unread=True),
            Notice("N-2", "Old Notice", "Already read", "2026-06-25T09:00:00Z", unread=False),
        ]
        drafts = [
            ActionDraft(
                draft_id="A-001",
                action_type=DraftActionType.LEAVE_REQUEST,
                status=DraftStatus.PENDING_APPROVAL,
                payload={"start_date": "2026-08-01", "end_date": "2026-08-03"},
                preview="Request Annual Leave from 2026-08-01 to 2026-08-03",
                idempotency_key="k1",
                created_at="2026-07-01T00:00:00Z",
                updated_at="2026-07-01T00:00:00Z",
            )
        ]

        briefing = build_morning_briefing(shifts, notices, drafts, today=date(2026, 7, 1))
        self.assertEqual(briefing["kind"], "morning")
        self.assertEqual(briefing["date"], "2026-07-01")
        self.assertEqual(len(briefing["today_shifts"]), 1)
        self.assertEqual(len(briefing["tomorrow_shifts"]), 1)
        self.assertEqual(briefing["unread_notice_count"], 1)
        self.assertEqual(briefing["pending_draft_count"], 1)

    def test_weekly_briefing_summarizes_seven_day_window(self) -> None:
        shifts = [
            _make_shift("SH-1", "2026-07-01", hours=7.5),
            _make_shift("SH-2", "2026-07-07", hours=11.5),
            _make_shift("SH-3", "2026-07-10", hours=7.5),
        ]
        leave = [
            LeaveRequest("L-1", "2026-07-03", "2026-07-04", LeaveStatus.BOOKED),
        ]
        bank = [
            BankShift("B-10", "2026-07-05", "07:30", "19:30", "Ward A", hours=11.5),
        ]

        briefing = build_weekly_briefing(shifts, leave, bank, [], start_date=date(2026, 7, 1))
        self.assertEqual(briefing["kind"], "weekly")
        self.assertEqual(briefing["shift_count"], 2)
        self.assertEqual(briefing["total_hours"], 19.0)
        self.assertEqual(len(briefing["leave_requests"]), 1)
        self.assertEqual(len(briefing["bank_shifts"]), 1)

    def test_watch_briefing_flags_has_changes(self) -> None:
        quiet = build_watch_briefing([], [])
        self.assertFalse(quiet["has_changes"])
        self.assertEqual(quiet["diff_count"], 0)

        diff = RosterDiff(
            kind=DiffKind.ADDED,
            shift_id="SH-9",
            date="2026-07-09",
            after=_make_shift("SH-9", "2026-07-09"),
        )
        noisy = build_watch_briefing([diff], [])
        self.assertTrue(noisy["has_changes"])
        self.assertEqual(noisy["diff_count"], 1)


class TestICalExport(unittest.TestCase):
    def test_export_shifts_to_ics_rfc5545_and_overnight(self) -> None:
        shifts = [
            _make_shift(
                shift_id="SH-1",
                shift_date="2026-07-01",
                start_time="07:30",
                end_time="15:30",
                title="Early",
                location="Main Hospital, Ward A",
                ward="Ward A",
            ),
            _make_shift(
                shift_id="SH-2",
                shift_date="2026-07-02",
                start_time="20:00",
                end_time="08:30",
                title="Night",
                location="Ward B",
                ward="Ward B",
            ),
        ]
        stamp = datetime(2026, 7, 1, 8, 0, 0, tzinfo=timezone.utc)
        ics = export_shifts_to_ics(shifts, dtstamp=stamp)

        self.assertIn("\r\n", ics)
        self.assertIn("BEGIN:VCALENDAR\r\n", ics)
        self.assertIn("VERSION:2.0\r\n", ics)
        self.assertIn("END:VCALENDAR\r\n", ics)
        self.assertIn("UID:SH-1@loopctl\r\n", ics)
        self.assertIn("DTSTART:20260701T073000\r\n", ics)
        self.assertIn("DTEND:20260701T153000\r\n", ics)
        self.assertIn("SUMMARY:Early (Ward A)\r\n", ics)
        self.assertIn("LOCATION:Main Hospital\\, Ward A\r\n", ics)
        # Overnight shift rolls DTEND to next day
        self.assertIn("DTSTART:20260702T200000\r\n", ics)
        self.assertIn("DTEND:20260703T083000\r\n", ics)


if __name__ == "__main__":
    unittest.main()
