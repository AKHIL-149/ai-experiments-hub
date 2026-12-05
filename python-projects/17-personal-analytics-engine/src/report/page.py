"""The report as one HTML file: plotly.js, the figures and the tables all inside it, nothing fetched from anywhere.

Two locks keep it offline: nothing in the file points outside it (no script or style sources, no fonts, no images), and a
Content-Security-Policy tells the browser to refuse any connection the page might still try. Every text that comes from
the data (site names, finding statements) is escaped. The file holds your activity, so it is written readable by you only.
"""
import html
import json
import os
from pathlib import Path

import plotly.io as pio
from plotly.offline import get_plotlyjs

from src.insights.detect import fmt
from src.insights.metrics import WEEKDAY_NAMES
from src.report.build import KIND_LABELS, KINDS, Kpi, Report, block_labels
from src.report.charts import FONT, THEMES, all_charts

CSP = ("default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; style-src 'unsafe-inline'; img-src data: blob:; "
       "font-src 'none'; connect-src 'none'; form-action 'none'; base-uri 'none'")

STYLE = """
:root { color-scheme: light; --page: #f9f9f9; --surface: #ffffff; --text: #191919; --muted: #666666; --hairline: #e7e7e7;
        --ring: rgba(11,11,11,0.10); }
:root[data-theme="dark"] { color-scheme: dark; --page: #0b0b0b; --surface: #191919; --text: #efefef; --muted: #9c9c9c;
        --hairline: #303030; --ring: rgba(255,255,255,0.10); }
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--text); font-family: FONT; font-size: 14px; line-height: 1.45; }
main { max-width: 980px; margin: 0 auto; padding: 24px 16px 48px; }
header { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }
h1 { font-size: 22px; margin: 0 0 4px; font-weight: 600; }
h2 { font-size: 16px; margin: 32px 0 8px; font-weight: 600; }
h3 { font-size: 15px; margin: 8px 8px 0; font-weight: 600; }
.sub, .note, footer, .legend-note { color: var(--muted); }
.note { margin: 2px 0; font-size: 13px; }
label.theme { color: var(--muted); font-size: 13px; }
select { font: inherit; color: var(--text); background: var(--surface); border: 1px solid var(--ring); border-radius: 6px; padding: 2px 6px; }
.kpis { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 12px; margin-top: 20px; }
.tile, .card { background: var(--surface); border: 1px solid var(--ring); border-radius: 10px; }
.tile { padding: 12px 14px; }
.tile .label { color: var(--muted); font-size: 13px; }
.tile .value { font-size: 24px; font-weight: 600; margin-top: 2px; }
.tile .delta { color: var(--muted); font-size: 12px; margin-top: 2px; }
.card { padding: 8px 8px 4px; margin-top: 16px; }
details { margin: 4px 8px 8px; }
summary { color: var(--muted); cursor: pointer; font-size: 13px; }
table { border-collapse: collapse; margin-top: 8px; font-size: 12.5px; font-variant-numeric: tabular-nums; }
th, td { padding: 3px 10px 3px 0; text-align: right; border-bottom: 1px solid var(--hairline); white-space: nowrap; }
th:first-child, td:first-child { text-align: left; }
th { color: var(--muted); font-weight: 600; }
.scroll { overflow-x: auto; }
ul.findings { padding-left: 18px; }
ul.findings li { margin: 6px 0; }
code { font-size: 12px; color: var(--muted); }
footer { margin-top: 40px; font-size: 12.5px; border-top: 1px solid var(--hairline); padding-top: 12px; }
""".replace("FONT", FONT)

