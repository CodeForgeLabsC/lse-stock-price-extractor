"""Smoke checks that the package and the supplied watchlist are wired up correctly."""

from __future__ import annotations

import csv
from pathlib import Path

import lse_stock_extractor

REPO_ROOT = Path(__file__).resolve().parents[2]
INPUT_CSV = REPO_ROOT / "input" / "london_stock_exchange_input.csv"


def test_package_exposes_version() -> None:
    assert lse_stock_extractor.__version__


def test_supplied_input_is_present_and_intact() -> None:
    """The supplied watchlist ships with the project and must not drift."""
    with INPUT_CSV.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    assert len(rows) == 11
    assert rows[0]["company name"] == "VODAFONE GROUP PLC"
    codes = [row["stock code"] for row in rows]
    assert "BT.A" in codes, "ticker punctuation must be preserved"
    assert "BP." in codes, "ticker punctuation must be preserved"
    assert codes[-1] == "NON", "the intentional negative-test row must be retained"
