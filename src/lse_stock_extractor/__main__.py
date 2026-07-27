"""Enables ``python -m lse_stock_extractor``."""

from __future__ import annotations

import sys

from lse_stock_extractor.cli import main

if __name__ == "__main__":
    sys.exit(main())
