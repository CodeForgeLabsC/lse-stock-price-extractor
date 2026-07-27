"""Tests for the domain models, validation rules and timestamp formatting."""

from __future__ import annotations

import re
from decimal import Decimal

import pytest

from lse_stock_extractor.exceptions import (
    ExtractionTimeoutError,
    InstrumentNotFoundError,
    NavigationError,
    PriceParseError,
    PriceUnavailableError,
    RowExtractionError,
)
from lse_stock_extractor.models import (
    ExtractionStatus,
    PriceQuote,
    RowResult,
    RunSummary,
    WatchlistRow,
    utc_now_iso,
)

COLLECTED_AT = "2026-07-27T09:15:00Z"


def make_row(
    company: str = "VODAFONE GROUP PLC", code: str = "VOD", number: int = 1
) -> WatchlistRow:
    return WatchlistRow(company_name=company, stock_code=code, row_number=number)


class TestTimestamps:
    def test_utc_now_iso_uses_zulu_second_precision(self) -> None:
        assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", utc_now_iso())


class TestWatchlistRowValidation:
    def test_valid_row_has_no_validation_error(self) -> None:
        assert make_row().validation_error() is None

    def test_blank_company_name_is_rejected(self) -> None:
        assert make_row(company="   ").validation_error() == "Company name is empty"

    def test_blank_stock_code_is_rejected(self) -> None:
        assert make_row(code="  ").validation_error() == "Stock code is empty"

    @pytest.mark.parametrize("code", ["BT.A", "BP."])
    def test_ticker_punctuation_is_valid_and_preserved(self, code: str) -> None:
        row = make_row(code=code)
        assert row.validation_error() is None
        assert row.stock_code == code
        assert row.lookup_code == code, "punctuation must survive normalisation"

    def test_lookup_code_normalises_only_whitespace_and_case(self) -> None:
        assert make_row(code="  vod ").lookup_code == "VOD"

    def test_lookup_code_does_not_mutate_the_stored_code(self) -> None:
        row = make_row(code=" bt.a ")
        assert row.lookup_code == "BT.A"
        assert row.stock_code == " bt.a ", "the input spelling is echoed to the output verbatim"


class TestRowResult:
    def test_from_quote_carries_value_currency_and_source(self) -> None:
        row = make_row()
        quote = PriceQuote(
            value=Decimal("72.40"),
            currency="GBX",
            source_url="https://www.londonstockexchange.com/stock/VOD/x/company-page",
            instrument_name="VODAFONE GROUP PLC",
        )
        result = RowResult.from_quote(row, quote, COLLECTED_AT)

        assert result.status is ExtractionStatus.SUCCESS
        assert result.succeeded
        assert result.value == Decimal("72.40")
        assert result.currency == "GBX"
        assert result.source_url == quote.source_url
        assert result.error_message is None
        assert result.collected_at == COLLECTED_AT

    def test_failed_result_keeps_value_empty_and_records_a_timestamp(self) -> None:
        row = make_row(company="NON EXISTING COMPANY LLC", code="NON", number=11)
        result = RowResult.failed(
            row,
            ExtractionStatus.NOT_FOUND,
            "No matching LSE equity instrument was found",
            COLLECTED_AT,
        )

        assert not result.succeeded
        assert result.value is None
        assert result.currency is None
        assert result.collected_at == COLLECTED_AT
        assert result.error_message == "No matching LSE equity instrument was found"

    def test_identity_fields_are_copied_verbatim(self) -> None:
        row = make_row(company="BP PLC", code="BP.")
        result = RowResult.failed(row, ExtractionStatus.TIMEOUT, "timed out", COLLECTED_AT)
        assert (result.company_name, result.stock_code) == ("BP PLC", "BP.")


class TestExceptionStatusMapping:
    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (InstrumentNotFoundError, ExtractionStatus.NOT_FOUND),
            (PriceUnavailableError, ExtractionStatus.UNAVAILABLE),
            (PriceParseError, ExtractionStatus.PARSE_ERROR),
            (NavigationError, ExtractionStatus.NAVIGATION_ERROR),
            (ExtractionTimeoutError, ExtractionStatus.TIMEOUT),
        ],
    )
    def test_each_error_declares_its_output_status(
        self, error: type[RowExtractionError], expected: ExtractionStatus
    ) -> None:
        assert error.status is expected

    def test_only_navigation_and_timeout_are_retried(self) -> None:
        assert NavigationError.transient
        assert ExtractionTimeoutError.transient
        assert not InstrumentNotFoundError.transient
        assert not PriceUnavailableError.transient
        assert not PriceParseError.transient


class TestRunSummary:
    def test_counts_group_by_status_and_report_totals(self) -> None:
        rows = [make_row(number=i) for i in range(1, 4)]
        results = [
            RowResult.from_quote(
                rows[0], PriceQuote(Decimal("1"), "GBX", "https://example.test"), COLLECTED_AT
            ),
            RowResult.from_quote(
                rows[1], PriceQuote(Decimal("2"), "GBX", "https://example.test"), COLLECTED_AT
            ),
            RowResult.failed(rows[2], ExtractionStatus.NOT_FOUND, "missing", COLLECTED_AT),
        ]

        summary = RunSummary.from_results(results, elapsed_seconds=12.34)

        assert summary.total_rows == 3
        assert summary.succeeded == 2
        assert summary.failed == 1
        assert summary.counts[ExtractionStatus.NOT_FOUND] == 1

    def test_describe_lists_only_statuses_that_occurred(self) -> None:
        summary = RunSummary.from_results(
            [RowResult.failed(make_row(), ExtractionStatus.TIMEOUT, "slow", COLLECTED_AT)],
            elapsed_seconds=5.0,
        )
        described = summary.describe()

        assert "1 rows: 0 succeeded, 1 failed" in described
        assert "timeout=1" in described
        assert "not_found" not in described

    def test_empty_run_summarises_cleanly(self) -> None:
        summary = RunSummary.from_results([], elapsed_seconds=0.0)
        assert (summary.total_rows, summary.succeeded, summary.failed) == (0, 0, 0)
