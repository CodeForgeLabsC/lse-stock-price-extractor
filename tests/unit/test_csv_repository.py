"""Tests for watchlist reading and result-CSV writing."""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path

import pytest

from lse_stock_extractor.csv_repository import (
    OUTPUT_COLUMNS,
    read_watchlist,
    write_results,
)
from lse_stock_extractor.exceptions import InputDataError
from lse_stock_extractor.models import ExtractionStatus, RowResult, WatchlistRow

COLLECTED_AT = "2026-07-27T09:15:00Z"

SUPPLIED_CSV = """company name,stock code,timestamp,value
VODAFONE GROUP PLC,VOD,,
LLOYDS BANKING GROUP PLC,LLOY,,
BT GROUP PLC,BT.A,,
BP PLC,BP.,,
NON EXISTING COMPANY LLC,NON,,
"""


def write_csv(tmp_path: Path, content: str, name: str = "input.csv") -> Path:
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")
    return path


class TestReadWatchlist:
    def test_reads_rows_in_order(self, tmp_path: Path) -> None:
        rows = read_watchlist(write_csv(tmp_path, SUPPLIED_CSV))

        assert [row.stock_code for row in rows] == ["VOD", "LLOY", "BT.A", "BP.", "NON"]
        assert [row.row_number for row in rows] == [1, 2, 3, 4, 5]
        assert rows[0].company_name == "VODAFONE GROUP PLC"

    def test_preserves_ticker_punctuation(self, tmp_path: Path) -> None:
        rows = read_watchlist(write_csv(tmp_path, SUPPLIED_CSV))
        codes = [row.stock_code for row in rows]

        assert "BT.A" in codes and "BTA" not in codes
        assert "BP." in codes and "BP" not in codes

    def test_blank_timestamp_and_value_columns_are_accepted(self, tmp_path: Path) -> None:
        assert len(read_watchlist(write_csv(tmp_path, SUPPLIED_CSV))) == 5

    def test_populated_timestamp_and_value_columns_are_ignored(self, tmp_path: Path) -> None:
        """A re-run over a previously populated file must not inherit stale readings."""
        content = (
            "company name,stock code,timestamp,value\n"
            "VODAFONE GROUP PLC,VOD,2020-01-01T00:00:00Z,999.99\n"
        )
        rows = read_watchlist(write_csv(tmp_path, content))

        assert len(rows) == 1
        assert not hasattr(rows[0], "value")

    def test_trailing_blank_lines_are_skipped(self, tmp_path: Path) -> None:
        rows = read_watchlist(write_csv(tmp_path, SUPPLIED_CSV + "\n,,,\n\n"))
        assert len(rows) == 5

    def test_header_casing_and_padding_are_tolerated(self, tmp_path: Path) -> None:
        content = "Company Name , STOCK CODE,Timestamp,Value\nVODAFONE GROUP PLC,VOD,,\n"
        rows = read_watchlist(write_csv(tmp_path, content))

        assert rows[0].stock_code == "VOD"

    def test_utf8_bom_is_tolerated(self, tmp_path: Path) -> None:
        path = tmp_path / "bom.csv"
        path.write_text(SUPPLIED_CSV, encoding="utf-8-sig")

        assert read_watchlist(path)[0].company_name == "VODAFONE GROUP PLC"

    def test_blank_company_name_is_read_and_left_for_row_level_reporting(
        self, tmp_path: Path
    ) -> None:
        content = "company name,stock code,timestamp,value\n,VOD,,\n"
        rows = read_watchlist(write_csv(tmp_path, content))

        assert len(rows) == 1
        assert rows[0].validation_error() == "Company name is empty"

    def test_blank_stock_code_is_read_and_left_for_row_level_reporting(
        self, tmp_path: Path
    ) -> None:
        content = "company name,stock code,timestamp,value\nSOME COMPANY PLC,,,\n"
        rows = read_watchlist(write_csv(tmp_path, content))

        assert rows[0].validation_error() == "Stock code is empty"

    def test_short_record_yields_empty_cells_rather_than_an_error(self, tmp_path: Path) -> None:
        content = "company name,stock code,timestamp,value\nSOME COMPANY PLC\n"
        rows = read_watchlist(write_csv(tmp_path, content))

        assert rows[0].stock_code == ""

    def test_duplicate_stock_codes_are_kept_as_separate_rows(self, tmp_path: Path) -> None:
        content = (
            "company name,stock code,timestamp,value\n"
            "VODAFONE GROUP PLC,VOD,,\n"
            "VODAFONE GROUP PLC,VOD,,\n"
        )
        rows = read_watchlist(write_csv(tmp_path, content))

        assert [row.row_number for row in rows] == [1, 2]

    def test_reading_does_not_modify_the_input_file(self, tmp_path: Path) -> None:
        path = write_csv(tmp_path, SUPPLIED_CSV)
        before = path.read_bytes()

        read_watchlist(path)

        assert path.read_bytes() == before

    @pytest.mark.parametrize(
        ("content", "missing"),
        [
            ("stock code,timestamp,value\nVOD,,\n", "company name"),
            ("company name,timestamp,value\nVODAFONE,,\n", "stock code"),
            ("company name,stock code\nVODAFONE,VOD\n", "timestamp"),
        ],
    )
    def test_missing_required_headers_are_rejected(
        self, tmp_path: Path, content: str, missing: str
    ) -> None:
        with pytest.raises(InputDataError, match=missing):
            read_watchlist(write_csv(tmp_path, content))

    def test_missing_file_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(InputDataError, match="does not exist"):
            read_watchlist(tmp_path / "absent.csv")

    def test_directory_path_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(InputDataError, match="not a regular file"):
            read_watchlist(tmp_path)

    def test_empty_file_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(InputDataError, match="empty"):
            read_watchlist(write_csv(tmp_path, ""))


