import tempfile
import unittest
from pathlib import Path

from loopctl.models import (
    BankShift,
    DraftActionType,
    DraftStatus,
    DutyRequest,
    DutyRequestKind,
    LeaveBalance,
    LeaveRequest,
    LeaveStatus,
    Notice,
    Shift,
    ShiftSwap,
    SwapStatus,
)
from loopctl.store import LoopStore


class TestLoopStore(unittest.TestCase):
    def test_tables_and_pragmas_on_file_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "loop.db"
            with LoopStore(db_path) as store:
                tables = {
                    row[0]
                    for row in store.conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                expected = {
                    "shifts",
                    "leave_balances",
                    "leave_requests",
                    "duty_requests",
                    "bank_shifts",
                    "shift_swaps",
                    "notices",
                    "action_drafts",
                    "audit_log",
                }
                self.assertTrue(expected.issubset(tables))
                journal_mode = store.conn.execute("PRAGMA journal_mode;").fetchone()[0]
                fk_mode = store.conn.execute("PRAGMA foreign_keys;").fetchone()[0]
                self.assertEqual(str(journal_mode).lower(), "wal")
                self.assertEqual(fk_mode, 1)

    def test_domain_entity_persistence(self) -> None:
        with LoopStore(":memory:") as store:
            shifts = [
                Shift("SH-1", "2026-07-01", "07:30", "15:30", "Early", ward="Ward A", hours=7.5),
                Shift("SH-2", "2026-07-05", "20:00", "08:00", "Night", ward="Ward A", hours=11.5),
            ]
            store.replace_shifts(shifts)
            self.assertEqual(len(store.list_shifts()), 2)
            self.assertEqual(
                [s.shift_id for s in store.list_shifts(date_from="2026-07-02", date_to="2026-07-06")],
                ["SH-2"],
            )
            self.assertEqual(store.get_shift("SH-1").title, "Early")  # type: ignore[union-attr]

            store.replace_leave_balances([LeaveBalance("Annual Leave", 202.5, 37.5, 165.0)])
            self.assertEqual(store.list_leave_balances()[0].remaining_hours, 165.0)

            store.replace_leave_requests(
                [LeaveRequest("LV-1", "2026-08-01", "2026-08-05", LeaveStatus.BOOKED, hours=37.5)]
            )
            self.assertEqual(store.get_leave_request("LV-1").status, LeaveStatus.BOOKED)  # type: ignore[union-attr]

            store.replace_duty_requests(
                [DutyRequest("DR-1", DutyRequestKind.PREFERRED_SHIFT, "2026-07-10", "2026-07-10", preference="Early")]
            )
            self.assertEqual(store.list_duty_requests()[0].kind, DutyRequestKind.PREFERRED_SHIFT)

            store.replace_bank_shifts(
                [BankShift("BK-1", "2026-07-12", "07:30", "20:00", "Ward A", role="RN", hours=12.5)]
            )
            self.assertEqual(store.get_bank_shift("BK-1").ward, "Ward A")  # type: ignore[union-attr]

            store.replace_shift_swaps(
                [ShiftSwap("SW-1", "SH-1", "SH-9", SwapStatus.OPEN, peer_name="Alex")]
            )
            self.assertEqual(store.get_shift_swap("SW-1").status, SwapStatus.OPEN)  # type: ignore[union-attr]

            store.replace_notices(
                [
                    Notice("N-1", "Policy", "Read me", "2026-07-01T08:00:00Z", unread=True),
                    Notice("N-2", "Old", "Archived", "2026-06-01T08:00:00Z", unread=False),
                ]
            )
            self.assertEqual([n.notice_id for n in store.list_notices(unread_only=True)], ["N-1"])

    def test_draft_short_prefix_ids_and_status_updates(self) -> None:
        with LoopStore(":memory:") as store:
            d1 = store.create_draft(
                DraftActionType.LEAVE_REQUEST,
                {"start_date": "2026-07-01", "end_date": "2026-07-05"},
                "Request leave 2026-07-01..2026-07-05",
                "key-1",
            )
            d2 = store.create_draft(
                DraftActionType.LEAVE_CANCEL,
                {"leave_id": "LV-1"},
                "Cancel leave LV-1",
                "key-2",
            )
            d3 = store.create_draft(
                DraftActionType.DUTY_REQUEST,
                {"kind": "DAY_OFF", "start_date": "2026-07-10", "end_date": "2026-07-10"},
                "Request DAY_OFF 2026-07-10",
                "key-3",
            )
            d4 = store.create_draft(
                DraftActionType.BANK_BOOK,
                {"bank_shift_id": "BK-1"},
                "Book bank shift BK-1",
                "key-4",
            )
            d5 = store.create_draft(
                DraftActionType.SWAP_REQUEST,
                {"my_shift_id": "SH-1", "target_shift_id": "SH-9"},
                "Swap SH-1 -> SH-9",
                "key-5",
            )
            d6 = store.create_draft(
                DraftActionType.SWAP_RESPOND,
                {"swap_id": "SW-1", "decision": "accept"},
                "Accept swap SW-1",
                "key-6",
            )
            self.assertEqual(d1.draft_id, "A-001")
            self.assertEqual(d2.draft_id, "A-002")
            self.assertEqual(d3.draft_id, "R-001")
            self.assertEqual(d4.draft_id, "B-001")
            self.assertEqual(d5.draft_id, "S-001")
            self.assertEqual(d6.draft_id, "S-002")
            self.assertEqual(d1.status, DraftStatus.PENDING_APPROVAL)

            approved = store.update_draft_status("A-001", DraftStatus.APPROVED, decision_reason="ok")
            self.assertEqual(approved.status, DraftStatus.APPROVED)
            self.assertEqual(approved.decision_reason, "ok")
            self.assertEqual(len(store.list_drafts(status=DraftStatus.PENDING_APPROVAL)), 5)
            self.assertEqual([d.draft_id for d in store.list_drafts(status=DraftStatus.APPROVED)], ["A-001"])

    def test_audit_log_is_append_only_and_ordered(self) -> None:
        with LoopStore(":memory:") as store:
            e1 = store.record_audit("SYNC", "system", {"scope": "all"})
            e2 = store.record_audit("DRAFT_APPROVE", "user", {"draft_id": "A-001"})
            entries = store.list_audit(limit=10)
            self.assertEqual(len(entries), 2)
            self.assertEqual(entries[0].audit_id, e2.audit_id)
            self.assertEqual(entries[1].audit_id, e1.audit_id)
            self.assertEqual(entries[0].detail, {"draft_id": "A-001"})


if __name__ == "__main__":
    unittest.main()
