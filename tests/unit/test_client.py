"""Tests for the LSE client's extraction logic and error mapping.

The browser is replaced with a small fake page so the decision logic — identity
verification, not-found detection, fallback selection and Playwright-to-domain
error translation — can be exercised without launching Chromium.

``TestAgainstCapturedMarkup`` complements these by running the real selectors
against the real captured markup in a local browser. It never touches the
network and skips when no browser is installed.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from lse_stock_extractor.exceptions import (
    ExtractionTimeoutError,
    InstrumentNotFoundError,
    NavigationError,
    PriceParseError,
    PriceUnavailableError,
)
from lse_stock_extractor.lse import selectors
from lse_stock_extractor.lse.client import LseClient

INSTRUMENT_URL = "https://www.londonstockexchange.com/stock/VOD/vodafone-group-plc/company-page"
REDIRECT_URL = (
    "https://www.londonstockexchange.com/live-markets/market-data-dashboard/price-explorer"
)

LIVE_TEXTS = {
    selectors.INSTRUMENT_SYMBOL: "VOD",
    selectors.PRICE_VALUE: "120.15 ",
    selectors.CURRENCY_LABEL: "Price (GBX)",
    selectors.COMPANY_HEADING: "VODAFONE GROUP PLC",
    selectors.MARKET_TIMESTAMP: (
        "As at 27.07.26 20:03:28 BST - All data delayed at least 15 minutes"
    ),
}


class FakeLocator:
    def __init__(self, text: str | None) -> None:
        self._text = text

    @property
    def first(self) -> FakeLocator:
        return self

    def count(self) -> int:
        return 0 if self._text is None else 1

    def wait_for(self, **_: Any) -> None:
        if self._text is None:
            raise PlaywrightTimeoutError("locator not attached")

    def inner_text(self, **_: Any) -> str:
        if self._text is None:
            raise PlaywrightTimeoutError("locator not attached")
        return self._text

    def is_visible(self, **_: Any) -> bool:
        return self._text is not None

    def click(self, **_: Any) -> None:
        return None


class FakePage:
    """Minimal stand-in for a Playwright page driven by a selector -> text map."""

    def __init__(
        self,
        texts: dict[str, str] | None = None,
        *,
        url: str = INSTRUMENT_URL,
        goto_error: Exception | None = None,
        ready_error: Exception | None = None,
    ) -> None:
        self.texts = dict(texts or {})
        self.url = url
        self.goto_error = goto_error
        self.ready_error = ready_error
        self.visited: list[str] = []
        self.screenshots: list[str] = []

    def goto(self, url: str, **_: Any) -> None:
        if self.goto_error is not None:
            raise self.goto_error
        self.visited.append(url)

    def wait_for_function(self, *_: Any, **__: Any) -> None:
        if self.ready_error is not None:
            raise self.ready_error

    def locator(self, selector: str) -> FakeLocator:
        return FakeLocator(self.texts.get(selector))

    def get_by_role(self, *_: Any, **__: Any) -> FakeLocator:
        return FakeLocator(None)

    def screenshot(self, *, path: str, **_: Any) -> None:
        self.screenshots.append(path)


def make_client(**kwargs: Any) -> LseClient:
    """A client that is never started; the fake page is passed to methods directly."""
    return LseClient(timeout_seconds=1.0, **kwargs)


def fetch(page: FakePage, code: str = "VOD", **kwargs: Any) -> Any:
    client = make_client(**kwargs)
    client._page = page  # type: ignore[assignment]
    return client.fetch_quote(code)


class TestSuccessfulExtraction:
    def test_reads_value_currency_and_source(self) -> None:
        quote = fetch(FakePage(LIVE_TEXTS))

        assert quote.value == Decimal("120.15")
        assert quote.currency == "GBX"
        assert quote.source_url == INSTRUMENT_URL

    def test_value_is_a_decimal(self) -> None:
        assert isinstance(fetch(FakePage(LIVE_TEXTS)).value, Decimal)

    def test_captures_the_market_timestamp_separately(self) -> None:
        quote = fetch(FakePage(LIVE_TEXTS))

        assert quote.market_timestamp == "27.07.26 20:03:28 BST"

    def test_captures_the_instrument_name(self) -> None:
        assert fetch(FakePage(LIVE_TEXTS)).instrument_name == "VODAFONE GROUP PLC"

    def test_navigates_to_the_expected_instrument_url(self) -> None:
        page = FakePage(LIVE_TEXTS)
        fetch(page)

        assert page.visited == [selectors.instrument_url("VOD")]

    @pytest.mark.parametrize("code", ["BT.A", "BP."])
    def test_punctuated_tickers_navigate_and_verify(self, code: str) -> None:
        texts = {**LIVE_TEXTS, selectors.INSTRUMENT_SYMBOL: code}
        page = FakePage(texts)

        quote = fetch(page, code)

        assert quote.value == Decimal("120.15")
        assert f"/stock/{code}/" in page.visited[0]

    def test_falls_back_to_the_scoped_parent_when_the_price_tag_is_absent(self) -> None:
        texts = {k: v for k, v in LIVE_TEXTS.items() if k != selectors.PRICE_VALUE}
        texts[selectors.PRICE_VALUE_FALLBACK] = "531.20"

        assert fetch(FakePage(texts)).value == Decimal("531.20")


class TestIdentityVerification:
    def test_a_different_ticker_on_the_page_is_refused(self) -> None:
        """The site resolves loose matches, so the widget's own ticker is authoritative."""
        texts = {**LIVE_TEXTS, selectors.INSTRUMENT_SYMBOL: "ARBN"}

        with pytest.raises(InstrumentNotFoundError, match="reports ticker"):
            fetch(FakePage(texts), "NON")

    def test_verification_is_case_insensitive(self) -> None:
        texts = {**LIVE_TEXTS, selectors.INSTRUMENT_SYMBOL: "vod"}

        assert fetch(FakePage(texts), "VOD").value == Decimal("120.15")

    def test_a_near_miss_ticker_is_refused(self) -> None:
        texts = {**LIVE_TEXTS, selectors.INSTRUMENT_SYMBOL: "BP.A"}

        with pytest.raises(InstrumentNotFoundError):
            fetch(FakePage(texts), "BP.")

    def test_missing_symbol_element_is_not_found(self) -> None:
        texts = {k: v for k, v in LIVE_TEXTS.items() if k != selectors.INSTRUMENT_SYMBOL}

        with pytest.raises(InstrumentNotFoundError):
            fetch(FakePage(texts))


