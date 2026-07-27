"""Typed domain models for the watchlist extraction run.

The models deliberately keep the *verbatim* company name and stock code taken
from the input file separate from the normalised code used to look an
instrument up on the website. The output CSV must echo the client's own
spelling — including ticker punctuation such as ``BT.A`` and ``BP.`` — even
when navigation needs a different representation.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from enum import StrEnum

# Collection timestamps are always UTC and always second-precision ISO 8601
# with a trailing "Z", so downstream consumers never have to guess an offset.
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def utc_now_iso() -> str:
    """Return the current UTC time as an ISO 8601 string, e.g. ``2026-07-27T09:15:00Z``."""
    return datetime.now(UTC).strftime(_TIMESTAMP_FORMAT)


class ExtractionStatus(StrEnum):
    """Outcome recorded against every attempted watchlist row."""

    SUCCESS = "success"
    NOT_FOUND = "not_found"
    UNAVAILABLE = "unavailable"
    INVALID_INPUT = "invalid_input"
    NAVIGATION_ERROR = "navigation_error"
    TIMEOUT = "timeout"
    PARSE_ERROR = "parse_error"
    UNEXPECTED_ERROR = "unexpected_error"


@dataclass(frozen=True, slots=True)
class WatchlistRow:
    """One requested instrument, exactly as supplied in the input CSV."""

    company_name: str
    stock_code: str
    row_number: int
    """1-based position among the data rows, used for logging and diagnostics."""

    @property
    def lookup_code(self) -> str:
        """The stock code normalised for website lookup.

        Only surrounding whitespace and letter case are normalised. Punctuation
        is meaningful on the London Stock Exchange (``BT.A`` and ``BP.`` are
        real tickers) and is never stripped.
        """
        return self.stock_code.strip().upper()

    def validation_error(self) -> str | None:
        """Return a human-readable reason this row cannot be looked up, or ``None``."""
        if not self.company_name.strip():
            return "Company name is empty"
        if not self.stock_code.strip():
            return "Stock code is empty"
        return None


@dataclass(frozen=True, slots=True)
class PriceQuote:
    """A verified price reading taken from an LSE instrument page."""

    value: Decimal
    currency: str
    """The unit exactly as displayed by the website, e.g. ``GBX``. Never converted."""
    source_url: str
    instrument_name: str | None = None
    """The instrument title shown on the page, used to confirm identity."""
    market_timestamp: str | None = None
    """A market-data timestamp if the page publishes one. Distinct from collection time."""


@dataclass(frozen=True, slots=True)
class RowResult:
    """The outcome of one watchlist row, ready to be serialised to the output CSV."""

    company_name: str
    stock_code: str
    collected_at: str
    status: ExtractionStatus
    value: Decimal | None = None
    currency: str | None = None
    error_message: str | None = None
    source_url: str | None = None

    @classmethod
    def from_quote(cls, row: WatchlistRow, quote: PriceQuote, collected_at: str) -> RowResult:
        return cls(
            company_name=row.company_name,
            stock_code=row.stock_code,
            collected_at=collected_at,
            status=ExtractionStatus.SUCCESS,
            value=quote.value,
            currency=quote.currency,
            source_url=quote.source_url,
        )

    @classmethod
    def failed(
        cls,
        row: WatchlistRow,
        status: ExtractionStatus,
        message: str,
        collected_at: str,
        source_url: str | None = None,
    ) -> RowResult:
        """Build a failed result. The value stays empty — no fallback is ever invented."""
        return cls(
            company_name=row.company_name,
            stock_code=row.stock_code,
            collected_at=collected_at,
            status=status,
            error_message=message,
            source_url=source_url,
        )

    @property
    def succeeded(self) -> bool:
        return self.status is ExtractionStatus.SUCCESS


@dataclass(frozen=True, slots=True)
class RunSummary:
    """Aggregate counts for a completed run, used for logging and the CLI exit code."""

    total_rows: int
    counts: Mapping[ExtractionStatus, int]
    elapsed_seconds: float

    @classmethod
    def from_results(cls, results: Iterable[RowResult], elapsed_seconds: float) -> RunSummary:
        materialised = list(results)
        return cls(
            total_rows=len(materialised),
            counts=Counter(result.status for result in materialised),
            elapsed_seconds=elapsed_seconds,
        )

    @property
    def succeeded(self) -> int:
        return self.counts.get(ExtractionStatus.SUCCESS, 0)

    @property
    def failed(self) -> int:
        return self.total_rows - self.succeeded

    def describe(self) -> str:
        """One-line human summary, e.g. ``11 rows: 10 succeeded, 1 failed (not_found=1)``."""
        breakdown = ", ".join(
            f"{status.value}={self.counts[status]}"
            for status in ExtractionStatus
            if self.counts.get(status)
        )
        return (
            f"{self.total_rows} rows: {self.succeeded} succeeded, {self.failed} failed "
            f"({breakdown}) in {self.elapsed_seconds:.1f}s"
        )
