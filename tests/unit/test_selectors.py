"""Tests for URL construction and the not-found URL signal."""

from __future__ import annotations

import pytest

from lse_stock_extractor.lse import selectors


class TestInstrumentUrl:
    @pytest.mark.parametrize("code", ["VOD", "LLOY", "HSBA", "GLEN", "BARC", "CNA", "OCDO", "BRBY"])
    def test_plain_codes_appear_verbatim(self, code: str) -> None:
        assert f"/stock/{code}/" in selectors.instrument_url(code)

    @pytest.mark.parametrize("code", ["BT.A", "BP."])
    def test_ticker_punctuation_is_not_encoded_or_stripped(self, code: str) -> None:
        """The site resolves BT.A and BP. verbatim; a dot must survive untouched."""
        url = selectors.instrument_url(code)

        assert f"/stock/{code}/" in url
        assert "%2E" not in url.upper()

    def test_url_targets_the_company_page(self) -> None:
        assert selectors.instrument_url("VOD").endswith("/company-page")

    def test_url_is_absolute_and_on_the_lse_domain(self) -> None:
        assert selectors.instrument_url("VOD").startswith(
            "https://www.londonstockexchange.com/stock/"
        )

    def test_separator_characters_cannot_inject_extra_path_segments(self) -> None:
        url = selectors.instrument_url("A/B")

        assert "/stock/A%2FB/" in url


class TestIsInstrumentUrl:
    def test_instrument_page_is_recognised(self) -> None:
        assert selectors.is_instrument_url(
            "https://www.londonstockexchange.com/stock/VOD/vodafone-group-plc/company-page"
        )

    def test_price_explorer_redirect_is_not_an_instrument_page(self) -> None:
        """Unknown tickers are bounced here; this is the observed not-found signal."""
        assert not selectors.is_instrument_url(
            "https://www.londonstockexchange.com/live-markets/market-data-dashboard/price-explorer"
        )


def test_price_selector_is_scoped_to_the_price_container() -> None:
    """Scoping is what stops open, high/low and bid/offer being read as the price."""
    assert ".price-container" in selectors.PRICE_VALUE
    assert ".price-container" in selectors.PRICE_VALUE_FALLBACK
    assert ".price-container" in selectors.CURRENCY_LABEL
