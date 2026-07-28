"""Renders a self-contained HTML dashboard for a completed run.

The page is built from the same :class:`~lse_stock_extractor.models.RowResult`
objects that produced the CSV, so the two can never disagree. It embeds the
written CSV verbatim behind a download control, which means a reviewer can read
the run and take the data away without touching the filesystem.

Self-contained by design: no external CSS, fonts or scripts, so the file can be
emailed, attached to a ticket, or opened straight from disk.
"""

from __future__ import annotations

import base64
from collections import Counter
from collections.abc import Sequence
from html import escape
from pathlib import Path

from lse_stock_extractor.models import ExtractionStatus, RowResult

#: Status -> (visual tone, wording shown to the reader). The tone drives a left
#: stripe and a pill, and the wording repeats the state in words, so a row never
#: depends on colour alone to be understood.
_STATUS_PRESENTATION: dict[ExtractionStatus, tuple[str, str]] = {
    ExtractionStatus.SUCCESS: ("ok", "Collected"),
    ExtractionStatus.NOT_FOUND: ("attention", "Not found"),
    ExtractionStatus.UNAVAILABLE: ("attention", "No value shown"),
    ExtractionStatus.INVALID_INPUT: ("attention", "Invalid input"),
    ExtractionStatus.NAVIGATION_ERROR: ("bad", "Navigation error"),
    ExtractionStatus.TIMEOUT: ("bad", "Timed out"),
    ExtractionStatus.PARSE_ERROR: ("bad", "Parse error"),
    ExtractionStatus.UNEXPECTED_ERROR: ("bad", "Unexpected error"),
}

