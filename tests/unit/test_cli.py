"""Tests for argument parsing, configuration validation and exit codes.

``main`` is exercised with the browser client patched out, so no test here
launches Chromium or contacts the website.
"""

from __future__ import annotations

import csv
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar

import pytest

from lse_stock_extractor import cli
from lse_stock_extractor.config import RunConfig
from lse_stock_extractor.exceptions import ConfigurationError, InstrumentNotFoundError
from lse_stock_extractor.models import PriceQuote

WATCHLIST_CSV = """company name,stock code,timestamp,value
VODAFONE GROUP PLC,VOD,,
BT GROUP PLC,BT.A,,
BP PLC,BP.,,
NON EXISTING COMPANY LLC,NON,,
"""


@pytest.fixture
def watchlist(tmp_path: Path) -> Path:
    path = tmp_path / "input.csv"
    path.write_text(WATCHLIST_CSV, encoding="utf-8")
    return path


class StubClient:
    """Stands in for LseClient, including its context-manager contract."""

    instances: ClassVar[list[StubClient]] = []

    def __init__(self, **kwargs: Any) -> None:
        self.kwargs = kwargs
        self.closed = False
        StubClient.instances.append(self)

    def __enter__(self) -> StubClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.closed = True

    def fetch_quote(self, lookup_code: str) -> PriceQuote:
        if lookup_code == "NON":
            raise InstrumentNotFoundError("No matching LSE equity instrument was found")
        return PriceQuote(
            value=Decimal("120.15"),
            currency="GBX",
            source_url=f"https://www.londonstockexchange.com/stock/{lookup_code}/x/company-page",
        )


@pytest.fixture
def stub_client(monkeypatch: pytest.MonkeyPatch) -> type[StubClient]:
    StubClient.instances = []
    monkeypatch.setattr(cli, "LseClient", StubClient)
    return StubClient


def read_output(path: Path) -> list[list[str]]:
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle))


class TestArgumentParsing:
    def test_help_is_available(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit) as exit_info:
            cli.build_parser().parse_args(["--help"])

        assert exit_info.value.code == 0
        assert "--input" in capsys.readouterr().out

    def test_help_documents_the_exit_codes(self, capsys: pytest.CaptureFixture[str]) -> None:
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args(["--help"])
        out = capsys.readouterr().out

        assert "Exit codes" in out
        assert "NON" in out, "the expected exit code 2 must be explained"

    def test_headless_is_the_default(self) -> None:
        args = cli.build_parser().parse_args(["--input", "a.csv", "--output", "b.csv"])

        assert args.headless is True

    def test_headed_switches_the_browser_on(self) -> None:
        args = cli.build_parser().parse_args(["--input", "a.csv", "--output", "b.csv", "--headed"])

        assert args.headless is False

    def test_headless_and_headed_are_mutually_exclusive(self) -> None:
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args(
                ["--input", "a.csv", "--output", "b.csv", "--headed", "--headless"]
            )

    def test_operational_options_are_parsed(self) -> None:
        args = cli.build_parser().parse_args(
            [
                "--input", "a.csv", "--output", "b.csv",
                "--timeout-seconds", "45",
                "--max-retries", "5",
                "--log-level", "DEBUG",
                "--artifacts-dir", "/tmp/art",
            ]
        )  # fmt: skip

        assert args.timeout_seconds == 45.0
        assert args.max_retries == 5
        assert args.log_level == "DEBUG"
        assert args.artifacts_dir == Path("/tmp/art")

    def test_input_and_output_are_required(self) -> None:
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args(["--input", "a.csv"])

    def test_an_unknown_log_level_is_rejected(self) -> None:
        with pytest.raises(SystemExit):
            cli.build_parser().parse_args(
                ["--input", "a.csv", "--output", "b.csv", "--log-level", "CHATTY"]
            )


class TestRunConfigValidation:
    def test_a_valid_configuration_passes(self, watchlist: Path, tmp_path: Path) -> None:
        config = RunConfig(watchlist, tmp_path / "out.csv").validate()

        assert config.input_path == watchlist

    def test_missing_input_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError, match="does not exist"):
            RunConfig(tmp_path / "absent.csv", tmp_path / "out.csv").validate()

    def test_directory_as_input_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError, match="not a regular file"):
            RunConfig(tmp_path, tmp_path / "out.csv").validate()

    def test_output_equal_to_input_is_rejected(self, watchlist: Path) -> None:
        """Protects the client's source file from being overwritten."""
        with pytest.raises(ConfigurationError, match="must differ"):
            RunConfig(watchlist, watchlist).validate()

    def test_output_equal_to_input_by_another_spelling_is_rejected(self, watchlist: Path) -> None:
        indirect = watchlist.parent / "." / watchlist.name

        with pytest.raises(ConfigurationError, match="must differ"):
            RunConfig(watchlist, indirect).validate()

    def test_missing_output_directories_are_created(self, watchlist: Path, tmp_path: Path) -> None:
        RunConfig(watchlist, tmp_path / "nested" / "deep" / "out.csv").validate()

        assert (tmp_path / "nested" / "deep").is_dir()

    @pytest.mark.parametrize("timeout", [0.0, -1.0])
    def test_non_positive_timeout_is_rejected(
        self, watchlist: Path, tmp_path: Path, timeout: float
    ) -> None:
        with pytest.raises(ConfigurationError, match="timeout-seconds"):
            RunConfig(watchlist, tmp_path / "out.csv", timeout_seconds=timeout).validate()

    def test_negative_retries_are_rejected(self, watchlist: Path, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError, match="max-retries"):
            RunConfig(watchlist, tmp_path / "out.csv", max_retries=-1).validate()

    def test_unknown_log_level_is_rejected(self, watchlist: Path, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError, match="Unknown log level"):
            RunConfig(watchlist, tmp_path / "out.csv", log_level="CHATTY").validate()

    def test_artifacts_directory_is_created(self, watchlist: Path, tmp_path: Path) -> None:
        artifacts = tmp_path / "artifacts"

        RunConfig(watchlist, tmp_path / "out.csv", artifacts_dir=artifacts).validate()

        assert artifacts.is_dir()


