"""Tests for the HTML dashboard and its embedded CSV export."""

from __future__ import annotations

import base64
import csv
import re
from decimal import Decimal
from pathlib import Path

import pytest

from lse_stock_extractor.csv_repository import write_results
from lse_stock_extractor.dashboard import (
    render_dashboard,
    summarise_statuses,
    write_dashboard,
)
from lse_stock_extractor.models import ExtractionStatus, RowResult

COLLECTED_AT = "2026-07-28T07:24:17Z"
CSV_BYTES = b"company name,stock code,timestamp,value\nVODAFONE GROUP PLC,VOD,x,119.45\n"


def success(
    company: str = "VODAFONE GROUP PLC",
    code: str = "VOD",
    value: str = "119.45",
    currency: str = "GBX",
) -> RowResult:
    return RowResult(
        company_name=company,
        stock_code=code,
        collected_at=COLLECTED_AT,
        status=ExtractionStatus.SUCCESS,
        value=Decimal(value),
        currency=currency,
        source_url=f"https://www.londonstockexchange.com/stock/{code}/x/company-page",
    )


def failure(
    company: str = "NON EXISTING COMPANY LLC",
    code: str = "NON",
    status: ExtractionStatus = ExtractionStatus.NOT_FOUND,
    message: str = "No matching LSE equity instrument was found",
) -> RowResult:
    return RowResult(
        company_name=company,
        stock_code=code,
        collected_at=COLLECTED_AT,
        status=status,
        error_message=message,
    )


def render(results: list[RowResult] | None = None, csv_bytes: bytes = CSV_BYTES) -> str:
    return render_dashboard(
        results if results is not None else [success(), failure()],
        csv_bytes=csv_bytes,
        csv_filename="latest_stock_values.csv",
    )


def extract_download(page: str) -> tuple[str, bytes]:
    """Return the download filename and the decoded embedded CSV."""
    match = re.search(r'href="data:text/csv;base64,([^"]+)"\s*download="([^"]+)"', page)
    assert match is not None, "the page must expose a CSV download control"
    return match.group(2), base64.b64decode(match.group(1))


class TestCsvExport:
    def test_page_exposes_a_download_control(self) -> None:
        assert "Download CSV" in render()

    def test_embedded_csv_is_byte_identical_to_the_source(self) -> None:
        """A re-serialisation could silently differ from the file on disk."""
        _, decoded = extract_download(render())

        assert decoded == CSV_BYTES

    def test_download_uses_the_output_filename(self) -> None:
        filename, _ = extract_download(render())

        assert filename == "latest_stock_values.csv"

    def test_export_survives_utf8_content(self) -> None:
        payload = "company name\nSOCIÉTÉ EXAMPLE PLC\n".encode()
        _, decoded = extract_download(render(csv_bytes=payload))

        assert decoded.decode("utf-8") == "company name\nSOCIÉTÉ EXAMPLE PLC\n"

    def test_export_round_trips_through_a_csv_reader(self) -> None:
        _, decoded = extract_download(render())
        rows = list(csv.reader(decoded.decode("utf-8").splitlines()))

        assert rows[0][:2] == ["company name", "stock code"]

    def test_export_matches_the_file_written_by_the_repository(self, tmp_path: Path) -> None:
        """End to end: what the button hands over is what write_results produced."""
        results = [success(), failure()]
        csv_path = tmp_path / "out.csv"
        write_results(csv_path, results)
        page_path = tmp_path / "dashboard.html"

        write_dashboard(page_path, results, csv_path)

        _, decoded = extract_download(page_path.read_text(encoding="utf-8"))
        assert decoded == csv_path.read_bytes()


