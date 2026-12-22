import { money } from "./timeline.js";

export const MODES = [
  { key: "ok", label: "Working", body: { mode: "ok" } },
  { key: "slow", label: "Slow", body: { mode: "slow", delay_s: 1.0 } },
  { key: "error", label: "Broken", body: { mode: "error", status: 503 } },
  { key: "flaky", label: "Flaky", body: { mode: "flaky", every: 2, status: 503 } },
  { key: "rate_limit", label: "Overloaded", body: { mode: "rate_limit", limit: 0, window_s: 60 } },
];

export default function Dials({ state, onService, onSource, onDials, onClearCache, onReset, busy }) {
  const services = state.services;
  const hotels = services.filter((s) => s.name.startsWith("hotels_"));
  const hotelsBroken = hotels.length > 0 && hotels.every((s) => s.mode === "error");
  const staywell = services.find((s) => s.name === "hotels_a");
  const staywellBroken = staywell?.mode === "error";
  const ledger = state.ledger;
  return (
    <div className="dials">
      <h3>Break things</h3>
      <div className="buttons">
        <button type="button" className={staywellBroken ? "primary" : "danger"} disabled={busy || !staywell}
          onClick={() => onService("hotels_a", staywellBroken ? MODES[0].body : MODES[2].body)}>
          {staywellBroken ? "Fix the hotel service" : "Break the hotel service"}
        </button>
        <button type="button" disabled={busy} onClick={() => hotels.forEach((h) => onService(h.name, hotelsBroken ? MODES[0].body : MODES[2].body))}>
          {hotelsBroken ? "Fix both hotel companies" : "Break both hotel companies"}
        </button>
      </div>
      <p className="note">StayWell is the first choice for hotels; RoomFinder is the backup. Break StayWell and ask again.</p>

      <h3>The services</h3>
      <p className="note">Weather, exchange rates and holidays can use real public data (no account needed); flights and hotels have no free
        real source, so their data is invented. Real data comes from the internet, so it cannot be told to fail on cue: use the Broken button for that.</p>
      <ul className="services">
        {services.map((s) => (
          <li key={s.name} data-testid={`service-${s.name}`}>
            <div className="svc-head">
              <strong>{s.title}</strong>
              {s.breaker !== "closed" && <span className="badge warn">circuit {s.breaker}</span>}
              <span className="note">{s.calls} calls · {s.price_eur > 0 ? `${money(s.price_eur)} a call (illustrative)` : "free"}</span>
            </div>
            <div className="source">
              <span className={`badge ${s.source === "live" ? "live" : ""}`}>{s.source === "live" ? `Real data · ${s.provider}` : "Invented data"}</span>
              {s.can_live && (
                <div className="seg small" role="group" aria-label={`${s.title} data source`}>
                  {[["live", "Real"], ["pretend", "Invented"]].map(([key, label]) => (
                    <button key={key} type="button" aria-pressed={s.source === key} className={s.source === key ? "on" : ""}
                      disabled={busy} onClick={() => s.source !== key && onSource(s.name, key)}>{label}</button>
                  ))}
                </div>
              )}
            </div>
            <div className="seg" role="group" aria-label={`${s.title} condition`}>
              {MODES.map((m) => (
                <button key={m.key} type="button" aria-pressed={s.mode === m.key} className={s.mode === m.key ? "on" : ""}
                  disabled={busy} onClick={() => onService(s.name, m.body)}>{m.label}</button>
              ))}
            </div>
          </li>
        ))}
      </ul>

      <h3>Settings</h3>
      <label className="row">Network delay: <strong>{state.dials.delay_ms} ms</strong>
        <input type="range" min="0" max="1500" step="50" value={state.dials.delay_ms} aria-label="Network delay in milliseconds"
          onChange={(e) => onDials({ delay_ms: Number(e.target.value) })} />
      </label>
      <label className="row check">
        <input type="checkbox" checked={state.dials.cache} onChange={(e) => onDials({ cache: e.target.checked })} /> Remember answers (cache)
      </label>
      <label className="row">Planner:
        <select value={state.dials.planner} aria-label="Planner" onChange={(e) => onDials({ planner: e.target.value })}>
          <option value="rules">Rules (fixed, predictable)</option>
          <option value="model" disabled={!state.model_available}>Local language model{state.model_available ? "" : " (not running)"}</option>
        </select>
      </label>

      <h3>So far</h3>
      {ledger && (
        <dl className="facts">
          <dt>Real requests</dt><dd>{ledger.requests}</dd>
          <dt>Spent</dt><dd>{money(ledger.spent_eur)}</dd>
          <dt>Saved by remembering</dt><dd>{money(ledger.saved_eur)}</dd>
          <dt>Answers remembered</dt><dd>{ledger.entries}</dd>
          <dt>From memory</dt><dd>{Math.round(ledger.hit_rate * 100)}%</dd>
        </dl>
      )}
      <div className="buttons">
        <button type="button" disabled={busy} onClick={onClearCache}>Forget remembered answers</button>
        <button type="button" disabled={busy} onClick={onReset}>Reset everything</button>
      </div>
    </div>
  );
}