class TestMainExitCodes:
    def test_all_rows_succeeding_exits_zero(
        self, tmp_path: Path, stub_client: type[StubClient]
    ) -> None:
        source = tmp_path / "ok.csv"
        source.write_text("company name,stock code,timestamp,value\nBP PLC,BP.,,\n", "utf-8")
        output = tmp_path / "out.csv"

        code = cli.main(
            ["--input", str(source), "--output", str(output), "--artifacts-dir", str(tmp_path)]
        )

        assert code == cli.EXIT_SUCCESS

    def test_a_failed_row_exits_two_and_still_writes_output(
        self, watchlist: Path, tmp_path: Path, stub_client: type[StubClient]
    ) -> None:
        """The documented outcome for the supplied watchlist."""
        output = tmp_path / "out.csv"

        code = cli.main(
            ["--input", str(watchlist), "--output", str(output), "--artifacts-dir", str(tmp_path)]
        )

        assert code == cli.EXIT_COMPLETED_WITH_FAILURES
        assert output.exists()

    def test_a_fatal_configuration_error_exits_one_and_writes_nothing(
        self, tmp_path: Path, stub_client: type[StubClient]
    ) -> None:
        output = tmp_path / "out.csv"

        code = cli.main(["--input", str(tmp_path / "absent.csv"), "--output", str(output)])

        assert code == cli.EXIT_FATAL
        assert not output.exists()

    def test_a_malformed_input_exits_one(
        self, tmp_path: Path, stub_client: type[StubClient]
    ) -> None:
        source = tmp_path / "bad.csv"
        source.write_text("wrong,headers\n1,2\n", encoding="utf-8")

        code = cli.main(
            ["--input", str(source), "--output", str(tmp_path / "out.csv"),
             "--artifacts-dir", str(tmp_path)]
        )  # fmt: skip

        assert code == cli.EXIT_FATAL


class TestMainOutput:
    def test_all_rows_are_written_in_order(
        self, watchlist: Path, tmp_path: Path, stub_client: type[StubClient]
    ) -> None:
        output = tmp_path / "out.csv"

        cli.main(
            ["--input", str(watchlist), "--output", str(output), "--artifacts-dir", str(tmp_path)]
        )

        written = read_output(output)
        assert [row[1] for row in written[1:]] == ["VOD", "BT.A", "BP.", "NON"]

    def test_the_invalid_row_is_reported_not_dropped(
        self, watchlist: Path, tmp_path: Path, stub_client: type[StubClient]
    ) -> None:
        output = tmp_path / "out.csv"

        cli.main(
            ["--input", str(watchlist), "--output", str(output), "--artifacts-dir", str(tmp_path)]
        )

        non_row = read_output(output)[-1]
        assert non_row[0] == "NON EXISTING COMPANY LLC"
        assert non_row[1] == "NON"
        assert non_row[3] == "", "a failed row must not carry a value"
        assert non_row[5] == "not_found"
        assert non_row[6] == "No matching LSE equity instrument was found"

    def test_the_input_file_is_never_modified(
        self, watchlist: Path, tmp_path: Path, stub_client: type[StubClient]
    ) -> None:
        before = watchlist.read_bytes()

        cli.main(
            ["--input", str(watchlist), "--output", str(tmp_path / "out.csv"),
             "--artifacts-dir", str(tmp_path)]
        )  # fmt: skip

        assert watchlist.read_bytes() == before

    def test_the_browser_is_closed_after_the_run(
        self, watchlist: Path, tmp_path: Path, stub_client: type[StubClient]
    ) -> None:
        cli.main(
            ["--input", str(watchlist), "--output", str(tmp_path / "out.csv"),
             "--artifacts-dir", str(tmp_path)]
        )  # fmt: skip

        assert stub_client.instances[0].closed is True

    def test_cli_options_are_passed_through_to_the_client(
        self, watchlist: Path, tmp_path: Path, stub_client: type[StubClient]
    ) -> None:
        cli.main(
            ["--input", str(watchlist), "--output", str(tmp_path / "out.csv"),
             "--headed", "--timeout-seconds", "12", "--artifacts-dir", str(tmp_path)]
        )  # fmt: skip

        kwargs = stub_client.instances[0].kwargs
        assert kwargs["headless"] is False
        assert kwargs["timeout_seconds"] == 12.0

    def test_summary_is_printed_and_names_the_failed_row(
        self,
        watchlist: Path,
        tmp_path: Path,
        stub_client: type[StubClient],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        cli.main(
            ["--input", str(watchlist), "--output", str(tmp_path / "out.csv"),
             "--artifacts-dir", str(tmp_path)]
        )  # fmt: skip

        out = capsys.readouterr().out
        assert "3 succeeded, 1 failed" in out
        assert "NON" in out
        assert "not_found" in out
