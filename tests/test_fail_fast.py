"""TDD tests for fail-fast error handling, timeouts, and roster next."""

from __future__ import annotations

import io
import json
import signal
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

from loopctl.cli import main
from loopctl.config import LoopConfig, load_config
from loopctl.models import (
    ConfigRequiredError,
    LoopError,
    NoRosterDataError,
    ScrapeEmptyError,
    Shift,
    TransportError,
    TransportTimeoutError,
)
from loopctl.service import LoopService
from loopctl.store import LoopStore
from loopctl.transport.playwright_driver import PlaywrightLoopTransport


class FailFastModelsTests(unittest.TestCase):
    def test_error_subclasses_and_codes(self) -> None:
        self.assertTrue(issubclass(ScrapeEmptyError, LoopError))
        self.assertTrue(issubclass(NoRosterDataError, LoopError))
        self.assertTrue(issubclass(TransportTimeoutError, LoopError))

        self.assertEqual(ScrapeEmptyError().error_code, "SCRAPE_EMPTY")
        self.assertEqual(NoRosterDataError().error_code, "NO_ROSTER_DATA")
        self.assertEqual(TransportTimeoutError().error_code, "TRANSPORT_TIMEOUT")


class FailFastConfigTests(unittest.TestCase):
    def test_command_timeout_default_env_and_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config({"LOOP_DATA_DIR": tmp})
            self.assertEqual(cfg.command_timeout, 90)

            Path(tmp, "config.json").write_text(json.dumps({"command_timeout": 45}), encoding="utf-8")
            cfg_json = load_config({"LOOP_DATA_DIR": tmp})
            self.assertEqual(cfg_json.command_timeout, 45)

            cfg_env = load_config({"LOOP_DATA_DIR": tmp, "LOOP_COMMAND_TIMEOUT": "120"})
            self.assertEqual(cfg_env.command_timeout, 120)

    def test_command_timeout_invalid_raises_config_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for bad in ("0", "-5", "abc"):
                with self.assertRaises(ConfigRequiredError):
                    load_config({"LOOP_DATA_DIR": tmp, "LOOP_COMMAND_TIMEOUT": bad})


class FailFastPlaywrightTests(unittest.TestCase):
    def _make_transport(self, tmp: str) -> PlaywrightLoopTransport:
        cfg = LoopConfig(
            base_url="https://web.loop.allocate-cloud.co.uk",
            tenant="",
            data_dir=Path(tmp),
            profile_dir=Path(tmp) / "profile",
            selectors_path=None,
            transport_mode="playwright",
        )
        return PlaywrightLoopTransport(cfg)

    def test_with_context_sets_timeouts_and_maps_playwright_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            transport = self._make_transport(tmp)
            mock_page = MagicMock()
            mock_ctx = MagicMock()
            mock_ctx.pages = [mock_page]
            mock_pw = MagicMock()
            mock_pw.chromium.launch_persistent_context.return_value = mock_ctx
            mock_sync_pw = MagicMock()
            mock_sync_pw.return_value.__enter__.return_value = mock_pw

            class FakeTimeoutError(Exception):
                pass

            class FakePlaywrightError(Exception):
                pass

            with (
                patch.object(transport, "_import_sync_playwright", return_value=mock_sync_pw),
                patch("loopctl.transport.playwright_driver._playwright_error_types", return_value=(FakeTimeoutError, FakePlaywrightError)),
            ):
                transport._with_context(headless=True, callback=lambda _c, _p: "ok")
                mock_page.set_default_navigation_timeout.assert_called_with(30_000)
                mock_page.set_default_timeout.assert_called_with(30_000)

                with self.assertRaises(TransportTimeoutError):
                    transport._with_context(
                        headless=True,
                        callback=lambda _c, _p: (_ for _ in ()).throw(FakeTimeoutError("timed out")),
                    )

                with self.assertRaises(TransportError) as ctx_err:
                    transport._with_context(
                        headless=True,
                        callback=lambda _c, _p: (_ for _ in ()).throw(FakePlaywrightError("boom\nTraceback...")),
                    )
                self.assertNotIn("Traceback", str(ctx_err.exception))

    def test_fetch_roster_empty_raises_scrape_empty_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            transport = self._make_transport(tmp)

            def fake_with_context(*, headless: bool, channel: str | None = None, callback):
                return callback(MagicMock(), MagicMock())

            with (
                patch.object(transport, "_with_context", side_effect=fake_with_context),
                patch.object(transport, "_goto_authenticated"),
                patch.object(transport, "_extract_rows", return_value=[]),
            ):
                with self.assertRaises(ScrapeEmptyError) as err_ctx:
                    transport.fetch_roster()
                self.assertIn("loopctl inspect", err_ctx.exception.hint)
                self.assertIn("do not debug loopctl source", err_ctx.exception.hint)


