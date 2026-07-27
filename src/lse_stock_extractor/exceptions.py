"""Domain exceptions.

Two things are encoded on the exception classes themselves so that callers do
not need a growing ``if isinstance(...)`` chain:

``status``
    the :class:`~lse_stock_extractor.models.ExtractionStatus` the row is
    recorded with when the failure reaches the service.

``transient``
    whether retrying the same request could plausibly succeed. Only genuinely
    transient failures are retried; a missing ticker is retried zero times.

Playwright exceptions never escape the LSE client — they are translated into
these types at the boundary so the rest of the application stays free of
browser internals.
"""

from __future__ import annotations

from typing import ClassVar

from lse_stock_extractor.models import ExtractionStatus


class LseExtractorError(Exception):
    """Base class for every error this application raises deliberately."""


class FatalError(LseExtractorError):
    """A run cannot start or continue at all. Surfaces as CLI exit code 1."""


class ConfigurationError(FatalError):
    """Invalid CLI arguments, paths, or run configuration."""


class InputDataError(FatalError):
    """The input CSV is structurally unusable, e.g. required headers are missing."""


class RowExtractionError(LseExtractorError):
    """A single watchlist row failed. The run continues with the remaining rows."""

    status: ClassVar[ExtractionStatus] = ExtractionStatus.UNEXPECTED_ERROR
    transient: ClassVar[bool] = False


class InvalidRowError(RowExtractionError):
    """The row cannot be looked up because the supplied data is incomplete."""

    status: ClassVar[ExtractionStatus] = ExtractionStatus.INVALID_INPUT


class InstrumentNotFoundError(RowExtractionError):
    """No LSE equity instrument matches the requested stock code."""

    status: ClassVar[ExtractionStatus] = ExtractionStatus.NOT_FOUND


class PriceUnavailableError(RowExtractionError):
    """The instrument page loaded but publishes no usable current value."""

    status: ClassVar[ExtractionStatus] = ExtractionStatus.UNAVAILABLE


class PriceParseError(RowExtractionError):
    """A value was displayed but could not be interpreted as a price."""

    status: ClassVar[ExtractionStatus] = ExtractionStatus.PARSE_ERROR


class NavigationError(RowExtractionError):
    """The browser could not reach or render the requested page."""

    status: ClassVar[ExtractionStatus] = ExtractionStatus.NAVIGATION_ERROR
    transient: ClassVar[bool] = True


class ExtractionTimeoutError(RowExtractionError):
    """A page or locator did not become ready within the configured timeout."""

    status: ClassVar[ExtractionStatus] = ExtractionStatus.TIMEOUT
    transient: ClassVar[bool] = True
