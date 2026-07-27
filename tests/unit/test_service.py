"""Tests for the extraction service: independence, ordering, retries and statuses.

The website client is always a stub — these tests never launch a browser.
"""

from __future__ import annotations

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
from lse_stock_extractor.models import ExtractionStatus, PriceQuote, WatchlistRow
from lse_stock_extractor.service import StockExtractionService

WATCHLIST = [
    ("VODAFONE GROUP PLC", "VOD"),
    ("LLOYDS BANKING GROUP PLC", "LLOY"),
    ("HSBC HOLDINGS PLC", "HSBA"),
    ("BT GROUP PLC", "BT.A"),
    ("BP PLC", "BP."),
    ("NON EXISTING COMPANY LLC", "NON"),
]


def rows(pairs: list[tuple[str, str]] | None = None) -> list[WatchlistRow]:
    source = pairs if pairs is not None else WATCHLIST
    return [
        WatchlistRow(company_name=company, stock_code=code, row_number=index)
        for index, (company, code) in enumerate(source, start=1)
    ]


def quote(value: str = "120.15", currency: str = "GBX") -> PriceQuote:
    return PriceQuote(
        value=Decimal(value),
        currency=currency,
        source_url="https://www.londonstockexchange.com/stock/VOD/x/company-page",
    )


class StubClient:
    """Returns a quote per code, or raises a configured exception."""

    def __init__(self, behaviour: dict[str, PriceQuote | Exception] | None = None) -> None:
        self.behaviour = behaviour or {}
        self.calls: list[str] = []

    def fetch_quote(self, lookup_code: str) -> PriceQuote:
        self.calls.append(lookup_code)
        outcome = self.behaviour.get(lookup_code, quote())
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class SequenceClient:
    """Raises/returns a scripted sequence, for retry behaviour."""

    def __init__(self, outcomes: list[PriceQuote | Exception]) -> None:
        self.outcomes = list(outcomes)
        self.calls = 0

    def fetch_quote(self, lookup_code: str) -> PriceQuote:
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make_service(client: object, **kwargs: object) -> StockExtractionService:
    """Service with sleeping disabled so retry tests stay fast."""
    kwargs.setdefault("sleep", lambda _seconds: None)
    return StockExtractionService(client, **kwargs)  # type: ignore[arg-type]


class TestRowIndependenceAndOrder:
    def test_every_input_row_produces_one_output_row(self) -> None:
        results, summary = make_service(StubClient()).collect(rows())

        assert len(results) == len(WATCHLIST)
        assert summary.total_rows == len(WATCHLIST)

    def test_input_order_is_preserved(self) -> None:
        results, _ = make_service(StubClient()).collect(rows())

        assert [r.stock_code for r in results] == [code for _, code in WATCHLIST]

    def test_a_failed_row_does_not_stop_later_rows(self) -> None:
        """The supplied NON row must not prevent the rows after it being collected."""
        client = StubClient({"NON": InstrumentNotFoundError("No matching LSE equity instrument")})
        ordered = [*WATCHLIST[:1], ("NON EXISTING COMPANY LLC", "NON"), *WATCHLIST[1:3]]

        results, summary = make_service(client).collect(rows(ordered))

        assert [r.status for r in results] == [
            ExtractionStatus.SUCCESS,
            ExtractionStatus.NOT_FOUND,
            ExtractionStatus.SUCCESS,
            ExtractionStatus.SUCCESS,
        ]
        assert summary.succeeded == 3

    def test_every_row_is_attempted_even_when_the_first_fails(self) -> None:
        client = StubClient({"VOD": NavigationError("down")})

        make_service(client, max_retries=0).collect(rows())

        assert client.calls == [code for _, code in WATCHLIST]

    def test_company_name_and_stock_code_are_echoed_verbatim(self) -> None:
        results, _ = make_service(StubClient()).collect(rows())

        assert [(r.company_name, r.stock_code) for r in results] == WATCHLIST

    def test_punctuated_codes_are_looked_up_with_punctuation_intact(self) -> None:
        client = StubClient()

        make_service(client).collect(rows([("BT GROUP PLC", "BT.A"), ("BP PLC", "BP.")]))

        assert client.calls == ["BT.A", "BP."]

    def test_duplicate_codes_are_each_processed(self) -> None:
        client = StubClient()

        results, _ = make_service(client).collect(
            rows([("VODAFONE GROUP PLC", "VOD"), ("VODAFONE GROUP PLC", "VOD")])
        )

        assert client.calls == ["VOD", "VOD"]
        assert len(results) == 2

    def test_empty_watchlist_is_handled(self) -> None:
        results, summary = make_service(StubClient()).collect([])

        assert results == []
        assert summary.total_rows == 0