class TestNotFound:
    def test_redirect_away_from_stock_is_not_found(self) -> None:
        with pytest.raises(InstrumentNotFoundError, match="No matching LSE equity instrument"):
            fetch(FakePage({}, url=REDIRECT_URL), "NON")

    def test_timeout_after_a_redirect_is_reported_as_not_found_not_timeout(self) -> None:
        page = FakePage({}, url=REDIRECT_URL, ready_error=PlaywrightTimeoutError("timeout"))

        with pytest.raises(InstrumentNotFoundError):
            fetch(page, "NON")

    def test_not_found_is_not_retried(self) -> None:
        assert not InstrumentNotFoundError.transient


class TestFailureMapping:
    def test_navigation_timeout_becomes_extraction_timeout(self) -> None:
        page = FakePage(LIVE_TEXTS, goto_error=PlaywrightTimeoutError("nav timeout"))

        with pytest.raises(ExtractionTimeoutError, match="Timed out loading"):
            fetch(page)

    def test_navigation_error_becomes_navigation_error(self) -> None:
        page = FakePage(LIVE_TEXTS, goto_error=PlaywrightError("net::ERR_CONNECTION_RESET"))

        with pytest.raises(NavigationError, match="Could not reach"):
            fetch(page)

    def test_widget_never_rendering_on_a_stock_url_is_a_timeout(self) -> None:
        page = FakePage({}, url=INSTRUMENT_URL, ready_error=PlaywrightTimeoutError("timeout"))

        with pytest.raises(ExtractionTimeoutError, match="did not render"):
            fetch(page)

    def test_render_failure_becomes_navigation_error(self) -> None:
        page = FakePage(LIVE_TEXTS, ready_error=PlaywrightError("execution context destroyed"))

        with pytest.raises(NavigationError, match="Could not render"):
            fetch(page)

    def test_absent_price_is_unavailable(self) -> None:
        texts = {
            k: v
            for k, v in LIVE_TEXTS.items()
            if k not in (selectors.PRICE_VALUE, selectors.PRICE_VALUE_FALLBACK)
        }

        with pytest.raises(PriceUnavailableError):
            fetch(FakePage(texts))

    def test_dash_price_is_unavailable(self) -> None:
        texts = {**LIVE_TEXTS, selectors.PRICE_VALUE: "-"}

        with pytest.raises(PriceUnavailableError):
            fetch(FakePage(texts))

    def test_unparseable_price_is_a_parse_error(self) -> None:
        texts = {**LIVE_TEXTS, selectors.PRICE_VALUE: "not a price"}

        with pytest.raises(PriceParseError):
            fetch(FakePage(texts))

    def test_missing_currency_label_is_a_parse_error(self) -> None:
        texts = {k: v for k, v in LIVE_TEXTS.items() if k != selectors.CURRENCY_LABEL}

        with pytest.raises(PriceParseError):
            fetch(FakePage(texts))

    def test_no_playwright_exception_escapes_the_client(self) -> None:
        page = FakePage(LIVE_TEXTS, goto_error=PlaywrightError("boom"))
        client = make_client()
        client._page = page  # type: ignore[assignment]

        with pytest.raises(Exception) as caught:
            client.fetch_quote("VOD")

        assert not isinstance(caught.value, PlaywrightError)

    def test_fetching_without_starting_the_browser_is_a_navigation_error(self) -> None:
        with pytest.raises(NavigationError, match="not running"):
            make_client().fetch_quote("VOD")


