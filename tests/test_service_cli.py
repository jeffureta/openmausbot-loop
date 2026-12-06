"""Tests for LoopService façade and loopctl CLI."""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from loopctl.cli import main as cli_main
from loopctl.config import LoopConfig
from loopctl.models import (
    AuthRequiredError,
    DraftStatus,
    GuardrailViolationError,
    LoopError,
)
from loopctl.service import LoopService
from loopctl.store import LoopStore
from loopctl.transport.base import MockLoopTransport


def _make_test_service(tmp_dir: Path, *, auth_expired: bool = False) -> LoopService:
    config = LoopConfig(
        base_url="https://web.loop.allocate-cloud.co.uk",
        tenant="DEMO_TENANT",
        data_dir=tmp_dir,
        profile_dir=tmp_dir / "browser-profile",
        selectors_path=None,
        transport_mode="mock",
    )
    store = LoopStore(tmp_dir / "loop.db")
    transport = MockLoopTransport(config, simulate_auth_expired=auth_expired)
    return LoopService(config=config, store=store, transport=transport)


class TestLoopService(unittest.TestCase):
    def test_sync_and_roster_queries_and_ics_export(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            with _make_test_service(tmp_path) as svc:
                sync_res = svc.sync("all")
                self.assertEqual(sync_res["scope"], "all")
                self.assertGreaterEqual(sync_res["counts"]["shifts"], 3)

                shifts = svc.roster_list()
                self.assertEqual(len(shifts), 3)
                sh1 = svc.roster_show("SH-001")
                self.assertEqual(sh1["title"], "Early")

                out_ics = tmp_path / "roster.ics"
                exported = svc.roster_export_ics(out_ics)
                self.assertEqual(exported["format"], "ics")
                self.assertTrue(out_ics.exists())
                self.assertIn("BEGIN:VCALENDAR", out_ics.read_text(encoding="utf-8"))

                diffs = svc.roster_diff()
                self.assertEqual(len(diffs), 3)

    def test_draft_first_lifecycle_approve_and_execute(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with _make_test_service(Path(tmp)) as svc:
                draft = svc.draft_leave_request("2026-08-01", "2026-08-03", notes="Summer")
                self.assertEqual(draft["draft_id"], "A-001")
                self.assertEqual(draft["status"], DraftStatus.PENDING_APPROVAL.value)

                # Cannot execute before approval
                with self.assertRaises(GuardrailViolationError):
                    svc.drafts_execute("A-001")

                approved = svc.drafts_approve("A-001")
                self.assertEqual(approved["status"], DraftStatus.APPROVED.value)

                executed = svc.drafts_execute("A-001")
                self.assertEqual(executed["status"], DraftStatus.EXECUTED.value)
                self.assertIsNotNone(executed["execution_result"])

                audit = svc.audit_list(limit=10)
                event_types = [a["event_type"] for a in audit]
                self.assertIn("DRAFT_CREATED", event_types)
                self.assertIn("DRAFT_APPROVED", event_types)
                self.assertIn("DRAFT_EXECUTED", event_types)

    def test_draft_reject_blocks_execution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with _make_test_service(Path(tmp)) as svc:
                draft = svc.draft_bank_book("BK-001")
                rejected = svc.drafts_reject(draft["draft_id"], reason="No longer needed")
                self.assertEqual(rejected["status"], DraftStatus.REJECTED.value)
                with self.assertRaises(GuardrailViolationError):
                    svc.drafts_execute(draft["draft_id"])

    def test_auth_required_error_propagates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with _make_test_service(Path(tmp), auth_expired=True) as svc:
                with self.assertRaises(AuthRequiredError):
                    svc.sync("roster")


class TestLoopCLI(unittest.TestCase):
    def _run_cli(self, argv: list[str], data_dir: Path) -> tuple[int, dict]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        old_env = os.environ.copy()
        try:
            os.environ["LOOP_TENANT"] = "DEMO_TENANT"
            os.environ["LOOP_TRANSPORT"] = "mock"
            os.environ["LOOP_DATA_DIR"] = str(data_dir)
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = cli_main(argv)
        finally:
            os.environ.clear()
            os.environ.update(old_env)
        payload = json.loads(stdout.getvalue())
        return code, payload

    def test_cli_end_to_end_json_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)

            code, res = self._run_cli(["auth", "status", "--json"], data_dir)
            self.assertEqual(code, 0)
            self.assertTrue(res["ok"])
            self.assertTrue(res["data"]["authenticated"])

            code, res = self._run_cli(
                ["auth", "login", "--timeout", "120", "--channel", "chrome", "--json"],
                data_dir,
            )
            self.assertEqual(code, 0)
            self.assertTrue(res["ok"])
            self.assertTrue(res["data"]["authenticated"])

            code, res = self._run_cli(["auth", "logout", "--json"], data_dir)
            self.assertEqual(code, 0)
            self.assertTrue(res["ok"])
            self.assertFalse(res["data"]["authenticated"])

            code, res = self._run_cli(["sync", "--scope", "all", "--json"], data_dir)
            self.assertEqual(code, 0)
            self.assertTrue(res["ok"])

            code, res = self._run_cli(["roster", "list", "--json"], data_dir)
            self.assertEqual(code, 0)
            self.assertEqual(len(res["data"]), 3)

            code, res = self._run_cli(["roster", "export", "--format", "ics", "--json"], data_dir)
            self.assertEqual(code, 0)
            self.assertIn("BEGIN:VCALENDAR", res["data"]["ics"])

            code, res = self._run_cli(["leave", "balance", "--json"], data_dir)
            self.assertEqual(code, 0)
            self.assertEqual(len(res["data"]), 1)

            code, res = self._run_cli(
                ["leave", "draft-request", "--start", "2026-08-10", "--end", "2026-08-12", "--json"],
                data_dir,
            )
            self.assertEqual(code, 0)
            draft_id = res["data"]["draft_id"]

            # Execute before approve returns non-zero JSON error envelope
            code, err = self._run_cli(["drafts", "execute", draft_id, "--json"], data_dir)
            self.assertNotEqual(code, 0)
            self.assertFalse(err["ok"])
            self.assertEqual(err["error_code"], "GUARDRAIL_VIOLATION")

            code, res = self._run_cli(["drafts", "approve", draft_id, "--json"], data_dir)
            self.assertEqual(code, 0)
            code, res = self._run_cli(["drafts", "execute", draft_id, "--json"], data_dir)
            self.assertEqual(code, 0)
            self.assertEqual(res["data"]["status"], "EXECUTED")

            code, res = self._run_cli(["briefing", "morning", "--json"], data_dir)
            self.assertEqual(code, 0)
            self.assertEqual(res["data"]["kind"], "morning")

            code, res = self._run_cli(["briefing", "watch", "--json"], data_dir)
            self.assertEqual(code, 0)
            self.assertTrue(res["data"]["has_changes"])

            code, res = self._run_cli(
                ["inspect", "--pages", "roster", "--out", str(data_dir / "inspect_out"), "--json"],
                data_dir,
            )
            self.assertEqual(code, 0)
            self.assertIn("roster", res["data"]["pages"])


if __name__ == "__main__":
    unittest.main()
