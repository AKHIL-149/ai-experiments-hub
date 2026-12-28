import React, { useState } from "react";
import { clock, count } from "./format.js";

const W = 300, H = 72, TOP = 6, BOTTOM = 4, SIDE = 4;

// One series, one axis starting at zero. A null is a gap in the line: nothing was heard, which is not the same as none.
export default function Chart({ points, label, unit }) {
  const [at, setAt] = useState(null);
  const known = points.filter(([, v]) => v !== null);
  if (!known.length) return <div className="chart empty">nothing recorded in this hour</div>;
  const most = Math.max(...known.map(([, v]) => v), 1);
  const x = (i) => SIDE + (i * (W - 2 * SIDE)) / Math.max(points.length - 1, 1);
  const y = (v) => H - BOTTOM - (v / most) * (H - TOP - BOTTOM);

  const runs = [];
  let run = [];
  points.forEach(([, v], i) => {
    if (v === null) {
      if (run.length) runs.push(run);
      run = [];
    } else run.push([x(i), y(v)]);
  });
  if (run.length) runs.push(run);

  const move = (event) => {
    const box = event.currentTarget.getBoundingClientRect();
    const i = Math.round(((event.clientX - box.left) / (box.width || 1)) * (points.length - 1));
    setAt(Math.min(points.length - 1, Math.max(0, i)));
  };

  return (
    <div className="chart">
      <div className="readout">
        {at === null ? `highest ${count(most)} ${unit}` : `${clock(points[at][0])}: ${points[at][1] === null ? "not heard" : `${count(points[at][1])} ${unit}`}`}
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label} onMouseMove={move} onMouseLeave={() => setAt(null)}>
        <line className="base" x1={SIDE} x2={W - SIDE} y1={H - BOTTOM} y2={H - BOTTOM} />
        {runs.map((r, i) => (r.length === 1
          ? <circle key={i} className="dot" cx={r[0][0]} cy={r[0][1]} r="2" />
          : <polyline key={i} className="line" points={r.map((p) => p.join(",")).join(" ")} />))}
        {at !== null && <line className="hair" x1={x(at)} x2={x(at)} y1={TOP} y2={H - BOTTOM} />}
        {at !== null && points[at][1] !== null && <circle className="mark" cx={x(at)} cy={y(points[at][1])} r="4" />}
      </svg>
      <div className="axis"><span>{clock(points[0][0])}</span><span>{clock(points[points.length - 1][0])}</span></div>
    </div>
  );
}
