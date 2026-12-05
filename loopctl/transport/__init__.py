"""Transport layer for Allocate Loop."""

from __future__ import annotations

from loopctl.config import LoopConfig
from loopctl.transport.base import LoopTransport, MockLoopTransport
from loopctl.transport.playwright_driver import PlaywrightLoopTransport
from loopctl.transport.redactor import redact_snapshot, redact_text
from loopctl.transport.selectors import DEFAULT_ROUTES, DEFAULT_SELECTORS, deep_merge, load_selectors


def create_transport(config: LoopConfig) -> LoopTransport:
    """Instantiate the configured transport driver ('mock' or 'playwright')."""
    if config.transport_mode == "mock":
        return MockLoopTransport(config)
    return PlaywrightLoopTransport(config)


__all__ = [
    "DEFAULT_ROUTES",
    "DEFAULT_SELECTORS",
    "LoopTransport",
    "MockLoopTransport",
    "PlaywrightLoopTransport",
    "create_transport",
    "deep_merge",
    "load_selectors",
    "redact_snapshot",
    "redact_text",
]