# Kept out of any f-string so the CSS braces need no escaping.
_STYLES = """
  :root {
    --ground:#F4F7F9; --surface:#FFFFFF; --surface-2:#FAFCFD;
    --ink:#0D1620; --ink-2:#41505C; --ink-3:#6B7C88;
    --rule:#DCE4E9; --rule-2:#EDF2F5;
    --accent:#0F5F72; --accent-soft:#E2EFF2;
    --ok:#146B47; --ok-soft:#E2F0E9;
    --attention:#8A5600; --attention-soft:#FAEBD4;
    --bad:#A32820; --bad-soft:#F8E4E2;
    --shadow:0 1px 2px rgba(13,22,32,.05), 0 8px 24px -16px rgba(13,22,32,.28);
    --serif:"Iowan Old Style","Palatino Linotype",Palatino,Georgia,serif;
    --sans:ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
    --mono:ui-monospace,SFMono-Regular,"SF Mono","Cascadia Mono",Menlo,Consolas,monospace;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --ground:#0A1014; --surface:#111B21; --surface-2:#0E171C;
      --ink:#E7EEF3; --ink-2:#A9B8C3; --ink-3:#7C8C98;
      --rule:#223038; --rule-2:#1A262D;
      --accent:#5CB6C9; --accent-soft:#0E323B;
      --ok:#57C892; --ok-soft:#0E2A1F;
      --attention:#DFA850; --attention-soft:#2E2411;
      --bad:#E8796E; --bad-soft:#2E1614;
      --shadow:0 1px 2px rgba(0,0,0,.4), 0 8px 24px -16px rgba(0,0,0,.8);
    }
  }
  :root[data-theme="dark"] {
    --ground:#0A1014; --surface:#111B21; --surface-2:#0E171C;
    --ink:#E7EEF3; --ink-2:#A9B8C3; --ink-3:#7C8C98;
    --rule:#223038; --rule-2:#1A262D;
    --accent:#5CB6C9; --accent-soft:#0E323B;
    --ok:#57C892; --ok-soft:#0E2A1F;
    --attention:#DFA850; --attention-soft:#2E2411;
    --bad:#E8796E; --bad-soft:#2E1614;
    --shadow:0 1px 2px rgba(0,0,0,.4), 0 8px 24px -16px rgba(0,0,0,.8);
  }
  :root[data-theme="light"] {
    --ground:#F4F7F9; --surface:#FFFFFF; --surface-2:#FAFCFD;
    --ink:#0D1620; --ink-2:#41505C; --ink-3:#6B7C88;
    --rule:#DCE4E9; --rule-2:#EDF2F5;
    --accent:#0F5F72; --accent-soft:#E2EFF2;
    --ok:#146B47; --ok-soft:#E2F0E9;
    --attention:#8A5600; --attention-soft:#FAEBD4;
    --bad:#A32820; --bad-soft:#F8E4E2;
    --shadow:0 1px 2px rgba(13,22,32,.05), 0 8px 24px -16px rgba(13,22,32,.28);
  }

  body { background:var(--ground); color:var(--ink); font-family:var(--sans);
         line-height:1.55; -webkit-font-smoothing:antialiased; }
  .wrap { max-width:78rem; margin:0 auto;
          padding:clamp(1.5rem,4vw,3.5rem) clamp(1rem,3vw,2rem) 4rem; }

  .mast { display:flex; flex-wrap:wrap; gap:1.5rem 2rem; align-items:flex-end;
          justify-content:space-between; padding-bottom:1.25rem;
          border-bottom:2px solid var(--ink); margin-bottom:.5rem; }
  .eyebrow { font-size:.7rem; letter-spacing:.16em; text-transform:uppercase;
             color:var(--accent); font-weight:650; margin-bottom:.5rem; }
  h1 { font-family:var(--serif); font-size:clamp(1.9rem,4.4vw,3rem); line-height:1.06;
       letter-spacing:-.015em; font-weight:600; text-wrap:balance; margin:0; }
  .sub { color:var(--ink-2); font-size:.95rem; margin-top:.6rem; max-width:44ch; }
  .prov { font-family:var(--mono); font-size:.72rem; color:var(--ink-3);
          text-align:right; line-height:1.9; }
  .prov b { color:var(--ink-2); font-weight:500; }
  .rule-thin { height:1px; background:var(--rule); margin-bottom:2.25rem; }
  .dl { display:inline-flex; align-items:center; gap:.4rem; margin-top:.85rem;
        font-family:var(--sans); font-size:.78rem; font-weight:600;
        color:var(--surface); background:var(--accent); text-decoration:none;
        padding:.5rem .85rem; border-radius:3px; border:1px solid var(--accent);
        transition:filter .15s ease; }
  .dl::before { content:"\\2193"; font-size:.9em; }
  .dl:hover, .dl:focus-visible { filter:brightness(1.12); }

  .stats { display:grid; gap:1px; background:var(--rule);
           grid-template-columns:repeat(auto-fit,minmax(9.5rem,1fr));
           border:1px solid var(--rule); border-radius:3px; overflow:hidden;
           margin-bottom:2.5rem; box-shadow:var(--shadow); }
  .stat { background:var(--surface); padding:1.05rem 1.15rem; }
  .stat dt { font-size:.68rem; letter-spacing:.1em; text-transform:uppercase;
             color:var(--ink-3); font-weight:600; }
  .stat dd { margin:.35rem 0 0; font-family:var(--mono); font-size:1.6rem;
             font-variant-numeric:tabular-nums; letter-spacing:-.02em; }
  .stat .qual { display:block; font-family:var(--sans); font-size:.72rem;
                color:var(--ink-3); margin-top:.15rem; }
  .stat--ok dd { color:var(--ok); }
  .stat--attention dd { color:var(--attention); }

  h2 { font-family:var(--serif); font-size:1.3rem; font-weight:600;
       letter-spacing:-.01em; margin:0 0 .2rem; }
  .sec-note { color:var(--ink-3); font-size:.85rem; margin:0 0 1rem; max-width:62ch; }

  .scroll { overflow-x:auto; border:1px solid var(--rule); border-radius:3px;
            background:var(--surface); box-shadow:var(--shadow); }
  table { border-collapse:collapse; width:100%; min-width:56rem; }
  thead th { text-align:left; font-size:.66rem; letter-spacing:.11em;
             text-transform:uppercase; color:var(--ink-3); font-weight:650;
             padding:.8rem 1rem; border-bottom:1px solid var(--rule);
             background:var(--surface-2); white-space:nowrap; }
  tbody td { padding:.78rem 1rem; border-bottom:1px solid var(--rule-2);
             vertical-align:top; }
  tbody tr:last-child td { border-bottom:0; }
  tbody tr:hover { background:var(--surface-2); }
  .r td:first-child { box-shadow:inset 3px 0 0 var(--tone,transparent); }
  .r--ok { --tone:var(--ok); }
  .r--attention { --tone:var(--attention); }
  .r--bad { --tone:var(--bad); }

  .c-idx { font-family:var(--mono); font-size:.75rem; color:var(--ink-3);
           width:2.5rem; font-variant-numeric:tabular-nums; }
  .co { font-weight:550; }
  .note { font-size:.78rem; color:var(--ink-2); margin-top:.25rem; max-width:34ch; }
  .tkr { font-family:var(--mono); font-size:.82rem; font-weight:600;
         background:var(--accent-soft); color:var(--accent);
         padding:.15rem .45rem; border-radius:2px; white-space:nowrap; }
  .c-val { text-align:right; white-space:nowrap; }
  .fig { font-family:var(--mono); font-size:1.02rem; font-variant-numeric:tabular-nums; }
  .unit { font-family:var(--mono); font-size:.7rem; color:var(--ink-3); margin-left:.4rem; }
  .empty { color:var(--ink-3); font-style:italic; font-size:.82rem; }
  .pill { display:inline-block; font-size:.7rem; font-weight:600;
          padding:.2rem .55rem; border-radius:999px; white-space:nowrap; }
  .pill--ok { background:var(--ok-soft); color:var(--ok); }
  .pill--attention { background:var(--attention-soft); color:var(--attention); }
  .pill--bad { background:var(--bad-soft); color:var(--bad); }
  .c-ts time { font-family:var(--mono); font-size:.74rem; color:var(--ink-2);
               font-variant-numeric:tabular-nums; white-space:nowrap; }
  .src { font-size:.76rem; color:var(--accent); text-decoration:none;
         border-bottom:1px solid transparent; white-space:nowrap; }
  .src:hover, .src:focus-visible { border-bottom-color:currentColor; }

  .review { margin-top:2.5rem; border:1px solid var(--rule);
            border-left:3px solid var(--attention); border-radius:3px;
            background:var(--surface); padding:1.25rem 1.4rem; box-shadow:var(--shadow); }
  .rv { list-style:none; margin:.85rem 0 0; padding:0; display:grid; gap:.6rem; }
  .rv li { display:flex; flex-wrap:wrap; gap:.6rem; align-items:baseline; }
  .rv-co { font-weight:550; }
  .rv-msg { color:var(--ink-2); font-size:.87rem; }
  .rv-foot { margin:1rem 0 0; font-size:.83rem; color:var(--ink-3); max-width:62ch; }

  .notes { margin-top:3rem; padding-top:1.5rem; border-top:1px solid var(--rule); }
  .grid { display:grid; gap:1.4rem 2.5rem;
          grid-template-columns:repeat(auto-fit,minmax(15rem,1fr)); margin-top:1rem; }
  .grid h3 { font-size:.68rem; letter-spacing:.11em; text-transform:uppercase;
             color:var(--accent); font-weight:650; margin:0 0 .35rem; }
  .grid p { margin:0; font-size:.86rem; color:var(--ink-2); }
  .disclaim { margin-top:2rem; font-size:.79rem; color:var(--ink-3); max-width:70ch; }
  code { font-family:var(--mono); font-size:.85em; background:var(--rule-2);
         padding:.1rem .3rem; border-radius:2px; }
  a { color:var(--accent); }
  :focus-visible { outline:2px solid var(--accent); outline-offset:2px; border-radius:2px; }
  @media (prefers-reduced-motion:reduce) { * { transition:none !important; } }
  @media (max-width:40rem) { .prov { text-align:left; } }
"""


