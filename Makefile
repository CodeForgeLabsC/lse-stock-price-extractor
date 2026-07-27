PYTHON ?= python3
VENV := .venv
BIN := $(VENV)/bin

INPUT ?= input/london_stock_exchange_input.csv
OUTPUT ?= output/latest_stock_values.csv

.PHONY: install browsers format lint typecheck test integration-test run clean

install:
	$(PYTHON) -m venv $(VENV)
	$(BIN)/python -m pip install --upgrade pip
	$(BIN)/python -m pip install -e ".[dev]"

browsers:
	$(BIN)/python -m playwright install chromium
	$(BIN)/python -m playwright install-deps chromium

format:
	$(BIN)/ruff format src tests
	$(BIN)/ruff check --fix src tests

lint:
	$(BIN)/ruff format --check src tests
	$(BIN)/ruff check src tests

typecheck:
	$(BIN)/mypy

test:
	$(BIN)/pytest

integration-test:
	$(BIN)/pytest -m integration

run:
	$(BIN)/python -m lse_stock_extractor --input $(INPUT) --output $(OUTPUT)

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache build dist src/*.egg-info
	find src tests -name __pycache__ -type d -prune -exec rm -rf {} +
	find artifacts -mindepth 1 ! -name .gitkeep -delete
