"""The report's charts, as plotly figures built only from the report's tables.

Colours follow the kind of activity, never its rank: work is always slot 1, meetings always slot 5, in every chart, whichever
kinds happen to be present. Each trace carries its colour role in `meta`, so the page can switch every figure between the
light and the dark palette (`THEMES`) without rebuilding it. The palette passed the colour-vision checks of the dataviz
validator in both modes; four light-mode colours are under 3:1 against white, so every chart has a legend and a table view.
"""
import plotly.graph_objects as go

from src.insights.detect import fmt
from src.insights.metrics import BLOCK_HOURS, N_BLOCKS, WEEKDAY_NAMES
from src.report.build import KIND_LABELS, KINDS, Report

THEMES = {
    "light": {"surface": "#ffffff", "text": "#191919", "muted_text": "#666666", "grid": "#e7e7e7", "axis": "#c2c2c2",
              "series-1": "#257de0", "series-2": "#f47230", "series-3": "#00b894", "series-4": "#f2a600", "series-5": "#ee7fac",
              "muted": "#c2c2c2",
              "ramp": [[0, "#cce3fd"], [0.25, "#84b9f3"], [0.5, "#338ced"], [0.75, "#1b64be"], [1, "#0e3d7e"]]},
    "dark": {"surface": "#191919", "text": "#efefef", "muted_text": "#9c9c9c", "grid": "#303030", "axis": "#474747",
             "series-1": "#338ced", "series-2": "#e76624", "series-3": "#00a888", "series-4": "#d28e05", "series-5": "#e24d8b",
             "muted": "#474747",
             "ramp": [[0, "#0e3d7e"], [0.25, "#1757ac"], [0.5, "#2370cd"], [0.75, "#519ced"], [1, "#9dc8f7"]]},
}
SLOT = {k: f"series-{i}" for i, k in enumerate(KINDS, 1)}
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'
MAX_BAR_PX = 24
PLOT_WIDTH_PX = 900                    # the width the page gives a chart, for keeping bars thin


def _gap_for(n_bars: int, width_px: float = PLOT_WIDTH_PX) -> float:
    """A bargap that keeps each bar at most MAX_BAR_PX wide, and leaves at least 15% of each slot as air."""
    if n_bars <= 0:
        return 0.15
    return max(0.15, 1 - MAX_BAR_PX / (width_px / n_bars))


def _layout(fig: go.Figure, title: str, *, height: int, y_title: str = "", x_title: str = "", legend: bool = True) -> go.Figure:
    """The title goes in meta (the page prints it above the chart, where a legend cannot cover it)."""
    t = THEMES["light"]
    fig.update_layout(
        meta={"title": title},
        height=height, margin={"l": 64, "r": 16, "t": 36 if legend else 12, "b": 48},
        paper_bgcolor=t["surface"], plot_bgcolor=t["surface"], font={"family": FONT, "size": 12, "color": t["muted_text"]},
        showlegend=legend, legend={"orientation": "h", "x": 0, "y": 1.02, "yanchor": "bottom", "font": {"color": t["muted_text"]},
                                   "traceorder": "normal"},
        hoverlabel={"font": {"family": FONT}}, barcornerradius=4,
    )
    axis = {"gridcolor": t["grid"], "gridwidth": 1, "linecolor": t["axis"], "zeroline": False, "ticks": "",
            "tickfont": {"color": t["muted_text"]}, "title": {"font": {"color": t["muted_text"]}}}
    fig.update_xaxes(**axis, showgrid=False, showline=True, title_text=x_title,
                     spikedash="solid", spikethickness=1, spikecolor=t["axis"], spikemode="across")
    fig.update_yaxes(**axis, showgrid=True, showline=False, title_text=y_title, rangemode="tozero")
    return fig


def time_by_kind(r: Report) -> go.Figure:
    """Where the time went, day by day: one stacked column per day, the kinds always in the same order and colours."""
    fig = go.Figure()
    x = [str(d) for d in r.days["date"]]
    for k in KINDS:
        minutes = r.days[f"{k}_min"].to_numpy()
        fig.add_bar(x=x, y=minutes / 60, name=KIND_LABELS[k], meta={"role": SLOT[k]},
                    marker={"color": THEMES["light"][SLOT[k]], "line": {"color": THEMES["light"]["surface"], "width": 1}},
                    customdata=[fmt(m, "min") for m in minutes],
                    hovertemplate="%{customdata}<extra>" + KIND_LABELS[k] + "</extra>")
    fig.update_layout(barmode="stack", bargap=_gap_for(len(x)), hovermode="x unified")
    _layout(fig, "Where the time went, by day", height=360, y_title="hours")
    fig.update_xaxes(type="category" if len(x) <= 14 else "date")
    return fig


