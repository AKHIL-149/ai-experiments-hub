"""The web app's server: the built React app, plotly.js, and a read-only JSON API over one snapshot of your data.

What keeps it private:
  * It only listens on this computer (serve.py refuses any other address), and it only answers requests addressed to this
    computer by name (127.0.0.1, localhost or ::1). A web page elsewhere cannot point a name of its own at 127.0.0.1 and
    read your data through it (DNS rebinding): such a request carries that other name and gets 403.
  * Nothing can be changed through it: every route is a GET, the data is read once at start, and the database connection is
    closed before the first request. Forgetting, importing and encrypting stay in the command line.
  * Pages are sent with a Content-Security-Policy that allows scripts, styles, data and images from this server only, and
    no framing; API answers are never cached.
"""
import json
from datetime import date
from pathlib import Path

import plotly.io as pio
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from plotly.offline import get_plotlyjs

from src.export import Snapshot, bundle, insight_json, plain

DIST = Path(__file__).resolve().parents[2] / "web" / "dist"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "[::1]"}
MAX_QUESTION = 300
CSP = ("default-src 'none'; script-src 'self' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
       "font-src 'self'; connect-src 'self'; manifest-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'")
# plotly.js builds some functions at run time ('unsafe-eval') and sets styles on its elements ('unsafe-inline' for styles only)
HEADERS = {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY",
           "Referrer-Policy": "no-referrer", "Cross-Origin-Opener-Policy": "same-origin",
           "Cross-Origin-Resource-Policy": "same-origin"}


class Plain(JSONResponse):
    """JSON with numpy numbers, dates and NaN turned into plain values first."""

    def render(self, content) -> bytes:
        return json.dumps(plain(content), ensure_ascii=False, separators=(",", ":")).encode()


def _host_name(header: str) -> str:
    header = header.strip().lower()
    if header.startswith("["):
        return header[: header.find("]") + 1]
    return header.rsplit(":", 1)[0] if header.count(":") == 1 else header


