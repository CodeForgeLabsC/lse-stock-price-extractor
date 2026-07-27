"""Application service coordinating the watchlist extraction run.

Rows are processed sequentially and independently: one row's failure never
stops the run, and every input row produces exactly one output row in the
original order. Contains no CSS or XPath — locating anything on the website is
the client's job.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Sequence
from typing import Protocol

from lse_stock_extractor.exceptions import RowExtractionError
from lse_stock_extractor.models import (
    ExtractionStatus,
    PriceQuote,
    RowResult,
    RunSummary,
    WatchlistRow,
    utc_now_iso,
)

logger = logging.getLogger(__name__)

DEFAULT_MAX_RETRIES = 2
DEFAULT_RETRY_BACKOFF_SECONDS = 2.0


class QuoteSource(Protocol):
    """What the service needs from the website client.

    Declared structurally so tests can substitute a stub without the service
    depending on Playwright.
    """

    def fetch_quote(self, lookup_code: str) -> PriceQuote: ...


class StockExtractionService:
    """Turns watchlist rows into results, one independent row at a time."""

    def __init__(
        self,
        client: QuoteSource,
        *,
        max_retries: int = DEFAULT_MAX_RETRIES,
        retry_backoff_seconds: float = DEFAULT_RETRY_BACKOFF_SECONDS,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        self._client = client
        self._max_retries = max_retries
        self._retry_backoff_seconds = retry_backoff_seconds
        self._sleep = sleep

    def collect(self, rows: Sequence[WatchlistRow]) -> tuple[list[RowResult], RunSummary]:
        """Process every row, returning the results in input order and a summary."""
        started = time.monotonic()
        logger.info("Processing %d watchlist row(s)", len(rows))

        results = [self._process_row(row, len(rows)) for row in rows]

        summary = RunSummary.from_results(results, elapsed_seconds=time.monotonic() - started)
        logger.info("Run complete — %s", summary.describe())
        return results, summary

    def _process_row(self, row: WatchlistRow, total: int) -> RowResult:
        logger.info("[%d/%d] %s — %s", row.row_number, total, row.stock_code, row.company_name)

        validation_error = row.validation_error()
        if validation_error is not None:
            logger.warning("[%d/%d] invalid_input: %s", row.row_number, total, validation_error)
            return RowResult.failed(
                row, ExtractionStatus.INVALID_INPUT, validation_error, utc_now_iso()
            )

        try:
            quote = self._fetch_with_retries(row, total)
        except RowExtractionError as exc:
            logger.warning(
                "[%d/%d] %s: %s", row.row_number, total, exc.status.value, exc, exc_info=False
            )
            return RowResult.failed(row, exc.status, str(exc), utc_now_iso())
        except Exception as exc:
            # A bug or an unforeseen library failure must still leave the row
            # visible in the output rather than ending the run.
            logger.exception("[%d/%d] unexpected failure", row.row_number, total)
            return RowResult.failed(
                row,
                ExtractionStatus.UNEXPECTED_ERROR,
                f"Unexpected {type(exc).__name__}: {exc}",
                utc_now_iso(),
            )

        logger.info(
            "[%d/%d] success: %s %s%s",
            row.row_number,
            total,
            quote.value,
            quote.currency,
            f" (market timestamp {quote.market_timestamp})" if quote.market_timestamp else "",
        )
        return RowResult.from_quote(row, quote, utc_now_iso())

    def _fetch_with_retries(self, row: WatchlistRow, total: int) -> PriceQuote:
        """Fetch a quote, retrying only failures that could plausibly succeed again.

        A missing ticker, an unparseable value or a confirmed unavailable price
        is deterministic — retrying it only adds load to the website.
        """
        attempt = 0
        while True:
            try:
                return self._client.fetch_quote(row.lookup_code)
            except RowExtractionError as exc:
                if not exc.transient or attempt >= self._max_retries:
                    raise
                attempt += 1
                delay = self._retry_backoff_seconds * attempt
                logger.info(
                    "[%d/%d] %s — retry %d/%d in %.1fs after %s",
                    row.row_number,
                    total,
                    row.stock_code,
                    attempt,
                    self._max_retries,
                    delay,
                    exc.status.value,
                )
                self._sleep(delay)
