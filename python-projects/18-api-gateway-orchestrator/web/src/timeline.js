// Turns the stream of happenings into rows for the timeline. Pure functions, easy to test.

export const JOB_NAMES = {
  "weather.forecast": "Weather",
  "weather.cities": "Cities with weather",
  "flight.search": "Flights",
  "hotel.search": "Hotels",
  "currency.convert": "Currency conversion",
  "currency.rates": "Exchange rates",
  "events.list": "Events",
};

export const jobName = (name) => JOB_NAMES[name] || name;

export function emptyRun() {
  return { plan: null, notes: [], rows: {}, order: [], finished: false, run: null, answer: null, ledger: null, planner: "", planningS: 0 };
}

const ARG_KEYS = ["city", "origin", "destination", "date", "start_date", "date_from", "date_to", "nights", "amount", "from", "to"];

function describeArgs(args) {
  if (!args || typeof args !== "object") return "";
  const bits = [];
  for (const k of ARG_KEYS) {
    const v = args[k];
    if (v !== undefined && v !== null && typeof v !== "object") bits.push(`${v}`);
  }
  return bits.join(" · ");
}

export function applyEvent(state, ev) {
  if (!ev || typeof ev !== "object") return state;
  if (ev.type === "plan") {
    const result = ev.result || {};
    const steps = (result.plan && result.plan.steps) || [];
    const rows = {};
    const order = [];
    for (const s of steps) {
      rows[s.id] = { id: s.id, name: s.name, why: s.why || "", detail: describeArgs(s.args), status: "waiting", start: null, end: null, service: null };
      order.push(s.id);
    }
    return { ...state, plan: result, notes: (result.plan && result.plan.notes) || [], rows, order, planner: result.planner || "", planningS: ev.planning_s || 0 };
  }
  if (ev.type === "event") {
    const row = state.rows[ev.step];
    if (!row) return state;
    let next;
    if (ev.event === "start") next = { ...row, status: "running", start: ev.t };
    else if (ev.event === "done" || ev.event === "failed" || ev.event === "skipped") {
      next = { ...row, status: ev.status, end: ev.t, service: ev.service || row.service, source: ev.source || row.source, kind: ev.kind, message: ev.message || "", viaFallback: !!ev.via_fallback };
      if (next.start === null) next.start = ev.t;         // a skipped step never started
    } else return state;
    return { ...state, rows: { ...state.rows, [ev.step]: next } };
  }
  if (ev.type === "result") {
    const rows = { ...state.rows };
    const run = ev.run;
    if (run && Array.isArray(run.steps)) {
      for (const s of run.steps) {
        const row = rows[s.id];
        if (!row) continue;
        rows[s.id] = { ...row, status: s.status, service: s.service, source: s.source || row.source, kind: s.kind, message: s.message, viaFallback: s.via_fallback, retries: s.retries,
          cache: s.cache, costEur: s.cost_eur, savedEur: s.saved_eur, ageS: s.age_s, start: s.started_s, end: s.started_s + s.elapsed_s,
          detail: describeArgs(s.args) || row.detail };
      }
    }
    return { ...state, rows, finished: true, run: run || null, answer: ev.answer || null, ledger: ev.ledger || null };
  }
  return state;
}

// What to say beside a bar, in plain words. Colour is never the only signal.
export function badges(row) {
  const out = [];
  if (row.status === "ok" && row.cache === "hit") out.push({ text: "remembered, free", tone: "good" });
  else if (row.status === "ok" && row.cache === "shared") out.push({ text: "shared with an identical call, free", tone: "good" });
  else if (row.status === "ok" && row.cache === "stale") out.push({ text: "older answer (service down)", tone: "warn" });
  if (row.status === "ok" && row.source === "live" && row.cache !== "hit" && row.cache !== "shared" && row.cache !== "stale") out.push({ text: "real data, free", tone: "good" });
  if (row.viaFallback) out.push({ text: "backup service used", tone: "warn" });
  if (row.retries > 0) out.push({ text: `retried ${row.retries}×`, tone: "warn" });
  return out;
}

export const STATUS_TEXT = { waiting: "waiting", running: "working…", ok: "done", failed: "failed", skipped: "skipped" };

// Seconds the whole run took so far (the right-hand edge of the timeline).
export function span(rows, now) {
  let end = 0;
  for (const r of Object.values(rows)) {
    if (r.end !== null && r.end !== undefined) end = Math.max(end, r.end);
    else if (r.status === "running") end = Math.max(end, now);
  }
  return Math.max(end, 0.3);
}

// What the same work would take one call after another.
export function sequentialSeconds(rows) {
  return Object.values(rows).reduce((sum, r) => (r.start == null || r.end == null ? sum : sum + Math.max(0, r.end - r.start)), 0);
}

export function money(eur) {
  if (!eur) return "nothing";
  if (eur >= 1) return `€${eur.toFixed(2)}`;
  const cents = eur * 100;
  return `${cents.toFixed(cents < 10 ? 1 : 0)} cents`;
}
