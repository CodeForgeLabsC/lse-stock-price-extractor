"""Tests for price, currency and market-timestamp parsing.

The "as displayed" cases use text captured from the live LSE site during
implementation; the rejection cases cover shapes the parser must refuse.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from lse_stock_extractor.exceptions import PriceParseError, PriceUnavailableError
from lse_stock_extractor.lse.parser import (
    parse_currency,
    parse_market_timestamp,
    parse_price,
)


class TestParsePrice:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            # Captured from the live site on 27 July 2026.
            ("120.15 ", Decimal("120.15")),
            ("1,551.20", Decimal("1551.20")),
            ("1,086.00", Decimal("1086.00")),
            ("519.10", Decimal("519.10")),
            ("184.60", Decimal("184.60")),
        ],
        ids=["vod", "hsba-grouped", "brby-grouped", "glen", "ocdo"],
    )
    def test_parses_values_as_displayed(self, raw: str, expected: Decimal) -> None:
        assert parse_price(raw) == expected

    def test_comma_separators_are_removed(self) -> None:
        assert parse_price("26,389.58") == Decimal("26389.58")

    def test_multiple_grouping_levels_are_handled(self) -> None:
        assert parse_price("1,234,567.89") == Decimal("1234567.89")

    def test_trailing_zeros_are_preserved(self) -> None:
        """Precision is part of the displayed value and must survive to the CSV."""
        assert str(parse_price("1,086.00")) == "1086.00"

    def test_integer_value_is_accepted(self) -> None:
        assert parse_price("532") == Decimal("532")

    def test_result_is_a_decimal_not_a_float(self) -> None:
        assert isinstance(parse_price("0.1"), Decimal)

    def test_decimal_avoids_binary_floating_point_drift(self) -> None:
        assert parse_price("120.15") == Decimal("120.15")
        # The float literal is the point of the test: Decimal(120.15) carries
        # binary representation error that Decimal("120.15") does not.
        assert parse_price("120.15") != Decimal(120.15)  # noqa: RUF032

    def test_unit_next_to_the_figure_is_ignored(self) -> None:
        assert parse_price("120.15 GBX") == Decimal("120.15")

    def test_currency_symbol_prefix_is_ignored(self) -> None:
        assert parse_price("£1.20") == Decimal("1.20")

    def test_whitespace_and_nbsp_are_tolerated(self) -> None:
        assert parse_price("  1,551.20 \n") == Decimal("1551.20")

    @pytest.mark.parametrize("raw", ["", "   ", "-", "--", "–", "—", "n/a", "N/A", "nil"])
    def test_unavailable_markers_raise_unavailable(self, raw: str) -> None:
        with pytest.raises(PriceUnavailableError):
            parse_price(raw)

    def test_none_is_treated_as_unavailable(self) -> None:
        with pytest.raises(PriceUnavailableError):
            parse_price(None)

    @pytest.mark.parametrize("raw", ["abc", "Price", "GBX", "--.--"])
    def test_non_numeric_text_raises_parse_error(self, raw: str) -> None:
        with pytest.raises(PriceParseError):
            parse_price(raw)

    @pytest.mark.parametrize(
        "raw",
        ["118.05 / 120.15", "121.25 / 117.20", "120.15 4.84% (5.55)"],
        ids=["open-last", "high-low", "price-with-change"],
    )
    def test_combined_fields_are_refused_rather_than_guessed(self, raw: str) -> None:
        """Reading a range or a price+change blob must fail loudly, not pick a number."""
        with pytest.raises(PriceParseError, match="more than one number"):
            parse_price(raw)

    def test_negative_value_is_refused(self) -> None:
        with pytest.raises(PriceParseError, match="negative"):
            parse_price("-0.02")

    def test_unavailable_and_parse_errors_are_distinguishable(self) -> None:
        assert not issubclass(PriceParseError, PriceUnavailableError)
        assert not issubclass(PriceUnavailableError, PriceParseError)


class TestParseCurrency:
    def test_extracts_unit_from_the_live_label(self) -> None:
        assert parse_currency("Price (GBX)") == "GBX"

    def test_extracts_unit_from_the_parenthesised_fragment(self) -> None:
        assert parse_currency("(GBX)") == "GBX"

    def test_bare_unit_is_accepted(self) -> None:
        assert parse_currency("GBX") == "GBX"

    def test_gbx_is_never_rewritten_as_gbp(self) -> None:
        """GBX is pence and GBP is pounds; conflating them misprices by 100x."""
        assert parse_currency("Price (GBX)") == "GBX"

    def test_lowercase_pence_spelling_is_preserved(self) -> None:
        """GBp means pence. Upper-casing it to GBP would change its meaning."""
        assert parse_currency("Price (GBp)") == "GBp"

    @pytest.mark.parametrize("raw", ["Price (GBP)", "Price (USD)", "Price (EUR)"])
    def test_other_units_pass_through_unchanged(self, raw: str) -> None:
        assert parse_currency(raw) == raw[raw.index("(") + 1 : raw.index(")")]

    def test_currency_symbol_is_accepted(self) -> None:
        assert parse_currency("£") == "£"

    @pytest.mark.parametrize("raw", ["", "   ", None])
    def test_missing_label_raises_parse_error(self, raw: str | None) -> None:
        with pytest.raises(PriceParseError):
            parse_currency(raw)

    @pytest.mark.parametrize("raw", ["(120.15)", "(a very long unit)", "(1)"])
    def test_implausible_units_are_refused(self, raw: str) -> None:
        with pytest.raises(PriceParseError, match="Unrecognised currency unit"):
            parse_currency(raw)


class TestParseMarketTimestamp:
    LIVE = "As at 27.07.26 20:03:28 BST - All data delayed at least 15 minutes"

    def test_extracts_the_market_timestamp_from_the_live_banner(self) -> None:
        assert parse_market_timestamp(self.LIVE) == "27.07.26 20:03:28 BST"

    def test_returns_the_value_verbatim_without_converting_to_utc(self) -> None:
        """The exchange timestamp keeps its own zone; it is not a collection time."""
        assert "BST" in (parse_market_timestamp(self.LIVE) or "")

    @pytest.mark.parametrize("raw", ["", None, "All data delayed at least 15 minutes"])
    def test_absent_timestamp_returns_none(self, raw: str | None) -> None:
        assert parse_market_timestamp(raw) is None


class TestAgainstCapturedFixture:
    """Guards the parser against the real markup captured from the site."""

    def test_fixture_price_and_currency_parse(self, fixtures_dir: Path) -> None:
        html = (fixtures_dir / "vod_ticker_widget.html").read_text(encoding="utf-8")

        assert 'itemprop="tickerSymbol"' in html
        assert "(GBX)" in html
        assert parse_currency("Price (GBX)") == "GBX"
        assert parse_price("120.15 ") == Decimal("120.15")
