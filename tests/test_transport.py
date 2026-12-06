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
            mock_page.url = cfg.page_url("roster")
            mock_page.evaluate.return_value = {
                "hasLoginForm": False,
                "hasLoggedInMarker": True,
                "bodyLen": 120,
                "hasLoopStorage": True,
            }
            mock_context = MagicMock()
            mock_context.pages = [mock_page]
            mock_pw = MagicMock()
            mock_pw.chromium.launch_persistent_context.return_value = mock_context
            mock_cm = MagicMock()
            mock_cm.__enter__.return_value = mock_pw
            mock_cm.__exit__.return_value = False

            with patch.object(driver, "_import_sync_playwright", return_value=lambda: mock_cm):
                res = driver.login(timeout_seconds=5, channel="chrome")

            self.assertTrue(res["authenticated"])
            self.assertEqual(res["portal_mode"], cfg.portal_mode)
            mock_pw.chromium.launch_persistent_context.assert_called_once()
            _, kwargs = mock_pw.chromium.launch_persistent_context.call_args
            self.assertFalse(kwargs["headless"])
            self.assertEqual(kwargs["channel"], "chrome")
            mock_page.goto.assert_called_once_with(
                cfg.page_url(driver.routes.get("auth_entry", "")),
                wait_until="domcontentloaded",
            )
            mock_context.close.assert_called_once()

    def test_empty_page_does_not_falsely_pass_check_auth_or_login(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = _make_config(tmpdir, transport_mode="playwright")
            driver = PlaywrightLoopTransport(cfg)

            mock_page = MagicMock()
            mock_page.url = cfg.page_url("")
            mock_page.evaluate.return_value = {
                "hasLoginForm": False,
                "hasLoggedInMarker": False,
                "bodyLen": 0,
                "hasLoopStorage": False,
            }
            mock_context = MagicMock()
            mock_context.pages = [mock_page]
            mock_pw = MagicMock()
            mock_pw.chromium.launch_persistent_context.return_value = mock_context
            mock_cm = MagicMock()
            mock_cm.__enter__.return_value = mock_pw
            mock_cm.__exit__.return_value = False

            with patch.object(driver, "_import_sync_playwright", return_value=lambda: mock_cm):
                res = driver.check_auth()
            self.assertFalse(res["authenticated"])

    def test_spa_hydration_race_resolves_after_sso_redirect(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = _make_config(tmpdir, transport_mode="playwright")
            driver = PlaywrightLoopTransport(cfg)

            mock_page = MagicMock()
            urls = [
                cfg.page_url(""),
                cfg.page_url("login"),
                "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
                cfg.page_url("roster"),
                cfg.page_url("roster"),
            ]
            evals = [
                {"hasLoginForm": False, "hasLoggedInMarker": False, "bodyLen": 0, "hasLoopStorage": False},
                {"hasLoginForm": True, "hasLoggedInMarker": False, "bodyLen": 50, "hasLoopStorage": False},
                {"hasLoginForm": False, "hasLoggedInMarker": True, "bodyLen": 200, "hasLoopStorage": True},
                {"hasLoginForm": False, "hasLoggedInMarker": True, "bodyLen": 200, "hasLoopStorage": True},
            ]
            url_iter = iter(urls)
            type(mock_page).url = property(lambda _self: next(url_iter, cfg.page_url("roster")))
            mock_page.evaluate.side_effect = evals

            mock_context = MagicMock()
            mock_context.pages = [mock_page]
            mock_pw = MagicMock()
            mock_pw.chromium.launch_persistent_context.return_value = mock_context
            mock_cm = MagicMock()
            mock_cm.__enter__.return_value = mock_pw
            mock_cm.__exit__.return_value = False

            with patch.object(driver, "_import_sync_playwright", return_value=lambda: mock_cm), \
                 patch("loopctl.transport.playwright_driver.time.sleep"):
                res = driver.login(timeout_seconds=10)
            self.assertTrue(res["authenticated"])

    def test_manual_window_close_fallback_success_and_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = _make_config(tmpdir, transport_mode="playwright")
            driver = PlaywrightLoopTransport(cfg)

            mock_page = MagicMock()
            mock_page.url = cfg.page_url("login")
            mock_context = MagicMock()
            mock_context.pages = []  # Simulates user closing all pages/window
            mock_pw = MagicMock()
            mock_pw.chromium.launch_persistent_context.return_value = mock_context
            mock_cm = MagicMock()
            mock_cm.__enter__.return_value = mock_pw
            mock_cm.__exit__.return_value = False

            with patch.object(driver, "_import_sync_playwright", return_value=lambda: mock_cm):
                with patch.object(driver, "check_auth", return_value={"authenticated": True, "tenant": cfg.tenant}):
                    res = driver.login(timeout_seconds=5)
                    self.assertTrue(res["authenticated"])
                    self.assertTrue(res.get("closed_by_user"))

                with patch.object(driver, "check_auth", return_value={"authenticated": False, "tenant": cfg.tenant}):
                    with self.assertRaises(AuthRequiredError):
                        driver.login(timeout_seconds=5)

    def test_login_timeout_raises_auth_required(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = _make_config(tmpdir, transport_mode="playwright")
            driver = PlaywrightLoopTransport(cfg)

            mock_page = MagicMock()
            mock_page.url = cfg.page_url("login")
            mock_context = MagicMock()
            mock_context.pages = [mock_page]
            mock_pw = MagicMock()
            mock_pw.chromium.launch_persistent_context.return_value = mock_context
            mock_cm = MagicMock()
            mock_cm.__enter__.return_value = mock_pw
            mock_cm.__exit__.return_value = False

            with patch.object(driver, "_import_sync_playwright", return_value=lambda: mock_cm), \
                 patch("loopctl.transport.playwright_driver.time.monotonic", side_effect=[0.0, 0.1, 2.0]), \
                 patch("loopctl.transport.playwright_driver.time.sleep"):
                with self.assertRaises(AuthRequiredError):
                    driver.login(timeout_seconds=1)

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