SCRIPT = """
(function () {
  const DATA = JSON.parse(document.getElementById('report-data').textContent);
  const media = window.matchMedia('(prefers-color-scheme: dark)');
  const select = document.getElementById('theme');
  const config = {displaylogo: false, responsive: true, modeBarButtonsToRemove: ['select2d', 'lasso2d', 'autoScale2d']};
  function themeName() { return select.value === 'auto' ? (media.matches ? 'dark' : 'light') : select.value; }
  function paint() {
    const name = themeName(), t = DATA.themes[name];
    document.documentElement.dataset.theme = name;
    for (const [id, fig] of Object.entries(DATA.figures)) {
      const el = document.getElementById('chart-' + id);
      if (!el || !el.data) continue;
      const axis = {gridcolor: t.grid, linecolor: t.axis, spikecolor: t.axis, tickfont: {color: t.muted_text},
                    'title.font.color': t.muted_text};
      const layout = {paper_bgcolor: t.surface, plot_bgcolor: t.surface, 'font.color': t.muted_text,
                      'legend.font.color': t.muted_text};
      for (const k of Object.keys(el.layout)) {
        if (/^[xy]axis\\d*$/.test(k)) for (const [p, v] of Object.entries(axis)) layout[k + '.' + p] = v;
      }
      Plotly.relayout(el, layout);
      el.data.forEach((trace, i) => {
        const role = trace.meta && trace.meta.role;
        if (role === 'ramp') Plotly.restyle(el, {colorscale: [t.ramp], 'colorbar.tickfont.color': t.muted_text,
                                                 'colorbar.title.font.color': t.muted_text}, [i]);
        else if (role) Plotly.restyle(el, {'marker.color': t[role], 'marker.line.color': t.surface}, [i]);
      });
    }
  }
  for (const [id, fig] of Object.entries(DATA.figures)) {
    Plotly.newPlot('chart-' + id, fig.data, fig.layout, config);
  }
  select.addEventListener('change', paint);
  media.addEventListener('change', paint);
  paint();
})();
"""


def _e(text) -> str:
    return html.escape(str(text), quote=True)


def _number(v: float, unit: str) -> str:
    return fmt(v, "min") if unit == "min" else f"{v:,.0f}"


def _kpi(k: Kpi, r: Report) -> str:
    if r.previous is None:
        delta = "no earlier period to compare"
    elif k.previous == 0:
        delta = "none in the period before" if k.value == 0 else "up from none in the period before"
    else:
        c = k.change
        arrow = "▲" if c > 0 else "▼" if c < 0 else "="
        delta = f"{arrow} {abs(c):.0%} against {_number(k.previous, k.unit)} the {r.n_days} days before"
    per = " (average)" if k.unit == "min" else f" (in {r.n_days} days)"
    return (f'<div class="tile"><div class="label">{_e(k.label)}{_e(per)}</div><div class="value">{_e(_number(k.value, k.unit))}</div>'
            f'<div class="delta">{_e(delta)}</div></div>')


def _table(head: list[str], rows: list[list]) -> str:
    h = "".join(f"<th>{_e(c)}</th>" for c in head)
    body = "".join("<tr>" + "".join(f"<td>{_e(c)}</td>" for c in row) + "</tr>" for row in rows)
    return f'<details><summary>Table</summary><div class="scroll"><table><thead><tr>{h}</tr></thead><tbody>{body}</tbody></table></div></details>'


def _tables(r: Report) -> dict[str, str]:
    t = {"time": _table(["day"] + [KIND_LABELS[k] for k in KINDS] + ["All active time", "Focus"],
                        [[f"{WEEKDAY_NAMES[row['date'].weekday()][:3]} {row['date']}"]
                         + [fmt(row[f"{k}_min"], "min") for k in KINDS] + [fmt(row["active_min"], "min"), fmt(row["focus_min"], "min")]
                         for _, row in r.days.iterrows()]),
         "rhythm": _table(["weekday (days)"] + block_labels(),
                          [[f"{WEEKDAY_NAMES[w]} ({r.rhythm_days[w]})"] + [f"{v:.1f}" for v in r.rhythm[w]] for w in range(7)]),
         "weeks": _table(["week of", "active time", "days in the data", "in this report"],
                         [[str(w["monday"]), fmt(w["active_min"], "min"), int(w["days"]), "yes" if w["in_period"] else ""]
                          for _, w in r.weeks.iterrows()])}
    if not r.sites.empty:
        t["sites"] = _table(["site", "counts as", "time", "visits"],
                            [[s["site"], KIND_LABELS.get(s["kind"], s["kind"]), fmt(s["minutes"], "min"), int(s["visits"])]
                             for _, s in r.sites.head(25).iterrows()])
    return t