def render_dashboard(
    results: Sequence[RowResult],
    *,
    csv_bytes: bytes,
    csv_filename: str,
) -> str:
    """Return a complete, self-contained HTML page for ``results``.

    Args:
        results: the run's results, in input order.
        csv_bytes: the exact bytes written to the output CSV. Embedded behind
            the download control so what a reader takes away is the same file
            on disk, not a re-serialisation that could drift from it.
        csv_filename: the name the browser should save the download as.
    """
    failed = [result for result in results if not result.succeeded]
    succeeded = len(results) - len(failed)
    stamps = sorted(result.collected_at for result in results if result.collected_at)
    window = f"{stamps[0]} – {stamps[-1]}" if stamps else "—"
    units = sorted({result.currency for result in results if result.currency})
    unit_note = ", ".join(units) if units else "—"
    exit_code = 0 if not failed else 2

    download = base64.b64encode(csv_bytes).decode("ascii")
    rows_html = "\n".join(
        _render_row(index, result) for index, result in enumerate(results, start=1)
    )

    return f"""<title>LSE Watchlist — Collection Run</title>
<style>{_STYLES}</style>

<div class="wrap">
  <header class="mast">
    <div>
      <div class="eyebrow">London Stock Exchange · Watchlist collection</div>
      <h1>Latest displayed values</h1>
      <p class="sub">One snapshot of every instrument on the watchlist, read from the
      official LSE website and recorded with the moment it was collected.</p>
    </div>
    <div class="prov">
      source &nbsp;<b>londonstockexchange.com</b><br>
      window &nbsp;<b>{escape(window)}</b><br>
      units &nbsp;<b>{escape(unit_note)}</b> (as displayed)<br>
      exit code &nbsp;<b>{exit_code}</b>
      <a class="dl" href="data:text/csv;base64,{download}"
         download="{escape(csv_filename)}">Download CSV</a>
    </div>
  </header>
  <div class="rule-thin"></div>

  <dl class="stats">
    <div class="stat"><dt>Watchlist rows</dt><dd>{len(results)}</dd>
      <span class="qual">all preserved, in order</span></div>
    <div class="stat stat--ok"><dt>Collected</dt><dd>{succeeded}</dd>
      <span class="qual">value + unit recorded</span></div>
    <div class="stat stat--attention"><dt>Needs review</dt><dd>{len(failed)}</dd>
      <span class="qual">reported, not dropped</span></div>
    <div class="stat"><dt>Fabricated values</dt><dd>0</dd>
      <span class="qual">by design</span></div>
  </dl>

  <h2>The ledger</h2>
  <p class="sec-note">Every row carries where it came from and when. There is deliberately
  no chart comparing these figures: a share price is not a company's value, so ranking
  prices side by side would imply a comparison that does not exist.</p>

  <div class="scroll">
    <table>
      <thead>
        <tr>
          <th>#</th><th>Company</th><th>Ticker</th>
          <th style="text-align:right">Latest value</th>
          <th>Status</th><th>Collected (UTC)</th><th>Source</th>
        </tr>
      </thead>
      <tbody>
{rows_html}
      </tbody>
    </table>
  </div>
{_render_review(failed)}
  <section class="notes">
    <h2>What these numbers are</h2>
    <div class="grid">
      <div>
        <h3>Delayed, not real-time</h3>
        <p>The LSE website states its data is delayed by at least 15 minutes. These are the
        values it displayed, not an exchange-grade feed.</p>
      </div>
      <div>
        <h3>Units are kept as shown</h3>
        <p>GBX is pence. Units are recorded exactly as displayed and never converted, because
        GBX and GBP differ by a factor of 100.</p>
      </div>
      <div>
        <h3>Two different clocks</h3>
        <p>“Collected” is when this tool read the page, in UTC. The exchange publishes its own
        timestamp in local time; the two are never conflated.</p>
      </div>
      <div>
        <h3>Failures stay visible</h3>
        <p>A row that cannot be read keeps its place with a status and a reason. It is never
        dropped and never given a stand-in figure.</p>
      </div>
    </div>
    <p class="disclaim">Exit code <code>{exit_code}</code> reflects this run: 0 when every row
    succeeded, 2 when the output was written with rows needing review. Informational only;
    not financial advice. Onward redistribution of market data may require a separate terms
    and licensing review.</p>
  </section>
</div>
"""