def make_result(
    company: str = "VODAFONE GROUP PLC",
    code: str = "VOD",
    *,
    status: ExtractionStatus = ExtractionStatus.SUCCESS,
    value: Decimal | None = Decimal("72.40"),
    currency: str | None = "GBX",
    error_message: str | None = None,
    source_url: str | None = "https://www.londonstockexchange.com/stock/VOD",
) -> RowResult:
    return RowResult(
        company_name=company,
        stock_code=code,
        collected_at=COLLECTED_AT,
        status=status,
        value=value,
        currency=currency,
        error_message=error_message,
        source_url=source_url,
    )


def read_back(path: Path) -> list[list[str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))


class TestWriteResults:
    def test_writes_expected_header(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        write_results(path, [make_result()])

        assert read_back(path)[0] == list(OUTPUT_COLUMNS)
        assert read_back(path)[0][:4] == ["company name", "stock code", "timestamp", "value"]

    def test_successful_row_is_serialised_with_value_and_currency(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        write_results(path, [make_result()])

        assert read_back(path)[1] == [
            "VODAFONE GROUP PLC",
            "VOD",
            COLLECTED_AT,
            "72.40",
            "GBX",
            "success",
            "",
            "https://www.londonstockexchange.com/stock/VOD",
        ]

    def test_decimal_precision_is_preserved_verbatim(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        write_results(path, [make_result(value=Decimal("1234.500"))])

        assert read_back(path)[1][3] == "1234.500"

    def test_failed_row_keeps_value_and_currency_empty(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        write_results(
            path,
            [
                make_result(
                    company="NON EXISTING COMPANY LLC",
                    code="NON",
                    status=ExtractionStatus.NOT_FOUND,
                    value=None,
                    currency=None,
                    error_message="No matching LSE equity instrument was found",
                    source_url=None,
                )
            ],
        )

        assert read_back(path)[1] == [
            "NON EXISTING COMPANY LLC",
            "NON",
            COLLECTED_AT,
            "",
            "",
            "not_found",
            "No matching LSE equity instrument was found",
            "",
        ]

    def test_error_messages_containing_commas_and_quotes_round_trip(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        message = 'Timed out after 30s, waiting for "current price"'
        write_results(
            path,
            [make_result(status=ExtractionStatus.TIMEOUT, value=None, error_message=message)],
        )

        rows = read_back(path)
        assert rows[1][6] == message
        assert len(rows) == 2, "a quoted message must not spill onto extra physical lines"

    def test_row_order_is_preserved(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        codes = ["VOD", "LLOY", "HSBA", "BT.A", "BP.", "NON"]
        write_results(path, [make_result(code=code) for code in codes])

        assert [row[1] for row in read_back(path)[1:]] == codes

    def test_ticker_punctuation_survives_the_round_trip(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        write_results(path, [make_result(code="BT.A"), make_result(code="BP.")])

        assert [row[1] for row in read_back(path)[1:]] == ["BT.A", "BP."]

    def test_output_is_utf8(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        write_results(path, [make_result(company="SOCIÉTÉ EXAMPLE PLC")])

        assert "SOCIÉTÉ EXAMPLE PLC" in path.read_text(encoding="utf-8")

    def test_missing_parent_directories_are_created(self, tmp_path: Path) -> None:
        path = tmp_path / "nested" / "deeper" / "out.csv"
        write_results(path, [make_result()])

        assert path.exists()

    def test_existing_output_is_replaced_atomically(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        write_results(path, [make_result(code="VOD")])
        write_results(path, [make_result(code="LLOY")])

        assert [row[1] for row in read_back(path)[1:]] == ["LLOY"]

    def test_no_temporary_files_are_left_behind(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        write_results(path, [make_result()])

        assert [p.name for p in tmp_path.iterdir()] == ["out.csv"]

    def test_a_failed_write_leaves_the_previous_output_intact(self, tmp_path: Path) -> None:
        """Serialisation blowing up mid-write must not destroy the last good result."""
        path = tmp_path / "out.csv"
        write_results(path, [make_result(code="VOD")])

        class Exploding(list[RowResult]):
            def __iter__(self) -> object:  # type: ignore[override]
                raise RuntimeError("serialisation failed")

        with pytest.raises(RuntimeError):
            write_results(path, Exploding())

        assert [row[1] for row in read_back(path)[1:]] == ["VOD"]
        assert [p.name for p in tmp_path.iterdir()] == ["out.csv"]

    def test_empty_result_set_still_writes_a_valid_header(self, tmp_path: Path) -> None:
        path = tmp_path / "out.csv"
        write_results(path, [])

        assert read_back(path) == [list(OUTPUT_COLUMNS)]


class TestRoundTrip:
    def test_every_input_row_appears_in_the_output_in_order(self, tmp_path: Path) -> None:
        source = write_csv(tmp_path, SUPPLIED_CSV)
        rows = read_watchlist(source)
        destination = tmp_path / "out.csv"

        write_results(
            destination,
            [
                RowResult.failed(row, ExtractionStatus.NOT_FOUND, "not found", COLLECTED_AT)
                for row in rows
            ],
        )

        written = read_back(destination)[1:]
        assert len(written) == len(rows)
        assert [row[1] for row in written] == [row.stock_code for row in rows]

    def test_writing_output_never_touches_the_input(self, tmp_path: Path) -> None:
        source = write_csv(tmp_path, SUPPLIED_CSV)
        before = source.read_bytes()
        rows = read_watchlist(source)

        write_results(
            tmp_path / "out.csv",
            [RowResult.failed(row, ExtractionStatus.TIMEOUT, "slow", COLLECTED_AT) for row in rows],
        )

        assert source.read_bytes() == before


def test_watchlist_row_is_immutable() -> None:
    row = WatchlistRow(company_name="BP PLC", stock_code="BP.", row_number=1)
    with pytest.raises(AttributeError):
        row.stock_code = "BP"  # type: ignore[misc]