def create_app(snap: Snapshot, *, dist: Path = DIST, allowed_hosts: set[str] | None = None) -> FastAPI:
    hosts = LOCAL_HOSTS | (allowed_hosts or set())
    app = FastAPI(title="Personal analytics", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if _host_name(request.headers.get("host", "")) not in hosts:
            return Plain({"error": "this server only answers requests addressed to this computer"}, status_code=403)
        if request.method not in ("GET", "HEAD"):
            return Plain({"error": "this server is read-only"}, status_code=405)
        response = await call_next(request)
        for k, v in HEADERS.items():
            response.headers.setdefault(k, v)
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def need_data():
        if snap.empty:
            raise HTTPException(409, "there is no data yet: import a source first")

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        return Plain({"error": exc.detail}, status_code=exc.status_code)

    # ------------------------------------------------------------------------------------------- the API
    @app.get("/api/overview")
    def overview():
        from src.forecast.backtest import FORECAST_METRICS
        from src.insights.metrics import METRIC_BY_NAME
        d = snap.data.days
        span = None if snap.empty else {"first": d["date"].iloc[0], "last": d["date"].iloc[-1], "days": len(d)}
        return Plain({"data": span, "sources": snap.sources, "today": date.today(),
                      "forecast_metrics": [{"name": m, "label": METRIC_BY_NAME[m].label, "unit": METRIC_BY_NAME[m].unit}
                                           for m in FORECAST_METRICS]})

    @app.get("/api/report")
    def report(period: str = "last_days:28", today: str | None = None, insights: bool = True):
        from src.report import charts
        from src.report.build import ReportError, as_json, build_report
        need_data()
        day = None
        if today:
            try:
                day = date.fromisoformat(today)
            except ValueError:
                raise HTTPException(400, f"today must be a date like 2026-05-24, not {today!r}")
        found = snap.insights()[0] if insights else None
        try:
            r = build_report(snap.data, period, today=day, insights=found)
        except ReportError as e:
            raise HTTPException(400, str(e))
        figures = {k: json.loads(pio.to_json(f, validate=False)) for k, f in charts.all_charts(r).items()}
        return Plain({"report": as_json(r), "figures": figures, "themes": charts.THEMES,
                      "findings": [insight_json(i) for i in r.findings], "spanning": [insight_json(i) for i in r.spanning]})

    @app.get("/api/insights")
    def insights():
        need_data()
        r, err = snap.insights()
        if r is None:
            raise HTTPException(400, err)
        return Plain({"found": [insight_json(i) for i in r.found], "tests": r.n_tests, "alpha": r.alpha, "perms": r.n_perm,
                      "days": r.n_days})

    @app.get("/api/insights/{item_id:path}")
    def insight(item_id: str):
        need_data()
        r, err = snap.insights()
        if r is None:
            raise HTTPException(400, err)
        item = next((i for i in r.insights if i.id == item_id), None)
        if item is None:
            raise HTTPException(404, f"no finding {item_id!r}")
        return Plain({**insight_json(item, evidence=True), "significant": item.significant})

    @app.get("/api/ask")
    def ask(q: str = "", parser: str = "rules", today: str | None = None):
        from src.ask.execute import Context, execute
        from src.ask.llm import LLMError, Ollama
        from src.ask.parse import understand
        from src.ask.plan import PlanError
        need_data()
        q = q.strip()
        if not q:
            raise HTTPException(400, "ask a question, e.g. 'Which weekday do I have the most meetings?'")
        if len(q) > MAX_QUESTION:
            raise HTTPException(400, f"a question can be at most {MAX_QUESTION} characters")
        if parser not in ("rules", "model"):
            raise HTTPException(400, "parser must be 'rules' or 'model'")
        day = None
        if today:
            try:
                day = date.fromisoformat(today)
            except ValueError:
                raise HTTPException(400, f"today must be a date like 2026-05-24, not {today!r}")
        ctx = Context.of(snap.data, day)
        client = None
        if parser == "model":
            try:
                client = Ollama()
            except LLMError as e:
                raise HTTPException(400, str(e))
        last = snap.data.days["date"].iloc[-1]
        parsed = understand(q, ctx.today, ctx.first, last, parser=parser, client=client)
        notes = []                      # the executor adds the 'today' note itself, only where 'today' decided the days
        if parsed.source == "rules (model unavailable)":
            notes.append(f"the model could not be used ({parsed.error}), so the keyword rules read the question")
        if parsed.plan is None:
            raise HTTPException(400, f"the question could not be turned into a plan that can be run: {parsed.error}")
        try:
            result = execute(parsed.plan, ctx)
        except PlanError as e:
            raise HTTPException(400, str(e))
        return Plain({"question": q, "source": parsed.source, "plan": parsed.raw, "understood": result.understood,
                      "answer": result.answer, "notes": notes + result.notes, "table": result.table,
                      "evidence": result.evidence})

    @app.get("/api/forecast")
    def forecast():
        from src.forecast.backtest import as_json, model_label
        from src.forecast.models import MODELS
        from src.report.charts import THEMES
        need_data()
        b, err = snap.forecast()
        if b is None:
            raise HTTPException(400, err)
        recent = snap.data.days.tail(28)
        out = as_json(b)
        out["labels"] = {m.name: model_label(m.name) for m in MODELS}
        out["themes"] = THEMES
        for m, r in zip(out["metrics"], b.results):
            m["label"] = r.label
            m["recent"] = [{"date": d, "value": v} for d, v in zip(recent["date"], recent[r.metric])]
        return Plain(out)

    @app.get("/api/suggest")
    def suggest():
        from src.forecast.suggest import ASSOCIATION, as_json
        need_data()
        s, err = snap.suggestions()
        if s is None:
            raise HTTPException(400, err)
        return Plain({**as_json(*s), "note": ASSOCIATION})

    @app.get("/api/export")
    def export():
        data = bundle(snap)
        name = "personal-analytics-export.zip"
        return Response(data, media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})

    @app.get("/api/{rest:path}")
    def unknown(rest: str):
        raise HTTPException(404, f"no such address: /api/{rest}")

    # ------------------------------------------------------------------------------------------- the app
    plotly_js = get_plotlyjs().encode()

    @app.get("/vendor/plotly.min.js")
    def plotly():
        return Response(plotly_js, media_type="text/javascript", headers={"Cache-Control": "public, max-age=86400"})

    @app.get("/assets/{name:path}")
    def asset(name: str):
        path = (dist / "assets" / name).resolve()
        if not path.is_file() or (dist / "assets").resolve() not in path.parents:
            raise HTTPException(404, "no such file")
        return FileResponse(path, headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.get("/{rest:path}")
    def page(rest: str):
        index = dist / "index.html"
        if not index.is_file():
            return Response("The web app is not built: run `npm run build` in web/.", media_type="text/plain", status_code=503)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
