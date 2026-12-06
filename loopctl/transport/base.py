"""Transport protocol and deterministic mock implementation for Allocate Loop."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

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
from loopctl.transport.selectors import DEFAULT_ROUTES


@runtime_checkable
class LoopTransport(Protocol):
    """Protocol implemented by Allocate Loop transport drivers."""

    def check_auth(self) -> dict[str, Any]: ...

    def login(
        self, *, timeout_seconds: int = 300, channel: str | None = None
    ) -> dict[str, Any]: ...

    def logout(self) -> dict[str, Any]: ...

    def fetch_roster(
        self, from_date: str | None = None, to_date: str | None = None
    ) -> list[Shift]: ...

    def fetch_leave_balance(self) -> list[LeaveBalance]: ...

    def fetch_leave_requests(self) -> list[LeaveRequest]: ...

    def submit_leave_request(
        self,
        start_date: str,
        end_date: str,
        notes: str = "",
        leave_type: str = "Annual Leave",
    ) -> LeaveRequest: ...

    def cancel_leave_request(self, leave_id: str) -> dict[str, Any]: ...

    def fetch_duty_requests(self) -> list[DutyRequest]: ...

    def submit_duty_request(
        self,
        kind: DutyRequestKind | str,
        start_date: str,
        end_date: str,
        preference: str = "",
        notes: str = "",
    ) -> DutyRequest: ...

    def fetch_bank_shifts(
        self, from_date: str | None = None, to_date: str | None = None
    ) -> list[BankShift]: ...

    def book_bank_shift(self, bank_shift_id: str) -> dict[str, Any]: ...

    def fetch_shift_swaps(self) -> list[ShiftSwap]: ...

    def request_shift_swap(
        self, my_shift_id: str, target_shift_id: str, notes: str = ""
    ) -> ShiftSwap: ...

    def respond_shift_swap(self, swap_id: str, decision: str) -> ShiftSwap: ...

    def fetch_notices(self) -> list[Notice]: ...

    def inspect_pages(
        self,
        pages: list[str] | None = None,
        out_dir: Path | str | None = None,
    ) -> dict[str, Any]: ...


class MockLoopTransport:
    """In-memory deterministic transport with anonymized DEMO_TENANT fixtures."""

    def __init__(
        self,
        config: LoopConfig | None = None,
        *,
        simulate_auth_expired: bool = False,
    ) -> None:
        self.config = config
        self.tenant = (config.tenant if config and config.tenant else "DEMO_TENANT")
        self.simulate_auth_expired = simulate_auth_expired
        self._leave_seq = 1
        self._duty_seq = 1
        self._swap_seq = 1

        self._shifts: list[Shift] = [
            Shift(
                shift_id="SH-001",
                date="2026-07-01",
                start_time="07:30",
                end_time="15:30",
                title="Early",
                location="Main Hospital",
                ward="Ward A",
                role="Staff Nurse",
                hours=7.5,
            ),
            Shift(
                shift_id="SH-002",
                date="2026-07-02",
                start_time="13:00",
                end_time="21:00",
                title="Late",
                location="Main Hospital",
                ward="Ward A",
                role="Staff Nurse",
                hours=7.5,
            ),
            Shift(
                shift_id="SH-003",
                date="2026-07-04",
                start_time="20:30",
                end_time="08:00",
                title="Night",
                location="Main Hospital",
                ward="Ward A",
                role="Staff Nurse",
                hours=11.0,
            ),
        ]
        self._leave_balances: list[LeaveBalance] = [
            LeaveBalance(
                category="Annual Leave",
                entitlement_hours=202.5,
                taken_hours=45.0,
                remaining_hours=157.5,
                unit="hours",
                period="2026/2027",
            )
        ]
        self._leave_requests: list[LeaveRequest] = [
            LeaveRequest(
                leave_id="LR-001",
                start_date="2026-07-20",
                end_date="2026-07-22",
                status=LeaveStatus.BOOKED,
                leave_type="Annual Leave",
                hours=22.5,
            )
        ]
        self._duty_requests: list[DutyRequest] = [
            DutyRequest(
                request_id="DR-001",
                kind=DutyRequestKind.DAY_OFF,
                start_date="2026-07-12",
                end_date="2026-07-12",
                preference="Day Off",
                status="PENDING",
            )
        ]
        self._bank_shifts: list[BankShift] = [
            BankShift(
                bank_shift_id="BK-001",
                date="2026-07-08",
                start_time="07:30",
                end_time="15:30",
                ward="Ward A",
                role="Staff Nurse",
                rate="Band 5",
                hours=7.5,
            ),
            BankShift(
                bank_shift_id="BK-002",
                date="2026-07-10",
                start_time="13:00",
                end_time="21:00",
                ward="Ward A",
                role="Staff Nurse",
                rate="Band 5",
                hours=7.5,
            ),
        ]
        self._shift_swaps: list[ShiftSwap] = [
            ShiftSwap(
                swap_id="SW-001",
                my_shift_id="SH-002",
                target_shift_id="PEER-SH-101",
                status=SwapStatus.OPEN,
                peer_name="Nurse B",
                date="2026-07-02",
            )
        ]
        self._notices: list[Notice] = [
            Notice(
                notice_id="NT-001",
                title="Ward A July Roster Published",
                body="The July roster for Ward A is now available for review.",
                published_at="2026-06-15T09:00:00Z",
                unread=True,
            )
        ]

    def _require_auth(self) -> None:
        if self.simulate_auth_expired:
            raise AuthRequiredError(
                "Mock Allocate Loop session has expired.",
                hint="Run 'loopctl auth login' to re-authenticate.",
            )

    def check_auth(self) -> dict[str, Any]:
        return {
            "authenticated": not self.simulate_auth_expired,
            "tenant": self.tenant,
            "mode": "mock",
        }

    def login(
        self, *, timeout_seconds: int = 300, channel: str | None = None
    ) -> dict[str, Any]:
        self.simulate_auth_expired = False
        return {
            "authenticated": True,
            "tenant": self.tenant,
            "mode": "mock",
        }

    def logout(self) -> dict[str, Any]:
        self.simulate_auth_expired = True
        return {
            "authenticated": False,
            "tenant": self.tenant,
            "mode": "mock",
        }

    def fetch_roster(
        self, from_date: str | None = None, to_date: str | None = None
    ) -> list[Shift]:
        self._require_auth()
        return [
            s
            for s in self._shifts
            if (from_date is None or s.date >= from_date)
            and (to_date is None or s.date <= to_date)
        ]

    def fetch_leave_balance(self) -> list[LeaveBalance]:
        self._require_auth()
        return list(self._leave_balances)

    def fetch_leave_requests(self) -> list[LeaveRequest]:
        self._require_auth()
        return list(self._leave_requests)

    def submit_leave_request(
        self,
        start_date: str,
        end_date: str,
        notes: str = "",
        leave_type: str = "Annual Leave",
    ) -> LeaveRequest:
        self._require_auth()
        self._leave_seq += 1
        req = LeaveRequest(
            leave_id=f"LR-{self._leave_seq:03d}",
            start_date=start_date,
            end_date=end_date,
            status=LeaveStatus.PENDING,
            leave_type=leave_type,
            hours=7.5,
            notes=notes,
        )
        self._leave_requests.append(req)
        return req

    def cancel_leave_request(self, leave_id: str) -> dict[str, Any]:
        self._require_auth()
        for idx, req in enumerate(self._leave_requests):
            if req.leave_id == leave_id:
                updated = LeaveRequest(
                    leave_id=req.leave_id,
                    start_date=req.start_date,
                    end_date=req.end_date,
                    status=LeaveStatus.CANCELLED,
                    leave_type=req.leave_type,
                    hours=req.hours,
                    notes=req.notes,
                )
                self._leave_requests[idx] = updated
                return {"leave_id": leave_id, "status": LeaveStatus.CANCELLED.value}
        raise TransportError(f"Leave request '{leave_id}' not found.")

    def fetch_duty_requests(self) -> list[DutyRequest]:
        self._require_auth()
        return list(self._duty_requests)

    def submit_duty_request(
        self,
        kind: DutyRequestKind | str,
        start_date: str,
        end_date: str,
        preference: str = "",
        notes: str = "",
    ) -> DutyRequest:
        self._require_auth()
        self._duty_seq += 1
        parsed_kind = kind if isinstance(kind, DutyRequestKind) else DutyRequestKind(kind)
        req = DutyRequest(
            request_id=f"DR-{self._duty_seq:03d}",
            kind=parsed_kind,
            start_date=start_date,
            end_date=end_date,
            preference=preference,
            status="PENDING",
            notes=notes,
        )
        self._duty_requests.append(req)
        return req

    def fetch_bank_shifts(
        self, from_date: str | None = None, to_date: str | None = None
    ) -> list[BankShift]:
        self._require_auth()
        return [
            b
            for b in self._bank_shifts
            if (from_date is None or b.date >= from_date)
            and (to_date is None or b.date <= to_date)
        ]

    def book_bank_shift(self, bank_shift_id: str) -> dict[str, Any]:
        self._require_auth()
        for idx, b in enumerate(self._bank_shifts):
            if b.bank_shift_id == bank_shift_id:
                self._bank_shifts.pop(idx)
                return {"bank_shift_id": bank_shift_id, "booked": True, "ward": b.ward}
        raise TransportError(f"Bank shift '{bank_shift_id}' not found.")

    def fetch_shift_swaps(self) -> list[ShiftSwap]:
        self._require_auth()
        return list(self._shift_swaps)

    def request_shift_swap(
        self, my_shift_id: str, target_shift_id: str, notes: str = ""
    ) -> ShiftSwap:
        self._require_auth()
        self._swap_seq += 1
        swap = ShiftSwap(
            swap_id=f"SW-{self._swap_seq:03d}",
            my_shift_id=my_shift_id,
            target_shift_id=target_shift_id,
            status=SwapStatus.OPEN,
            peer_name="Nurse C",
            date="2026-07-05",
            notes=notes,
        )
        self._shift_swaps.append(swap)
        return swap

    def respond_shift_swap(self, swap_id: str, decision: str) -> ShiftSwap:
        self._require_auth()
        normalized = decision.strip().lower()
        if normalized not in {"accept", "decline"}:
            raise TransportError(f"Unsupported swap decision '{decision}'.")
        new_status = SwapStatus.ACCEPTED if normalized == "accept" else SwapStatus.DECLINED
        for idx, swap in enumerate(self._shift_swaps):
            if swap.swap_id == swap_id:
                updated = ShiftSwap(
                    swap_id=swap.swap_id,
                    my_shift_id=swap.my_shift_id,
                    target_shift_id=swap.target_shift_id,
                    status=new_status,
                    peer_name=swap.peer_name,
                    date=swap.date,
                    notes=swap.notes,
                )
                self._shift_swaps[idx] = updated
                return updated
        raise TransportError(f"Shift swap '{swap_id}' not found.")

    def fetch_notices(self) -> list[Notice]:
        self._require_auth()
        return list(self._notices)

    def inspect_pages(
        self,
        pages: list[str] | None = None,
        out_dir: Path | str | None = None,
    ) -> dict[str, Any]:
        self._require_auth()
        target_pages = pages or list(DEFAULT_ROUTES.keys())
        snapshots: dict[str, Any] = {}
        target_dir = Path(out_dir) if out_dir is not None else None
        if target_dir is not None:
            target_dir.mkdir(parents=True, exist_ok=True)

        for page_key in target_pages:
            route = DEFAULT_ROUTES.get(page_key, page_key)
            page_url = (
                self.config.page_url(route)
                if self.config is not None
                else f"https://web.loop.allocate-cloud.co.uk/EmployeeOnlineHealth/{self.tenant}/{route}"
            )
            raw_snapshot = {
                "page": page_key,
                "url": page_url,
                "title": f"Loop - {page_key}",
                "xhr": [f"/EmployeeOnlineHealth/{self.tenant}/api/{page_key}"],
                "dom_items": [
                    {
                        "tag": "div",
                        "role": "region",
                        "text": f"Ward A {page_key} sample schedule",
                        "notes": "Sample free-text note",
                    }
                ],
            }
            redacted = redact_snapshot(raw_snapshot, tenant=self.tenant)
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