def _findings(items, empty: str) -> str:
    if not items:
        return f'<p class="note">{_e(empty)}</p>'
    lis = []
    for i in items:
        score = f"q = {i.q:.3f}" if i.q is not None else f"z = {i.z:+.1f}"
        lis.append(f"<li>{_e(i.statement)} <code>{_e(score)} · {_e(i.id)}</code></li>")
    return '<ul class="findings">' + "".join(lis) + "</ul>"


def _json_for_script(text: str) -> str:
    """JSON that cannot end its <script> element early, whatever the data says."""
    return text.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def render(r: Report) -> str:
    charts = all_charts(r)
    figures = "{" + ",".join(f"{json.dumps(k)}:{pio.to_json(f, validate=False, engine='json')}" for k, f in charts.items()) + "}"
    data = '{"themes":' + json.dumps(THEMES) + ',"figures":' + figures + "}"
    tables = _tables(r)
    plotly_js = get_plotlyjs()
    if "</script" in plotly_js.lower():
        raise RuntimeError("the bundled plotly.js contains '</script' and cannot be inlined safely")
    titles = {"time": "", "rhythm": "Page visits, commits and sent emails, counted in 3-hour blocks of each day.",
              "sites": "Time a visit owned (see timeuse), by the site's domain.",
              "weeks": "Whole weeks; a week at the edge of the data has fewer days (the tooltip and table say how many)."}
    cards = "".join(f'<section class="card"><h3>{_e(f.layout.meta["title"])}</h3><div id="chart-{k}"></div>'
                    + (f'<p class="note legend-note" style="margin:0 8px">{_e(titles[k])}</p>' if titles[k] else "")
                    + tables[k] + "</section>" for k, f in charts.items())
    notes = "".join(f'<p class="note">{_e(n)}</p>' for n in r.notes)
    span = f"{r.start} to {r.end}" if r.start != r.end else f"{r.start}"
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="{_e(CSP)}">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Activity report, {_e(span)}</title>
<style>{STYLE}</style>
</head>
<body>
<main>
<header>
  <div>
    <h1>Activity report</h1>
    <div class="sub">{_e(span)} · {r.n_days} day{"s" if r.n_days != 1 else ""} · the data covers {_e(r.first)} to {_e(r.last)} · a day runs {r.day_start_hour:02d}:00 to {r.day_start_hour:02d}:00</div>
    {notes}
  </div>
  <label class="theme">Theme <select id="theme"><option value="auto">as the system</option><option value="light">light</option><option value="dark">dark</option></select></label>
</header>
<section class="kpis">{"".join(_kpi(k, r) for k in r.kpis)}</section>
{cards}
<h2>Found in this period</h2>
{_findings(r.findings, "No change, unusual day or unusual week in this period passed the tests.")}
<h2>Across all the data</h2>
{_findings(r.spanning, "No trend or weekly rhythm passed the tests.")}
<p class="note">Each finding passed a permutation test corrected for the number of patterns looked at (q), or is at least 3.5 robust
standard deviations from what is usual around it (z). <code>python3 -m src.cli insights --evidence ID</code> shows the rows behind one.</p>
<footer>Made on this computer by <code>python3 -m src.cli report</code>. Every number was computed from your imported traces by code; no model
wrote any of it. This file holds your activity, was written readable by you only, and loads nothing from the network.</footer>
</main>
<script type="application/json" id="report-data">{_json_for_script(data)}</script>
<script>{plotly_js}</script>
<script>{SCRIPT}</script>
</body>
</html>
"""


def write(path: Path, text: str | bytes) -> None:
    """Write owner-only (0600), also when the file already existed with wider permissions. Text is written as UTF-8."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.fchmod(fd, 0o600)
        with (os.fdopen(fd, "wb") if isinstance(text, bytes) else os.fdopen(fd, "w", encoding="utf-8")) as fh:
            fd = None
            fh.write(text)
    finally:
        if fd is not None:
            os.close(fd)