def rhythm(r: Report) -> go.Figure:
    """Events per day by weekday and 3-hour block (page visits, commits and sent emails together)."""
    t = THEMES["light"]
    blocks = [f"{b * BLOCK_HOURS}-{(b + 1) * BLOCK_HOURS}" for b in range(N_BLOCKS)]      # short ("9-12"): fits a narrow page
    text = [[f"{r.rhythm[w, b]:.1f} events a day, averaged over {r.rhythm_days[w]} {WEEKDAY_NAMES[w]}s"
             for b in range(len(blocks))] for w in range(7)]
    fig = go.Figure(go.Heatmap(z=r.rhythm, x=blocks, y=WEEKDAY_NAMES, colorscale=t["ramp"], zmin=0, meta={"role": "ramp"},
                               xgap=2, ygap=2, text=text, hovertemplate="%{y} %{x}: %{text}<extra></extra>",
                               colorbar={"title": {"text": "events a day", "side": "right"}, "thickness": 10, "outlinewidth": 0,
                                         "tickfont": {"color": t["muted_text"]}}))
    _layout(fig, "When things happen: events a day, by weekday and time of day", height=320, x_title="hours of the day",
            legend=False)
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(showline=False, type="category", tickangle=0)
    return fig


def top_sites(r: Report, n: int = 10) -> go.Figure:
    """The sites that took the most time, largest first, coloured by the kind of activity they count as."""
    top = r.sites.head(n)
    order = list(top["site"])
    fig = go.Figure()
    for k in KINDS:
        part = top[top["kind"] == k]
        if part.empty:
            continue
        fig.add_bar(y=list(part["site"]), x=part["minutes"] / 60, orientation="h", name=KIND_LABELS[k], meta={"role": SLOT[k]},
                    marker={"color": THEMES["light"][SLOT[k]]},
                    customdata=[[fmt(m, "min"), int(v)] for m, v in zip(part["minutes"], part["visits"])],
                    hovertemplate="%{y}: %{customdata[0]} over %{customdata[1]} visits<extra>" + KIND_LABELS[k] + "</extra>")
    band = 34
    fig.update_layout(barmode="overlay", bargap=1 - MAX_BAR_PX / band)
    kinds = [t.name for t in fig.data]
    title = f"The {len(order)} site{'s' if len(order) != 1 else ''} that took the most time"
    if len(kinds) == 1:
        title += f" (all counted as {kinds[0].lower()})"      # no legend for one series, so the title says what the colour is
    _layout(fig, title, height=max(160, band * len(order) + 110), x_title="hours")
    fig.update_yaxes(categoryorder="array", categoryarray=order[::-1], showgrid=False, type="category")
    fig.update_xaxes(showgrid=True, showline=False, rangemode="tozero")
    return fig


def weeks(r: Report) -> go.Figure:
    """Active time per week over all the data, the weeks of this report in colour and the rest in grey."""
    fig = go.Figure()
    w = r.weeks
    for in_period, name, role in ((True, "Weeks in this report", "series-1"), (False, "Other weeks", "muted")):
        part = w[w["in_period"] == in_period]
        if part.empty:
            continue
        fig.add_bar(x=[str(m) for m in part["monday"]], y=part["active_min"] / 60, name=name, meta={"role": role},
                    marker={"color": THEMES["light"][role]},
                    customdata=[[fmt(a, "min"), int(d)] for a, d in zip(part["active_min"], part["days"])],
                    hovertemplate="week of %{x}: %{customdata[0]} active (%{customdata[1]} of 7 days in the data)<extra></extra>")
    fig.update_layout(barmode="overlay", bargap=_gap_for(len(w)))
    _layout(fig, "Active time per week, all the data", height=300, y_title="hours")
    fig.update_xaxes(type="date", tickformat="%b %-d", hoverformat="%Y-%m-%d")   # a time axis keeps the weeks in order
    return fig


def all_charts(r: Report) -> dict[str, go.Figure]:
    charts = {"time": time_by_kind(r), "rhythm": rhythm(r)}
    if not r.sites.empty:
        charts["sites"] = top_sites(r)
    charts["weeks"] = weeks(r)
    for fig in charts.values():
        fig.update_layout(showlegend=len(fig.data) >= 2)        # one series: the title names it, a legend box would repeat it
        if len(fig.data) < 2:
            fig.update_layout(margin={"t": 12})
    return charts
