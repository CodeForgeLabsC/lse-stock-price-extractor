"""Logging setup.

Logs go to stderr so stdout stays free for the run summary, and the output CSV
is never mixed with diagnostics.
"""

from __future__ import annotations

import logging
import sys
import time

_FORMAT = "%(asctime)s %(levelname)-8s %(name)s | %(message)s"
_DATE_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def configure_logging(level: str = "INFO") -> None:
    """Send application logs to stderr, timestamped in UTC to match the CSV."""
    formatter = logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT)
    formatter.converter = time.gmtime

    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(level.upper())

    # Playwright's own logging is verbose and would drown the run narrative.
    logging.getLogger("playwright").setLevel(logging.WARNING)
