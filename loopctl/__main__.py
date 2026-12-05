"""Entry point for `python3 -m loopctl`."""

from __future__ import annotations

import sys

from loopctl.cli import main

if __name__ == "__main__":
    sys.exit(main())
