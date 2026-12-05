import unittest

from loopctl.transport.redactor import redact_snapshot, redact_text


class TestRedactor(unittest.TestCase):
    def test_masks_tenant_slug_in_url(self) -> None:
        raw = "https://web.loop.allocate-cloud.co.uk/EmployeeOnlineHealth/TRUST_XYZ/Roster/AnnualLeave"
        redacted = redact_text(raw)
        self.assertNotIn("TRUST_XYZ", redacted)
        self.assertIn("EmployeeOnlineHealth/[REDACTED_TENANT]", redacted)

    def test_masks_email_addresses(self) -> None:
        raw = "Contact jane.doe+nhs@example.org or admin@hospital.nhs.uk for access."
        redacted = redact_text(raw)
        self.assertNotIn("jane.doe+nhs@example.org", redacted)
        self.assertNotIn("admin@hospital.nhs.uk", redacted)
        self.assertEqual(redacted.count("[REDACTED_EMAIL]"), 2)

    def test_masks_uk_and_international_phone_numbers_without_touching_dates(self) -> None:
        raw = "Shift on 2026-07-01. Call +44 7700 900123 or 07700900456 or +1-202-555-0147."
        redacted = redact_text(raw)
        self.assertIn("2026-07-01", redacted)
        self.assertNotIn("7700", redacted)
        self.assertNotIn("202-555-0147", redacted)
        self.assertEqual(redacted.count("[REDACTED_PHONE]"), 3)

    def test_masks_ten_digit_nhs_and_employee_numbers(self) -> None:
        raw = "NHS: 485 777 3456, Employee: 1234567890"
        redacted = redact_text(raw)
        self.assertNotIn("485 777 3456", redacted)
        self.assertNotIn("1234567890", redacted)
        self.assertEqual(redacted.count("[REDACTED_ID]"), 2)

    def test_masks_bearer_tokens_and_auth_cookies(self) -> None:
        raw = (
            "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.abc.def\n"
            "Cookie: ASP.NET_SessionId=secret_session_value_123; .AspNetCore.Cookies=topsecret"
        )
        redacted = redact_text(raw)
        self.assertNotIn("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", redacted)
        self.assertNotIn("secret_session_value_123", redacted)
        self.assertNotIn("topsecret", redacted)
        self.assertIn("[REDACTED_TOKEN]", redacted)
        self.assertIn("[REDACTED_AUTH]", redacted)

    def test_redact_snapshot_masks_free_text_notes_and_nested_pii(self) -> None:
        snapshot = {
            "url": "https://web.loop.allocate-cloud.co.uk/EmployeeOnlineHealth/ACME_TRUST/Roster/Roster",
            "xhr": [
                {
                    "endpoint": "/EmployeeOnlineHealth/ACME_TRUST/api/roster",
                    "headers": {"Authorization": "Bearer supersecrettoken"},
                }
            ],
            "dom_items": [
                {"role": "row", "text": "Ward A Early 07:30-15:30", "notes": "Covering for Dr Smith 07700900123"},
                {"role": "cell", "reason": "Family appointment", "email": "nurse@example.org"},
            ],
        }
        redacted = redact_snapshot(snapshot, tenant="ACME_TRUST")
        self.assertNotIn("ACME_TRUST", str(redacted))
        self.assertNotIn("supersecrettoken", str(redacted))
        self.assertNotIn("Covering for Dr Smith", str(redacted))
        self.assertNotIn("Family appointment", str(redacted))
        self.assertNotIn("nurse@example.org", str(redacted))
        self.assertEqual(redacted["dom_items"][0]["notes"], "[REDACTED_NOTE]")
        self.assertEqual(redacted["dom_items"][1]["reason"], "[REDACTED_NOTE]")
        self.assertEqual(redacted["dom_items"][0]["text"], "Ward A Early 07:30-15:30")


if __name__ == "__main__":
    unittest.main()
