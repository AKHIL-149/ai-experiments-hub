import { useApi } from "../hooks.js";
import { ErrorNote, Loading } from "./Status.jsx";

export function reason(c, cut) {
  const e = c.earlier;
  const l = c.later;
  if (c.status === "too few days") {
    return `before ${cut}: ${e.n_in} days in the group and ${e.n_out} not; from then: ${l.n_in} and ${l.n_out} (5 needed on each side)`;
  }
  if (c.status === "not clear on the earlier weeks") return `q = ${e.q.toFixed(2)} after the correction`;
  if (c.status === "did not hold on the later weeks") {
    return `${c.statement} From ${cut} the difference was ${l.diff.toFixed(2)}, against ${e.diff.toFixed(2)} before.`;
  }
  return c.statement;
}

export default function Suggest() {
  const { data, error, loading } = useApi("/api/suggest");
  const shown = data ? data.comparisons.filter((c) => c.shown) : [];
  const rest = data ? data.comparisons.filter((c) => !c.shown) : [];
  return (
    <section>
      <h1>Suggestions</h1>
      {error && <ErrorNote error={error} />}
      {loading && <Loading what="the comparisons" />}
      {data && (
        <>
          <p className="sub">
            {data.comparisons.length} comparisons, written before looking at any data. Each is tested on the days before{" "}
            {data.later_weeks_from} and shown only if it is clear there, big enough to matter, and holds again (the same way, at
            least half as large) from {data.later_weeks_from} on.
          </p>
          {shown.length === 0 && <p className="big">Nothing to suggest: no comparison passed.</p>}
          {shown.map((c) => (
            <div className="card suggestion" key={c.id}>
              <p className="big">{c.statement}</p>
              <p>{c.advice || "No suggestion: the difference goes the other way from the one advice could act on."}</p>
            </div>
          ))}
          {shown.length > 0 && <p className="note">{data.note}</p>}
          {rest.length > 0 && <h2>Not shown</h2>}
          <ul className="findings">
            {rest.map((c) => (
              <li key={c.id}>
                <strong>{c.question}</strong> {c.status}: {reason(c, data.later_weeks_from)}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
