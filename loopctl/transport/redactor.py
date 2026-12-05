"""Deterministic PII redaction engine for loopctl inspect snapshots."""

from __future__ import annotations

import re
from typing import Any

_TENANT_PATH_RE = re.compile(r"(EmployeeOnlineHealth/)([A-Za-z0-9._-]+)", re.IGNORECASE)
_BEARER_RE = re.compile(r"\b(Bearer)\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_AUTH_HEADER_RE = re.compile(
    r"(\b(?:Cookie|Set-Cookie|Authorization|X-Auth-Token)\b)(\s*:\s*)([^\r\n]+)",
    re.IGNORECASE,
)
_AUTH_KV_RE = re.compile(
    r"(?<![A-Za-z0-9_])(__RequestVerificationToken|\.AspNetCore\.Cookies|ASP\.NET_SessionId|X-Auth-Token)"
    r"(\s*=\s*)([^;\s\r\n\"']+)",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:"
    r"\+\d{1,3}(?:[\s.-]?\(?\d{2,4}\)?){2,4}[\s.-]?\d{2,4}"
    r"|0[127]\d{2,3}[\s.-]?\d{3}[\s.-]?\d{3,4}"
    r"|0[127]\d{8,9}"
    r")(?!\d)"
)
_NHS_OR_EMP_ID_RE = re.compile(r"(?<!\d)(?:\d{3}[\s-]\d{3}[\s-]\d{4}|\d{10})(?!\d)")

_NOTE_KEYS = frozenset(
    {
        "note",
        "notes",
        "reason",
        "comment",
        "comments",
        "free_text",
        "freetext",
        "message",
        "body",
    }
)

_AUTH_KEYS = frozenset(
    {
        "cookie",
        "cookies",
        "authorization",
        "token",
        "access_token",
        "refresh_token",
        "password",
        "secret",
    }
)


def _redact_auth_header(match: re.Match[str]) -> str:
    key = match.group(1)
    sep = match.group(2)
    value = match.group(3)
    if value.strip().lower().startswith("bearer "):
        return f"{key}{sep}Bearer [REDACTED_TOKEN]"
    if key.lower() in {"cookie", "set-cookie"} and "=" in value:
        parts = []
        for segment in value.split(";"):
            seg = segment.strip()
            if "=" in seg:
                name, _ = seg.split("=", 1)
                parts.append(f"{name.strip()}=[REDACTED_AUTH]")
            elif seg:
                parts.append("[REDACTED_AUTH]")
        return f"{key}{sep}{'; '.join(parts)}"
    return f"{key}{sep}[REDACTED_AUTH]"


def redact_text(text: str, tenant: str | None = None) -> str:
    """Deterministically mask tenant slugs, emails, phones, 10-digit IDs, and auth tokens."""
    if not text:
        return text

    result = _BEARER_RE.sub(r"\1 [REDACTED_TOKEN]", text)
    result = _AUTH_HEADER_RE.sub(_redact_auth_header, result)
    result = _AUTH_KV_RE.sub(r"\1\2[REDACTED_AUTH]", result)
    result = _TENANT_PATH_RE.sub(r"\1[REDACTED_TENANT]", result)

    if tenant and tenant not in {"DEMO_TENANT", "EXAMPLE_TENANT", "[REDACTED_TENANT]"}:
        result = result.replace(tenant, "[REDACTED_TENANT]")

    result = _EMAIL_RE.sub("[REDACTED_EMAIL]", result)
    result = _PHONE_RE.sub("[REDACTED_PHONE]", result)
    result = _NHS_OR_EMP_ID_RE.sub("[REDACTED_ID]", result)
    return result


def redact_snapshot(data: Any, tenant: str | None = None) -> Any:
    """Recursively redact PII and free-text notes in an inspection snapshot."""
    if isinstance(data, str):
        return redact_text(data, tenant=tenant)
    if isinstance(data, list):
        return [redact_snapshot(item, tenant=tenant) for item in data]
    if isinstance(data, dict):
        redacted: dict[Any, Any] = {}
        for key, value in data.items():
            key_lower = str(key).lower()
            if key_lower in _AUTH_KEYS and isinstance(value, str) and value:
                redacted[key] = "[REDACTED_AUTH]"
            elif key_lower in _NOTE_KEYS and isinstance(value, str) and value.strip():
                redacted[key] = "[REDACTED_NOTE]"
            else:
                redacted[key] = redact_snapshot(value, tenant=tenant)
        return redacted
    return data
