import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from loopctl.config import LoopConfig
from loopctl.models import (
    AuthRequiredError,
    DutyRequestKind,
    LeaveStatus,
    SwapStatus,
    TransportError,
)
from loopctl.transport.base import LoopTransport, MockLoopTransport
from loopctl.transport.playwright_driver import PlaywrightLoopTransport


def _make_config(tmpdir: str, *, transport_mode: str = "mock", tenant: str = "DEMO_TENANT") -> LoopConfig:
    base = Path(tmpdir)
    return LoopConfig(
        base_url="https://web.loop.allocate-cloud.co.uk",
        tenant=tenant,
        data_dir=base / "data",
        profile_dir=base / "browser-profile",
        selectors_path=None,
        transport_mode=transport_mode,
    )


class TestMockLoopTransport(unittest.TestCase):
    def test_implements_protocol_and_returns_deterministic_fixtures(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            transport = MockLoopTransport(_make_config(tmpdir))
            self.assertIsInstance(transport, LoopTransport)

            auth = transport.check_auth()
            self.assertTrue(auth["authenticated"])
            self.assertEqual(auth["tenant"], "DEMO_TENANT")

            shifts = transport.fetch_roster()
            self.assertGreaterEqual(len(shifts), 3)
            self.assertTrue(all(s.ward == "Ward A" for s in shifts))
            titles = {s.title for s in shifts}
            self.assertTrue({"Early", "Late", "Night"}.issubset(titles))

            balances = transport.fetch_leave_balance()
            self.assertGreaterEqual(len(balances), 1)

            leave_reqs = transport.fetch_leave_requests()
            self.assertGreaterEqual(len(leave_reqs), 1)

            duty_reqs = transport.fetch_duty_requests()
            self.assertGreaterEqual(len(duty_reqs), 1)

            bank_shifts = transport.fetch_bank_shifts()
            self.assertGreaterEqual(len(bank_shifts), 1)

            swaps = transport.fetch_shift_swaps()
            self.assertGreaterEqual(len(swaps), 1)

            notices = transport.fetch_notices()
            self.assertGreaterEqual(len(notices), 1)

    def test_mutations_update_mock_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            transport = MockLoopTransport(_make_config(tmpdir))

            created_leave = transport.submit_leave_request("2026-08-01", "2026-08-03", notes="Holiday")
            self.assertEqual(created_leave.status, LeaveStatus.PENDING)
            self.assertTrue(any(r.leave_id == created_leave.leave_id for r in transport.fetch_leave_requests()))

            cancelled = transport.cancel_leave_request(created_leave.leave_id)
            self.assertEqual(cancelled["status"], LeaveStatus.CANCELLED.value)

            created_duty = transport.submit_duty_request(
                DutyRequestKind.PREFERRED_SHIFT, "2026-08-10", "2026-08-10", preference="Early"
            )
            self.assertTrue(any(d.request_id == created_duty.request_id for d in transport.fetch_duty_requests()))

            bank_id = transport.fetch_bank_shifts()[0].bank_shift_id
            booked = transport.book_bank_shift(bank_id)
            self.assertTrue(booked["booked"])

            swap = transport.request_shift_swap("SH-001", "PEER-SH-001", notes="Swap please")
            self.assertEqual(swap.status, SwapStatus.OPEN)

            responded = transport.respond_shift_swap(swap.swap_id, "accept")
            self.assertEqual(responded.status, SwapStatus.ACCEPTED)

    def test_simulate_auth_expired_raises_and_login_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            transport = MockLoopTransport(_make_config(tmpdir), simulate_auth_expired=True)
            self.assertFalse(transport.check_auth()["authenticated"])

            with self.assertRaises(AuthRequiredError):
                transport.fetch_roster()
            with self.assertRaises(AuthRequiredError):
                transport.inspect_pages()

            login_res = transport.login()
            self.assertTrue(login_res["authenticated"])
            self.assertGreaterEqual(len(transport.fetch_roster()), 3)

            logout_res = transport.logout()
            self.assertFalse(logout_res["authenticated"])
            with self.assertRaises(AuthRequiredError):
                transport.fetch_notices()

    def test_inspect_pages_writes_redacted_snapshots(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            transport = MockLoopTransport(_make_config(tmpdir))
            out_dir = Path(tmpdir) / "inspect_out"
            result = transport.inspect_pages(pages=["roster"], out_dir=out_dir)
            self.assertIn("roster", result["pages"])
            snapshot_file = out_dir / "roster.json"
            self.assertTrue(snapshot_file.is_file())
            content = snapshot_file.read_text(encoding="utf-8")
            self.assertIn("[REDACTED_NOTE]", content)
            self.assertIn("[REDACTED_TENANT]", content)


class TestPlaywrightLoopTransport(unittest.TestCase):
    def test_playwright_is_not_imported_at_module_load(self) -> None:
        self.assertNotIn("playwright", sys.modules)

    def test_missing_playwright_raises_transport_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            driver = PlaywrightLoopTransport(_make_config(tmpdir, transport_mode="playwright"))
            with patch.object(driver, "_import_sync_playwright", side_effect=TransportError("Playwright not installed")):
                with self.assertRaises(TransportError):
                    driver.check_auth()

    def test_login_uses_headed_context_and_closes_in_finally(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = _make_config(tmpdir, transport_mode="playwright")
            driver = PlaywrightLoopTransport(cfg)

            mock_page = MagicMock()
            mock_page.url = cfg.page_url("Roster/AnnualLeave")
            mock_context = MagicMock()
            mock_context.pages = [mock_page]
            mock_pw = MagicMock()
            mock_pw.chromium.launch_persistent_context.return_value = mock_context
            mock_cm = MagicMock()
            mock_cm.__enter__.return_value = mock_pw
            mock_cm.__exit__.return_value = False

            with patch.object(driver, "_import_sync_playwright", return_value=lambda: mock_cm):
                res = driver.login()

            self.assertTrue(res["authenticated"])
            mock_pw.chromium.launch_persistent_context.assert_called_once()
            _, kwargs = mock_pw.chromium.launch_persistent_context.call_args
            self.assertFalse(kwargs["headless"])
            mock_page.goto.assert_called_once_with(cfg.page_url("Roster/AnnualLeave"), wait_until="domcontentloaded")
            mock_context.close.assert_called_once()

    def test_login_redirect_raises_auth_required_and_closes_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = _make_config(tmpdir, transport_mode="playwright")
            driver = PlaywrightLoopTransport(cfg)

            mock_page = MagicMock()
            mock_page.url = "https://web.loop.allocate-cloud.co.uk/Account/Login"
            mock_context = MagicMock()
            mock_context.pages = [mock_page]
            mock_pw = MagicMock()
            mock_pw.chromium.launch_persistent_context.return_value = mock_context
            mock_cm = MagicMock()
            mock_cm.__enter__.return_value = mock_pw
            mock_cm.__exit__.return_value = False

            with patch.object(driver, "_import_sync_playwright", return_value=lambda: mock_cm):
                with self.assertRaises(AuthRequiredError):
                    driver.fetch_roster()

            _, kwargs = mock_pw.chromium.launch_persistent_context.call_args
            self.assertTrue(kwargs["headless"])
            mock_context.close.assert_called_once()

    def test_inspect_pages_redacts_before_saving(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = _make_config(tmpdir, transport_mode="playwright", tenant="ACME_TRUST")
            driver = PlaywrightLoopTransport(cfg)
            out_dir = Path(tmpdir) / "inspect_out"

            mock_page = MagicMock()
            mock_page.url = cfg.page_url("Roster/Roster")
            mock_page.title.return_value = "Roster - ACME_TRUST"
            mock_page.evaluate.return_value = [
                {"tag": "div", "role": "row", "text": "Contact nurse@example.org", "notes": "Private note"}
            ]
            mock_context = MagicMock()
            mock_context.pages = [mock_page]
            mock_pw = MagicMock()
            mock_pw.chromium.launch_persistent_context.return_value = mock_context
            mock_cm = MagicMock()
            mock_cm.__enter__.return_value = mock_pw
            mock_cm.__exit__.return_value = False

            with patch.object(driver, "_import_sync_playwright", return_value=lambda: mock_cm):
                result = driver.inspect_pages(pages=["roster"], out_dir=out_dir)

            self.assertIn("roster", result["pages"])
            saved = json.loads((out_dir / "roster.json").read_text(encoding="utf-8"))
            serialized = json.dumps(saved)
            self.assertNotIn("ACME_TRUST", serialized)
            self.assertNotIn("nurse@example.org", serialized)
            self.assertNotIn("Private note", serialized)
            mock_context.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