def _render_row(index: int, result: RowResult) -> str:
    tone, label = _STATUS_PRESENTATION.get(result.status, ("bad", result.status.value))

    if result.value is not None:
        value_cell = (
            f'<span class="fig">{escape(str(result.value))}</span>'
            f'<span class="unit">{escape(result.currency or "")}</span>'
        )
    else:
        value_cell = (
            '<span class="empty" title="No value is ever invented for a failed row">'
            "not recorded</span>"
        )

    note = f'<div class="note">{escape(result.error_message)}</div>' if result.error_message else ""

    if result.source_url:
        source = (
            f'<a class="src" href="{escape(result.source_url)}" target="_blank" '
            'rel="noopener noreferrer">LSE page ↗</a>'
        )
    else:
        source = '<span class="empty">—</span>'

    return f"""      <tr class="r r--{tone}">
        <td class="c-idx">{index}</td>
        <td class="c-co"><span class="co">{escape(result.company_name)}</span>{note}</td>
        <td class="c-tkr"><span class="tkr">{escape(result.stock_code)}</span></td>
        <td class="c-val">{value_cell}</td>
        <td class="c-st"><span class="pill pill--{tone}">{escape(label)}</span></td>
        <td class="c-ts"><time>{escape(result.collected_at)}</time></td>
        <td class="c-src">{source}</td>
      </tr>"""


def _render_review(failed: Sequence[RowResult]) -> str:
    """A short "needs review" panel, omitted entirely when every row succeeded."""
    if not failed:
        return ""
    items = "\n".join(
        f'        <li><span class="tkr">{escape(result.stock_code)}</span>'
        f'<span class="rv-co">{escape(result.company_name)}</span>'
        f'<span class="rv-msg">{escape(result.error_message or "")}</span></li>'
        for result in failed
    )
    return f"""
    <section class="review" aria-labelledby="review-h">
      <h2 id="review-h">Needs review</h2>
      <ul class="rv">
{items}
      </ul>
      <p class="rv-foot">These rows were kept in the output rather than dropped, so the
      watchlist stays complete and the gap is visible.</p>
    </section>
"""


def summarise_statuses(results: Sequence[RowResult]) -> dict[str, int]:
    """Counts by status value, for logging alongside the rendered page."""
    return dict(Counter(result.status.value for result in results))


def write_dashboard(path: Path, results: Sequence[RowResult], csv_path: Path) -> None:
    """Render the dashboard for ``results`` and write it to ``path``.

    ``csv_path`` must already exist — it is read back so the embedded download
    is byte-for-byte the file the run produced.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    page = render_dashboard(
        results,
        csv_bytes=csv_path.read_bytes(),
        csv_filename=csv_path.name,
    )
    path.write_text(page, encoding="utf-8")
