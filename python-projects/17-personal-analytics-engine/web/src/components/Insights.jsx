import { useState } from "react";
import { useApi } from "../hooks.js";
import { href } from "../router.js";
import Table from "./Table.jsx";
import { ErrorNote, Loading } from "./Status.jsx";

export const KIND_NAMES = { trend: "Trends", weekday: "Weekday rhythms", hours: "Time-of-week rhythms", change: "Changes",
  week: "Unusual weeks", day: "Unusual days" };

export function score(i) {
  if (i.q !== null && i.q !== undefined) return `q = ${i.q.toFixed(3)}`;
  if (i.z !== null && i.z !== undefined) return `z = ${i.z > 0 ? "+" : ""}${i.z.toFixed(1)}`;
  return "";
}

function Detail({ id }) {
  const { data: i, error, loading } = useApi(`/api/insights/${encodeURIComponent(id)}`);
  return (
    <section>
      <p><a href={href("insights")}>← All findings</a></p>
      {error && <ErrorNote error={error} />}
      {loading && <Loading what="the evidence" />}
      {i && (
        <>
          <h1>{i.statement}</h1>
          <p className="sub">
            <code>{i.id}</code> · {i.significant ? "reported" : "tested, not reported"}
          </p>
          <dl className="facts">
            <dt>Method</dt><dd>{i.method}</dd>
            {i.p !== null && <><dt>Significance</dt><dd>p = {i.p.toFixed(4)} from the shuffles; q = {i.q.toFixed(4)} after the correction</dd></>}
            {i.z !== null && <><dt>How unusual</dt><dd>z = {i.z.toFixed(2)}</dd></>}
            <dt>Size</dt>
            <dd>
              {Object.entries(i.effect).map(([k, v]) => `${k} ${typeof v === "number" ? Number(v.toPrecision(4)) : v}`).join(", ")}
              ; big enough to matter: {i.big_enough ? "yes" : "no"}
            </dd>
            {Object.entries(i.where).map(([k, v]) => <FragmentRow key={k} k={k} v={v} />)}
          </dl>
          <h2>Evidence ({i.evidence.length} rows)</h2>
          <Table rows={i.evidence} />
        </>
      )}
    </section>
  );
}

function FragmentRow({ k, v }) {
  return <><dt>{k}</dt><dd>{typeof v === "object" ? JSON.stringify(v) : String(v)}</dd></>;
}

export default function Insights({ id }) {
  const { data, error, loading } = useApi(id ? null : "/api/insights");
  const [kind, setKind] = useState("all");
  if (id) return <Detail id={id} />;
  const found = data ? data.found.filter((i) => kind === "all" || i.kind === kind) : [];
  const kinds = Object.keys(KIND_NAMES).filter((k) => found.some((i) => i.kind === k));
  return (
    <section>
      <h1>Insights</h1>
      {error && <ErrorNote error={error} />}
      {loading && <Loading what="the patterns (about a thousand shuffles per test)" />}
      {data && (
        <>
          <p className="sub">
            {data.found.length} findings from {data.tests} tests over {data.days} days, corrected together (Benjamini-Hochberg,
            false discovery rate {data.alpha}). Each links to the rows it rests on.
          </p>
          <label>
            Show{" "}
            <select value={kind} onChange={(e) => setKind(e.target.value)}>
              <option value="all">every kind</option>
              {Object.entries(KIND_NAMES).map(([k, n]) => <option key={k} value={k}>{n}</option>)}
            </select>
          </label>
          {found.length === 0 && <p className="note">No finding of this kind passed its test.</p>}
          {kinds.map((k) => (
            <div key={k}>
              <h2>{KIND_NAMES[k]}</h2>
              <ul className="findings">
                {found.filter((i) => i.kind === k).map((i) => (
                  <li key={i.id}>
                    {i.statement} <a href={href("insights", i.id)}>{score(i)} · evidence</a>
                  </li>
                ))}
              </ul>
            </div>
          ))}
          <p className="note">
            A finding says a pattern is unlikely to be chance in these weeks of traces. It does not say why.
          </p>
        </>
      )}
    </section>
  );
}
