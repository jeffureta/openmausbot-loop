import json
import tempfile
import unittest
from pathlib import Path

from loopctl.transport.selectors import (
    DEFAULT_ROUTES,
    DEFAULT_SELECTORS,
    LOOP_SPA_ROUTES,
    deep_merge,
    load_selectors,
)


class TestSelectors(unittest.TestCase):
    def test_default_routes_contain_expected_keys(self) -> None:
        expected = {"roster", "annual_leave", "requests", "bank", "swaps", "notices"}
        self.assertEqual(set(DEFAULT_ROUTES.keys()), expected)
        self.assertEqual(DEFAULT_ROUTES["annual_leave"], "Roster/AnnualLeave")
        for route in DEFAULT_ROUTES.values():
            self.assertIsInstance(route, str)
            self.assertTrue(len(route) > 0)

    def test_default_selectors_contain_auth_and_domain_sections(self) -> None:
        for section in ("auth", "roster", "annual_leave", "requests", "bank", "swaps", "notices"):
            self.assertIn(section, DEFAULT_SELECTORS)
            self.assertIsInstance(DEFAULT_SELECTORS[section], dict)
            self.assertTrue(len(DEFAULT_SELECTORS[section]) > 0)

    def test_deep_merge_preserves_inputs_and_merges_nested_dicts(self) -> None:
        base = {
            "routes": {"roster": "Roster/Roster", "bank": "Bank/Available"},
            "selectors": {"roster": {"shift_row": ".shift-row", "date": ".date"}},
        }
        override = {
            "routes": {"roster": "Custom/Roster"},
            "selectors": {"roster": {"shift_row": "[data-testid='shift']"}},
        }
        merged = deep_merge(base, override)
        self.assertEqual(merged["routes"]["roster"], "Custom/Roster")
        self.assertEqual(merged["routes"]["bank"], "Bank/Available")
        self.assertEqual(merged["selectors"]["roster"]["shift_row"], "[data-testid='shift']")
        self.assertEqual(merged["selectors"]["roster"]["date"], ".date")
        # Ensure base was not mutated
        self.assertEqual(base["routes"]["roster"], "Roster/Roster")

    def test_load_selectors_merges_override_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            override_file = Path(tmpdir) / "selectors.local.json"
            override_file.write_text(
                json.dumps(
                    {
                        "routes": {"notices": "Custom/Notices"},
                        "selectors": {"auth": {"login_form": "#custom-login"}},
                    }
                ),
                encoding="utf-8",
            )
            loaded = load_selectors(selectors_path=override_file, local_override_path=Path(tmpdir) / "missing.json")
            self.assertEqual(loaded["routes"]["notices"], "Custom/Notices")
            self.assertEqual(loaded["routes"]["annual_leave"], "leave")
            self.assertEqual(loaded["selectors"]["auth"]["login_form"], "#custom-login")
            self.assertIn("username_input", loaded["selectors"]["auth"])

    def test_load_selectors_ignores_missing_override_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            missing = Path(tmpdir) / "nonexistent.json"
            loaded = load_selectors(selectors_path=missing, local_override_path=missing)
            self.assertEqual(loaded["routes"], LOOP_SPA_ROUTES)
            self.assertEqual(loaded["selectors"], DEFAULT_SELECTORS)


if __name__ == "__main__":
    unittest.main()
