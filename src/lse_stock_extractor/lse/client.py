"""Playwright client for the London Stock Exchange website.

Owns the entire browser lifecycle and is the only place Playwright types are
imported. Every Playwright failure is translated into a domain exception at
this boundary, so the service layer never sees a browser detail.

One browser, context and page are reused for the whole run. That keeps the
work sequential and light on the site: exactly one page load per instrument.
"""

from __future__ import annotations

import logging
import re
from decimal import Decimal
from pathlib import Path
from types import TracebackType
from typing import Self

from playwright.sync_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    ViewportSize,
    sync_playwright,
)
from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from lse_stock_extractor.exceptions import (
    ExtractionTimeoutError,
    InstrumentNotFoundError,
    NavigationError,
    PriceUnavailableError,
    RowExtractionError,
)
from lse_stock_extractor.lse import selectors
from lse_stock_extractor.lse.parser import (
    parse_currency,
    parse_market_timestamp,
    parse_price,
)
from lse_stock_extractor.models import PriceQuote

logger = logging.getLogger(__name__)

_VIEWPORT: ViewportSize = {"width": 1440, "height": 900}

# Characters that are fine in a ticker but not in an artifact filename.
_UNSAFE_FILENAME = re.compile(r"[^A-Za-z0-9._-]")


class LseClient:
    """Fetches the currently displayed value for an instrument.

    Use as a context manager so the browser is always closed:

        with LseClient(headless=True) as client:
            quote = client.fetch_quote("VOD")
    """

    def __init__(
        self,
        *,
        headless: bool = True,
        timeout_seconds: float = 30.0,
        artifacts_dir: Path | None = None,
        trace: bool = False,
    ) -> None:
        self._headless = headless
        self._timeout_ms = int(timeout_seconds * 1000)
        # A failure screenshot is written whenever an artifacts directory is
        # configured; a full Playwright trace only in debug mode, because it is
        # far larger and is rarely needed to explain a single failed row.
        self._artifacts_dir = artifacts_dir
        self._trace = trace and artifacts_dir is not None
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._cookie_banner_handled = False

    # --- lifecycle ---------------------------------------------------------

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def start(self) -> None:
        """Launch the browser. Partial failures still release what was acquired."""
        try:
            self._playwright = sync_playwright().start()
            self._browser = self._playwright.chromium.launch(headless=self._headless)
            self._context = self._browser.new_context(viewport=_VIEWPORT)
            self._context.set_default_timeout(self._timeout_ms)
            if self._trace:
                self._context.tracing.start(screenshots=True, snapshots=True)
            self._page = self._context.new_page()
        except PlaywrightError as exc:
            self.close()
            raise NavigationError(f"Could not start the browser: {exc}") from exc

    def close(self) -> None:
        """Release every browser resource. Safe to call more than once."""
        if self._trace and self._context is not None:
            self._save_trace()
        for name in ("_page", "_context", "_browser"):
            resource = getattr(self, name)
            if resource is not None:
                try:
                    resource.close()
                except PlaywrightError as exc:
                    logger.debug("Ignoring error while closing %s: %s", name, exc)
                setattr(self, name, None)
        if self._playwright is not None:
            try:
                self._playwright.stop()
            except PlaywrightError as exc:
                logger.debug("Ignoring error while stopping Playwright: %s", exc)
            self._playwright = None

    def _save_trace(self) -> None:
        assert self._context is not None and self._artifacts_dir is not None
        destination = self._artifacts_dir / "trace.zip"
        try:
            self._context.tracing.stop(path=str(destination))
            logger.info("Playwright trace written to %s", destination)
        except PlaywrightError as exc:
            logger.warning("Could not write Playwright trace: %s", exc)

    # --- extraction --------------------------------------------------------

    def fetch_quote(self, lookup_code: str) -> PriceQuote:
        """Return the value currently displayed for ``lookup_code``.

        Raises:
            InstrumentNotFoundError: no LSE instrument carries this code.
            ExtractionTimeoutError: the page did not become ready in time.
            NavigationError: the page could not be reached or rendered.
            PriceUnavailableError: the page loaded but shows no current value.
            PriceParseError: the displayed value could not be interpreted.
        """
        page = self._require_page()
        url = selectors.instrument_url(lookup_code)

        self._goto(page, url, lookup_code)
        self._dismiss_cookie_banner(page)
        self._await_instrument_or_redirect(page, lookup_code, url)
        self._verify_identity(page, lookup_code, url)

        try:
            return self._read_quote(page, url)
        except RowExtractionError:
            # Any failure at the read stage means the page rendered but did not
            # yield a usable value — a parse error above all, which is the
            # signal that the site's structure has moved. That is exactly when
            # a screenshot of what was actually on screen is worth having.
            self._capture_failure(page, lookup_code)
            raise

    def _require_page(self) -> Page:
        if self._page is None:
            raise NavigationError("The browser is not running; call start() first")
        return self._page

    def _goto(self, page: Page, url: str, lookup_code: str) -> None:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=self._timeout_ms)
        except PlaywrightTimeoutError as exc:
            raise ExtractionTimeoutError(
                f"Timed out loading the page for {lookup_code} after {self._timeout_ms // 1000}s"
            ) from exc
        except PlaywrightError as exc:
            raise NavigationError(f"Could not reach the page for {lookup_code}: {exc}") from exc

    def _await_instrument_or_redirect(self, page: Page, lookup_code: str, url: str) -> None:
        """Wait until either the ticker widget renders or the site redirects away.

        An unknown ticker is bounced off ``/stock/`` client-side, so racing the
        two outcomes resolves a missing instrument as soon as the redirect
        happens instead of burning the full timeout.
        """
        try:
            page.wait_for_function(
                """(selector) =>
                     document.querySelector(selector) !== null
                     || !window.location.pathname.startsWith('/stock/')""",
                arg=selectors.INSTRUMENT_SYMBOL,
                timeout=self._timeout_ms,
            )
        except PlaywrightTimeoutError as exc:
            if not selectors.is_instrument_url(page.url):
                raise InstrumentNotFoundError(
                    "No matching LSE equity instrument was found"
                ) from exc
            self._capture_failure(page, lookup_code)
            raise ExtractionTimeoutError(
                f"The instrument page for {lookup_code} did not render the price widget "
                f"within {self._timeout_ms // 1000}s"
            ) from exc
        except PlaywrightError as exc:
            raise NavigationError(f"Could not render the page for {lookup_code}: {exc}") from exc

        if not selectors.is_instrument_url(page.url):
            logger.debug("%s redirected from %s to %s", lookup_code, url, page.url)
            raise InstrumentNotFoundError("No matching LSE equity instrument was found")

    def _verify_identity(self, page: Page, lookup_code: str, url: str) -> None:
        """Confirm the rendered widget belongs to the requested instrument."""
        symbol = self._text(page, selectors.INSTRUMENT_SYMBOL)
        if symbol is None:
            raise InstrumentNotFoundError("No matching LSE equity instrument was found")
        if symbol.strip().upper() != lookup_code.strip().upper():
            raise InstrumentNotFoundError(
                f"The page at {url} reports ticker {symbol.strip()!r}, not {lookup_code!r}"
            )

    def _read_quote(self, page: Page, url: str) -> PriceQuote:
        raw_price = self._text(page, selectors.PRICE_VALUE)
        if raw_price is None:
            raw_price = self._text(page, selectors.PRICE_VALUE_FALLBACK)
        if raw_price is None:
            raise PriceUnavailableError("The page displayed no current value")

        value: Decimal = parse_price(raw_price)
        currency = parse_currency(self._text(page, selectors.CURRENCY_LABEL))

        return PriceQuote(
            value=value,
            currency=currency,
            source_url=page.url or url,
            instrument_name=self._text(page, selectors.COMPANY_HEADING),
            market_timestamp=parse_market_timestamp(self._text(page, selectors.MARKET_TIMESTAMP)),
        )

    def _text(self, page: Page, selector: str) -> str | None:
        """Read the first match's text, or ``None`` when it is absent or not ready."""
        try:
            locator = page.locator(selector).first
            locator.wait_for(state="attached", timeout=self._timeout_ms)
            return locator.inner_text(timeout=self._timeout_ms)
        except PlaywrightTimeoutError:
            return None
        except PlaywrightError as exc:
            logger.debug("Reading %s failed: %s", selector, exc)
            return None

    def _dismiss_cookie_banner(self, page: Page) -> None:
        """Best-effort consent dismissal, attempted once per run.

        The banner did not render during website research, so this must never
        be able to fail a row that would otherwise succeed.
        """
        if self._cookie_banner_handled:
            return
        self._cookie_banner_handled = True
        try:
            button = page.locator(selectors.COOKIE_ACCEPT_BUTTON)
            if button.count() and button.first.is_visible(timeout=2000):
                button.first.click(timeout=5000)
                logger.debug("Dismissed the cookie banner")
                return
            for label in selectors.COOKIE_ACCEPT_LABELS:
                candidate = page.get_by_role("button", name=label, exact=False)
                if candidate.count() and candidate.first.is_visible(timeout=1000):
                    candidate.first.click(timeout=5000)
                    logger.debug("Dismissed the cookie banner via %r", label)
                    return
        except PlaywrightError as exc:
            logger.debug("No cookie banner dismissed: %s", exc)

    def _capture_failure(self, page: Page, lookup_code: str) -> None:
        """Save a screenshot for a browser-side failure, when an artifacts dir is set."""
        if self._artifacts_dir is None:
            return
        safe_code = _UNSAFE_FILENAME.sub("_", lookup_code) or "unknown"
        destination = self._artifacts_dir / f"failure-{safe_code}.png"
        try:
            self._artifacts_dir.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(destination))
            logger.info("Failure screenshot written to %s", destination)
        except (PlaywrightError, OSError) as exc:
            logger.warning("Could not write failure screenshot: %s", exc)