class TestSuccessfulRows:
    def test_value_currency_and_source_are_recorded(self) -> None:
        results, _ = make_service(StubClient()).collect(rows([("VODAFONE GROUP PLC", "VOD")]))

        assert results[0].value == Decimal("120.15")
        assert results[0].currency == "GBX"
        assert (results[0].source_url or "").startswith("https://www.londonstockexchange.com/")
        assert results[0].error_message is None

    def test_displayed_precision_is_preserved(self) -> None:
        client = StubClient({"HSBA": quote("1551.20")})

        results, _ = make_service(client).collect(rows([("HSBC HOLDINGS PLC", "HSBA")]))

        assert str(results[0].value) == "1551.20"

    def test_a_utc_timestamp_is_set(self) -> None:
        results, _ = make_service(StubClient()).collect(rows([("VODAFONE GROUP PLC", "VOD")]))

        assert results[0].collected_at.endswith("Z")


class TestFailureStatusMapping:
    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (InstrumentNotFoundError("missing"), ExtractionStatus.NOT_FOUND),
            (PriceUnavailableError("no value"), ExtractionStatus.UNAVAILABLE),
            (PriceParseError("bad value"), ExtractionStatus.PARSE_ERROR),
            (NavigationError("unreachable"), ExtractionStatus.NAVIGATION_ERROR),
            (ExtractionTimeoutError("slow"), ExtractionStatus.TIMEOUT),
        ],
    )
    def test_domain_errors_map_to_their_status(
        self, error: RowExtractionError, expected: ExtractionStatus
    ) -> None:
        client = StubClient({"VOD": error})

        results, _ = make_service(client, max_retries=0).collect(
            rows([("VODAFONE GROUP PLC", "VOD")])
        )

        assert results[0].status is expected

    def test_failed_rows_carry_a_message_and_no_value(self) -> None:
        client = StubClient({"NON": InstrumentNotFoundError("No matching LSE equity instrument")})

        results, _ = make_service(client).collect(rows([("NON EXISTING COMPANY LLC", "NON")]))

        assert results[0].value is None
        assert results[0].currency is None
        assert results[0].error_message == "No matching LSE equity instrument"

    def test_failed_rows_still_get_a_timestamp(self) -> None:
        client = StubClient({"NON": InstrumentNotFoundError("missing")})

        results, _ = make_service(client).collect(rows([("NON EXISTING COMPANY LLC", "NON")]))

        assert results[0].collected_at.endswith("Z")

    def test_error_messages_do_not_contain_stack_traces(self) -> None:
        client = StubClient({"VOD": NavigationError("net::ERR_CONNECTION_RESET")})

        results, _ = make_service(client, max_retries=0).collect(
            rows([("VODAFONE GROUP PLC", "VOD")])
        )

        assert "Traceback" not in (results[0].error_message or "")

    def test_an_unexpected_exception_becomes_unexpected_error(self) -> None:
        client = StubClient({"VOD": RuntimeError("something broke")})

        results, _ = make_service(client).collect(rows([("VODAFONE GROUP PLC", "VOD")]))

        assert results[0].status is ExtractionStatus.UNEXPECTED_ERROR
        assert "RuntimeError" in (results[0].error_message or "")

    def test_an_unexpected_exception_does_not_stop_the_run(self) -> None:
        client = StubClient({"VOD": RuntimeError("boom")})

        results, summary = make_service(client).collect(rows())

        assert len(results) == len(WATCHLIST)
        assert summary.succeeded == len(WATCHLIST) - 1