class TestRendering:
    def test_every_row_appears(self) -> None:
        page = render([success(code="VOD"), success(code="BT.A"), failure()])

        for code in ("VOD", "BT.A", "NON"):
            assert f">{code}</span>" in page

    def test_rows_keep_input_order(self) -> None:
        page = render([success(code="VOD"), success(code="LLOY"), success(code="HSBA")])
        positions = [page.index(f">{code}</span>") for code in ("VOD", "LLOY", "HSBA")]

        assert positions == sorted(positions)

    def test_ticker_punctuation_is_preserved(self) -> None:
        page = render([success(code="BT.A"), success(code="BP.")])

        assert ">BT.A</span>" in page
        assert ">BP.</span>" in page

    def test_value_and_unit_are_shown_for_a_collected_row(self) -> None:
        page = render([success(value="1546.00", currency="GBX")])

        assert "1546.00" in page
        assert "GBX" in page

    def test_displayed_precision_is_preserved(self) -> None:
        assert "1086.00" in render([success(value="1086.00")])

    def test_a_failed_row_shows_no_value_and_no_zero(self) -> None:
        page = render([failure()])

        assert "not recorded" in page
        assert "0.00" not in page

    def test_a_failed_row_shows_its_reason(self) -> None:
        assert "No matching LSE equity instrument was found" in render([failure()])

    def test_state_is_conveyed_in_words_not_only_colour(self) -> None:
        page = render([success(), failure()])

        assert "Collected" in page
        assert "Not found" in page

    def test_review_panel_lists_failures(self) -> None:
        page = render([success(), failure()])

        assert 'id="review-h"' in page
        assert "watchlist stays complete" in page

    def test_review_panel_is_omitted_when_everything_succeeded(self) -> None:
        """The stat tile keeps its label; only the panel is conditional."""
        page = render([success()])

        assert 'id="review-h"' not in page
        assert "<dt>Needs review</dt>" in page

    def test_exit_code_reflects_the_run(self) -> None:
        assert "exit code &nbsp;<b>2</b>" in render([success(), failure()])
        assert "exit code &nbsp;<b>0</b>" in render([success()])

    def test_counts_are_reported(self) -> None:
        page = render([success(), success(), failure()])

        assert "<dd>3</dd>" in page
        assert "<dd>2</dd>" in page
        assert "<dd>1</dd>" in page

    @pytest.mark.parametrize(
        "status",
        [
            ExtractionStatus.UNAVAILABLE,
            ExtractionStatus.INVALID_INPUT,
            ExtractionStatus.NAVIGATION_ERROR,
            ExtractionStatus.TIMEOUT,
            ExtractionStatus.PARSE_ERROR,
            ExtractionStatus.UNEXPECTED_ERROR,
        ],
    )
    def test_every_failure_status_renders(self, status: ExtractionStatus) -> None:
        page = render([failure(status=status, message="something went wrong")])

        assert "not recorded" in page
        assert "pill--" in page

    def test_empty_result_set_still_renders_a_valid_page(self) -> None:
        page = render([])

        assert "<title>" in page
        assert 'id="review-h"' not in page
        assert "<dd>0</dd>" in page


class TestSafety:
    def test_company_names_are_escaped(self) -> None:
        page = render([success(company='<script>alert("x")</script>')])

        assert "<script>alert" not in page
        assert "&lt;script&gt;" in page

    def test_error_messages_are_escaped(self) -> None:
        page = render([failure(message='<img src=x onerror="alert(1)">')])

        assert "onerror=" not in page or "&lt;img" in page

    def test_source_urls_are_escaped(self) -> None:
        result = RowResult(
            company_name="X PLC",
            stock_code="X",
            collected_at=COLLECTED_AT,
            status=ExtractionStatus.SUCCESS,
            value=Decimal("1"),
            currency="GBX",
            source_url='https://example.test/"><script>alert(1)</script>',
        )
        page = render([result])

        assert "<script>alert(1)</script>" not in page

    def test_page_is_self_contained(self) -> None:
        """A strict CSP and offline viewing both require no external requests."""
        page = render()

        assert "<script" not in page
        assert "http-equiv" not in page
        for marker in ('src="http', 'href="http://cdn', "@import", "fonts.googleapis"):
            assert marker not in page

    def test_no_unresolved_template_placeholders(self) -> None:
        page = render()

        assert "{" not in page.split("<style>")[0]
        assert "None" not in page.split("<style>")[1].split("</style>")[1]

    def test_no_control_characters_leak_into_the_page(self) -> None:
        """Guards the CSS escape bug where an arrow glyph rendered as digits."""
        page = render()
        stray = [c for c in page if ord(c) < 32 and c not in "\n\r\t"]

        assert stray == []


class TestWriteDashboard:
    def test_writes_the_file(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "out.csv"
        write_results(csv_path, [success()])
        destination = tmp_path / "dashboard.html"

        write_dashboard(destination, [success()], csv_path)

        assert destination.is_file()
        assert destination.read_text(encoding="utf-8").startswith("<title>")

    def test_creates_missing_parent_directories(self, tmp_path: Path) -> None:
        csv_path = tmp_path / "out.csv"
        write_results(csv_path, [success()])
        destination = tmp_path / "nested" / "deep" / "dashboard.html"

        write_dashboard(destination, [success()], csv_path)

        assert destination.is_file()

    def test_is_written_as_utf8(self, tmp_path: Path) -> None:
        results = [success(company="SOCIÉTÉ EXAMPLE PLC")]
        csv_path = tmp_path / "out.csv"
        write_results(csv_path, results)
        destination = tmp_path / "dashboard.html"

        write_dashboard(destination, results, csv_path)

        assert "SOCIÉTÉ EXAMPLE PLC" in destination.read_text(encoding="utf-8")


def test_summarise_statuses_counts_by_status() -> None:
    counts = summarise_statuses([success(), success(), failure()])

    assert counts == {"success": 2, "not_found": 1}
