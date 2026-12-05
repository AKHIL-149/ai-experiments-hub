import { useState } from "react";
import { useApi } from "../hooks.js";
import { themed } from "../lib/charts.js";
import { minutes, value as fmtValue, weekdayDate } from "../lib/format.js";
import { href } from "../router.js";
import Plot from "./Plot.jsx";
import Table from "./Table.jsx";
import { ErrorNote, Loading } from "./Status.jsx";

export const PRESETS = [
  ["last_days:7", "Last 7 days"], ["last_days:28", "Last 28 days"], ["last_week", "Last week (Mon-Sun)"],
  ["this_month", "This month"], ["last_month", "Last month"], ["all", "All the data"],
];
export const DEFAULT_PERIOD = "last_days:28";
const KIND_LABELS = { work: "Work", comms: "Email and chat", leisure: "Leisure sites", other: "Other sites", meeting: "Meetings" };
const KINDS = Object.keys(KIND_LABELS);

export function kpiDelta(k, report) {
  if (report.previous === null) return "no earlier period to compare";
  if (k.previous === 0) return k.value === 0 ? "none in the period before" : "up from none in the period before";
  const c = k.change;
  const arrow = c > 0 ? "▲" : c < 0 ? "▼" : "=";
  const prev = k.unit === "min" ? minutes(k.previous) : Math.round(k.previous).toLocaleString("en-US");
  return `${arrow} ${Math.round(Math.abs(c) * 100)}% against ${prev} the ${report.days} days before`;
}

function PeriodPicker({ period, onChange, data }) {
  const preset = PRESETS.some(([p]) => p === period);
  const [month, setMonth] = useState(period.startsWith("month:") ? period.slice(6) : "");
  const [from, setFrom] = useState(period.startsWith("range:") ? period.slice(6).split("..")[0] : "");
  const [to, setTo] = useState(period.startsWith("range:") ? period.slice(6).split("..")[1] || "" : "");
  const bounds = data ? { min: data.first, max: data.last } : {};
  return (
    <form className="controls" onSubmit={(e) => e.preventDefault()}>
      <label>
        Period{" "}
        <select value={preset ? period : "custom"} onChange={(e) => e.target.value !== "custom" && onChange(e.target.value)}>
          {PRESETS.map(([p, label]) => <option key={p} value={p}>{label}</option>)}
          <option value="custom" disabled>{preset ? "Or pick a month or days:" : period}</option>
        </select>
      </label>
      <label>
        Month{" "}
        <input type="month" value={month} min={bounds.min && bounds.min.slice(0, 7)} max={bounds.max && bounds.max.slice(0, 7)}
          onChange={(e) => { setMonth(e.target.value); if (e.target.value) onChange(`month:${e.target.value}`); }} />
      </label>
      <label>
        From <input type="date" value={from} {...bounds} onChange={(e) => setFrom(e.target.value)} />
      </label>
      <label>
        to <input type="date" value={to} {...bounds} onChange={(e) => setTo(e.target.value)} />
      </label>
      <button type="button" disabled={!from || !to || from > to} onClick={() => onChange(`range:${from}..${to}`)}>Show these days</button>
    </form>
  );
}

function tableFor(name, r) {
  if (name === "time") {
    return <Table rows={r.by_day} columns={[
      { key: "date", label: "day", format: weekdayDate },
      ...KINDS.map((k) => ({ key: `${k}_min`, label: KIND_LABELS[k], format: minutes })),
      { key: "active_min", label: "All active time", format: minutes }, { key: "focus_min", label: "Focus", format: minutes }]} />;
  }
  if (name === "rhythm") {
    const rows = r.rhythm.weekdays.map((w, i) => ({ weekday: `${w} (${r.rhythm.days[i]})`,
      ...Object.fromEntries(r.rhythm.blocks.map((b, j) => [b, r.rhythm.events_per_day[i][j].toFixed(1)])) }));
    return <Table rows={rows} columns={[{ key: "weekday", label: "weekday (days)" }, ...r.rhythm.blocks.map((b) => ({ key: b, label: b }))]} />;
  }
  if (name === "sites") {
    return <Table rows={r.sites.slice(0, 25)} columns={[{ key: "site", label: "site" },
      { key: "kind", label: "counts as", format: (k) => KIND_LABELS[k] || k }, { key: "minutes", label: "time", format: minutes },
      { key: "visits", label: "visits" }]} />;
  }
  return <Table rows={r.weeks} columns={[{ key: "monday", label: "week of" }, { key: "active_min", label: "active time", format: minutes },
    { key: "days", label: "days in the data" }, { key: "in_period", label: "in this period", format: (v) => (v ? "yes" : "") }]} />;
}

function Findings({ items, empty }) {
  if (!items.length) return <p className="note">{empty}</p>;
  return (
    <ul className="findings">
      {items.map((i) => (
        <li key={i.id}>
          {i.statement}{" "}
          <a href={href("insights", i.id)}>{i.q !== null ? `q = ${i.q.toFixed(3)}` : `z = ${i.z > 0 ? "+" : ""}${i.z.toFixed(1)}`} · evidence</a>
        </li>
      ))}
    </ul>
  );
}

export default function Overview({ period, onPeriod, theme, data }) {
  const { data: res, error, loading } = useApi("/api/report", { period });
  return (
    <section>
      <h1>Overview</h1>
      <PeriodPicker key={period} period={period} onChange={onPeriod} data={data} />
      {error && <ErrorNote error={error} />}
      {loading && !res && <Loading what="the report" />}
      {res && (
        <div aria-busy={loading}>
          <p className="sub">
            {res.report.start} to {res.report.end} ({res.report.days} days)
          </p>
          {res.report.notes.map((n) => <p key={n} className="note">Note: {n}</p>)}
          <div className="kpis">
            {res.report.kpis.map((k) => (
              <div className="tile" key={k.key}>
                <div className="label">{k.label}{k.unit === "min" ? " (average)" : ` (in ${res.report.days} days)`}</div>
                <div className="value">{k.unit === "min" ? minutes(k.value) : fmtValue(k.value, "count")}</div>
                <div className="delta">{kpiDelta(k, res.report)}</div>
              </div>
            ))}
          </div>
          {Object.entries(res.figures).map(([name, fig]) => (
            <div className="card" key={name}>
              <h2 className="chart-title">{fig.layout.meta.title}</h2>
              <Plot figure={themed(fig, res.themes[theme])} label={fig.layout.meta.title} />
              <details><summary>Table</summary>{tableFor(name, res.report)}</details>
            </div>
          ))}
          <h2>Findings in this period</h2>
          <Findings items={res.findings} empty="No finding dated inside this period passed its test." />
          <h2>Across all the data</h2>
          <Findings items={res.spanning} empty="No trend or weekly rhythm passed its test." />
        </div>
      )}
    </section>
  );
}
