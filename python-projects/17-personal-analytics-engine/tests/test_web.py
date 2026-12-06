"""The web app's server: answers this computer only, changes nothing, sends strict headers, and gives the same numbers as the
command line."""
import io
import json
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from plotly.offline import get_plotlyjs

from src.cli import main
from src.core.db import connect
from src.export import Snapshot
from src.report.build import build_report
from src.web import app as web
from src.web.serve import ServeError, check_host

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def snap(synth, tmp_path_factory):
    out, _ = synth
    path = tmp_path_factory.mktemp("web") / "a.db"
    base = ["--db", str(path), "--tz", "Europe/Berlin"]
    assert main(base + ["import", "chrome", str(out / "chrome" / "History")]) == 0
    assert main(base + ["import", "git", str(out / "repo"), "--author", "maya@example.org"]) == 0
    assert main(base + ["import", "ics", str(out / "calendar.ics")]) == 0
    assert main(base + ["import", "notes", str(out / "notes")]) == 0
    assert main(base + ["import", "mbox", str(out / "mail.mbox"), "--me", "maya@example.org"]) == 0
    conn = connect(path)
    try:
        return Snapshot.read(conn)
    finally:
        conn.close()


@pytest.fixture(scope="module")
def client(snap):
    return TestClient(web.create_app(snap), base_url="http://127.0.0.1:8017")


@pytest.fixture
def empty(tmp_path):
    return TestClient(web.create_app(Snapshot.read(connect(tmp_path / "e.db"))), base_url="http://127.0.0.1:8017")


# ------------------------------------------------------------------------------------------------- who it answers
@pytest.mark.parametrize("host", ["127.0.0.1:8017", "localhost:8017", "[::1]:8017", "LOCALHOST", "127.0.0.1"])
def test_requests_addressed_to_this_computer_are_answered(client, host):
    assert client.get("/api/overview", headers={"host": host}).status_code == 200


@pytest.mark.parametrize("host", ["evil.example:8017", "127.0.0.1.evil.example", "localhost.evil.example:8017", "192.168.1.5:8017",
                                  "", "0.0.0.0:8017"])
def test_a_request_addressed_to_another_name_is_refused(client, host):
    r = client.get("/api/overview", headers={"host": host})
    assert r.status_code == 403 and "only answers requests addressed to this computer" in r.json()["error"]
    assert client.get("/", headers={"host": host}).status_code == 403


@pytest.mark.parametrize("method", ["post", "put", "delete", "patch"])
def test_nothing_can_be_changed_through_it(client, method):
    r = getattr(client, method)("/api/overview")
    assert r.status_code == 405 and r.json()["error"] == "this server is read-only"


def test_every_route_only_reads(snap):
    for route in web.create_app(snap).routes:
        assert set(getattr(route, "methods", None) or {"GET"}) <= {"GET", "HEAD"}, route.path


def test_strict_headers_on_pages_and_no_caching_of_answers(client):
    page = client.get("/")
    csp = dict(r.strip().split(" ", 1) for r in page.headers["content-security-policy"].split(";"))
    assert csp["default-src"] == "'none'" and csp["connect-src"] == "'self'" and csp["frame-ancestors"] == "'none'"
    assert csp["script-src"] == "'self' 'unsafe-eval'" and "http" not in page.headers["content-security-policy"]
    assert page.headers["x-frame-options"] == "DENY" and page.headers["x-content-type-options"] == "nosniff"
    assert page.headers["referrer-policy"] == "no-referrer"
    assert client.get("/api/overview").headers["cache-control"] == "no-store"


# ------------------------------------------------------------------------------------------------- the API
def test_overview_says_what_is_there(client):
    j = client.get("/api/overview").json()
    assert j["data"] == {"first": "2026-01-05", "last": "2026-05-24", "days": 140}
    assert [s["kind"] for s in j["sources"]] == ["chrome", "git", "ics", "notes", "mbox"] and "path_hash" not in j["sources"][0]
    assert len(j["forecast_metrics"]) == 9


def test_the_report_has_the_same_numbers_as_the_command_line(client, snap):
    j = client.get("/api/report", params={"period": "month:2026-03"}).json()
    want = build_report(snap.data, "month:2026-03", insights=snap.insights()[0])
    assert j["report"]["start"] == "2026-03-01" and j["report"]["days"] == 31
    assert next(k for k in j["report"]["kpis"] if k["key"] == "commits")["value"] == 81 == next(k.value for k in want.kpis if k.key == "commits")
    assert list(j["figures"]) == ["time", "rhythm", "sites", "weeks"] and j["themes"]["dark"]["series-1"] == "#338ced"
    assert [f["id"] for f in j["findings"]] == [i.id for i in want.findings]


@pytest.mark.parametrize("params, message", [({"period": "fortnight"}, "cannot read the period"),
                                             ({"period": "month:2020-01"}, "no data from 2020-01-01"),
                                             ({"today": "soon"}, "today must be a date")])
