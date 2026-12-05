import json
import tempfile
import unittest
from pathlib import Path

from loopctl.config import LoopConfig, load_config
from loopctl.models import (
    ConfigRequiredError,
    DiffKind,
    DraftActionType,
    DraftStatus,
    DutyRequestKind,
    LeaveStatus,
    LoopError,
    Shift,
    SwapStatus,
)


class TestModelsAndConfig(unittest.TestCase):
    def test_error_hierarchy_and_to_dict(self) -> None:
        err = ConfigRequiredError("Tenant missing", hint="Set LOOP_TENANT")
        self.assertIsInstance(err, LoopError)
        self.assertEqual(err.error_code, "CONFIG_REQUIRED")
        self.assertEqual(
            err.to_dict(),
            {
                "ok": False,
                "error_code": "CONFIG_REQUIRED",
                "message": "Tenant missing",
                "hint": "Set LOOP_TENANT",
            },
        )

    def test_enums_and_frozen_dataclass_to_dict(self) -> None:
        self.assertEqual(DiffKind.ADDED.value, "ADDED")
        self.assertEqual(LeaveStatus.BOOKED.value, "BOOKED")
        self.assertEqual(DutyRequestKind.UNAVAILABILITY.value, "UNAVAILABILITY")
        self.assertEqual(SwapStatus.OPEN.value, "OPEN")
        self.assertEqual(DraftActionType.LEAVE_REQUEST.value, "LEAVE_REQUEST")
        self.assertEqual(DraftStatus.PENDING_APPROVAL.value, "PENDING_APPROVAL")

        shift = Shift(
            shift_id="SH-1",
            date="2026-07-01",
            start_time="07:30",
            end_time="20:00",
            title="Long Day",
            location="Ward A",
            ward="Ward A",
            role="RN",
            hours=12.5,
        )
        with self.assertRaises(AttributeError):
            shift.title = "Night"  # type: ignore[misc]
        self.assertEqual(shift.to_dict()["shift_id"], "SH-1")
        self.assertEqual(shift.to_dict()["hours"], 12.5)

    def test_load_config_defaults(self) -> None:
        cfg = load_config(env={})
        self.assertIsInstance(cfg, LoopConfig)
        self.assertEqual(cfg.base_url, "https://web.loop.allocate-cloud.co.uk")
        self.assertEqual(cfg.tenant, "")
        self.assertEqual(cfg.data_dir, Path("./data"))
        self.assertEqual(cfg.profile_dir, Path("./data/browser-profile"))
        self.assertIsNone(cfg.selectors_path)
        self.assertEqual(cfg.transport_mode, "playwright")

    def test_load_config_from_json_and_env_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "config.json").write_text(
                json.dumps(
                    {
                        "tenant": "EXAMPLE_TENANT",
                        "transport_mode": "mock",
                        "base_url": "https://example.invalid",
                    }
                ),
                encoding="utf-8",
            )
            cfg = load_config(
                env={
                    "LOOP_DATA_DIR": str(data_dir),
                    "LOOP_TENANT": "DEMO_TENANT",
                }
            )
            self.assertEqual(cfg.tenant, "DEMO_TENANT")
            self.assertEqual(cfg.transport_mode, "mock")
            self.assertEqual(cfg.base_url, "https://example.invalid")
            self.assertEqual(cfg.profile_dir, data_dir / "browser-profile")

    def test_load_config_rejects_invalid_transport(self) -> None:
        with self.assertRaises(ConfigRequiredError):
            load_config(env={"LOOP_TRANSPORT": "invalid"})

    def test_page_url_requires_tenant(self) -> None:
        cfg = load_config(env={})
        with self.assertRaises(ConfigRequiredError):
            cfg.page_url("Roster/AnnualLeave")

        cfg_ok = load_config(env={"LOOP_TENANT": "DEMO_TENANT"})
        self.assertEqual(
            cfg_ok.page_url("/Roster/AnnualLeave"),
            "https://web.loop.allocate-cloud.co.uk/EmployeeOnlineHealth/DEMO_TENANT/Roster/AnnualLeave",
        )


if __name__ == "__main__":
    unittest.main()
