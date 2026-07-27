"""Opt-in checks against the live London Stock Exchange website.

Deselected by default (``addopts = -m 'not integration'``). Run them with::

    make integration-test
    # or: pytest -m integration

These tests deliberately assert *shape*, never a particular market price. A
price assertion would fail every time the market moved, which would say
nothing about the software.
"""

from __future__ import annotations

import socket
from collections.abc import Iterator
from decimal import Decimal

import pytest

from lse_stock_extractor.exceptions import InstrumentNotFoundError
from lse_stock_extractor.lse import selectors
from lse_stock_extractor.lse.client import LseClient

pytestmark = pytest.mark.integration

KNOWN_INSTRUMENT = "VOD"
KNOWN_COMPANY = "VODAFONE GROUP PLC"
TIMEOUT_SECONDS = 60.0


def _site_is_reachable() -> bool:
    try:
        with socket.create_connection(("www.londonstockexchange.com", 443), timeout=10):
            return True
    except OSError:
        return False


@pytest.fixture(scope="module")
def client() -> Iterator[LseClient]:
    if not _site_is_reachable():
        pytest.skip("The London Stock Exchange website is not reachable from this environment")

    instance = LseClient(headless=True, timeout_seconds=TIMEOUT_SECONDS)
    try:
        instance.start()
    except Exception as exc:
        pytest.skip(f"Could not start a browser: {exc}")

    yield instance
    instance.close()


class TestKnownInstrument:
    def test_returns_a_plausible_value_for_a_known_instrument(self, client: LseClient) -> None:
        quote = client.fetch_quote(KNOWN_INSTRUMENT)

        assert isinstance(quote.value, Decimal)
        assert quote.value > 0, "a live equity should display a positive value"
        assert quote.value < Decimal("1000000"), "implausibly large for a quoted price"

    def test_returns_the_displayed_unit(self, client: LseClient) -> None:
        quote = client.fetch_quote(KNOWN_INSTRUMENT)

        assert quote.currency
        assert quote.currency.upper() in {"GBX", "GBP", "USD", "EUR"}

    def test_lands_on_the_requested_instrument(self, client: LseClient) -> None:
        quote = client.fetch_quote(KNOWN_INSTRUMENT)

        assert f"/stock/{KNOWN_INSTRUMENT}/" in quote.source_url
        assert selectors.is_instrument_url(quote.source_url)
        assert KNOWN_COMPANY in (quote.instrument_name or "").upper()

    def test_publishes_a_market_timestamp_distinct_from_collection_time(
        self, client: LseClient
    ) -> None:
        quote = client.fetch_quote(KNOWN_INSTRUMENT)

        # Recorded verbatim in exchange local time; never relabelled as our
        # UTC collection timestamp.
        assert quote.market_timestamp is None or quote.market_timestamp.strip()


class TestTickerPunctuation:
    @pytest.mark.parametrize("code", ["BT.A", "BP."])
    def test_punctuated_tickers_resolve_to_themselves(self, client: LseClient, code: str) -> None:
        """The supplied watchlist depends on BT.A and BP. resolving unmodified."""
        quote = client.fetch_quote(code)

        assert quote.value > 0
        assert f"/stock/{code}/" in quote.source_url


class TestUnknownInstrument:
    def test_the_supplied_invalid_ticker_is_reported_as_not_found(self, client: LseClient) -> None:
        with pytest.raises(InstrumentNotFoundError):
            client.fetch_quote("NON")

    def test_a_not_found_failure_does_not_break_the_session(self, client: LseClient) -> None:
        """The browser must stay usable so the run can continue with later rows."""
        with pytest.raises(InstrumentNotFoundError):
            client.fetch_quote("NON")

        assert client.fetch_quote(KNOWN_INSTRUMENT).value > 0