def test_a_bad_report_request_says_why(client, params, message):
    r = client.get("/api/report", params=params)
    assert r.status_code == 400 and message in r.json()["error"]


def test_insights_and_one_finding_with_its_evidence(client, snap):
    j = client.get("/api/insights").json()
    found = snap.insights()[0].found
    assert [i["id"] for i in j["found"]] == [i.id for i in found] and j["tests"] > 200
    one = client.get(f"/api/insights/{found[0].id}").json()
    assert one["statement"] == found[0].statement and one["significant"] and len(one["evidence"]) == len(found[0].evidence)
    tested = next(i for i in snap.insights()[0].insights if not i.significant)     # tested, not reported: still opens
    other = client.get(f"/api/insights/{tested.id}").json()
    assert other["id"] == tested.id and other["significant"] is False
    r = client.get("/api/insights/nothing:like:this")
    assert r.status_code == 404 and "no finding" in r.json()["error"]


def test_the_app_uses_as_many_shuffles_as_the_command_line(client):
    from src.cli import build_parser
    assert client.get("/api/insights").json()["perms"] == build_parser().parse_args(["insights"]).perms == 999


def test_ask_answers_with_the_plan_and_its_rows(client):
    j = client.get("/api/ask", params={"q": "How many commits did I make in March?"}).json()
    assert j["source"] == "rules" and j["plan"]["measure"] == "commits" and "81" in j["answer"]
    assert j["understood"].startswith("Total commits") and len(j["evidence"]) == 31


ASK_EXAMPLES = re.findall(r'^  "([^"]+)",$', (ROOT / "web" / "src" / "components" / "Ask.jsx").read_text(), re.M)
COUNTS = {"commits", "visits", "sent", "notes", "meetings", "sessions", "focus_blocks"}


def test_every_example_button_in_the_app_is_read_the_way_it_is_meant(client):
    """The Ask screen offers these questions as examples, so each must be answered, and one about time must measure time."""
    assert len(ASK_EXAMPLES) == 5
    for q in ASK_EXAMPLES:
        j = client.get("/api/ask", params={"q": q}).json()
        assert "answer" in j and j["plan"].get("kind") != "unsupported", (q, j)
        if "time" in q:
            assert j["plan"]["measure"] not in COUNTS, (q, j["understood"])


def test_ask_gives_the_same_notes_as_the_command_line_each_once(client, snap):
    from src.ask.execute import Context, execute
    from src.ask.parse import understand
    for q in ("Which leisure sites took the most time last month?", "How many commits did I make in March?"):
        ctx = Context.of(snap.data, None)
        parsed = understand(q, ctx.today, ctx.first, snap.data.days["date"].iloc[-1], parser="rules")
        want = execute(parsed.plan, ctx).notes
        notes = client.get("/api/ask", params={"q": q}).json()["notes"]
        assert notes == want and len(set(notes)) == len(notes), q
    today = [n for n in client.get("/api/ask", params={"q": "How many commits did I make last week?"}).json()["notes"] if "today" in n]
    assert len(today) == 1                                       # 'last week' depends on today, so it is said, once


@pytest.mark.parametrize("params, message", [({"q": "  "}, "ask a question"), ({"q": "x" * 301}, "at most 300"),
                                             ({"q": "commits", "parser": "magic"}, "parser must be"),
                                             ({"q": "commits", "today": "x"}, "today must be a date")])
def test_a_bad_question_says_why(client, params, message):
    r = client.get("/api/ask", params=params)
    assert r.status_code == 400 and message in r.json()["error"]


def test_the_model_parser_falls_back_to_the_rules_when_no_model_answers(client, monkeypatch):
    monkeypatch.setenv("PA_OLLAMA_URL", "http://127.0.0.1:9")                 # nothing listens there
    j = client.get("/api/ask", params={"q": "How many commits did I make in March?", "parser": "model"}).json()
    assert j["source"] == "rules (model unavailable)" and any("the model could not be used" in n for n in j["notes"])
    monkeypatch.setenv("PA_OLLAMA_URL", "http://example.org:11434")
    r = client.get("/api/ask", params={"q": "commits", "parser": "model"})
    assert r.status_code == 400 and "must run on this computer" in r.json()["error"]


def test_forecast_and_suggestions(client):
    f = client.get("/api/forecast").json()
    assert [m["metric"] for m in f["metrics"]][:2] == ["active_min", "work_min"] and len(f["metrics"]) == 9
    m = f["metrics"][0]
    assert len(m["recent"]) == 28 and m["recent"][-1]["date"] == "2026-05-24" and m["label"] == "active time"
    assert f["labels"]["seasonal_naive"] == "the same weekday last week" and f["themes"]["light"]["series-2"] == "#f47230"
    s = client.get("/api/suggest").json()
    assert [c["shown"] for c in s["comparisons"]] == [False] * 3 and "not proof of a cause" in s["note"]


