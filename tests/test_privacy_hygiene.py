import re
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

_SKIP_DIRS = {".git", ".venv", "data", "inspect_output", "__pycache__", ".pytest_cache"}
_ALLOWED_TENANT_SLUGS = {
    "EXAMPLE_TENANT",
    "DEMO_TENANT",
    "[REDACTED_TENANT]",
}
_SYNTHETIC_TEST_TENANT_SLUGS = {"TRUST_XYZ", "ACME_TRUST"}

_FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("personal_users_path", re.compile(r"/" + r"Users/[A-Za-z0-9._-]+")),
    ("personal_home_path", re.compile(r"/" + r"home/[A-Za-z0-9._-]+")),
    (
        "personal_email_domain",
        re.compile(
            r"@" + r"(?:gmail|yahoo|hotmail|outlook|icloud|proton|protonmail)\.(?:com|co\.uk|me)",
            re.IGNORECASE,
        ),
    ),
    ("bearer_jwt_token", re.compile(r"eyJ" + r"[A-Za-z0-9_-]{15,}\.[A-Za-z0-9_-]{10,}")),
    ("github_pat", re.compile(r"(?:ghp|github_pat)" + r"_[A-Za-z0-9_]{10,}")),
    ("openai_key", re.compile(r"sk-" + r"proj-[A-Za-z0-9_-]{10,}")),
)

_TENANT_SLUG_RE = re.compile(r"EmployeeOnlineHealth" + r"/([A-Za-z0-9_.-]+)")
_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_UK_MOBILE_RE = re.compile(r"(?:\+44\s?7\d{3}|07\d{3})\s?\d{6}")
_NHS_SPACED_RE = re.compile(r"\b\d{3}\s\d{3}\s\d{4}\b")

_ALLOWED_EMAIL_DOMAINS = {"example.com", "example.org", "example.net", "example.nhs.uk"}
_SYNTHETIC_TEST_DOMAINS = {"hospital.nhs.uk"}


class TestPrivacyHygiene(unittest.TestCase):
    def test_no_db_sqlite_or_browser_profile_artifacts(self) -> None:
        artifacts: list[str] = []
        for path in REPO_ROOT.rglob("*"):
            if any(part in _SKIP_DIRS for part in path.parts):
                continue
            rel = str(path.relative_to(REPO_ROOT))
            if path.name == "browser-profile" or "browser-profile" in path.parts:
                artifacts.append(rel)
            elif path.is_file() and path.suffix.lower() in {".db", ".sqlite", ".sqlite3"}:
                artifacts.append(rel)

        self.assertEqual(artifacts, [], f"Forbidden runtime artifacts in repo: {artifacts}")

    def test_no_personal_paths_pii_secrets_or_real_tenant_slugs(self) -> None:
        violations: list[str] = []
        for path in REPO_ROOT.rglob("*"):
            if not path.is_file():
                continue
            if any(part in _SKIP_DIRS for part in path.parts):
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue

            rel = path.relative_to(REPO_ROOT)
            is_redactor_test = rel.as_posix() == "tests/test_redactor.py"

            for label, pattern in _FORBIDDEN_PATTERNS:
                if label == "bearer_jwt_token" and is_redactor_test:
                    continue
                if pattern.search(content):
                    violations.append(f"{rel}: matched {label}")

            for match in _TENANT_SLUG_RE.finditer(content):
                slug = match.group(1)
                if slug in _ALLOWED_TENANT_SLUGS:
                    continue
                if is_redactor_test and slug in _SYNTHETIC_TEST_TENANT_SLUGS:
                    continue
                violations.append(f"{rel}: non-placeholder tenant slug '{slug}'")

            for match in _EMAIL_RE.finditer(content):
                domain = match.group(1).lower()
                if domain in _ALLOWED_EMAIL_DOMAINS:
                    continue
                if is_redactor_test and domain in _SYNTHETIC_TEST_DOMAINS:
                    continue
                violations.append(f"{rel}: non-placeholder email domain '{domain}'")

            for match in _UK_MOBILE_RE.finditer(content):
                digits = re.sub(r"\D", "", match.group(0))
                # Allow Ofcom drama range (07700 900xxx / +44 7700 900xxx) in redactor tests.
                if is_redactor_test and ("7700900" in digits):
                    continue
                violations.append(f"{rel}: real-looking phone number")

            for match in _NHS_SPACED_RE.finditer(content):
                if is_redactor_test and match.group(0) == ("485 " + "777 3456"):
                    continue
                violations.append(f"{rel}: real-looking 10-digit NHS number")

        self.assertEqual(violations, [], f"Privacy hygiene violations found: {violations}")


if __name__ == "__main__":
    unittest.main()