class TestValidation:
    def test_blank_stock_code_is_invalid_input_and_is_never_looked_up(self) -> None:
        client = StubClient()

        results, _ = make_service(client).collect(rows([("SOME COMPANY PLC", "")]))

        assert results[0].status is ExtractionStatus.INVALID_INPUT
        assert results[0].error_message == "Stock code is empty"
        assert client.calls == []

    def test_blank_company_name_is_invalid_input(self) -> None:
        results, _ = make_service(StubClient()).collect(rows([("", "VOD")]))

        assert results[0].status is ExtractionStatus.INVALID_INPUT

    def test_an_invalid_row_does_not_stop_the_others(self) -> None:
        results, summary = make_service(StubClient()).collect(
            rows([("", "VOD"), ("BP PLC", "BP.")])
        )

        assert results[0].status is ExtractionStatus.INVALID_INPUT
        assert results[1].status is ExtractionStatus.SUCCESS
        assert summary.succeeded == 1


class TestRetryPolicy:
    def test_a_transient_failure_is_retried_and_can_succeed(self) -> None:
        client = SequenceClient([ExtractionTimeoutError("slow"), quote()])

        results, _ = make_service(client, max_retries=2).collect(
            rows([("VODAFONE GROUP PLC", "VOD")])
        )

        assert client.calls == 2
        assert results[0].status is ExtractionStatus.SUCCESS

    def test_retries_are_bounded(self) -> None:
        client = SequenceClient([NavigationError("down")] * 5)

        results, _ = make_service(client, max_retries=2).collect(
            rows([("VODAFONE GROUP PLC", "VOD")])
        )

        assert client.calls == 3, "one initial attempt plus max_retries"
        assert results[0].status is ExtractionStatus.NAVIGATION_ERROR

    def test_max_retries_zero_means_a_single_attempt(self) -> None:
        client = SequenceClient([NavigationError("down")] * 3)

        make_service(client, max_retries=0).collect(rows([("VODAFONE GROUP PLC", "VOD")]))

        assert client.calls == 1

    @pytest.mark.parametrize(
        "error",
        [
            InstrumentNotFoundError("missing"),
            PriceUnavailableError("no value"),
            PriceParseError("bad value"),
        ],
        ids=["not_found", "unavailable", "parse_error"],
    )
    def test_deterministic_failures_are_not_retried(self, error: RowExtractionError) -> None:
        """Retrying a missing ticker only adds load to the website."""
        client = SequenceClient([error] * 4)

        make_service(client, max_retries=3).collect(rows([("NON EXISTING COMPANY LLC", "NON")]))

        assert client.calls == 1

    def test_backoff_grows_with_each_attempt(self) -> None:
        delays: list[float] = []
        client = SequenceClient([ExtractionTimeoutError("slow")] * 3)

        StockExtractionService(
            client,
            max_retries=2,
            retry_backoff_seconds=1.5,
            sleep=delays.append,
        ).collect(rows([("VODAFONE GROUP PLC", "VOD")]))

        assert delays == [1.5, 3.0]

    def test_no_sleep_happens_on_a_first_attempt_success(self) -> None:
        delays: list[float] = []

        StockExtractionService(StubClient(), sleep=delays.append).collect(
            rows([("VODAFONE GROUP PLC", "VOD")])
        )

        assert delays == []

    def test_negative_max_retries_is_rejected(self) -> None:
        with pytest.raises(ValueError, match="max_retries"):
            StockExtractionService(StubClient(), max_retries=-1)


class TestRunSummary:
    def test_counts_reflect_the_supplied_watchlist_shape(self) -> None:
        """Ten valid instruments plus the intentional NON row."""
        client = StubClient({"NON": InstrumentNotFoundError("No matching LSE equity instrument")})

        _, summary = make_service(client).collect(rows())

        assert summary.total_rows == len(WATCHLIST)
        assert summary.succeeded == len(WATCHLIST) - 1
        assert summary.failed == 1
        assert summary.counts[ExtractionStatus.NOT_FOUND] == 1

    def test_summary_describes_only_statuses_that_occurred(self) -> None:
        client = StubClient({"NON": InstrumentNotFoundError("missing")})

        _, summary = make_service(client).collect(rows())
        described = summary.describe()

        assert "success=5" in described
        assert "not_found=1" in described
        assert "timeout" not in described

    def test_elapsed_time_is_recorded(self) -> None:
        _, summary = make_service(StubClient()).collect(rows())

        assert summary.elapsed_seconds >= 0.0
