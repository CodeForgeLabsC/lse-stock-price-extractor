"""Parsing of the text the LSE instrument page displays.

Kept free of Playwright so the rules can be tested directly against strings
captured from the real site.

Two decisions are deliberate:

*   Values go through :class:`~decimal.Decimal`, never ``float``. A share price
    is a decimal quantity and binary floating point would silently perturb the
    last digit of a figure the client expects to match the website exactly.
*   The displayed unit is returned **verbatim**. ``GBX`` (pence) and ``GBP``
    (pounds) differ by a factor of 100, and ``GBp`` is a real spelling of
    pence, so upper-casing or "tidying" the unit would corrupt its meaning.
    No conversion is ever performed.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from lse_stock_extractor.exceptions import PriceParseError, PriceUnavailableError

# Markers the site (like most market pages) uses to mean "there is no figure".
# Matched case-insensitively against the whole trimmed cell.
_UNAVAILABLE_MARKERS = frozenset(
    {"", "-", "--", "---", "–", "—", "n/a", "n.a.", "na", "nil", "not available"}
)

# Thousands separators are grouped, e.g. "1,551.20". Requiring the grouping to
# be well formed stops a mangled cell such as "1,55,1.20" being read as a price.
_NUMBER_PATTERN = re.compile(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?")

# A displayed unit is a short alphabetic code (GBX, GBp, GBP, USD, EUR) or a
# common currency symbol. Anything else is not something we are willing to
# label a currency.
_UNIT_PATTERN = re.compile(r"^(?:[A-Za-z]{2,4}|[£$€¥])$")

_PARENTHESISED = re.compile(r"\(([^)]+)\)")

# "As at 27.07.26 20:03:28 BST - All data delayed at least 15 minutes"
_MARKET_TIMESTAMP = re.compile(r"as at\s+(.+?)(?:\s+-\s+|$)", re.IGNORECASE)


def _normalise(raw: str | None) -> str:
    """Trim and collapse whitespace, including the non-breaking spaces the site emits."""
    if raw is None:
        return ""
    return " ".join(raw.replace(" ", " ").split())


def parse_price(raw: str | None) -> Decimal:
    """Parse a displayed price into a Decimal.

    Accepts an optional unit alongside the figure (``"120.15 GBX"``, ``"£1.20"``)
    because the site has been observed to render the unit in a sibling element
    and there is no guarantee it always will.

    Raises:
        PriceUnavailableError: the cell is blank or an explicit "no value" marker.
        PriceParseError: the cell holds something that is not a single price.
    """
    text = _normalise(raw)
    if text.lower() in _UNAVAILABLE_MARKERS:
        raise PriceUnavailableError("The page displayed no current value")

    numbers = _NUMBER_PATTERN.findall(text)
    if not numbers:
        raise PriceParseError(f"No numeric value found in displayed price {text!r}")
    if len(numbers) > 1:
        # Two figures in one cell means we are reading a range or a combined
        # field such as "Bid / Offer" — not the single current price.
        raise PriceParseError(f"Displayed price {text!r} contains more than one number")

    if "-" in text.split(numbers[0])[0]:
        raise PriceParseError(f"Displayed price {text!r} is negative")

    try:
        return Decimal(numbers[0].replace(",", ""))
    except InvalidOperation as exc:  # pragma: no cover - guarded by the pattern above
        raise PriceParseError(f"Displayed price {text!r} is not a valid decimal") from exc


def parse_currency(raw: str | None) -> str:
    """Extract the displayed unit, e.g. ``"Price (GBX)"`` -> ``"GBX"``.

    The unit is returned exactly as the site spells it. ``GBp`` stays ``GBp``.

    Raises:
        PriceParseError: no recognisable unit is present.
    """
    text = _normalise(raw)
    if not text:
        raise PriceParseError("No currency unit was displayed")

    parenthesised = _PARENTHESISED.search(text)
    candidate = parenthesised.group(1).strip() if parenthesised else text

    # Strip the label the site puts in front of the unit, without touching the
    # unit's own casing.
    if not parenthesised:
        candidate = re.sub(r"^price\b[:\s]*", "", candidate, flags=re.IGNORECASE).strip()

    if not _UNIT_PATTERN.match(candidate):
        raise PriceParseError(f"Unrecognised currency unit {text!r}")
    return candidate


def parse_market_timestamp(raw: str | None) -> str | None:
    """Extract the market-data timestamp the page publishes, if any.

    Returned verbatim as displayed (local exchange time, with its own zone
    abbreviation). It is deliberately *not* reformatted or converted to UTC and
    never substitutes for the collection timestamp.
    """
    text = _normalise(raw)
    if not text:
        return None
    match = _MARKET_TIMESTAMP.search(text)
    if not match:
        return None
    return match.group(1).strip() or None
