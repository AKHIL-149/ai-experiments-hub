import React from "react";
import Chart from "./Chart.jsx";
import { NAMES, ORDER, clock, count, rates } from "./format.js";

export default function Sources({ series, sources, past }) {
  return (
    <div className="sources">
      {ORDER.map((name) => {
        const points = rates(series[name] || []);
        const latest = [...points].reverse().find(([, v]) => v !== null);
        const state = sources[name] || { delivering: false, last: null };
        return (
          <section className="card" key={name} aria-label={NAMES[name]}>
            <h3>{NAMES[name]}</h3>
            <p className={state.delivering ? "state good" : "state bad"}>
              {state.delivering ? `● ${past ? "was " : ""}receiving` : `▲ ${past ? "was " : ""}not receiving${state.last ? ` since ${clock(state.last)}` : ""}`}
            </p>
            <p className="big">{latest ? count(latest[1]) : "–"} <small>{latest ? `in the minute of ${clock(latest[0])}` : ""}</small></p>
            {points.length ? <Chart points={points} unit="a minute" label={`${NAMES[name]} per minute, last hour`} />
              : <div className="chart empty">nothing recorded in this hour</div>}
          </section>
        );
      })}
    </div>
  );
}
