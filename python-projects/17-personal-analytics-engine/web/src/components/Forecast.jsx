import { useApi } from "../hooks.js";
import { forecastFigure, themed } from "../lib/charts.js";
import { error as fmtError, percent, value as fmtValue, weekdayDate } from "../lib/format.js";
import { href } from "../router.js";
import Plot from "./Plot.jsx";
import Table from "./Table.jsx";
import { ErrorNote, Loading } from "./Status.jsx";

export function verdict(m, labels) {
  const base = Math.min(...Object.entries(m.heldout_mae).filter(([k]) => k === "seasonal_naive" || k === "mean_28").map(([, v]) => v));
  const cand = m.heldout_mae[m.chosen];
  if (m.kept) {
    return `kept: ${labels[m.chosen]}. Off by ${fmtError(cand, m.unit)} a day against ${fmtError(base, m.unit)}, ` +
      `${percent(m.gain)} less; better in ${m.wins} of ${m.weeks_compared} held-out weeks.`;
  }
  const how = m.gain === null || m.gain <= 0 ? "no better" : `only ${percent(m.gain)} better`;
  return `baseline: ${labels[m.used]}. The best other method (${labels[m.chosen]}) was ${how} on the held-out weeks ` +
    `(${fmtError(cand, m.unit)} against ${fmtError(base, m.unit)}).`;
}

function Metric({ m, labels, theme, themes }) {
  return (
    <div className="card">
      <h2 className="chart-title">{m.label}</h2>
      <p className="note">{verdict(m, labels)} The 80% range held {percent(m.coverage)} of held-out days.</p>
      <Plot figure={themed(forecastFigure(m), themes[theme])} label={`${m.label}: forecast`} />
      <details>
        <summary>Table: each day, and every backtest week</summary>
        <Table rows={m.forecast} columns={[{ key: "date", label: "day", format: weekdayDate },
          { key: "value", label: "forecast", format: (v) => fmtValue(v, m.unit) },
          { key: "low", label: "80% from", format: (v) => fmtValue(v, m.unit) },
          { key: "high", label: "to", format: (v) => fmtValue(v, m.unit) }]} />
        <Table rows={m.weekly_errors} columns={[{ key: "origin", label: "week of" }, { key: "split", label: "used to" ,
          format: (v) => (v === "held-out" ? "judge" : "choose") },
          ...Object.keys(labels).map((k) => ({ key: k, label: labels[k], format: (v) => fmtError(v, m.unit) }))]} />
      </details>
    </div>
  );
}

export default function Forecast({ metric, theme }) {
  const { data, error, loading } = useApi("/api/forecast");
  const shown = data ? data.metrics.filter((m) => !metric || m.metric === metric) : [];
  return (
    <section>
      <h1>Forecast</h1>
      {error && <ErrorNote error={error} />}
      {loading && <Loading what="the backtest" />}
      {data && (
        <>
          <p className="sub">
            {data.forecast_days[0]} to {data.forecast_days[1]}, the 7 days after your data ends. Each method forecast{" "}
            {data.backtest.origins.length} past weeks from the days before them: the first {data.backtest.validation_weeks} chose a
            method, the last {data.backtest.heldout_weeks} judged it. A method is kept only if its error on those weeks is at
            least {percent(data.rule.min_gain)} below the better plain baseline&apos;s ({data.labels.seasonal_naive}, or{" "}
            {data.labels.mean_28}).
          </p>
          <div className="scroll">
            <table>
              <thead>
                <tr><th scope="col">metric</th><th scope="col">used</th><th scope="col">held-out error vs baseline</th>
                  <th scope="col">weeks won</th><th scope="col">80% range held</th></tr>
              </thead>
              <tbody>
                {data.metrics.map((m) => (
                  <tr key={m.metric}>
                    <td><a href={href("forecast", m.metric)}>{m.label}</a></td>
                    <td>{m.kept ? "kept method" : "baseline"}</td>
                    <td>{m.gain === null ? "–" : `${m.gain >= 0 ? "" : "+"}${percent(Math.abs(m.gain))} ${m.gain >= 0 ? "lower" : "higher"}`}</td>
                    <td>{m.wins} of {m.weeks_compared}</td>
                    <td>{percent(m.coverage)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {metric && <p><a href={href("forecast")}>← Every metric</a></p>}
          {shown.map((m) => <Metric key={m.metric} m={m} labels={data.labels} theme={theme} themes={data.themes} />)}
        </>
      )}
    </section>
  );
}
