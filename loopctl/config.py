"""Configuration loading and URL building for loopctl."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from loopctl.models import ConfigRequiredError

DEFAULT_BASE_URL = "https://web.loop.allocate-cloud.co.uk"
DEFAULT_DATA_DIR = "./data"
VALID_TRANSPORTS = frozenset({"playwright", "mock"})
VALID_PORTAL_MODES = frozenset({"loop", "eoh"})


@dataclass(frozen=True)
class LoopConfig:
    base_url: str
    tenant: str
    data_dir: Path
    profile_dir: Path
    selectors_path: Path | None
    transport_mode: str
    portal_mode: str = "loop"
    browser_channel: str | None = "chrome"
    chrome_path: Path | None = None
    command_timeout: int = 90

    def page_url(self, path: str) -> str:
        """Build a Loop SPA or EmployeeOnlineHealth tenant URL for a given route path."""
        clean_base = self.base_url.rstrip("/")
        clean_path = path.lstrip("/")
        if self.portal_mode == "loop":
            if clean_base.endswith("/loop"):
                base_loop = clean_base
            else:
                base_loop = f"{clean_base}/loop"
            if not clean_path or clean_path == "loop":
                return base_loop
            if clean_path.startswith("loop/"):
                clean_path = clean_path[len("loop/") :]
            return f"{base_loop}/{clean_path}" if clean_path else base_loop

        tenant = self.tenant.strip()
        if not tenant:
            raise ConfigRequiredError(
                "LOOP_TENANT is required to build EmployeeOnlineHealth page URLs.",
                hint="Set LOOP_TENANT=DEMO_TENANT or configure tenant in <data_dir>/config.json.",
            )
        return f"{clean_base}/EmployeeOnlineHealth/{tenant}/{clean_path}"


def _read_config_json(data_dir: Path) -> dict[str, str]:
    config_file = data_dir / "config.json"
    if not config_file.exists():
        return {}
    try:
        raw = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigRequiredError(
            f"Failed to parse config file at {config_file}: {exc}",
            hint="Fix invalid JSON or remove the file.",
        ) from exc
    if not isinstance(raw, dict):
        raise ConfigRequiredError(
            f"Config file at {config_file} must be a JSON object.",
        )
    return {str(k): str(v) for k, v in raw.items() if v is not None}


def load_config(env: Mapping[str, str] | None = None) -> LoopConfig:
    """Load LoopConfig from optional <data_dir>/config.json overridden by environment variables."""
    source = os.environ if env is None else env

    raw_data_dir = source.get("LOOP_DATA_DIR", "").strip() or DEFAULT_DATA_DIR
    data_dir = Path(raw_data_dir)
    file_cfg = _read_config_json(data_dir)

    base_url = (
        source.get("LOOP_BASE_URL", "").strip()
        or file_cfg.get("base_url", "").strip()
        or file_cfg.get("LOOP_BASE_URL", "").strip()
        or DEFAULT_BASE_URL
    )
    tenant = (
        source.get("LOOP_TENANT", "").strip()
        or file_cfg.get("tenant", "").strip()
        or file_cfg.get("LOOP_TENANT", "").strip()
    )
    raw_profile_dir = (
        source.get("LOOP_PROFILE_DIR", "").strip()
        or file_cfg.get("profile_dir", "").strip()
        or file_cfg.get("LOOP_PROFILE_DIR", "").strip()
    )
    profile_dir = Path(raw_profile_dir) if raw_profile_dir else data_dir / "chrome-profile"

    raw_selectors = (
        source.get("LOOP_SELECTORS_PATH", "").strip()
        or file_cfg.get("selectors_path", "").strip()
        or file_cfg.get("LOOP_SELECTORS_PATH", "").strip()
    )
    selectors_path = Path(raw_selectors) if raw_selectors else None

    transport_mode = (
        source.get("LOOP_TRANSPORT", "").strip()
        or file_cfg.get("transport_mode", "").strip()
        or file_cfg.get("LOOP_TRANSPORT", "").strip()
        or "playwright"
    ).lower()
    if transport_mode not in VALID_TRANSPORTS:
        raise ConfigRequiredError(
            f"Unsupported LOOP_TRANSPORT '{transport_mode}'.",
            hint="Use 'playwright' or 'mock'.",
        )

    default_portal_mode = "eoh" if "employeeonlinehealth" in base_url.lower() else "loop"
    portal_mode = (
        source.get("LOOP_PORTAL_MODE", "").strip()
        or file_cfg.get("portal_mode", "").strip()
        or file_cfg.get("LOOP_PORTAL_MODE", "").strip()
        or default_portal_mode
    ).lower()
    if portal_mode not in VALID_PORTAL_MODES:
        raise ConfigRequiredError(
            f"Unsupported LOOP_PORTAL_MODE '{portal_mode}'.",
            hint="Use 'loop' or 'eoh'.",
        )

    raw_browser_channel = (
        source.get("LOOP_BROWSER_CHANNEL", "").strip()
        or file_cfg.get("browser_channel", "").strip()
        or file_cfg.get("LOOP_BROWSER_CHANNEL", "").strip()
    )
    browser_channel = raw_browser_channel or "chrome"

    raw_chrome_path = (
        source.get("LOOP_CHROME_PATH", "").strip()
        or file_cfg.get("chrome_path", "").strip()
        or file_cfg.get("LOOP_CHROME_PATH", "").strip()
    )
    chrome_path = Path(raw_chrome_path) if raw_chrome_path else None

    raw_timeout = (
        source.get("LOOP_COMMAND_TIMEOUT", "").strip()
        or file_cfg.get("command_timeout", "").strip()
        or file_cfg.get("LOOP_COMMAND_TIMEOUT", "").strip()
    )
    if raw_timeout:
        try:
            command_timeout = int(raw_timeout)
        except ValueError as exc:
            raise ConfigRequiredError(
                f"Invalid command_timeout '{raw_timeout}'; must be a positive integer.",
                hint="Set LOOP_COMMAND_TIMEOUT to a positive integer (seconds).",
            ) from exc
        if command_timeout <= 0:
            raise ConfigRequiredError(
                f"Invalid command_timeout '{raw_timeout}'; must be a positive integer.",
                hint="Set LOOP_COMMAND_TIMEOUT to a positive integer (seconds).",
            )
    else:
        command_timeout = 90

    return LoopConfig(
        base_url=base_url,
        tenant=tenant,
        data_dir=data_dir,
        profile_dir=profile_dir,
        selectors_path=selectors_path,
        transport_mode=transport_mode,
        portal_mode=portal_mode,
        browser_channel=browser_channel,
        chrome_path=chrome_path,
        command_timeout=command_timeout,
    )
