"""Acceptance checks over the actual supplied watchlist file.

Runs the whole pipeline — read, collect, write — against
``input/london_stock_exchange_input.csv`` with the website client stubbed, so
the guarantees promised to the client are asserted on the real file rather
than on a hand-made sample.
"""

from __future__ import annotations

import csv
import re
from decimal import Decimal
from pathlib import Path

import pytest

from lse_stock_extractor.csv_repository import OUTPUT_COLUMNS, read_watchlist, write_results
from lse_stock_extractor.exceptions import InstrumentNotFoundError
from lse_stock_extractor.models import ExtractionStatus, PriceQuote
from lse_stock_extractor.service import StockExtractionService

REPO_ROOT = Path(__file__).resolve().parents[2]
SUPPLIED_INPUT = REPO_ROOT / "input" / "london_stock_exchange_input.csv"

EXPECTED_ROWS = [
    ("VODAFONE GROUP PLC", "VOD"),
    ("LLOYDS BANKING GROUP PLC", "LLOY"),
    ("HSBC HOLDINGS PLC", "HSBA"),
    ("GLENCORE PLC", "GLEN"),
    ("BT GROUP PLC", "BT.A"),
    ("BARCLAYS PLC", "BARC"),
    ("CENTRICA PLC", "CNA"),
    ("BP PLC", "BP."),
    ("OCADO GROUP PLC", "OCDO"),
    ("BURBERRY GROUP PLC", "BRBY"),
    ("NON EXISTING COMPANY LLC", "NON"),
]

NOT_FOUND_MESSAGE = "No matching LSE equity instrument was found"


class StubClient:
    """Every code resolves except NON, which behaves as the live site does."""

    def fetch_quote(self, lookup_code: str) -> PriceQuote:
        if lookup_code == "NON":
            raise InstrumentNotFoundError(NOT_FOUND_MESSAGE)
        return PriceQuote(
            value=Decimal("120.15"),
            currency="GBX",
            source_url=(f"https://www.londonstockexchange.com/stock/{lookup_code}/x/company-page"),
        )


@pytest.fixture
def collected(tmp_path: Path) -> list[list[str]]:
    rows = read_watchlist(SUPPLIED_INPUT)
    results, _ = StockExtractionService(StubClient(), sleep=lambda _s: None).collect(rows)
    destination = tmp_path / "latest_stock_values.csv"
    write_results(destination, results)
    with destination.open(newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))


class TestSuppliedInput:
    def test_the_file_is_present(self) -> None:
        assert SUPPLIED_INPUT.is_file()

    def test_it_holds_eleven_rows_in_the_documented_order(self) -> None:
        rows = read_watchlist(SUPPLIED_INPUT)

        assert len(rows) == 11
        assert [(r.company_name, r.stock_code) for r in rows] == EXPECTED_ROWS

    def test_a_full_run_does_not_modify_it(self, tmp_path: Path) -> None:
        before = SUPPLIED_INPUT.read_bytes()

        rows = read_watchlist(SUPPLIED_INPUT)
        results, _ = StockExtractionService(StubClient(), sleep=lambda _s: None).collect(rows)
        write_results(tmp_path / "out.csv", results)

        assert SUPPLIED_INPUT.read_bytes() == before


class TestOutputShape:
    def test_header_is_the_four_original_columns_then_the_operational_ones(
        self, collected: list[list[str]]
    ) -> None:
        assert collected[0] == list(OUTPUT_COLUMNS)
        assert collected[0][:4] == ["company name", "stock code", "timestamp", "value"]

    def test_all_eleven_rows_are_present_in_the_original_order(
        self, collected: list[list[str]]
    ) -> None:
        body = collected[1:]

        assert len(body) == 11
        assert [(row[0], row[1]) for row in body] == EXPECTED_ROWS

    def test_ticker_punctuation_is_unchanged(self, collected: list[list[str]]) -> None:
        codes = [row[1] for row in collected[1:]]

        assert "BT.A" in codes and "BTA" not in codes
        assert "BP." in codes and "BP" not in codes

    def test_every_row_carries_a_utc_collection_timestamp(self, collected: list[list[str]]) -> None:
        for row in collected[1:]:
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", row[2]), row

    def test_each_record_is_one_physical_line(self, collected: list[list[str]]) -> None:
        assert len(collected) == 12, "header plus eleven rows, nothing wrapped"


class TestSuccessfulRows:
    def test_the_ten_valid_instruments_succeed(self, collected: list[list[str]]) -> None:
        successes = [row for row in collected[1:] if row[5] == "success"]

        assert len(successes) == 10

    def test_successful_rows_carry_a_value_a_unit_and_a_source(
        self, collected: list[list[str]]
    ) -> None:
        for row in (r for r in collected[1:] if r[5] == "success"):
            assert row[3], "value must be populated"
            assert row[4] == "GBX", "the displayed unit is preserved, not converted"
            assert row[7].startswith("https://www.londonstockexchange.com/")
            assert row[6] == "", "a successful row carries no error message"


class TestTheIntentionalNegativeCase:
    def test_non_is_reported_as_a_controlled_row_level_failure(
        self, collected: list[list[str]]
    ) -> None:
        non_row = collected[-1]

        assert non_row[0] == "NON EXISTING COMPANY LLC"
        assert non_row[1] == "NON"
        assert non_row[3] == "", "no value is ever invented for a failed row"
        assert non_row[4] == "", "no currency is invented either"
        assert non_row[5] == ExtractionStatus.NOT_FOUND.value
        assert non_row[6] == NOT_FOUND_MESSAGE

    def test_non_does_not_prevent_the_rows_before_it(self, collected: list[list[str]]) -> None:
        assert all(row[5] == "success" for row in collected[1:11])

    def test_no_stack_trace_reaches_the_csv(self, collected: list[list[str]]) -> None:
        for row in collected[1:]:
            assert "Traceback" not in row[6]
            assert "  File " not in row[6]
