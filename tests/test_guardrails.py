import unittest

from loopctl.guardrails import DraftGuardrails, DraftValidation
from loopctl.models import (
    ActionDraft,
    DraftActionType,
    DraftStatus,
    GuardrailViolationError,
)


class TestDraftGuardrails(unittest.TestCase):
    def setUp(self) -> None:
        self.guardrails = DraftGuardrails()

    def test_validate_leave_request_generates_deterministic_key_and_preview(self) -> None:
        v1 = self.guardrails.validate_draft(
            DraftActionType.LEAVE_REQUEST,
            {"start_date": "2026-07-01", "end_date": "2026-07-05", "notes": "Summer"},
            [],
        )
        v2 = self.guardrails.validate_draft(
            DraftActionType.LEAVE_REQUEST,
            {"end_date": "2026-07-05", "start_date": "2026-07-01", "notes": "Summer"},
            [],
        )
        self.assertIsInstance(v1, DraftValidation)
        self.assertEqual(v1.idempotency_key, v2.idempotency_key)
        self.assertIn("2026-07-01", v1.preview)
        self.assertIn("2026-07-05", v1.preview)

    def test_validate_rejects_missing_fields_and_invalid_dates(self) -> None:
        with self.assertRaises(GuardrailViolationError):
            self.guardrails.validate_draft(DraftActionType.LEAVE_REQUEST, {"start_date": "2026-07-01"}, [])

        with self.assertRaises(GuardrailViolationError):
            self.guardrails.validate_draft(
                DraftActionType.LEAVE_REQUEST,
                {"start_date": "2026-07-10", "end_date": "2026-07-01"},
                [],
            )

        with self.assertRaises(GuardrailViolationError):
            self.guardrails.validate_draft(
                DraftActionType.LEAVE_REQUEST,
                {"start_date": "01-07-2026", "end_date": "2026-07-05"},
                [],
            )

    def test_validate_rejects_duplicate_pending_target(self) -> None:
        existing = ActionDraft(
            draft_id="B-001",
            action_type=DraftActionType.BANK_BOOK,
            status=DraftStatus.PENDING_APPROVAL,
            payload={"bank_shift_id": "BK-1"},
            preview="Book bank shift BK-1",
            idempotency_key="abc",
            created_at="2026-07-01T00:00:00Z",
            updated_at="2026-07-01T00:00:00Z",
        )
        with self.assertRaises(GuardrailViolationError):
            self.guardrails.validate_draft(
                DraftActionType.BANK_BOOK,
                {"bank_shift_id": "BK-1"},
                [existing],
            )

    def test_validate_swap_and_duty_requests(self) -> None:
        with self.assertRaises(GuardrailViolationError):
            self.guardrails.validate_draft(
                DraftActionType.SWAP_REQUEST,
                {"my_shift_id": "SH-1", "target_shift_id": "SH-1"},
                [],
            )
        with self.assertRaises(GuardrailViolationError):
            self.guardrails.validate_draft(
                DraftActionType.SWAP_RESPOND,
                {"swap_id": "SW-1", "decision": "maybe"},
                [],
            )

        duty = self.guardrails.validate_draft(
            DraftActionType.DUTY_REQUEST,
            {"kind": "PREFERRED_SHIFT", "start_date": "2026-07-15", "end_date": "2026-07-15", "preference": "Early"},
            [],
        )
        self.assertIn("PREFERRED_SHIFT", duty.preview)

    def test_assert_executable_requires_approved_status(self) -> None:
        for status in (
            DraftStatus.PENDING_APPROVAL,
            DraftStatus.REJECTED,
            DraftStatus.EXECUTED,
            DraftStatus.FAILED,
        ):
            draft = ActionDraft(
                draft_id="A-001",
                action_type=DraftActionType.LEAVE_CANCEL,
                status=status,
                payload={"leave_id": "LV-1"},
                preview="Cancel leave LV-1",
                idempotency_key="k1",
                created_at="2026-07-01T00:00:00Z",
                updated_at="2026-07-01T00:00:00Z",
            )
            with self.assertRaises(GuardrailViolationError):
                self.guardrails.assert_executable(draft)

        approved = ActionDraft(
            draft_id="A-001",
            action_type=DraftActionType.LEAVE_CANCEL,
            status=DraftStatus.APPROVED,
            payload={"leave_id": "LV-1"},
            preview="Cancel leave LV-1",
            idempotency_key="k1",
            created_at="2026-07-01T00:00:00Z",
            updated_at="2026-07-01T00:00:00Z",
        )
        self.guardrails.assert_executable(approved)


if __name__ == "__main__":
    unittest.main()
