"""Every londonstockexchange.com-specific string the application depends on.

When the site changes, this is the only module that should need editing.

Verified against the live site on 27 July 2026 (site release 1.113.0). The
notes below record what was actually observed, so a future maintainer can tell
a deliberate choice from a guess.

Navigation
    ``/stock/<TICKER>/<slug>/company-page`` resolves on the ticker segment
    alone; the slug is cosmetic and the Angular app rewrites the URL to the
    canonical one. ``BT.A`` and ``BP.`` work verbatim in the path, so ticker
    punctuation needs no special representation.

    Direct navigation is preferred over the site's quick-search box for three
    reasons: it is one page load per instrument rather than three, it is
    deterministic, and the search box returns *fuzzy* matches — searching
    ``BP.`` also offers ``BP.A`` and ``BP.B``, and searching ``NON`` offers
    ``ARBN`` and ``CTYA``. Any search-based flow would still have to filter for
    an exact ticker, so it adds traffic and risk without adding certainty.

Not found
    An unknown ticker is redirected client-side away from ``/stock/`` to the
    price-explorer page. Observed identically for ``NON``, ``ZZZZ9`` and
    ``NOTATICKER``, so "the URL left /stock/" is the not-found signal.

Identity
    The widget publishes schema.org microdata: ``[itemprop="tickerSymbol"]``
    holds the instrument's own ticker. That is the strongest available identity
    check and is asserted to equal the requested code before any value is read.

Price
    ``#ticker .price-container`` holds only the current price, the percentage
    change and the net change. Open / Last close, High / Low and Bid / Offer
    live in separate ``.ticker-item`` blocks outside it, so scoping to
    ``.price-container`` structurally excludes the fields that must never be
    mistaken for the current value.

Cookie banner
    The app ships an ``app-cookie-policy-banner`` component, but it did not
    render during research from this environment. Dismissal is therefore
    implemented as best-effort and never fails a row.
"""

from __future__ import annotations

from urllib.parse import quote

BASE_URL = "https://www.londonstockexchange.com"

#: Path prefix that indicates the browser is still on an instrument page.
INSTRUMENT_PATH_PREFIX = "/stock/"

#: The slug is ignored by the site's router; a neutral placeholder keeps the
#: request honest rather than implying we know the company's canonical slug.
_SLUG_PLACEHOLDER = "company"

# --- Instrument page -------------------------------------------------------

TICKER_WIDGET = "#ticker"

#: schema.org microdata carrying the instrument's own ticker — identity check.
INSTRUMENT_SYMBOL = "#ticker [itemprop='tickerSymbol']"

#: Instrument description, e.g. "ORD USD0.20 20/21".
INSTRUMENT_DESCRIPTION = "#ticker [itemprop='name']"

#: Company heading rendered above the widget.
COMPANY_HEADING = "app-company-hero h1"

#: Preferred current-price locator, scoped inside .price-container.
PRICE_VALUE = "#ticker .price-container .last-price .price-tag"

#: Single fallback: the same element's parent, still inside .price-container so
#: it cannot reach the open, high/low or bid/offer figures.
PRICE_VALUE_FALLBACK = "#ticker .price-container .last-price"

#: Unit label, rendered as "Price (GBX)".
CURRENCY_LABEL = "#ticker .price-container .currency-label"

#: "As at 27.07.26 20:03:28 BST - All data delayed at least 15 minutes".
MARKET_TIMESTAMP = "#ticker .ticker-item.delay"

#: "Trading Status: Normal - Closed".
TRADING_STATUS = "#ticker .trading-status"

# --- Cookie consent --------------------------------------------------------

COOKIE_BANNER = "app-cookie-policy-banner"
COOKIE_ACCEPT_BUTTON = "#onetrust-accept-btn-handler"
COOKIE_ACCEPT_LABELS = ("Accept all cookies", "Accept all", "Accept")


def instrument_url(lookup_code: str) -> str:
    """Build the instrument page URL for a stock code.

    The code is percent-encoded so an unexpected value cannot inject extra path
    segments. Unreserved characters — including the ``.`` in ``BT.A`` and
    ``BP.`` — pass through unchanged.
    """
    encoded = quote(lookup_code, safe="")
    return f"{BASE_URL}{INSTRUMENT_PATH_PREFIX}{encoded}/{_SLUG_PLACEHOLDER}/company-page"


def is_instrument_url(url: str) -> bool:
    """Whether the browser is still on an instrument page rather than redirected away."""
    return INSTRUMENT_PATH_PREFIX in url