class FailFastServiceTests(unittest.TestCase):
    def test_sync_preserves_existing_shifts_on_scrape_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = LoopConfig(
                base_url="https://web.loop.allocate-cloud.co.uk",
                tenant="",
                data_dir=Path(tmp),
                profile_dir=Path(tmp) / "profile",
                selectors_path=None,
                transport_mode="mock",
            )
            store = LoopStore(Path(tmp) / "loopctl.db")
            existing = [
                Shift(shift_id="SH-1", date="2026-12-10", start_time="08:00", end_time="16:00", title="Day")
            ]
            store.replace_shifts(existing)
            transport = MagicMock()
            transport.fetch_roster.side_effect = ScrapeEmptyError("empty")
            svc = LoopService(config=cfg, store=store, transport=transport)
            try:
                with self.assertRaises(ScrapeEmptyError):
                    svc.sync(scope="roster")
                self.assertEqual([s.shift_id for s in store.list_shifts()], ["SH-1"])
            finally:
                svc.close()

    def test_roster_next_returns_earliest_upcoming_and_last_synced_at(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = LoopConfig(
                base_url="https://web.loop.allocate-cloud.co.uk",
                tenant="",
                data_dir=Path(tmp),
                profile_dir=Path(tmp) / "profile",
                selectors_path=None,
                transport_mode="mock",
            )
            store = LoopStore(Path(tmp) / "loopctl.db")
            store.replace_shifts([
                Shift(shift_id="PAST", date="2026-12-01", start_time="08:00", end_time="16:00", title="Past"),
                Shift(shift_id="LATE", date="2026-12-07", start_time="14:00", end_time="22:00", title="Late"),
                Shift(shift_id="EARLY", date="2026-12-07", start_time="07:00", end_time="15:00", title="Early"),
            ])
            store.record_audit("SYNC", "user", {"scope": "roster", "counts": {"shifts": 3}, "diffs": []})
            store.record_audit("SYNC", "user", {"scope": "leave", "counts": {"leave_balances": 1}, "diffs": []})
            svc = LoopService(config=cfg, store=store, transport=MagicMock())
            try:
                res = svc.roster_next(today=date(2026, 12, 6))
                self.assertEqual(res["shift"]["shift_id"], "EARLY")
                self.assertIsNotNone(res["last_synced_at"])
            finally:
                svc.close()

    def test_roster_next_raises_no_roster_data_when_empty(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = LoopConfig(
                base_url="https://web.loop.allocate-cloud.co.uk",
                tenant="",
                data_dir=Path(tmp),
                profile_dir=Path(tmp) / "profile",
                selectors_path=None,
                transport_mode="mock",
            )
            store = LoopStore(Path(tmp) / "loopctl.db")
            svc = LoopService(config=cfg, store=store, transport=MagicMock())
            try:
                with self.assertRaises(NoRosterDataError) as err_ctx:
                    svc.roster_next(today=date(2026, 12, 6))
                self.assertIn("loopctl sync --scope roster --json", err_ctx.exception.hint)
            finally:
                svc.close()


class FailFastCLITests(unittest.TestCase):
    def test_cli_roster_next_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.dict("os.environ", {"LOOP_DATA_DIR": tmp, "LOOP_TRANSPORT": "mock"}, clear=False):
                with LoopService() as svc:
                    svc.store.replace_shifts([
                        Shift(shift_id="SH-NEXT", date="2099-01-01", start_time="08:00", end_time="16:00", title="Next")
                    ])
                buf = io.StringIO()
                with redirect_stdout(buf):
                    code = main(["roster", "next", "--json"])
                self.assertEqual(code, 0)
                payload = json.loads(buf.getvalue())
                self.assertTrue(payload["ok"])
                self.assertEqual(payload["data"]["shift"]["shift_id"], "SH-NEXT")

    def test_cli_catch_all_internal_error(self) -> None:
        buf = io.StringIO()
        with (
            patch("loopctl.cli._dispatch", side_effect=RuntimeError("unexpected boom")),
            redirect_stdout(buf),
        ):
            code = main(["auth", "status", "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["ok"], False)
        self.assertEqual(payload["error_code"], "INTERNAL_ERROR")
        self.assertEqual(payload["message"], "unexpected boom")
        self.assertEqual(payload["hint"], "Report this error to the user.")

    @unittest.skipUnless(hasattr(signal, "SIGALRM"), "SIGALRM required")
    def test_cli_sigalrm_timeout_emits_transport_timeout(self) -> None:
        def slow_dispatch(_args, _svc):
            signal.raise_signal(signal.SIGALRM)
            return {}

        buf = io.StringIO()
        with (
            patch("loopctl.cli._dispatch", side_effect=slow_dispatch),
            redirect_stdout(buf),
        ):
            code = main(["auth", "status", "--json"])
        self.assertEqual(code, 1)
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["error_code"], "TRANSPORT_TIMEOUT")


if __name__ == "__main__":
    unittest.main()
