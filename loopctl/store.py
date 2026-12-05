"""SQLite persistence layer for loopctl."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from loopctl.models import (
    ActionDraft,
    AuditEntry,
    BankShift,
    DraftActionType,
    DraftStatus,
    DutyRequest,
    DutyRequestKind,
    GuardrailViolationError,
    LeaveBalance,
    LeaveRequest,
    LeaveStatus,
    Notice,
    Shift,
    ShiftSwap,
    SwapStatus,
)

DRAFT_PREFIX_MAP: dict[DraftActionType, str] = {
    DraftActionType.LEAVE_REQUEST: "A",
    DraftActionType.LEAVE_CANCEL: "A",
    DraftActionType.DUTY_REQUEST: "R",
    DraftActionType.BANK_BOOK: "B",
    DraftActionType.SWAP_REQUEST: "S",
    DraftActionType.SWAP_RESPOND: "S",
}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class LoopStore:
    """SQLite-backed store for synced Allocate Loop state, drafts, and audit logs."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        if self.db_path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self._init_schema()

    def __enter__(self) -> LoopStore:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        self.conn.close()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS shifts (
                shift_id TEXT PRIMARY KEY,
                date TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                title TEXT NOT NULL,
                location TEXT NOT NULL DEFAULT '',
                ward TEXT NOT NULL DEFAULT '',
                role TEXT NOT NULL DEFAULT '',
                hours REAL NOT NULL DEFAULT 0.0,
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS leave_balances (
                category TEXT PRIMARY KEY,
                entitlement_hours REAL NOT NULL,
                taken_hours REAL NOT NULL,
                remaining_hours REAL NOT NULL,
                unit TEXT NOT NULL DEFAULT 'hours',
                period TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS leave_requests (
                leave_id TEXT PRIMARY KEY,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                status TEXT NOT NULL,
                leave_type TEXT NOT NULL DEFAULT 'Annual Leave',
                hours REAL NOT NULL DEFAULT 0.0,
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS duty_requests (
                request_id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                preference TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'PENDING',
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS bank_shifts (
                bank_shift_id TEXT PRIMARY KEY,
                date TEXT NOT NULL,
                start_time TEXT NOT NULL,
                end_time TEXT NOT NULL,
                ward TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT '',
                rate TEXT NOT NULL DEFAULT '',
                hours REAL NOT NULL DEFAULT 0.0
            );

            CREATE TABLE IF NOT EXISTS shift_swaps (
                swap_id TEXT PRIMARY KEY,
                my_shift_id TEXT NOT NULL,
                target_shift_id TEXT NOT NULL,
                status TEXT NOT NULL,
                peer_name TEXT NOT NULL DEFAULT '',
                date TEXT NOT NULL DEFAULT '',
                notes TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS notices (
                notice_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                published_at TEXT NOT NULL,
                unread INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS action_drafts (
                draft_id TEXT PRIMARY KEY,
                action_type TEXT NOT NULL,
                status TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                preview TEXT NOT NULL,
                idempotency_key TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                decision_reason TEXT NOT NULL DEFAULT '',
                execution_result_json TEXT
            );

            CREATE TABLE IF NOT EXISTS draft_sequences (
                prefix TEXT PRIMARY KEY,
                next_num INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_log (
                audit_id INTEGER PRIMARY KEY AUTOINCREMENT,
                timestamp TEXT NOT NULL,
                event_type TEXT NOT NULL,
                actor TEXT NOT NULL,
                detail_json TEXT NOT NULL
            );
            """
        )
        self.conn.commit()

    # -- Shifts ---------------------------------------------------------------

    def replace_shifts(self, shifts: Iterable[Shift]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM shifts")
            self.conn.executemany(
                """
                INSERT INTO shifts (shift_id, date, start_time, end_time, title, location, ward, role, hours, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        s.shift_id,
                        s.date,
                        s.start_time,
                        s.end_time,
                        s.title,
                        s.location,
                        s.ward,
                        s.role,
                        s.hours,
                        s.notes,
                    )
                    for s in shifts
                ],
            )

    def list_shifts(self, date_from: str | None = None, date_to: str | None = None) -> list[Shift]:
        clauses: list[str] = []
        params: list[str] = []
        if date_from:
            clauses.append("date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("date <= ?")
            params.append(date_to)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"SELECT * FROM shifts {where} ORDER BY date ASC, start_time ASC, shift_id ASC",
            params,
        ).fetchall()
        return [
            Shift(
                shift_id=r["shift_id"],
                date=r["date"],
                start_time=r["start_time"],
                end_time=r["end_time"],
                title=r["title"],
                location=r["location"],
                ward=r["ward"],
                role=r["role"],
                hours=float(r["hours"]),
                notes=r["notes"],
            )
            for r in rows
        ]

    def get_shift(self, shift_id: str) -> Shift | None:
        r = self.conn.execute("SELECT * FROM shifts WHERE shift_id = ?", (shift_id,)).fetchone()
        if r is None:
            return None
        return Shift(
            shift_id=r["shift_id"],
            date=r["date"],
            start_time=r["start_time"],
            end_time=r["end_time"],
            title=r["title"],
            location=r["location"],
            ward=r["ward"],
            role=r["role"],
            hours=float(r["hours"]),
            notes=r["notes"],
        )

    # -- Leave balances & requests -------------------------------------------

    def replace_leave_balances(self, balances: Iterable[LeaveBalance]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM leave_balances")
            self.conn.executemany(
                """
                INSERT INTO leave_balances (category, entitlement_hours, taken_hours, remaining_hours, unit, period)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (b.category, b.entitlement_hours, b.taken_hours, b.remaining_hours, b.unit, b.period)
                    for b in balances
                ],
            )

    def list_leave_balances(self) -> list[LeaveBalance]:
        rows = self.conn.execute("SELECT * FROM leave_balances ORDER BY category ASC").fetchall()
        return [
            LeaveBalance(
                category=r["category"],
                entitlement_hours=float(r["entitlement_hours"]),
                taken_hours=float(r["taken_hours"]),
                remaining_hours=float(r["remaining_hours"]),
                unit=r["unit"],
                period=r["period"],
            )
            for r in rows
        ]

    def replace_leave_requests(self, requests: Iterable[LeaveRequest]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM leave_requests")
            self.conn.executemany(
                """
                INSERT INTO leave_requests (leave_id, start_date, end_date, status, leave_type, hours, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (r.leave_id, r.start_date, r.end_date, r.status.value, r.leave_type, r.hours, r.notes)
                    for r in requests
                ],
            )

    def list_leave_requests(self) -> list[LeaveRequest]:
        rows = self.conn.execute("SELECT * FROM leave_requests ORDER BY start_date ASC, leave_id ASC").fetchall()
        return [
            LeaveRequest(
                leave_id=r["leave_id"],
                start_date=r["start_date"],
                end_date=r["end_date"],
                status=LeaveStatus(r["status"]),
                leave_type=r["leave_type"],
                hours=float(r["hours"]),
                notes=r["notes"],
            )
            for r in rows
        ]

    def get_leave_request(self, leave_id: str) -> LeaveRequest | None:
        r = self.conn.execute("SELECT * FROM leave_requests WHERE leave_id = ?", (leave_id,)).fetchone()
        if r is None:
            return None
        return LeaveRequest(
            leave_id=r["leave_id"],
            start_date=r["start_date"],
            end_date=r["end_date"],
            status=LeaveStatus(r["status"]),
            leave_type=r["leave_type"],
            hours=float(r["hours"]),
            notes=r["notes"],
        )

    # -- Duty requests --------------------------------------------------------

    def replace_duty_requests(self, requests: Iterable[DutyRequest]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM duty_requests")
            self.conn.executemany(
                """
                INSERT INTO duty_requests (request_id, kind, start_date, end_date, preference, status, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (r.request_id, r.kind.value, r.start_date, r.end_date, r.preference, r.status, r.notes)
                    for r in requests
                ],
            )

    def list_duty_requests(self) -> list[DutyRequest]:
        rows = self.conn.execute("SELECT * FROM duty_requests ORDER BY start_date ASC, request_id ASC").fetchall()
        return [
            DutyRequest(
                request_id=r["request_id"],
                kind=DutyRequestKind(r["kind"]),
                start_date=r["start_date"],
                end_date=r["end_date"],
                preference=r["preference"],
                status=r["status"],
                notes=r["notes"],
            )
            for r in rows
        ]

    # -- Bank shifts ----------------------------------------------------------

    def replace_bank_shifts(self, shifts: Iterable[BankShift]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM bank_shifts")
            self.conn.executemany(
                """
                INSERT INTO bank_shifts (bank_shift_id, date, start_time, end_time, ward, role, rate, hours)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (s.bank_shift_id, s.date, s.start_time, s.end_time, s.ward, s.role, s.rate, s.hours)
                    for s in shifts
                ],
            )

    def list_bank_shifts(self, date_from: str | None = None, date_to: str | None = None) -> list[BankShift]:
        clauses: list[str] = []
        params: list[str] = []
        if date_from:
            clauses.append("date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("date <= ?")
            params.append(date_to)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"SELECT * FROM bank_shifts {where} ORDER BY date ASC, start_time ASC, bank_shift_id ASC",
            params,
        ).fetchall()
        return [
            BankShift(
                bank_shift_id=r["bank_shift_id"],
                date=r["date"],
                start_time=r["start_time"],
                end_time=r["end_time"],
                ward=r["ward"],
                role=r["role"],
                rate=r["rate"],
                hours=float(r["hours"]),
            )
            for r in rows
        ]

    def get_bank_shift(self, bank_shift_id: str) -> BankShift | None:
        r = self.conn.execute("SELECT * FROM bank_shifts WHERE bank_shift_id = ?", (bank_shift_id,)).fetchone()
        if r is None:
            return None
        return BankShift(
            bank_shift_id=r["bank_shift_id"],
            date=r["date"],
            start_time=r["start_time"],
            end_time=r["end_time"],
            ward=r["ward"],
            role=r["role"],
            rate=r["rate"],
            hours=float(r["hours"]),
        )

    # -- Shift swaps ----------------------------------------------------------

    def replace_shift_swaps(self, swaps: Iterable[ShiftSwap]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM shift_swaps")
            self.conn.executemany(
                """
                INSERT INTO shift_swaps (swap_id, my_shift_id, target_shift_id, status, peer_name, date, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (s.swap_id, s.my_shift_id, s.target_shift_id, s.status.value, s.peer_name, s.date, s.notes)
                    for s in swaps
                ],
            )

    def list_shift_swaps(self) -> list[ShiftSwap]:
        rows = self.conn.execute("SELECT * FROM shift_swaps ORDER BY date ASC, swap_id ASC").fetchall()
        return [
            ShiftSwap(
                swap_id=r["swap_id"],
                my_shift_id=r["my_shift_id"],
                target_shift_id=r["target_shift_id"],
                status=SwapStatus(r["status"]),
                peer_name=r["peer_name"],
                date=r["date"],
                notes=r["notes"],
            )
            for r in rows
        ]

    def get_shift_swap(self, swap_id: str) -> ShiftSwap | None:
        r = self.conn.execute("SELECT * FROM shift_swaps WHERE swap_id = ?", (swap_id,)).fetchone()
        if r is None:
            return None
        return ShiftSwap(
            swap_id=r["swap_id"],
            my_shift_id=r["my_shift_id"],
            target_shift_id=r["target_shift_id"],
            status=SwapStatus(r["status"]),
            peer_name=r["peer_name"],
            date=r["date"],
            notes=r["notes"],
        )

    # -- Notices --------------------------------------------------------------

    def replace_notices(self, notices: Iterable[Notice]) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM notices")
            self.conn.executemany(
                """
                INSERT INTO notices (notice_id, title, body, published_at, unread)
                VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (n.notice_id, n.title, n.body, n.published_at, 1 if n.unread else 0)
                    for n in notices
                ],
            )

    def list_notices(self, unread_only: bool = False) -> list[Notice]:
        where = "WHERE unread = 1" if unread_only else ""
        rows = self.conn.execute(
            f"SELECT * FROM notices {where} ORDER BY published_at DESC, notice_id ASC"
        ).fetchall()
        return [
            Notice(
                notice_id=r["notice_id"],
                title=r["title"],
                body=r["body"],
                published_at=r["published_at"],
                unread=bool(r["unread"]),
            )
            for r in rows
        ]

    def get_notice(self, notice_id: str) -> Notice | None:
        r = self.conn.execute("SELECT * FROM notices WHERE notice_id = ?", (notice_id,)).fetchone()
        if r is None:
            return None
        return Notice(
            notice_id=r["notice_id"],
            title=r["title"],
            body=r["body"],
            published_at=r["published_at"],
            unread=bool(r["unread"]),
        )

    # -- Action drafts --------------------------------------------------------

    def _next_draft_id(self, action_type: DraftActionType) -> str:
        prefix = DRAFT_PREFIX_MAP[action_type]
        row = self.conn.execute(
            "SELECT next_num FROM draft_sequences WHERE prefix = ?", (prefix,)
        ).fetchone()
        num = 1 if row is None else int(row["next_num"])
        self.conn.execute(
            """
            INSERT INTO draft_sequences (prefix, next_num) VALUES (?, ?)
            ON CONFLICT(prefix) DO UPDATE SET next_num = excluded.next_num
            """,
            (prefix, num + 1),
        )
        return f"{prefix}-{num:03d}"

    def _row_to_draft(self, r: sqlite3.Row) -> ActionDraft:
        exec_raw = r["execution_result_json"]
        return ActionDraft(
            draft_id=r["draft_id"],
            action_type=DraftActionType(r["action_type"]),
            status=DraftStatus(r["status"]),
            payload=json.loads(r["payload_json"]),
            preview=r["preview"],
            idempotency_key=r["idempotency_key"],
            created_at=r["created_at"],
            updated_at=r["updated_at"],
            decision_reason=r["decision_reason"],
            execution_result=json.loads(exec_raw) if exec_raw else None,
        )

    def create_draft(
        self,
        action_type: DraftActionType,
        payload: dict[str, Any],
        preview: str,
        idempotency_key: str,
    ) -> ActionDraft:
        now = _utc_now_iso()
        with self.conn:
            draft_id = self._next_draft_id(action_type)
            self.conn.execute(
                """
                INSERT INTO action_drafts (
                    draft_id, action_type, status, payload_json, preview,
                    idempotency_key, created_at, updated_at, decision_reason, execution_result_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, '', NULL)
                """,
                (
                    draft_id,
                    action_type.value,
                    DraftStatus.PENDING_APPROVAL.value,
                    json.dumps(payload, sort_keys=True),
                    preview,
                    idempotency_key,
                    now,
                    now,
                ),
            )
        draft = self.get_draft(draft_id)
        assert draft is not None
        return draft

    def get_draft(self, draft_id: str) -> ActionDraft | None:
        r = self.conn.execute("SELECT * FROM action_drafts WHERE draft_id = ?", (draft_id,)).fetchone()
        return None if r is None else self._row_to_draft(r)

    def list_drafts(self, status: DraftStatus | None = None) -> list[ActionDraft]:
        if status is not None:
            rows = self.conn.execute(
                "SELECT * FROM action_drafts WHERE status = ? ORDER BY created_at DESC, draft_id DESC",
                (status.value,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM action_drafts ORDER BY created_at DESC, draft_id DESC"
            ).fetchall()
        return [self._row_to_draft(r) for r in rows]

    def update_draft_status(
        self,
        draft_id: str,
        status: DraftStatus,
        decision_reason: str = "",
        execution_result: dict[str, Any] | None = None,
    ) -> ActionDraft:
        now = _utc_now_iso()
        exec_json = json.dumps(execution_result, sort_keys=True) if execution_result is not None else None
        with self.conn:
            cur = self.conn.execute(
                """
                UPDATE action_drafts
                SET status = ?, updated_at = ?, decision_reason = ?, execution_result_json = COALESCE(?, execution_result_json)
                WHERE draft_id = ?
                """,
                (status.value, now, decision_reason, exec_json, draft_id),
            )
            if cur.rowcount == 0:
                raise GuardrailViolationError(
                    f"Draft '{draft_id}' not found.",
                    hint="Run 'loopctl drafts list' to see valid draft IDs.",
                )
        updated = self.get_draft(draft_id)
        assert updated is not None
        return updated

    # -- Append-only audit log ------------------------------------------------

    def record_audit(self, event_type: str, actor: str, detail: dict[str, Any]) -> AuditEntry:
        now = _utc_now_iso()
        detail_json = json.dumps(detail, sort_keys=True)
        with self.conn:
            cur = self.conn.execute(
                """
                INSERT INTO audit_log (timestamp, event_type, actor, detail_json)
                VALUES (?, ?, ?, ?)
                """,
                (now, event_type, actor, detail_json),
            )
            audit_id = int(cur.lastrowid)
        return AuditEntry(
            audit_id=audit_id,
            timestamp=now,
            event_type=event_type,
            actor=actor,
            detail=dict(detail),
        )

    def list_audit(self, limit: int = 20) -> list[AuditEntry]:
        rows = self.conn.execute(
            "SELECT * FROM audit_log ORDER BY audit_id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            AuditEntry(
                audit_id=int(r["audit_id"]),
                timestamp=r["timestamp"],
                event_type=r["event_type"],
                actor=r["actor"],
                detail=json.loads(r["detail_json"]),
            )
            for r in rows
        ]
