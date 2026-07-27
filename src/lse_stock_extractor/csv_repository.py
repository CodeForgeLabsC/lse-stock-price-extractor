"""Reading the supplied watchlist and writing the populated result CSV.

The output keeps the client's four original columns first and appends
operational columns after them, so the file stays readable by whatever
already consumes the input schema.

Reading is deliberately forgiving about presentation (BOM, header casing,
surrounding whitespace, trailing blank lines) and strict about structure
(the four required columns must exist). Anything wrong with an individual
*row* is not a read error — the row is still returned so it can be reported
in the output with an ``invalid_input`` status.
"""

from __future__ import annotations

import csv
import os
import tempfile
from collections.abc import Sequence
from pathlib import Path

from lse_stock_extractor.exceptions import InputDataError
from lse_stock_extractor.models import RowResult, WatchlistRow

COMPANY_NAME_COLUMN = "company name"
STOCK_CODE_COLUMN = "stock code"
TIMESTAMP_COLUMN = "timestamp"
VALUE_COLUMN = "value"

REQUIRED_COLUMNS: tuple[str, ...] = (
    COMPANY_NAME_COLUMN,
    STOCK_CODE_COLUMN,
    TIMESTAMP_COLUMN,
    VALUE_COLUMN,
)

OUTPUT_COLUMNS: tuple[str, ...] = (
    *REQUIRED_COLUMNS,
    "currency",
    "status",
    "error_message",
    "source_url",
)

# "\n" keeps each record on one physical line and avoids stray CR bytes in a
# file that is read on Linux and in Git as often as it is opened in a spreadsheet.
_LINE_TERMINATOR = "\n"


def read_watchlist(path: Path) -> list[WatchlistRow]:
    """Read the watchlist, preserving input order.

    Raises:
        InputDataError: the path is unusable or the required columns are absent.
    """
    if not path.exists():
        raise InputDataError(f"Input file does not exist: {path}")
    if not path.is_file():
        raise InputDataError(f"Input path is not a regular file: {path}")

    try:
        # utf-8-sig transparently drops a BOM if a spreadsheet export added one.
        with path.open(newline="", encoding="utf-8-sig") as handle:
            records = list(csv.reader(handle))
    except UnicodeDecodeError as exc:
        raise InputDataError(f"Input file is not valid UTF-8: {path}") from exc
    except OSError as exc:
        raise InputDataError(f"Input file could not be read: {path} ({exc})") from exc

    if not records:
        raise InputDataError(f"Input file is empty: {path}")

    column_index = _map_required_columns(records[0], path)
    return _build_rows(records[1:], column_index)


def _map_required_columns(header: Sequence[str], path: Path) -> dict[str, int]:
    """Locate each required column, tolerating header casing and padding."""
    seen = {name.strip().lower(): index for index, name in enumerate(header)}
    missing = [name for name in REQUIRED_COLUMNS if name not in seen]
    if missing:
        raise InputDataError(
            f"Input file {path} is missing required column(s): {', '.join(missing)}. "
            f"Expected: {', '.join(REQUIRED_COLUMNS)}"
        )
    return {name: seen[name] for name in REQUIRED_COLUMNS}


def _build_rows(
    records: Sequence[Sequence[str]], column_index: dict[str, int]
) -> list[WatchlistRow]:
    """Turn raw records into watchlist rows, dropping only fully blank lines.

    Duplicate stock codes are kept as separate rows and looked up independently,
    so a duplicated watchlist entry produces a duplicated output row rather than
    being silently collapsed.
    """
    rows: list[WatchlistRow] = []
    for record in records:
        if not any(field.strip() for field in record):
            continue
        rows.append(
            WatchlistRow(
                company_name=_field(record, column_index[COMPANY_NAME_COLUMN]),
                stock_code=_field(record, column_index[STOCK_CODE_COLUMN]),
                row_number=len(rows) + 1,
            )
        )
    return rows


def _field(record: Sequence[str], index: int) -> str:
    """Read a column verbatim, treating a short record as an empty cell."""
    return record[index] if index < len(record) else ""


def write_results(path: Path, results: Sequence[RowResult]) -> None:
    """Write results to ``path`` atomically, preserving the order given.

    The rows are rendered to a temporary file in the destination directory and
    then moved into place with ``os.replace``, so a reader never observes a
    half-written file and a crash mid-run cannot corrupt a previous result.
    """
    path.parent.mkdir(parents=True, exist_ok=True)

    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp"
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle, lineterminator=_LINE_TERMINATOR)
            writer.writerow(OUTPUT_COLUMNS)
            writer.writerows(_serialise(result) for result in results)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, path)
    except BaseException:
        # Deliberately broader than Exception: a KeyboardInterrupt mid-write
        # must still not leave a stray temporary file beside the client's
        # results. Nothing is swallowed — the failure is re-raised unchanged.
        temporary_path.unlink(missing_ok=True)
        raise


def _serialise(result: RowResult) -> list[str]:
    """Render one result as output cells; unknown values stay empty, never zero."""
    return [
        result.company_name,
        result.stock_code,
        result.collected_at,
        "" if result.value is None else str(result.value),
        result.currency or "",
        result.status.value,
        result.error_message or "",
        result.source_url or "",
    ]