def test_the_export_is_a_download(client):
    r = client.get("/api/export")
    assert r.headers["content-type"] == "application/zip" and r.headers["cache-control"] == "no-store"
    assert r.headers["content-disposition"] == 'attachment; filename="personal-analytics-export.zip"'
    assert "events.csv" in zipfile.ZipFile(io.BytesIO(r.content)).namelist()


def test_an_unknown_api_address_is_a_json_404(client):
    r = client.get("/api/nothing")
    assert r.status_code == 404 and r.json() == {"error": "no such address: /api/nothing"}


def test_no_data_yet_is_said_plainly(empty):
    assert empty.get("/api/overview").json()["data"] is None
    for path in ("/api/report", "/api/insights", "/api/forecast", "/api/suggest", "/api/ask?q=commits"):
        r = empty.get(path)
        assert r.status_code == 409 and "import a source first" in r.json()["error"], path


def test_answers_are_strict_json(client):
    for path in ("/api/report?period=all", "/api/forecast", "/api/insights"):
        json.loads(client.get(path).text, parse_constant=lambda c: pytest.fail(f"{path} has {c}"))


# ------------------------------------------------------------------------------------------------- the app and its files
def test_plotly_comes_from_this_server(client):
    r = client.get("/vendor/plotly.min.js")
    assert r.status_code == 200 and r.content == get_plotlyjs().encode() and r.headers["content-type"].startswith("text/javascript")


def test_the_page_is_served_for_any_screen_and_files_only_from_assets(tmp_path, snap):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<p>app</p>")
    (dist / "assets" / "a.js").write_text("x")
    (tmp_path / "secret.txt").write_text("no")
    c = TestClient(web.create_app(snap, dist=dist), base_url="http://127.0.0.1")
    assert c.get("/").text == c.get("/insights/x").text == "<p>app</p>"
    assert c.get("/assets/a.js").text == "x" and "immutable" in c.get("/assets/a.js").headers["cache-control"]
    for bad in ("/assets/%2e%2e/%2e%2e/secret.txt", "/assets/..%2f..%2fsecret.txt", "/assets/nope.js"):
        assert c.get(bad).status_code == 404, bad
    r = c.get("/assets/../../secret.txt")                       # the client tidies this to /secret.txt: the page, not the file
    assert r.text == "<p>app</p>"
    missing = TestClient(web.create_app(snap, dist=tmp_path / "none"), base_url="http://127.0.0.1").get("/")
    assert missing.status_code == 503 and "npm run build" in missing.text


def test_the_built_app_is_committed_and_loads_nothing_from_elsewhere():
    index = (ROOT / "web" / "dist" / "index.html").read_text()
    assert '<script src="/vendor/plotly.min.js"></script>' in index and "/assets/" in index
    names_only = index.replace("xmlns='http://www.w3.org/2000/svg'", "")   # an SVG namespace is a name, never fetched
    assert "http://" not in names_only and "https://" not in names_only


def test_only_the_api_client_fetches_anything():
    users = [p.relative_to(ROOT).as_posix() for p in (ROOT / "web" / "src").rglob("*.js*") if "fetch(" in p.read_text()]
    assert users == ["web/src/api.js"]
    assert "XMLHttpRequest" not in "".join(p.read_text() for p in (ROOT / "web" / "src").rglob("*.js*"))


# ------------------------------------------------------------------------------------------------- serving
@pytest.mark.parametrize("host, want", [("127.0.0.1", "127.0.0.1"), ("localhost", "127.0.0.1"), ("::1", "::1"), ("127.0.0.2", "127.0.0.2")])
def test_serving_on_a_loopback_address(host, want):
    assert check_host(host) == want


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.5", "::", "example.org", "10.0.0.1"])
def test_serving_anywhere_else_is_refused(host):
    with pytest.raises(ServeError, match="loopback"):
        check_host(host)


def test_serve_listens_only_on_the_address_it_checked_and_trusts_no_proxy(snap, monkeypatch):
    from src.web import serve as serving
    calls = []
    monkeypatch.setattr(serving.uvicorn, "run", lambda app, **kw: calls.append(kw))
    serving.serve(snap, "localhost", 8099)
    assert calls[0]["host"] == "127.0.0.1" and calls[0]["port"] == 8099 and calls[0]["proxy_headers"] is False
    assert calls[0]["server_header"] is False and calls[0]["access_log"] is False
    with pytest.raises(ServeError):
        serving.serve(snap, "0.0.0.0", 8099)
    assert len(calls) == 1


@pytest.mark.parametrize("args, message", [(["--host", "0.0.0.0"], "would let other computers read your data"),
                                           (["--port", "0"], "--port must be between")])
def test_the_serve_command_refuses_before_listening(tmp_path, capsys, args, message):
    assert main(["--db", str(tmp_path / "e.db"), "serve", *args]) == 1
    assert message in capsys.readouterr().err
