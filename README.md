# LSE Stock Extractor

Collects the latest values displayed on the [London Stock Exchange
website](https://www.londonstockexchange.com/) for a watchlist of companies and
writes a timestamped CSV.

```bash
python -m lse_stock_extractor \
  --input input/london_stock_exchange_input.csv \
  --output output/latest_stock_values.csv
```

---

## Contents

1. [Project overview](#1-project-overview)
2. [Business context](#2-business-context)
3. [End-user need](#3-end-user-need)
4. [Scope](#4-scope)
5. [Input schema](#5-input-schema)
6. [Output schema](#6-output-schema)
7. [What "most recent value" means](#7-what-most-recent-value-means)
8. [Timestamp semantics](#8-timestamp-semantics)
9. [Assumptions](#9-assumptions)
10. [Architecture](#10-architecture)
11. [Project structure](#11-project-structure)
12. [Installation](#12-installation)
13. [Playwright browser installation](#13-playwright-browser-installation)
14. [CLI usage](#14-cli-usage)
15. [Docker usage](#15-docker-usage)
16. [Example output](#16-example-output)
17. [Status and error behaviour](#17-status-and-error-behaviour)
18. [Exit codes](#18-exit-codes)
19. [Logging and debugging](#19-logging-and-debugging)
20. [Testing](#20-testing)
21. [Integration testing](#21-integration-testing)
22. [Design decisions](#22-design-decisions)
23. [Tradeoffs](#23-tradeoffs)
24. [Website-change resilience](#24-website-change-resilience)
25. [Known limitations](#25-known-limitations)
26. [Market-data and production-use considerations](#26-market-data-and-production-use-considerations)
27. [Productionisation roadmap](#27-productionisation-roadmap)
28. [Interview demonstration guide](#28-interview-demonstration-guide)

---

## 1. Project overview

The application reads a CSV watchlist of London Stock Exchange companies and
stock codes, drives a real browser to the official LSE website, reads the value
currently displayed for each instrument, and writes a new CSV containing the
original rows plus the collected value, its unit and a UTC collection
timestamp.

Every input row appears in the output in its original order, whether it
succeeded or not. A stock that cannot be found or read is reported on its own
row with a status and a short diagnostic message; it never stops the run and
never receives an invented value.

## 2. Business context

The official London Stock Exchange website is the required source for this
work. A finance, operations or reporting user maintains a small watchlist of
listed companies. Today that person opens the LSE site, searches for each
company in turn, finds the latest displayed value, copies it into a
spreadsheet, and notes when they collected it.

That process is slow and, more importantly, error-prone: it is easy to copy the
day's high instead of the current price, to transcribe a figure incorrectly, to
mix up two similarly named instruments, or to forget which values came from
which moment in time.

This application performs the same task consistently and produces an auditable
CSV that can be reviewed, shared, or picked up by another reporting workflow.
Its value is not speed alone — it is that every row records *what* was
collected, *from where*, *when*, and *whether it worked*.

Important characteristics of the data, stated plainly:

- Values are **the latest value displayed by the LSE website at collection
  time**. They are not an exchange-level real-time feed.
- The site states that its data is **delayed by at least 15 minutes**, and it
  displays this alongside the price. Delays therefore exist by design.
- **No currency conversion is performed.** Displayed price units are preserved
  exactly. UK equities are quoted in GBX (pence), and GBX is *not* rewritten as
  GBP.
- The **collection timestamp and the market timestamp are different concepts**
  and are never conflated. See [section 8](#8-timestamp-semantics).
- **Failed instruments stay visible** in the output rather than being dropped.
- The output is **informational and is not financial advice**.

Production use or onward redistribution of market data may be subject to the
website's terms of use and to market-data licensing. That is a separate
commercial and legal review, and this project makes no claim about it.

## 3. End-user need

The user needs to be able to say, of any row in the result:

| Need | How it is met |
| --- | --- |
| "Is this my watchlist, unchanged?" | Company names, stock codes and row order are echoed verbatim. |
| "What was the value?" | `value` with the unit in `currency`. |
| "When was it taken?" | `timestamp`, UTC ISO 8601. |
| "Where did it come from?" | `source_url` — the exact instrument page read. |
| "Did anything fail, and why?" | `status` and `error_message` on the row itself. |
| "Can I trust a number that is there?" | Values are written only after the page's own ticker symbol has been confirmed to match the requested code. |

## 4. Scope

**In scope**

- Reading the supplied CSV watchlist.
- Navigating to the official LSE website with a real browser.
- Reading the currently displayed value and its unit for each stock code.
- Recording a UTC collection timestamp per attempted row.
- Writing a populated output CSV that preserves all input rows and order.
- Handling missing, invalid and unreadable instruments row by row.

**Out of scope**

- Currency conversion or unit normalisation.
- Historical data, charting, fundamentals or news.
- Scheduling, alerting or persistence beyond the output CSV.
- Any attempt to bypass access controls, bot protection or authentication.
- Replacing the LSE website with a third-party finance API.

## 5. Input schema

`input/london_stock_exchange_input.csv` — a verbatim copy of the supplied file.
The original is never modified.

| Column | Required | Notes |
| --- | --- | --- |
| `company name` | yes | Non-empty. Echoed to the output unchanged. |
| `stock code` | yes | Non-empty. Punctuation is meaningful; see below. |
| `timestamp` | header only | May be blank. Any existing value is ignored. |
| `value` | header only | May be blank. Any existing value is ignored. |

Header casing, surrounding whitespace, a UTF-8 BOM and trailing blank lines are
tolerated. Missing required columns are a fatal error.

**Ticker punctuation is preserved exactly.** `BT.A` is not `BTA`, and `BP.` is
not `BP`. Both resolve on the LSE website verbatim — this was verified against
the live site, not assumed. Validation never rejects a stock code merely for
containing a period.

The supplied file contains **eleven** rows. The task description mentions ten
stocks; the eleventh, `NON EXISTING COMPANY LLC / NON`, is treated as a
deliberate negative test for graceful error handling. It is preserved and
reported, not removed.

## 6. Output schema

The four original columns come first, so anything that already consumes the
input schema keeps working. Operational columns follow.

| Column | Description |
| --- | --- |
| `company name` | Copied verbatim from the input. |
| `stock code` | Copied verbatim from the input. |
| `timestamp` | UTC ISO 8601 collection time, e.g. `2026-07-27T19:46:10Z`. Set for every attempted row. |
| `value` | The displayed value. Empty for a failed row. |
| `currency` | The unit exactly as displayed, e.g. `GBX`. Empty for a failed row. |
| `status` | One of the statuses in [section 17](#17-status-and-error-behaviour). |
| `error_message` | Short diagnostic for a failed row. Never a stack trace. |
| `source_url` | The instrument page the value was read from. |

The file is UTF-8, one physical line per record, with standard CSV quoting so a
message containing a comma or a quote round-trips correctly.

## 7. What "most recent value" means

> The primary current or latest available value displayed on the selected
> London Stock Exchange equity page at the moment the page is successfully
> read.

On the instrument page this is the figure under the **`Price (GBX)`** label in
the ticker widget. It is deliberately distinguished from every other number on
the page. The price locator is scoped inside the page's `.price-container`
element, which contains only the current price, the percentage change and the
net change. These fields live in *separate* containers and can never be read as
the current value:

- Open / Last close
- High / Low
- Bid / Offer
- Market capitalisation, volume, and the trades table

The parser adds a second guard: a cell containing more than one number is
rejected outright rather than guessed at, so a combined field such as
`118.05 / 120.15` fails loudly instead of silently yielding `118.05`.

**Identity is verified before any value is recorded.** The widget publishes
schema.org microdata, and the client asserts that `[itemprop="tickerSymbol"]`
equals the requested code. This matters: the site resolves loose matches, so a
search for `NON` offers `ARBN` and `CTYA`, and a search for `BP.` also offers
`BP.A` and `BP.B`. Without an exact check, one of those could be recorded
against the wrong company.

Values are parsed with `Decimal`, never `float`, so displayed precision —
including trailing zeros such as `1086.00` — reaches the CSV unchanged.

## 8. Timestamp semantics

Two different times exist, and the project keeps them apart.

**Collection timestamp** — the `timestamp` column. The UTC moment this
application successfully read the page, formatted `YYYY-MM-DDTHH:MM:SSZ`. It is
set for every attempted row, including failures. It says when *we looked*.

**Market timestamp** — the exchange-side time the site prints beside the price,
for example `27.07.26 20:31:10 BST`, alongside "All data delayed at least 15
minutes". The application extracts this verbatim and logs it, and it is
available on the internal `PriceQuote` model. It is *not* written to the output
CSV, because the output schema is fixed by the task, and it is never converted
to UTC or reformatted.

A collection timestamp is never labelled as an exchange timestamp. The two can
differ by more than fifteen minutes, and treating one as the other would
misrepresent the data.

## 9. Assumptions

1. **Eleven rows, not ten.** The extra `NON` row is an intentional negative
   test. All eleven rows are preserved.
2. **The LSE website is the required source.** No third-party finance API is
   used, even where one would be more reliable.
3. **"Most recent value" means the primary displayed price**, as defined in
   section 7.
4. **GBX is the expected unit for UK equities** and is preserved as displayed.
   The application does not assume GBX — it reads whatever unit the page shows.
5. **Ticker punctuation is meaningful** and is passed to the site unchanged.
6. **Sequential processing is appropriate.** Eleven rows do not justify
   concurrency, and sequential access is gentler on the website.
7. **The input file is read-only** from this application's point of view.
8. **A run is a snapshot**, not a subscription. Re-running produces a new
   snapshot; any previously populated `timestamp`/`value` cells in the input
   are ignored rather than trusted.
9. **Exit code 2 is a normal outcome** for the supplied watchlist, because it
   contains a deliberately invalid ticker.

## 10. Architecture

```
        CLI  (cli.py)                argument parsing, exit codes, run summary
         │
         ├── RunConfig  (config.py)  validate paths and options before launching a browser
         │
         ├── csv_repository.py       read the watchlist / write the result atomically
         │
         └── StockExtractionService  (service.py)
                  │                  one independent row at a time, retries, status mapping
                  │
                  └── LseClient  (lse/client.py)
                           │        browser lifecycle, navigation, identity check
                           ├── lse/selectors.py   every site-specific string, in one place
                           └── lse/parser.py      text -> Decimal, unit, market timestamp
```

Responsibilities are kept narrow and one-directional:

- **CLI** parses arguments, validates configuration, runs the use case, prints a
  summary and returns a documented exit code. It contains no extraction logic.
- **Service** coordinates the run. It processes rows independently, preserves
  order, applies the retry policy and converts domain failures into output
  statuses. **It contains no CSS or XPath** — locating things on a website is
  not its job.
- **CSV repository** validates headers, reads rows verbatim, and writes the
  result atomically.
- **LSE client** owns the browser, navigates, verifies instrument identity,
  reads the displayed value, and translates every Playwright failure into a
  domain exception. It is the only module that imports Playwright.
- **Parser** turns displayed text into a `Decimal` and a unit, with no browser
  dependency, so its rules are tested directly against captured strings.
- **Models** are frozen dataclasses and a status enum.
- **Exceptions** declare their own output `status` and whether they are
  `transient`, which keeps status mapping and the retry policy declarative
  rather than a growing chain of `isinstance` checks.

## 11. Project structure

```
flobotics-lse-stock-extractor/
├── README.md
├── pyproject.toml              packaging, Ruff, mypy, pytest configuration
├── Makefile                    developer workflow commands
├── Dockerfile
├── .dockerignore
├── .env.example                optional proxy / Playwright environment settings
├── .gitignore
├── input/
│   └── london_stock_exchange_input.csv    verbatim copy of the supplied file
├── output/                     generated CSV and dashboard (git-ignored except a verified sample)
├── artifacts/                  failure screenshots and debug traces (git-ignored)
├── src/lse_stock_extractor/
│   ├── __init__.py
│   ├── __main__.py             enables `python -m lse_stock_extractor`
│   ├── cli.py
│   ├── config.py
│   ├── models.py
│   ├── exceptions.py
│   ├── logging_config.py
│   ├── csv_repository.py
│   ├── dashboard.py            self-contained HTML report + CSV export
│   ├── service.py
│   └── lse/
│       ├── client.py
│       ├── parser.py
│       └── selectors.py
└── tests/
    ├── conftest.py
    ├── fixtures/
    │   └── vod_ticker_widget.html   real markup captured from the live site
    ├── unit/
    └── integration/                 opt-in, hits the live website
```

## 12. Installation

Requires **Python 3.12**.

```bash
git clone <repository-url>
cd flobotics-lse-stock-extractor

make install      # creates .venv and installs the package with dev dependencies
make browsers     # downloads the Chromium build Playwright uses
```

`make install` is equivalent to:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -e ".[dev]"
```

> **Debian/Ubuntu note.** `python3 -m venv` needs the `python3.12-venv` package.
> If `make install` fails with "ensurepip is not available", run
> `sudo apt install python3.12-venv` and try again.

## 13. Playwright browser installation

Playwright needs a browser binary in addition to the Python package:

```bash
make browsers
# equivalent to: .venv/bin/python -m playwright install chromium
```

Only Chromium is used. On a bare Linux host that is missing the shared
libraries Chromium needs, also run:

```bash
.venv/bin/python -m playwright install-deps chromium   # requires root
```

The Docker image avoids this step entirely — see [section 15](#15-docker-usage).

## 14. CLI usage

```bash
python -m lse_stock_extractor \
  --input input/london_stock_exchange_input.csv \
  --output output/latest_stock_values.csv
```

Or via the Makefile:

```bash
make run             # headless; writes the CSV and the dashboard
make run-headed      # visible browser, for a demonstration
make open-dashboard  # open the dashboard in your browser
```

`make run` exits cleanly on exit code 2, since "written, some rows need review"
is the expected outcome for this watchlist rather than a build failure. A fatal
exit code 1 still stops it.

| Option | Default | Purpose |
| --- | --- | --- |
| `--input PATH` | required | Watchlist CSV to read. Never modified. |
| `--output PATH` | required | Result CSV to write. Must differ from the input. |
| `--headless` | on | Run the browser without a visible window. |
| `--headed` | — | Show the browser window. |
| `--timeout-seconds N` | `30.0` | Per-page navigation and readiness timeout. |
| `--max-retries N` | `2` | Retries for transient failures only. |
| `--log-level LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. |
| `--artifacts-dir PATH` | `artifacts` | Where failure screenshots and traces go. |
| `--dashboard PATH` | off | Also write a self-contained HTML dashboard with a CSV download. |
| `--trace` | off | Record a full Playwright trace for the run. |
| `--version` | — | Print the version. |

```bash
python -m lse_stock_extractor --help
```

An installed console script, `lse-stock-extractor`, accepts the same arguments.

## 15. Docker usage

```bash
make docker-build     # docker build -t lse-stock-extractor .

docker run --rm \
  -v "$PWD/input:/data/input:ro" \
  -v "$PWD/output:/data/output" \
  lse-stock-extractor \
  --input /data/input/london_stock_exchange_input.csv \
  --output /data/output/latest_stock_values.csv
```

Or `make docker-run`, which performs the same mounts.

The image is based on `mcr.microsoft.com/playwright/python:v1.61.0-noble`, which
already carries the system libraries Chromium needs, and runs as the image's
unprivileged `pwuser`. The input directory is mounted read-only, which enforces
at the container boundary the same guarantee the application makes in code.

> **Honesty note.** The Dockerfile was written and reviewed, and the base image
> tag was checked against the Microsoft container registry rather than assumed.
> `docker build` was **not executed**, because Docker is not installed in the
> environment this project was developed in.

## 16. Example output

Real output from a live run against the LSE website on 27 July 2026. These are
actual collected values, not illustrations:

```csv
company name,stock code,timestamp,value,currency,status,error_message,source_url
VODAFONE GROUP PLC,VOD,2026-07-27T19:46:10Z,120.15,GBX,success,,https://www.londonstockexchange.com/stock/VOD/vodafone-group-plc/company-page
LLOYDS BANKING GROUP PLC,LLOY,2026-07-27T19:46:17Z,114.70,GBX,success,,https://www.londonstockexchange.com/stock/LLOY/lloyds-banking-group-plc/company-page
HSBC HOLDINGS PLC,HSBA,2026-07-27T19:46:23Z,1551.20,GBX,success,,https://www.londonstockexchange.com/stock/HSBA/hsbc-holdings-plc/company-page
GLENCORE PLC,GLEN,2026-07-27T19:46:29Z,519.10,GBX,success,,https://www.londonstockexchange.com/stock/GLEN/glencore-plc/company-page
BT GROUP PLC,BT.A,2026-07-27T19:46:39Z,198.85,GBX,success,,https://www.londonstockexchange.com/stock/BT.A/bt-group-plc/company-page
BARCLAYS PLC,BARC,2026-07-27T19:46:46Z,530.40,GBX,success,,https://www.londonstockexchange.com/stock/BARC/barclays-plc/company-page
CENTRICA PLC,CNA,2026-07-27T19:46:53Z,159.80,GBX,success,,https://www.londonstockexchange.com/stock/CNA/centrica-plc/company-page
BP PLC,BP.,2026-07-27T19:47:01Z,534.30,GBX,success,,https://www.londonstockexchange.com/stock/BP./bp-plc/company-page
OCADO GROUP PLC,OCDO,2026-07-27T19:47:10Z,184.60,GBX,success,,https://www.londonstockexchange.com/stock/OCDO/ocado-group-plc/company-page
BURBERRY GROUP PLC,BRBY,2026-07-27T19:47:17Z,1086.00,GBX,success,,https://www.londonstockexchange.com/stock/BRBY/burberry-group-plc/company-page
NON EXISTING COMPANY LLC,NON,2026-07-27T19:47:22Z,,,not_found,No matching LSE equity instrument was found,
```

Note `BT.A` and `BP.` unchanged, `GBX` preserved rather than converted,
`1086.00` keeping its trailing zero, and the `NON` row carrying a timestamp and
a diagnostic but no value.

The run summary printed to stdout:

```
London Stock Exchange extraction — 11 rows: 10 succeeded, 1 failed (success=10, not_found=1) in 88.1s
Output: output/latest_stock_values.csv

1 row(s) need review:
  NON      not_found          No matching LSE equity instrument was found (NON EXISTING COMPANY LLC)
```

### Dashboard and CSV export

Passing `--dashboard PATH` writes a single self-contained HTML file alongside
the CSV:

```bash
python -m lse_stock_extractor \
  --input input/london_stock_exchange_input.csv \
  --output output/latest_stock_values.csv \
  --dashboard output/dashboard.html
```

It renders the run as a ledger — every row with its value, unit, status, UTC
collection time and a link to the exact LSE page it came from — above a summary
strip and a "needs review" panel listing anything that failed.

**Exporting the data.** The page carries a **Download CSV** button. The output
file is embedded in the HTML itself, so the download is byte-for-byte the file
on disk rather than a re-serialisation that could quietly drift from it; a test
asserts exactly that. Because everything is inlined, the file can be emailed or
attached to a ticket and still works offline with no external requests.

Two presentation decisions worth noting:

- A failed row reads **"not recorded"** in place of the value, so the "no figure
  is ever invented" guarantee is visible rather than merely documented. It is
  never shown as blank or zero.
- There is **no chart comparing the prices**. A share price is not a company's
  value, so ranking GBX figures side by side would imply a comparison that does
  not exist. The page says so instead of decorating with a misleading graphic.

## 17. Status and error behaviour

Every attempted row gets exactly one status.

| Status | Meaning | Retried? |
| --- | --- | --- |
| `success` | A value was read and its instrument identity confirmed. | — |
| `not_found` | No LSE instrument carries this stock code. | No |
| `unavailable` | The page loaded but displayed no current value. | No |
| `invalid_input` | The row is missing a company name or a stock code. | No — never contacts the site |
| `navigation_error` | The page could not be reached or rendered. | Yes |
| `timeout` | The page or price did not become ready in time. | Yes |
| `parse_error` | A value was displayed but could not be interpreted. | No |
| `unexpected_error` | An unforeseen failure. Logged with a traceback; the CSV gets a short message only. | No |

Principles:

- A row-level failure **never stops the run.** Remaining rows are still
  collected.
- A failed row **never receives a fabricated or fallback value.** `value` and
  `currency` stay empty.
- `error_message` is a short diagnostic. **Stack traces never reach the CSV**;
  they go to the log.
- The output CSV is valid even when every row fails.

**Retry policy.** Only genuinely transient failures — navigation errors and
timeouts — are retried, with bounded linear backoff (`--max-retries`,
default 2). Deterministic failures such as a missing ticker, an unparseable
value or a confirmed-unavailable price are attempted exactly once. Retrying
them would add load to the website and could not change the answer.

## 18. Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Processing completed and every row succeeded. |
| `1` | Fatal input, configuration or execution failure. No output was written. |
| `2` | Processing completed and output was written, but one or more rows failed. |

> **Expected result for the supplied watchlist: exit code 2.**
>
> The file intentionally contains the invalid ticker `NON`, so a correct run
> reports ten successes, one `not_found`, and returns 2 while writing a
> complete and correct output file. **This is the negative test working, not a
> crash.** Exit code 1 is the one that means nothing usable was produced.

## 19. Logging and debugging

Logs go to **stderr** with UTC timestamps, so stdout stays free for the run
summary. A run logs the application version, input and output paths, row count,
each ticker as it is processed, the value and unit on success, the status on
failure, retry attempts, final counts by status, elapsed time, and the location
of any failure artifacts.

Deliberately **not** logged: full page HTML, cookies, browser storage, and
credentials.

```bash
python -m lse_stock_extractor --input ... --output ... --log-level DEBUG
```

**Failure artifacts.** A screenshot is written to `--artifacts-dir` when a
browser-side extraction failure occurs — a timeout, a render failure, or a page
that shows no value. A `not_found` row does not produce one: nothing rendered
that would be worth looking at.

**Traces.** `--trace` records a full Playwright trace to
`artifacts/trace.zip`, viewable with:

```bash
.venv/bin/python -m playwright show-trace artifacts/trace.zip
```

Artifacts are git-ignored and are never committed.

## 20. Testing

```bash
make test      # 235 tests, no network, no live website
make lint
make typecheck
```

The default suite **never contacts the live LSE website** — integration tests
are deselected by default in `pyproject.toml`. Service and CLI tests drive a
stub client, so no browser is launched.

Coverage includes: watchlist reading (valid input, missing headers, blank
company name, blank stock code, BOM, header casing, short records, duplicate
codes, `BT.A`/`BP.` preservation); parsing (comma separators, decimals, GBX and
GBP extraction, `GBp` not being rewritten as `GBP`, dash and unavailable
markers, malformed values, multi-number rejection); client behaviour
(identity verification, not-found detection, fallback selection, and every
Playwright-to-domain error mapping); the service (row independence, order
preservation, continuation after a failure, retry bounds, deterministic
failures not being retried, summary counts); output writing (columns, quoting
of messages containing commas and quotes, UTC formatting, atomic replacement,
no temporary files left behind, previous output surviving a failed write);
and CLI argument parsing, configuration validation and exit codes.

Two tests are worth calling out:

- `tests/unit/test_supplied_watchlist.py` runs the whole pipeline against the
  **actual supplied input file** with the client stubbed, asserting the
  eleven-row, original-order, punctuation-preserving, `NON`-reported guarantees
  on the real file rather than a sample.
- `TestAgainstCapturedMarkup` in `tests/unit/test_client.py` runs the real
  selectors against `tests/fixtures/vod_ticker_widget.html` — genuine markup
  captured from the live VOD page during research — in a local browser. It
  makes no network request and skips cleanly if no browser is installed.

## 21. Integration testing

```bash
make integration-test      # pytest -m integration
```

These tests are **opt-in**, hit the live website, and skip cleanly when the
site is unreachable or no browser is available.

They assert **shape, never a price**. A test that asserted `VOD == 120.15`
would fail the moment the market moved and would tell you nothing about the
software. Instead they check that a known instrument returns a positive,
plausible `Decimal`; that the unit is one the site actually uses; that the page
reached is the requested instrument; that `BT.A` and `BP.` resolve to
themselves; that `NON` raises `InstrumentNotFoundError`; and that a not-found
failure leaves the browser session usable for subsequent rows.

## 22. Design decisions

**Direct navigation instead of the site's search box.** The instrument URL
`/stock/<TICKER>/<slug>/company-page` resolves on the ticker segment alone; the
slug is cosmetic and the site rewrites it. This was chosen over driving the
quick-search box because it is one page load per instrument instead of three,
it is deterministic, and — decisively — **search returns fuzzy matches**.
Searching `BP.` also offers `BP.A` and `BP.B`; searching `NON` offers `ARBN`
and `CTYA`. Any search-based flow would still have to filter for an exact
ticker, so it would add traffic and a failure mode without adding certainty.

**Identity verification is mandatory, not decorative.** Because the site
resolves loose matches, the client asserts the page's own
`[itemprop="tickerSymbol"]` equals the requested code before recording
anything.

**Not-found is detected by redirect.** An unknown ticker is bounced off
`/stock/` to the price-explorer page. Verified identically for `NON`, `ZZZZ9`
and `NOTATICKER`. The readiness wait races "widget rendered" against
"redirected away", so a missing instrument resolves in seconds instead of
burning the full timeout.

**`Decimal`, never `float`.** Monetary values are decimal quantities. Binary
floating point would perturb the last digit of figures the client expects to
match the website exactly.

**Units are preserved verbatim.** `GBX` (pence) and `GBP` (pounds) differ by a
factor of 100, and `GBp` is a real spelling of pence. Upper-casing or "tidying"
a unit would corrupt its meaning, so the parser returns exactly what is
displayed.

**Exceptions carry their own status and transience.** This keeps status mapping
and the retry policy declarative and puts the "is this worth retrying?"
decision next to the definition of the failure.

**Atomic output writing.** Results are written to a temporary file in the
destination directory, fsynced, then moved into place with `os.replace`. A
reader never sees a half-written file, and a crash cannot corrupt a previous
result.

**No sleeps for synchronisation.** Readiness is expressed with Playwright
locators and an explicit `wait_for_function` condition. `sleep` appears only as
retry backoff, and it is injectable so tests do not wait.

**Selectors live in exactly one module.** `lse/selectors.py` also records what
was observed on the site and when, so a maintainer can distinguish a verified
choice from a guess.

**No pandas.** Eleven rows do not justify the dependency; the standard `csv`
module is sufficient and keeps the footprint small.

## 23. Tradeoffs

| Choice | Gain | Cost |
| --- | --- | --- |
| Direct URL navigation | Fast, deterministic, one page load per row | Depends on the `/stock/<TICKER>/` URL scheme remaining stable |
| Sequential processing | Gentle on the site, simple, ordered | ~8s per instrument; ~90s for eleven rows |
| One reused browser session | Much faster than a browser per row | A poisoned session would affect later rows (mitigated: verified that a not-found row leaves the session usable) |
| Real browser instead of an HTTP client | The site is an Angular SPA; the price does not exist in the served HTML | Heavier, slower, needs a browser binary |
| One scoped fallback selector only | No risk of a speculative selector returning the wrong number | A layout change fails loudly rather than degrading |
| Market timestamp not in the CSV | Output schema stays exactly as specified | Consumers wanting exchange time must read the logs |
| Strict typing and `--strict` mypy | Errors caught before runtime | More annotation effort |

## 24. Website-change resilience

The LSE site is a client-rendered Angular application and can change without
notice. The design limits the blast radius:

- **One module to edit.** Every site-specific string is in
  `lse/selectors.py`, with the research notes that justify it.
- **Semantic anchors first.** `[itemprop="tickerSymbol"]` is schema.org
  microdata, which is more stable than a generated CSS class.
- **Structural scoping, not luck.** Scoping the price to `.price-container`
  means Open/High/Low/Bid/Offer are excluded by the DOM's own structure, not by
  the order selectors happen to match in.
- **Fail loudly, never silently.** One documented fallback, then an explicit
  `parse_error`. There is no long list of speculative selectors that could
  return a plausible but wrong number, and a multi-number cell is rejected.
- **Captured markup in the test suite.** `tests/fixtures/vod_ticker_widget.html`
  is real markup; the selectors are exercised against it offline.
- **Artifacts on failure.** A screenshot (and optionally a trace) shows what the
  page actually looked like when extraction failed.

If the site changes, the expected failure mode is a `parse_error` or `timeout`
status on affected rows with a screenshot to diagnose from — not a silently
wrong number.

## 25. Known limitations

1. **Values are website-displayed and delayed.** The site states its data is
   delayed by at least 15 minutes. This is not an exchange-grade feed.
2. **Selector coupling.** Extraction depends on the current page structure.
   Verified on 27 July 2026 against site release 1.113.0.
3. **`docker build` was not executed** in the development environment because
   Docker is not installed. The Dockerfile is reviewed and its base image tag
   verified, but not built.
4. **No cookie banner was observed** from the development environment. Dismissal
   is implemented as best-effort and can never fail a row, but it could not be
   exercised against a real banner.
5. **Equities only.** The watchlist is equities; bonds and other instrument
   types are not specifically handled.
6. **No concurrency.** Deliberate at this size, but a much larger watchlist
   would want controlled parallelism.
7. **Anti-bot protection.** None was encountered, but if the site introduces it,
   this application will fail honestly rather than attempt to bypass it.
8. **Market timestamp is not in the output CSV**, because the output schema is
   fixed. It is captured and logged.
9. **Snapshot only.** No history is retained; each run overwrites the output.
10. **Single market.** London Stock Exchange only.

## 26. Market-data and production-use considerations

- Values are read from a public website and are informational only. **This is
  not financial advice.**
- The website states its data is **delayed at least 15 minutes**. Any downstream
  process must not treat these values as real-time.
- **No currency conversion is performed.** GBX is pence. Multiplying or dividing
  by 100 is a downstream decision, made deliberately and never silently here.
- Reading a website is not the same as being licensed to redistribute what it
  shows. **Production use or onward distribution of market data may require a
  separate terms-of-use and licensing review.** This project makes no claim
  about what is permitted.
- For anything business-critical, a **licensed market-data API** is the correct
  source. Browser automation against a public website is well suited to a small
  watchlist and periodic reporting; it is not a substitute for a data feed with
  a service-level agreement.
- The application does not bypass CAPTCHAs, anti-bot measures, authentication or
  any other technical control, and does not impersonate another user.
- Traffic is kept modest: sequential, one page load per instrument, bounded
  retries, configurable timeouts, no aggressive concurrency.

## 27. Productionisation roadmap

Discussed, deliberately **not** implemented — the current implementation is kept
proportionate to eleven rows.

**Scheduling and execution.** Run on a schedule via cron, GitHub Actions, or AWS
EventBridge triggering an ECS task using the existing container image. Emit a
run identifier so each execution is traceable.

**Storage and history.** Write timestamped, idempotent output names
(`latest_stock_values_2026-07-27T19-46-10Z.csv`) to object storage such as S3,
keeping `latest.csv` as a pointer. Retain history so values can be compared over
time, and persist run metadata (row counts by status, duration, site release) in
a small table.

**Observability and alerting.** Export metrics for rows collected, failures by
status, and per-row latency. Alert on a sustained rise in `parse_error` or
`timeout` — the earliest signal that the website's structure has changed. Alert
separately if a previously working ticker starts returning `not_found`.

**Selector-change monitoring.** A scheduled contract test that runs the real
selectors against a freshly captured page and fails when the structure shifts,
so the team learns from a test rather than from a client's spreadsheet.

**Scale.** For a much larger watchlist, introduce controlled concurrency with a
small worker pool and a rate limit, keeping the same per-row independence.

**Reliability.** For business-critical use, move to a licensed market-data API
and keep this browser-based collector as a fallback or cross-check.

Deliberately excluded from this assessment: Kubernetes, Terraform, databases and
message queues. None of them would make an eleven-row extraction better.

## 28. Interview demonstration guide

A ten-minute walkthrough, ordered to tell the story rather than tour the files.

**1. Start from the client's problem (1 min).**
Show `input/london_stock_exchange_input.csv`. Eleven rows. Explain the manual
process it replaces and what the user needs to be able to trust.

**2. Run it live (2 min).**

```bash
make run-headed
```

The browser is visible, so it is obvious the official LSE website is being
used. Narrate the log as it goes: each ticker, its value and unit, then the
`NON` row failing in a controlled way.

**3. Show the result (2 min).**

```bash
cat output/latest_stock_values.csv
```

Point out: eleven rows in the original order; `BT.A` and `BP.` unchanged; `GBX`
preserved, not converted; `1086.00` keeping its precision; every row carrying a
UTC timestamp; and the `NON` row with a status, a message, and **no invented
value**.

**4. Explain the exit code before anyone asks (1 min).**

```bash
echo $?      # 2
```

Exit code 2 means "output written, some rows need review". For this watchlist
that is the *expected* result, because `NON` is a deliberate negative test.
Exit code 1 is the one that means nothing usable was produced.

**5. The most interesting technical point (2 min).**
Searching `NON` on the LSE site offers `ARBN` and `CTYA`; searching `BP.` also
offers `BP.A` and `BP.B`. A naive "click the first result" implementation would
have recorded Arbuthnot Banking Group's price against "NON EXISTING COMPANY
LLC" — a plausible-looking, completely wrong number. Show the identity check in
`lse/client.py` and the scoping in `lse/selectors.py` that also keeps
Open/High/Low/Bid/Offer from being read as the price. **Being wrong quietly is
the worst outcome for a reporting tool**, so the design fails loudly instead.

**6. Show the quality gates (1 min).**

```bash
make lint && make typecheck && make test
```

235 tests, no network. Then mention `make integration-test` for the opt-in live
checks.

**7. Close on honesty (1 min).**
Walk through [Known limitations](#25-known-limitations): the data is delayed,
selectors are coupled to a site that can change, `docker build` was not
executed here, and a licensed market-data API is the right answer if this
becomes business-critical. Finish on
[section 24](#24-website-change-resilience) — when the site does change, this
fails visibly with a screenshot, rather than silently reporting a wrong price.
