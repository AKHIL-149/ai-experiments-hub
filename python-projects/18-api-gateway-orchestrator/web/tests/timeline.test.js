import { applyEvent, badges, emptyRun, jobName, money, sequentialSeconds, span } from "../src/timeline.js";

const PLAN = {
  type: "plan", planning_s: 0.005,
  result: { status: "plan", planner: "rules", message: "", plan: { notes: ["Prices are in euros."], steps: [
    { id: "s1", name: "hotel.search", why: "hotels", args: { city: "Rome", start_date: "2027-01-02", nights: 2 } },
    { id: "s2", name: "currency.convert", why: "convert", args: { amount: { ref: "s1", path: ["x"] }, from: "EUR", to: "USD" } },
  ] } },
};

describe("applyEvent", () => {
  it("makes waiting rows from the plan, in order, with readable details", () => {
    const s = applyEvent(emptyRun(), PLAN);
    expect(s.order).toEqual(["s1", "s2"]);
    expect(s.rows.s1).toMatchObject({ status: "waiting", name: "hotel.search", detail: "Rome · 2027-01-02 · 2", start: null });
    expect(s.rows.s2.detail).toBe("EUR · USD");              // a value from an earlier step is not shown as if it were typed
    expect(s.notes).toEqual(["Prices are in euros."]);
    expect(s.planner).toBe("rules");
    expect(s.planningS).toBe(0.005);
  });

  it("follows a step from start to done", () => {
    let s = applyEvent(emptyRun(), PLAN);
    s = applyEvent(s, { type: "event", event: "start", step: "s1", t: 0.01 });
    expect(s.rows.s1).toMatchObject({ status: "running", start: 0.01, end: null });
    s = applyEvent(s, { type: "event", event: "done", step: "s1", status: "ok", service: "hotels_b", via_fallback: true, t: 0.5 });
    expect(s.rows.s1).toMatchObject({ status: "ok", end: 0.5, service: "hotels_b", viaFallback: true });
    expect(s.rows.s2.status).toBe("waiting");
  });

  it("shows failures and skips with their reasons; a skipped step gets a start", () => {
    let s = applyEvent(emptyRun(), PLAN);
    s = applyEvent(s, { type: "event", event: "failed", step: "s1", status: "failed", kind: "server_error", message: "down", t: 0.4 });
    s = applyEvent(s, { type: "event", event: "skipped", step: "s2", status: "skipped", kind: "dependency", message: "waiting on s1", t: 0.4 });
    expect(s.rows.s1).toMatchObject({ status: "failed", message: "down", kind: "server_error" });
    expect(s.rows.s2).toMatchObject({ status: "skipped", start: 0.4, end: 0.4, message: "waiting on s1" });
  });

  it("ignores events for unknown steps, unknown kinds and junk", () => {
    const s = applyEvent(emptyRun(), PLAN);
    expect(applyEvent(s, { type: "event", event: "start", step: "zzz", t: 1 })).toBe(s);
    expect(applyEvent(s, { type: "event", event: "weird", step: "s1" })).toBe(s);
    expect(applyEvent(s, { type: "nope" })).toBe(s);
    expect(applyEvent(s, null)).toBe(s);
    expect(applyEvent(s, "x")).toBe(s);
  });

  it("merges the final result into the rows and keeps the answer", () => {
    let s = applyEvent(emptyRun(), PLAN);
    const run = { elapsed_s: 0.6, steps: [
      { id: "s1", status: "ok", service: "hotels_a", kind: null, message: "", via_fallback: false, retries: 1, cache: "miss", cost_eur: 0.01, saved_eur: 0, age_s: 0, started_s: 0, elapsed_s: 0.3, args: { city: "Rome" } },
      { id: "s2", status: "ok", service: "currency", via_fallback: false, retries: 0, cache: "hit", cost_eur: 0, saved_eur: 0.001, started_s: 0.3, elapsed_s: 0.3, args: { amount: 100, from: "EUR", to: "USD" } },
      { id: "gone", status: "ok", started_s: 0, elapsed_s: 0 }] };
    s = applyEvent(s, { type: "result", run, answer: { headline: "hi", lines: [] }, ledger: { requests: 2 } });
    expect(s.finished).toBe(true);
    expect(s.rows.s1).toMatchObject({ status: "ok", retries: 1, cache: "miss", costEur: 0.01, start: 0, end: 0.3, detail: "Rome" });
    expect(s.rows.s2.detail).toBe("100 · EUR · USD");
    expect(s.rows.gone).toBeUndefined();
    expect(s.answer.headline).toBe("hi");
    expect(s.ledger.requests).toBe(2);
  });

  it("a result without a run (a refusal) still finishes", () => {
    const s = applyEvent(emptyRun(), { type: "result", run: null, answer: { headline: "no" } });
    expect(s.finished).toBe(true);
    expect(s.run).toBeNull();
  });

  it("a refused plan has no rows", () => {
    const s = applyEvent(emptyRun(), { type: "plan", planning_s: 0, result: { status: "refused", message: "I cannot book", plan: null } });
    expect(s.order).toEqual([]);
    expect(s.plan.message).toBe("I cannot book");
  });
});

