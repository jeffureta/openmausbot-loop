import json
import tempfile
import unittest
from pathlib import Path

from loopctl.config import LoopConfig, VALID_PORTAL_MODES, load_config
from loopctl.transport.selectors import (
    DEFAULT_ROUTES,
    DEFAULT_SELECTORS,
    EOH_ROUTES,
    LOOP_SPA_ROUTES,
    load_selectors,
)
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
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(env={"LOOP_DATA_DIR": tmp})
            self.assertIsInstance(cfg, LoopConfig)
            self.assertEqual(cfg.base_url, "https://web.loop.allocate-cloud.co.uk")
            self.assertEqual(cfg.tenant, "")
            self.assertEqual(cfg.data_dir, Path(tmp))
            self.assertEqual(cfg.profile_dir, Path(tmp) / "chrome-profile")
            self.assertIsNone(cfg.selectors_path)
            self.assertEqual(cfg.transport_mode, "playwright")
            self.assertEqual(cfg.portal_mode, "loop")
            self.assertEqual(cfg.browser_channel, "chrome")
            self.assertIsNone(cfg.chrome_path)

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
            self.assertEqual(cfg.profile_dir, data_dir / "chrome-profile")

    def test_load_config_rejects_invalid_transport(self) -> None:
        with self.assertRaises(ConfigRequiredError):
            load_config(env={"LOOP_TRANSPORT": "invalid"})

    def test_page_url_requires_tenant(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(env={"LOOP_DATA_DIR": tmp, "LOOP_PORTAL_MODE": "eoh"})
            with self.assertRaises(ConfigRequiredError):
                cfg.page_url("Roster/AnnualLeave")

            cfg_ok = load_config(
                env={
                    "LOOP_DATA_DIR": tmp,
                    "LOOP_PORTAL_MODE": "eoh",
                    "LOOP_TENANT": "DEMO_TENANT",
                }
            )
            self.assertEqual(
                cfg_ok.page_url("/Roster/AnnualLeave"),
                "https://web.loop.allocate-cloud.co.uk/EmployeeOnlineHealth/DEMO_TENANT/Roster/AnnualLeave",
            )

    def test_portal_mode_and_browser_channel_config(self) -> None:
        self.assertEqual(VALID_PORTAL_MODES, frozenset({"loop", "eoh"}))
        with tempfile.TemporaryDirectory() as tmp:
            cfg_default = load_config(env={"LOOP_DATA_DIR": tmp})
            self.assertEqual(cfg_default.portal_mode, "loop")
            self.assertEqual(cfg_default.browser_channel, "chrome")

            cfg_inferred = load_config(
                env={
                    "LOOP_DATA_DIR": tmp,
                    "LOOP_BASE_URL": "https://example.employeeonlinehealth.co.uk",
                }
            )
            self.assertEqual(cfg_inferred.portal_mode, "eoh")

            cfg_explicit = load_config(
                env={
                    "LOOP_DATA_DIR": tmp,
                    "LOOP_PORTAL_MODE": "EOH",
                    "LOOP_BROWSER_CHANNEL": "chrome",
                }
            )
            self.assertEqual(cfg_explicit.portal_mode, "eoh")
            self.assertEqual(cfg_explicit.browser_channel, "chrome")

            cfg_empty_channel = load_config(
                env={
                    "LOOP_DATA_DIR": tmp,
                    "LOOP_BROWSER_CHANNEL": "   ",
                }
            )
            self.assertEqual(cfg_empty_channel.browser_channel, "chrome")

            with self.assertRaises(ConfigRequiredError):
                load_config(env={"LOOP_DATA_DIR": tmp, "LOOP_PORTAL_MODE": "unknown"})

    def test_chrome_path_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "config.json").write_text(
                json.dumps({"chrome_path": "/custom/from/json/chrome"}),
                encoding="utf-8",
            )
            cfg_json = load_config(env={"LOOP_DATA_DIR": str(data_dir)})
            self.assertEqual(cfg_json.chrome_path, Path("/custom/from/json/chrome"))

            cfg_env = load_config(
                env={
                    "LOOP_DATA_DIR": str(data_dir),
                    "LOOP_CHROME_PATH": "/custom/from/env/chrome",
                }
            )
            self.assertEqual(cfg_env.chrome_path, Path("/custom/from/env/chrome"))

    def test_page_url_loop_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_config(env={"LOOP_DATA_DIR": tmp, "LOOP_PORTAL_MODE": "loop"})
            self.assertEqual(
                cfg.page_url(""),
                "https://web.loop.allocate-cloud.co.uk/loop",
            )
            self.assertEqual(
                cfg.page_url("loop"),
                "https://web.loop.allocate-cloud.co.uk/loop",
            )
            self.assertEqual(
                cfg.page_url("roster"),
                "https://web.loop.allocate-cloud.co.uk/loop/roster",
            )
            self.assertEqual(
                cfg.page_url("/roster"),
                "https://web.loop.allocate-cloud.co.uk/loop/roster",
            )

    def test_selectors_routes_and_auth_markers(self) -> None:
        self.assertEqual(
            LOOP_SPA_ROUTES,
            {
                "auth_entry": "",
                "roster": "roster",
                "annual_leave": "leave",
                "requests": "requests",
                "bank": "bank",
                "swaps": "swaps",
                "notices": "newsfeed",
            },
        )
        self.assertEqual(EOH_ROUTES["auth_entry"], "Roster/AnnualLeave")
        for key, val in DEFAULT_ROUTES.items():
            self.assertEqual(EOH_ROUTES[key], val)

        auth = DEFAULT_SELECTORS["auth"]
        self.assertNotIn("nav[aria-label*='Main']", auth["logged_in_marker"])
        for marker in (
            "[data-testid='user-menu']",
            "[data-testid*='logout']",
            "[data-testid*='avatar']",
            ".user-profile",
            "button[aria-label*='Sign out']",
            "button[aria-label*='Log out']",
            "a[href*='/loop/roster']",
            "a[href*='LogOff']",
            "a[href*='Logout']",
        ):
            self.assertIn(marker, auth["logged_in_marker"])

        for login_sel in (
            "form#loginForm",
            "form[action*='Login']",
            "form[action*='Account']",
            "input[type='password']",
            "input[name='username']",
            "input[autocomplete='username']",
        ):
            self.assertIn(login_sel, auth["login_form"])

    def test_load_selectors_portal_mode_and_data_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "selectors.local.json").write_text(
                json.dumps({"routes": {"roster": "custom-roster"}}),
                encoding="utf-8",
            )
            explicit_path = data_dir / "explicit.json"
            explicit_path.write_text(
                json.dumps({"routes": {"notices": "custom-notices"}}),
                encoding="utf-8",
            )

            loop_cfg = load_selectors(
                selectors_path=explicit_path,
                local_override_path=None,
                portal_mode="loop",
                data_dir=data_dir,
            )
            self.assertEqual(loop_cfg["routes"]["roster"], "custom-roster")
            self.assertEqual(loop_cfg["routes"]["notices"], "custom-notices")
            self.assertEqual(loop_cfg["routes"]["annual_leave"], "leave")

            eoh_cfg = load_selectors(
                local_override_path=None,
                portal_mode="eoh",
            )
            self.assertEqual(eoh_cfg["routes"]["annual_leave"], "Roster/AnnualLeave")
            self.assertEqual(eoh_cfg["routes"]["auth_entry"], "Roster/AnnualLeave")


if __name__ == "__main__":
    unittest.main()
