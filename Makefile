PYTHON ?= python3
VENV := .venv
BIN := $(VENV)/bin

INPUT ?= input/london_stock_exchange_input.csv
OUTPUT ?= output/latest_stock_values.csv
DASHBOARD ?= output/dashboard.html
IMAGE ?= lse-stock-extractor

.DEFAULT_GOAL := help

.PHONY: help install browsers format lint typecheck test integration-test run run-headed \
        open-dashboard docker-build docker-run clean

help: ## Show the available targets
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-18s\033[0m %s\n", $$1, $$2}'

install: ## Create the virtualenv and install the package with dev dependencies
	$(PYTHON) -m venv $(VENV)
	$(BIN)/python -m pip install --upgrade pip
	$(BIN)/python -m pip install -e ".[dev]"

browsers: ## Download the Chromium build Playwright needs
	$(BIN)/python -m playwright install chromium

format: ## Apply formatting and safe lint fixes
	$(BIN)/ruff format src tests
	$(BIN)/ruff check --fix src tests

lint: ## Check formatting and lint rules without changing files
	$(BIN)/ruff format --check src tests
	$(BIN)/ruff check src tests

typecheck: ## Run mypy in strict mode
	$(BIN)/mypy

test: ## Run the default suite (never contacts the live website)
	$(BIN)/pytest

integration-test: ## Run the opt-in tests against the live LSE website
	$(BIN)/pytest -m integration

# Exit code 2 means the output was written with rows needing review — expected
# for the supplied watchlist, so it must not read as a build failure. Only a
# fatal exit 1 stops make.
run: ## Collect the watchlist headlessly, writing the CSV and the dashboard
	$(BIN)/python -m lse_stock_extractor --input $(INPUT) --output $(OUTPUT) \
		--dashboard $(DASHBOARD) || [ $$? -eq 2 ]

run-headed: ## Collect with a visible browser, for a demonstration
	$(BIN)/python -m lse_stock_extractor --input $(INPUT) --output $(OUTPUT) \
		--dashboard $(DASHBOARD) --headed || [ $$? -eq 2 ]

open-dashboard: ## Open the last dashboard in the default browser
	xdg-open $(DASHBOARD) 2>/dev/null || open $(DASHBOARD)

docker-build: ## Build the container image
	docker build -t $(IMAGE) .

docker-run: ## Run the collection in the container, mounting input and output
	docker run --rm \
		-v "$(CURDIR)/input:/data/input:ro" \
		-v "$(CURDIR)/output:/data/output" \
		$(IMAGE) \
		--input /data/input/$(notdir $(INPUT)) \
		--output /data/output/$(notdir $(OUTPUT)) \
		--dashboard /data/output/$(notdir $(DASHBOARD)) || [ $$? -eq 2 ]

clean: ## Remove caches, build products and debugging artifacts
	rm -rf .pytest_cache .mypy_cache .ruff_cache build dist src/*.egg-info
	find src tests -name __pycache__ -type d -prune -exec rm -rf {} +
	find artifacts -mindepth 1 ! -name .gitkeep -delete
