"""Validated run configuration.

Every check that can be made before a browser is launched is made here, so a
mistyped path or an unusable output location fails in under a second rather
than after the first page load.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from lse_stock_extractor.exceptions import ConfigurationError

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


@dataclass(frozen=True, slots=True)
class RunConfig:
    """Everything one run needs, already validated."""

    input_path: Path
    output_path: Path
    headless: bool = True
    timeout_seconds: float = 30.0
    max_retries: int = 2
    log_level: str = "INFO"
    artifacts_dir: Path = Path("artifacts")
    trace: bool = False
    dashboard_path: Path | None = None

    def validate(self) -> RunConfig:
        """Return self once every precondition holds.

        Raises:
            ConfigurationError: any argument or path is unusable.
        """
        self._validate_input()
        self._validate_output()
        self._validate_dashboard()
        self._validate_numbers()
        self._validate_log_level()
        self._validate_artifacts_dir()
        return self

    def _validate_input(self) -> None:
        if not self.input_path.exists():
            raise ConfigurationError(f"Input file does not exist: {self.input_path}")
        if not self.input_path.is_file():
            raise ConfigurationError(f"Input path is not a regular file: {self.input_path}")

    def _validate_output(self) -> None:
        # Compare resolved paths so a relative and an absolute spelling of the
        # same file cannot slip through and overwrite the client's input.
        if _same_file(self.input_path, self.output_path):
            raise ConfigurationError(
                f"Output path must differ from the input path: {self.output_path}"
            )
        parent = self.output_path.parent
        try:
            parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConfigurationError(
                f"Output directory cannot be created: {parent} ({exc})"
            ) from exc
        if not parent.is_dir():
            raise ConfigurationError(f"Output directory is not a directory: {parent}")

    def _validate_dashboard(self) -> None:
        if self.dashboard_path is None:
            return
        for name, other in (("input", self.input_path), ("output", self.output_path)):
            if _same_file(self.dashboard_path, other):
                raise ConfigurationError(
                    f"Dashboard path must differ from the {name} path: {self.dashboard_path}"
                )
        parent = self.dashboard_path.parent
        try:
            parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConfigurationError(
                f"Dashboard directory cannot be created: {parent} ({exc})"
            ) from exc

    def _validate_numbers(self) -> None:
        if self.timeout_seconds <= 0:
            raise ConfigurationError("--timeout-seconds must be greater than zero")
        if self.max_retries < 0:
            raise ConfigurationError("--max-retries cannot be negative")

    def _validate_log_level(self) -> None:
        if self.log_level.upper() not in LOG_LEVELS:
            raise ConfigurationError(
                f"Unknown log level {self.log_level!r}; expected one of {', '.join(LOG_LEVELS)}"
            )

    def _validate_artifacts_dir(self) -> None:
        try:
            self.artifacts_dir.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ConfigurationError(
                f"Artifacts directory cannot be created: {self.artifacts_dir} ({exc})"
            ) from exc


def _same_file(left: Path, right: Path) -> bool:
    """Whether two paths point at the same file, tolerating a missing target."""
    try:
        if left.exists() and right.exists():
            return left.samefile(right)
    except OSError:
        pass
    return left.resolve() == right.resolve()
