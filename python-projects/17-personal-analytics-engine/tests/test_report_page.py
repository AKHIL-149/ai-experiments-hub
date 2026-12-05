"""The report's charts and its HTML file: drawn from the numbers, coloured by what they show, offline, escaped, owner-only."""
import json
import os
import re
import stat

import numpy as np
import pytest

from src.report import charts, page
from src.report.build import KINDS, build_report
from tests.ask_helpers import LAST, make_data

VALIDATED = {"light": ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"],      # passed the dataviz palette checks
             "dark": ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b"]}


def report(period="all", data=None):
    return build_report(data or make_data(), period, today=LAST)


# ------------------------------------------------------------------------------------------------- charts
def test_the_palette_is_the_validated_one_and_both_themes_have_every_role():
    for mode, colours in VALIDATED.items():
        assert [charts.THEMES[mode][f"series-{i}"] for i in range(1, 6)] == colours
    assert charts.THEMES["light"].keys() == charts.THEMES["dark"].keys()


def test_time_by_kind_stacks_the_kinds_in_a_fixed_order_and_colour():
    r = report()
    fig = charts.time_by_kind(r)
    assert [t.name for t in fig.data] == ["Work", "Email and chat", "Leisure sites", "Other sites", "Meetings"]
    assert [t.meta["role"] for t in fig.data] == [f"series-{i}" for i in range(1, 6)]
    assert fig.layout.barmode == "stack" and fig.layout.hovermode == "x unified"
    meetings = fig.data[4]
    assert list(meetings.y) == pytest.approx(list(r.days["meeting_min"] / 60))
    assert meetings.customdata[2] == "1 h 00 min" and meetings.customdata[0] == "0 min"


def test_bars_stay_thin():
    for n in (1, 7, 28, 140, 400):
        gap = charts._gap_for(n)
        assert (1 - gap) * charts.PLOT_WIDTH_PX / n <= charts.MAX_BAR_PX + 1e-9 and gap >= 0.15


def test_the_rhythm_heatmap_is_the_rhythm_table():
    r = report()
    fig = charts.rhythm(r)
    h = fig.data[0]
    assert np.array_equal(np.asarray(h.z), r.rhythm) and list(h.x) == ["0-3", "3-6", "6-9", "9-12", "12-15", "15-18", "18-21", "21-24"]
    assert list(h.y)[0] == "Monday" and fig.layout.yaxis.autorange == "reversed" and h.meta["role"] == "ramp"
    assert h.text[0][6] == "1.2 events a day, averaged over 4 Mondays"


def test_sites_keep_their_kind_colour_whatever_else_is_shown():
    r = report()
    fig = charts.top_sites(r)
    roles = {t.name: t.meta["role"] for t in fig.data}
    assert roles == {"Work": "series-1", "Leisure sites": "series-3"}                # no other kinds present: no repaint
    assert list(fig.layout.yaxis.categoryarray) == ["github.com", "reddit.com", "youtube.com"]   # largest on top
    leisure = next(t for t in fig.data if t.name == "Leisure sites")
    assert list(leisure.x) == pytest.approx([1.0, 50 / 60]) and leisure.customdata[0][1] == 2


def test_a_single_kind_of_site_is_named_in_the_title():
    data = make_data()
    data.segments = data.segments[data.segments["cls"] != "work"]
    figs = charts.all_charts(report(data=data))
    assert figs["sites"].layout.meta["title"] == "The 2 sites that took the most time (all counted as leisure sites)"
    assert figs["sites"].layout.showlegend is False and figs["weeks"].layout.showlegend is False


def test_weeks_put_the_report_in_colour_and_the_rest_in_grey_on_a_time_axis():
    r = build_report(make_data(), "last_days:7", today=LAST)
    fig = charts.weeks(r)
    assert [(t.name, t.meta["role"], len(t.x)) for t in fig.data] == [("Weeks in this report", "series-1", 1), ("Other weeks", "muted", 3)]
    assert fig.layout.xaxis.type == "date"


def test_one_axis_per_chart_a_legend_for_several_series_and_no_dashes():
    for fig in [*charts.all_charts(report()).values(), *charts.all_charts(report("last_days:7")).values()]:
        lay = fig.to_plotly_json()["layout"]
        assert not any(re.fullmatch(r"[xy]axis\d+", k) for k in lay)               # never a second axis
        assert fig.layout.showlegend == (len(fig.data) >= 2)
        assert fig.layout.xaxis.spikedash == "solid" and fig.layout.meta["title"]
        assert all(t.meta["role"] in charts.THEMES["light"] for t in fig.data)


# ------------------------------------------------------------------------------------------------- the page
@pytest.fixture(scope="module")
def html():
    return page.render(report())


def outside_plotly(text: str) -> str:
    """The page without the plotly.js bundle (which has URLs in its own code and comments)."""
    js = page.get_plotlyjs()
    assert text.count(js) == 1
    return text.replace(js, "")


def test_nothing_in_the_page_points_outside_it(html):
    rest = outside_plotly(html)
    assert not re.search(r"<(script|link|img|iframe|source|video|audio|object|embed)\b[^>]*\b(src|href|data)\s*=", rest, re.I)
    assert "http://" not in rest and "https://" not in rest and "@import" not in rest and "url(" not in rest


def test_the_browser_is_told_to_refuse_any_connection(html):
    csp = __import__("html").unescape(re.search(r'<meta http-equiv="Content-Security-Policy" content="([^"]+)">', html).group(1))
    rules = dict(r.strip().split(" ", 1) for r in csp.split(";"))
    assert rules["default-src"] == "'none'" and rules["connect-src"] == "'none'" and rules["font-src"] == "'none'"
    assert "http" not in csp and rules["img-src"] == "data: blob:"


def test_the_embedded_data_is_the_charts(html):
    data = json.loads(re.search(r'<script type="application/json" id="report-data">(.*?)</script>', html, re.S).group(1))
    assert list(data["figures"]) == ["time", "rhythm", "sites", "weeks"] and data["themes"] == charts.THEMES
    time = data["figures"]["time"]["data"]
    assert [t["name"] for t in time] == ["Work", "Email and chat", "Leisure sites", "Other sites", "Meetings"]
    assert html.count("<details>") == 4 and html.count('<div class="tile">') == 6


def test_text_from_the_data_cannot_break_out_of_the_page():
    data = make_data()
    evil = "</script><img src=x onerror=alert(1)>&amp;"
    data.segments.loc[data.segments["category"] == "reddit.com", "category"] = evil
    text = page.render(report(data=data))
    rest = outside_plotly(text)
    assert "<img src=x" not in rest and rest.count("</script>") == 3          # only the page's own three scripts end
    assert "&lt;/script&gt;&lt;img src=x onerror=alert(1)&gt;&amp;amp;" in rest   # escaped in the table
    blob = re.search(r'id="report-data">(.*?)</script>', text, re.S).group(1)
    assert "<" not in blob and ">" not in blob                               # no tag of any kind can start inside the data
    assert evil in json.dumps(json.loads(blob)["figures"]["sites"]["data"], ensure_ascii=False).replace("\\u003c", "<")


def test_kpi_tiles_say_the_change_in_words():
    week = page.render(build_report(make_data(), "last_days:7", today=LAST))
    assert "▲ 41% against 119 the 7 days before" in week                     # commits 168 against 119
    assert "= 0% against 1 h 14 min the 7 days before" in week               # the same active time
    assert "none in the period before" in week                               # no emails sent either week
    assert "no earlier period to compare" in page.render(report("last_days:28"))


def test_the_file_is_written_readable_by_its_owner_only(tmp_path):
    path = tmp_path / "deep" / "r.html"
    page.write(path, "one")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600 and path.read_text() == "one"
    os.chmod(path, 0o644)
    page.write(path, "two")
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600 and path.read_text() == "two"
    page.write(path, b"\x00\xff")
    assert path.read_bytes() == b"\x00\xff" and stat.S_IMODE(os.stat(path).st_mode) == 0o600
