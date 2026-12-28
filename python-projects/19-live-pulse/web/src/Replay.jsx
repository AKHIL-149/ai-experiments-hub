import React, { useEffect } from "react";
import { clock, day, when } from "./format.js";

export const STEP_MS = 1000;
const STEP_S = 60;

// Replay is only of what was really recorded, so the choice is between the stretches that exist.
export default function Replay({ stretches, at, playing, choose, play, live }) {
  const replaying = at !== null;
  const stretch = replaying ? stretches.find(([a, b]) => at >= a && at <= b) || stretches[stretches.length - 1] : null;

  useEffect(() => {
    if (!playing || !stretch) return undefined;
    const timer = setTimeout(() => (at + STEP_S > stretch[1] ? play(false) : choose(at + STEP_S)), STEP_MS);
    return () => clearTimeout(timer);
  }, [playing, at]);

  const long = [...stretches].filter(([a, b]) => b - a >= 600).reverse();
  return (
    <div className="replay">
      <label>
        Replay{" "}
        <select aria-label="Recorded stretch" value={stretch ? stretch[0] : ""} onChange={(e) => {
          const picked = long.find(([a]) => String(a) === e.target.value);
          if (picked) choose(picked[1]);
          else live();
        }}>
          <option value="">{long.length ? "choose a recorded stretch…" : "nothing long enough recorded yet"}</option>
          {long.map(([a, b]) => <option key={a} value={a}>{day(a)} {clock(a)} to {clock(b)} ({Math.round((b - a) / 60)} min)</option>)}
        </select>
      </label>
      {replaying && stretch && (
        <>
          <button onClick={() => { if (!playing && at >= stretch[1]) choose(stretch[0]); play(!playing); }}>{playing ? "Pause" : "Play"}</button>
          <input type="range" aria-label="Time" min={stretch[0]} max={stretch[1]} step={STEP_S} value={at}
            onChange={(e) => { play(false); choose(Number(e.target.value)); }} />
          <span>{when(at)}</span>
          <button onClick={live}>Back to live</button>
        </>
      )}
    </div>
  );
}