describe("badges", () => {
  it("says in words what the colour says", () => {
    expect(badges({ status: "ok", cache: "hit" })).toEqual([{ text: "remembered, free", tone: "good" }]);
    expect(badges({ status: "ok", cache: "shared" })[0].text).toMatch(/shared/);
    expect(badges({ status: "ok", cache: "stale" })[0]).toEqual({ text: "older answer (service down)", tone: "warn" });
    expect(badges({ status: "ok", cache: "miss" })).toEqual([]);
    expect(badges({ status: "failed", cache: "hit" })).toEqual([]);
    expect(badges({ status: "ok", viaFallback: true, retries: 2 }).map((b) => b.text)).toEqual(["backup service used", "retried 2×"]);
    expect(badges({ status: "ok", retries: 0 })).toEqual([]);
  });
});

describe("numbers", () => {
  it("span is the latest end, at least 0.3 s, and grows for running steps", () => {
    expect(span({}, 0)).toBe(0.3);
    expect(span({ a: { status: "ok", end: 1.2 }, b: { status: "ok", end: 0.4 } }, 0)).toBe(1.2);
    expect(span({ a: { status: "running", end: null } }, 0.8)).toBe(0.8);
    expect(span({ a: { status: "waiting", end: null } }, 5)).toBe(0.3);
  });
  it("sequential time adds up the calls that ran", () => {
    expect(sequentialSeconds({ a: { start: 0, end: 0.3 }, b: { start: 0, end: 0.3 }, c: { status: "skipped", start: 0.3, end: 0.3 }, d: { start: null, end: null } })).toBeCloseTo(0.6);
    expect(sequentialSeconds({})).toBe(0);
  });
  it("money in plain words", () => {
    expect(money(0)).toBe("nothing");
    expect(money(0.002)).toBe("0.2 cents");
    expect(money(0.0204)).toBe("2.0 cents");
    expect(money(0.15)).toBe("15 cents");
    expect(money(1)).toBe("€1.00");
    expect(money(12.5)).toBe("€12.50");
  });
  it("job names are friendly, unknown ones pass through", () => {
    expect(jobName("hotel.search")).toBe("Hotels");
    expect(jobName("weird.thing")).toBe("weird.thing");
  });
});

describe("gaps", () => {
  it("the end of a step is when it started plus how long it took", () => {
    let s = applyEvent(emptyRun(), PLAN);
    const run = { steps: [{ id: "s2", status: "ok", started_s: 0.3, elapsed_s: 0.2, args: {} }] };
    s = applyEvent(s, { type: "result", run, answer: null });
    expect(s.rows.s2.start).toBe(0.3);
    expect(s.rows.s2.end).toBeCloseTo(0.5);
  });
});

describe("real data and cost", () => {
  it("says a finished real step was free, but not when it came from memory", () => {
    const base = { status: "ok", source: "live", cache: "miss" };
    expect(badges(base).map((b) => b.text)).toContain("real data, free");
    expect(badges({ ...base, cache: "hit" }).map((b) => b.text)).toEqual(["remembered, free"]);
    expect(badges({ ...base, cache: "shared" }).map((b) => b.text)).not.toContain("real data, free");
    expect(badges({ ...base, cache: "stale" }).map((b) => b.text)).not.toContain("real data, free");
    expect(badges({ ...base, source: "pretend" }).map((b) => b.text)).toEqual([]);
    expect(badges({ ...base, status: "failed" }).map((b) => b.text)).toEqual([]);
  });

  it("keeps the source from the live event and takes it from the final result", () => {
    let s = applyEvent(emptyRun(), PLAN);
    s = applyEvent(s, { type: "event", event: "done", step: "s1", status: "ok", service: "weather", source: "live", t: 0.3 });
    expect(s.rows.s1.source).toBe("live");
    s = applyEvent(s, { type: "result", run: { steps: [{ id: "s1", status: "ok", source: "pretend", started_s: 0, elapsed_s: 0.3, args: {} }, { id: "s2", status: "ok", started_s: 0, elapsed_s: 0.3, args: {} }] }, answer: null });
    expect(s.rows.s1.source).toBe("pretend");
    expect(s.rows.s2.source).toBeUndefined();
  });
});
