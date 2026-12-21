import { badges, jobName, money, sequentialSeconds, span, STATUS_TEXT } from "./timeline.js";

const ICON = { waiting: "○", running: "◔", ok: "✓", failed: "✕", skipped: "–" };

function Row({ row, total, now, services }) {
  const running = row.status === "running";
  const start = row.start ?? 0;
  const end = running ? now : row.end ?? start;
  const left = row.status === "waiting" ? 0 : (start / total) * 100;
  const width = row.status === "waiting" ? 0 : Math.max(((end - start) / total) * 100, row.status === "skipped" ? 0 : 1.5);
  const label = services[row.service]?.title || row.service;
  return (
    <li className={`step ${row.status}`} data-testid={`step-${row.id}`}>
      <div className="step-head">
        <span className="icon" aria-hidden="true">{ICON[row.status]}</span>
        <strong>{jobName(row.name)}</strong>
        {row.detail && <span className="detail">{row.detail}</span>}
        <span className="state">{STATUS_TEXT[row.status] || row.status}</span>
      </div>
      <div className="track" aria-hidden="true">
        {row.status !== "waiting" && row.status !== "skipped" && <div className="bar" style={{ left: `${left}%`, width: `${width}%` }} />}
      </div>
      <div className="step-foot">
        {row.service && <span>by {label}</span>}
        {row.status === "ok" && row.end != null && <span>{Math.round((row.end - row.start) * 1000)} ms</span>}
        {badges(row).map((b) => <span key={b.text} className={`badge ${b.tone}`}>{b.text}</span>)}
        {(row.status === "failed" || row.status === "skipped") && row.message && <span className="why">{row.message}</span>}
        {row.status === "ok" && row.costEur > 0 && <span>cost {money(row.costEur)}</span>}
      </div>
    </li>
  );
}

export default function Timeline({ run, now, services, running }) {
  if (!run.plan && running) {
    return <p className="note" role="status">Working out which services to call… (the local model can take several seconds)</p>;
  }
  if (!run.plan) {
    return <p className="note">Ask a question and the work shows up here, step by step, as it happens.</p>;
  }
  if (run.order.length === 0) {
    return <p className="note">{run.plan.message || "No plan was made for that question."}</p>;
  }
  const total = span(run.rows, now);
  const seq = sequentialSeconds(run.rows);
  const r = run.run;
  return (
    <div>
      <p className="note">
        Planned by the {run.planner === "model" ? "local language model" : "rule-based planner"} in {Math.round(run.planningS * 1000)} ms.
        {run.notes.length > 0 && <> Assumed: {run.notes.map((n) => n.replace(/\.$/, "")).join("; ")}.</>}
      </p>
      <ol className="steps">
        {run.order.map((id) => <Row key={id} row={run.rows[id]} total={total} now={now} services={services} />)}
      </ol>
      <div className="axis" aria-hidden="true"><span>0</span><span>{total.toFixed(1)} s</span></div>
      {run.finished && r && (
        <dl className="facts summary">
          <dt>Took</dt><dd>{(r.elapsed_s * 1000).toFixed(0)} ms{r.peak_parallel > 1 && seq > r.elapsed_s * 1.2 ? ` (one after another: about ${(seq * 1000).toFixed(0)} ms; up to ${r.peak_parallel} at once)` : ""}</dd>
          <dt>Cost</dt><dd>{money(r.cost_eur)}{r.saved_eur > 0 ? `, saved ${money(r.saved_eur)} by remembering` : ""}</dd>
          <dt>Cache</dt><dd>{["hit", "shared", "stale", "miss"].map((k) => [k, r.cache?.[k] || 0]).filter(([, n]) => n).map(([k, n]) => `${n} ${{ hit: "remembered", shared: "shared", stale: "older answer", miss: "fresh" }[k]}`).join(", ") || "not used"}</dd>
        </dl>
      )}
      {running && <p className="note" role="status">Working…</p>}
    </div>
  );
}
