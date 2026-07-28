"""Command-line entry point.

Exit codes are part of the contract so a scheduler can act on them:

===== ===========================================================
Code  Meaning
===== ===========================================================
0     Every row succeeded.
1     Fatal error — no output was written.
2     Output was written, but at least one row failed.
===== ===========================================================

Exit code 2 is the *expected* result for the supplied watchlist, because it
intentionally contains the invalid ticker ``NON``. It signals "review the
failed rows", not "the run crashed".
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from lse_stock_extractor import __version__
from lse_stock_extractor.config import LOG_LEVELS, RunConfig
from lse_stock_extractor.csv_repository import read_watchlist, write_results
from lse_stock_extractor.dashboard import write_dashboard
from lse_stock_extractor.exceptions import FatalError
from lse_stock_extractor.logging_config import configure_logging
from lse_stock_extractor.lse.client import LseClient
from lse_stock_extractor.models import ExtractionStatus, RowResult, RunSummary
from lse_stock_extractor.service import (
    DEFAULT_MAX_RETRIES,
    StockExtractionService,
)

logger = logging.getLogger(__name__)

EXIT_SUCCESS = 0
EXIT_FATAL = 1
EXIT_COMPLETED_WITH_FAILURES = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m lse_stock_extractor",
        description=(
            "Collect the latest values displayed on the London Stock Exchange website "
            "for a watchlist of equities and write a timestamped CSV."
        ),
        epilog=(
            "Exit codes: 0 = all rows succeeded, 1 = fatal error (no output written), "
            "2 = output written but one or more rows failed. The supplied watchlist "
            "contains the deliberately invalid ticker NON, so exit code 2 is the "
            "expected result of a normal run."
        ),
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument(
        "--input", type=Path, required=True, help="Watchlist CSV to read. Never modified."
    )
    parser.add_argument("--output", type=Path, required=True, help="Result CSV to write.")

    # The default is declared on --headless only. Repeating it on --headed
    # would make the help print "(default: True)" against the flag that turns
    # headless off, which reads as a contradiction.
    display = parser.add_mutually_exclusive_group()
    display.add_argument(
        "--headless",
        dest="headless",
        action="store_true",
        default=True,
        help="Run the browser without a visible window.",
    )
    display.add_argument(
        "--headed",
        dest="headless",
        action="store_false",
        default=argparse.SUPPRESS,
        help="Show the browser window, useful for a demonstration.",
    )

    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=30.0,
        help="Per-page timeout for navigation and readiness waits.",
    )
    parser.add_argument(
        "--max-retries",
        type=int,
        default=DEFAULT_MAX_RETRIES,
        help="Retries for transient failures only. Missing tickers are never retried.",
    )
    parser.add_argument(
        "--log-level", default="INFO", choices=LOG_LEVELS, help="Logging verbosity."
    )
    parser.add_argument(
        "--artifacts-dir",
        type=Path,
        default=Path("artifacts"),
        help="Where failure screenshots and debug traces are written.",
    )
    parser.add_argument(
        "--dashboard",
        type=Path,
        default=None,
        help=(
            "Also write a self-contained HTML dashboard of the run to this path. "
            "It embeds the output CSV behind a download button."
        ),
    )
    parser.add_argument(
        "--trace",
        action="store_true",
        help="Record a full Playwright trace for the run. Larger; for debugging.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the extraction and return the process exit code."""
    args = build_parser().parse_args(argv)
    configure_logging(args.log_level)

    try:
        config = RunConfig(
            input_path=args.input,
            output_path=args.output,
            headless=args.headless,
            timeout_seconds=args.timeout_seconds,
            max_retries=args.max_retries,
            log_level=args.log_level,
            artifacts_dir=args.artifacts_dir,
            trace=args.trace,
            dashboard_path=args.dashboard,
        ).validate()
        results, summary = _run(config)
    except FatalError as exc:
        logger.error("%s", exc)
        return EXIT_FATAL
    except KeyboardInterrupt:
        logger.warning("Interrupted before the output was written")
        return EXIT_FATAL

    _print_summary(config, results, summary)
    return EXIT_SUCCESS if summary.failed == 0 else EXIT_COMPLETED_WITH_FAILURES


def _run(config: RunConfig) -> tuple[list[RowResult], RunSummary]:
    """Read, collect and write. The browser is closed on every path."""
    logger.info("lse-stock-extractor %s starting", __version__)
    logger.info("Input:  %s", config.input_path)
    logger.info("Output: %s", config.output_path)

    rows = read_watchlist(config.input_path)
    logger.info("Read %d watchlist row(s)", len(rows))

    with LseClient(
        headless=config.headless,
        timeout_seconds=config.timeout_seconds,
        artifacts_dir=config.artifacts_dir,
        trace=config.trace,
    ) as client:
        service = StockExtractionService(client, max_retries=config.max_retries)
        results, summary = service.collect(rows)

    write_results(config.output_path, results)
    logger.info("Wrote %d row(s) to %s", len(results), config.output_path)

    if config.dashboard_path is not None:
        write_dashboard(config.dashboard_path, results, config.output_path)
        logger.info("Wrote dashboard to %s", config.dashboard_path)

    return results, summary


def _print_summary(config: RunConfig, results: list[RowResult], summary: RunSummary) -> None:
    """Write a concise, human-readable run summary to stdout."""
    print(f"\nLondon Stock Exchange extraction — {summary.describe()}")
    print(f"Output: {config.output_path}")
    if config.dashboard_path is not None:
        print(f"Dashboard: {config.dashboard_path}")

    failures = [result for result in results if not result.succeeded]
    if not failures:
        return

    print(f"\n{len(failures)} row(s) need review:")
    for result in failures:
        print(
            f"  {result.stock_code:<8} {result.status.value:<18} "
            f"{result.error_message or ''} ({result.company_name})"
        )
    if any(result.status is ExtractionStatus.NOT_FOUND for result in failures):
        print(
            "\nNote: a not_found row means no LSE instrument carries that code. "
            "The supplied watchlist includes NON as a deliberate negative test."
        )


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