class TestArtifacts:
    def test_failure_screenshot_is_written_when_enabled(self, tmp_path: Path) -> None:
        texts = {**LIVE_TEXTS, selectors.PRICE_VALUE: "-"}
        page = FakePage(texts)

        with pytest.raises(PriceUnavailableError):
            fetch(page, "VOD", artifacts_dir=tmp_path)

        assert page.screenshots == [str(tmp_path / "failure-VOD.png")]

    def test_no_screenshot_is_written_without_an_artifacts_directory(self) -> None:
        texts = {**LIVE_TEXTS, selectors.PRICE_VALUE: "-"}
        page = FakePage(texts)

        with pytest.raises(PriceUnavailableError):
            fetch(page, "VOD")

        assert page.screenshots == []

    def test_a_parse_failure_is_also_captured(self, tmp_path: Path) -> None:
        """A parse error means the page structure moved — the likeliest reason
        to want a screenshot, so it must not be left out of the capture."""
        texts = {**LIVE_TEXTS, selectors.PRICE_VALUE: "not a price"}
        page = FakePage(texts)

        with pytest.raises(PriceParseError):
            fetch(page, "VOD", artifacts_dir=tmp_path)

        assert page.screenshots == [str(tmp_path / "failure-VOD.png")]

    def test_punctuated_ticker_produces_a_safe_filename(self, tmp_path: Path) -> None:
        texts = {**LIVE_TEXTS, selectors.INSTRUMENT_SYMBOL: "BP.", selectors.PRICE_VALUE: "-"}
        page = FakePage(texts)

        with pytest.raises(PriceUnavailableError):
            fetch(page, "BP.", artifacts_dir=tmp_path)

        assert page.screenshots == [str(tmp_path / "failure-BP..png")]


class TestLifecycle:
    def test_close_is_idempotent_and_safe_before_start(self) -> None:
        client = make_client()
        client.close()
        client.close()

    def test_context_manager_closes_the_browser_even_when_the_body_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        closed: list[bool] = []
        client = make_client()
        monkeypatch.setattr(client, "start", lambda: None)
        monkeypatch.setattr(client, "close", lambda: closed.append(True))

        with pytest.raises(RuntimeError), client:
            raise RuntimeError("row blew up")

        assert closed == [True]


class TestAgainstCapturedMarkup:
    """Runs the real selectors over the real captured markup in a local browser."""

    def test_selectors_resolve_against_the_captured_vod_widget(self, fixtures_dir: Path) -> None:
        sync_playwright = pytest.importorskip("playwright.sync_api").sync_playwright
        html = (fixtures_dir / "vod_ticker_widget.html").read_text(encoding="utf-8")

        with sync_playwright() as p:
            try:
                browser = p.chromium.launch(headless=True)
            except PlaywrightError as exc:
                pytest.skip(f"No local browser available: {exc}")
            try:
                page = browser.new_page()
                page.set_content(html)

                symbol = page.locator(selectors.INSTRUMENT_SYMBOL).first.inner_text().strip()
                price = page.locator(selectors.PRICE_VALUE).first.inner_text().strip()
                currency = page.locator(selectors.CURRENCY_LABEL).first.inner_text().strip()

                assert symbol == "VOD"
                assert currency == "Price (GBX)"
                # The captured figure is whatever the site showed at capture time;
                # assert its shape, never a specific market price.
                assert price.replace(",", "").replace(".", "").isdigit()
                assert page.locator(selectors.PRICE_VALUE).count() == 1
            finally:
                browser.close()
