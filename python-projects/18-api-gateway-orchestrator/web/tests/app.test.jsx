import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "../src/App.jsx";

const enc = new TextEncoder();

const SERVICES = [
  ["weather", "Sunny Weather"], ["flights", "SkyScanner Lite"], ["hotels_a", "StayWell hotels"], ["hotels_b", "RoomFinder hotels"],
  ["currency", "Currency desk"], ["events", "City events"],
].map(([name, title]) => ({ name, title, source: ["weather", "currency", "events"].includes(name) ? "live" : "pretend",
  can_live: ["weather", "currency", "events"].includes(name), provider: ["weather", "currency", "events"].includes(name) ? "Provider " + name : null, mode: "ok", status: 503, delay_s: 0, calls: 0, injected: 0, breaker: "closed", price_eur: ["weather", "currency", "events"].includes(name) ? 0 : 0.01, capabilities: [] }));

const LEDGER = { requests: 0, spent_eur: 0, saved_eur: 0, hits: 0, misses: 0, stale: 0, shared: 0, hit_rate: 0, entries: 0, store: "memory", per_service: {} };

function makeState(over = {}) {
  return { services: SERVICES.map((s) => ({ ...s })), dials: { delay_ms: 300, cache: true, planner: "rules" }, model_available: false,
    cities: ["Lisbon"], examples: ["Weather in Rome?", "Hotels in Berlin"], ledger: LEDGER, today: "2026-12-21", ...over };
}

const PLAN = { type: "plan", planning_s: 0.004, result: { status: "plan", planner: "rules", message: "", plan: { notes: [], steps: [
  { id: "s1", name: "weather.forecast", why: "weather", args: { city: "Rome", date: "2026-12-22" } },
  { id: "s2", name: "hotel.search", why: "hotels", args: { city: "Rome", start_date: "2026-12-22", nights: 1 } }] } } };

function resultFor(over = {}) {
  return { type: "result", ledger: { ...LEDGER, requests: 2 },
    answer: { headline: "Here is what I found (2 lookups, all worked).", lines: ["Rome: rainy", "Hotels: Old Inn"], problems: [], notes: [], checks: [{ name: "budget", ok: true, message: "Within budget." }], complete: true, cost: "2.0 cents for 2 paid lookups.", text: "" },
    run: { ok: true, elapsed_s: 0.31, peak_parallel: 2, cost_eur: 0.012, saved_eur: 0, cache: { hit: 0, miss: 2, stale: 0, shared: 0 }, steps: [
      { id: "s1", status: "ok", service: "weather", message: "", via_fallback: false, retries: 0, cache: "miss", cost_eur: 0.002, saved_eur: 0, started_s: 0, elapsed_s: 0.3, args: { city: "Rome" } },
      { id: "s2", status: "ok", service: "hotels_b", message: "", via_fallback: true, retries: 1, cache: "miss", cost_eur: 0.008, saved_eur: 0, started_s: 0, elapsed_s: 0.3, args: { city: "Rome" } }] }, ...over };
}

function stream(events) {
  const lines = events.map((e) => JSON.stringify(e) + "\n");
  let i = 0;
  return { ok: true, status: 200, body: { getReader: () => ({ read: async () => (i < lines.length ? { done: false, value: enc.encode(lines[i++]) } : { done: true }) }) } };
}

let state;
let calls;

function install({ askEvents = [PLAN, { type: "event", event: "start", step: "s1", t: 0 }, { type: "event", event: "start", step: "s2", t: 0 },
  { type: "event", event: "done", step: "s1", status: "ok", service: "weather", t: 0.3 }, { type: "event", event: "done", step: "s2", status: "ok", service: "hotels_b", via_fallback: true, t: 0.3 }, resultFor()] } = {}) {
  state = makeState();
  calls = [];
  globalThis.fetch = vi.fn(async (url, init = {}) => {
    const body = init.body ? JSON.parse(init.body) : null;
    calls.push({ url, method: init.method || "GET", body });
    if (url === "/api/state") return { ok: true, json: async () => state };
    if (url === "/api/ask") return stream(askEvents);
    if (url.endsWith("/source")) {
      const name = decodeURIComponent(url.split("/")[3]);
      state = { ...state, services: state.services.map((s) => (s.name === name ? { ...s, source: body.source } : s)) };
      return { ok: true, json: async () => ({}) };
    }
    if (url.startsWith("/api/services/")) {
      const name = decodeURIComponent(url.split("/").pop());
      state = { ...state, services: state.services.map((s) => (s.name === name ? { ...s, mode: body.mode } : s)) };
      return { ok: true, json: async () => ({}) };
    }
    if (url === "/api/dials") { state = { ...state, dials: { ...state.dials, ...body } }; return { ok: true, json: async () => state.dials }; }
    if (url === "/api/clear-cache" || url === "/api/reset") return { ok: true, json: async () => ({}) };
    return { ok: false, status: 404, json: async () => ({}) };
  });
}

async function ready() {
  render(<App />);
  await screen.findByText("1 · Ask");
}

describe("the page", () => {
  it("shows the three panels and the services", async () => {
    install();
    await ready();
    expect(screen.getByRole("heading", { name: "2 · What it did" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "3 · Dials" })).toBeInTheDocument();
    for (const t of ["Sunny Weather", "StayWell hotels", "RoomFinder hotels"]) expect(screen.getAllByText(t).length).toBeGreaterThan(0);
    expect(screen.getByText(/Ask a question and the work shows up here/)).toBeInTheDocument();
  });

  it("says plainly when the server cannot be reached", async () => {
    globalThis.fetch = vi.fn().mockRejectedValue(new TypeError("x"));
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent(/Cannot reach the demo server/);
  });

  it("asking fills the answer and the timeline", async () => {
    install();
    await ready();
    await userEvent.type(screen.getByLabelText("Your question"), "Weather in Rome?");
    await userEvent.click(screen.getByRole("button", { name: "Ask" }));
    expect(await screen.findByText("Here is what I found (2 lookups, all worked).")).toBeInTheDocument();
    expect(screen.getByText("Rome: rainy")).toBeInTheDocument();
    expect(screen.getByText("✓ Within budget.")).toBeInTheDocument();
    expect(screen.getByText("2.0 cents for 2 paid lookups.")).toBeInTheDocument();
    const step = screen.getByTestId("step-s2");
    expect(within(step).getByText("Hotels")).toBeInTheDocument();
    expect(within(step).getByText("backup service used")).toBeInTheDocument();
    expect(within(step).getByText("retried 1×")).toBeInTheDocument();
    expect(within(step).getByText(/RoomFinder hotels/)).toBeInTheDocument();
    expect(screen.getByText(/Planned by the rule-based planner in 4 ms/)).toBeInTheDocument();
    expect(calls.find((c) => c.url === "/api/ask").body).toEqual({ question: "Weather in Rome?", fresh: false });
    expect(screen.getByLabelText("Your question")).toHaveValue("");
  });

  it("while the planner is thinking the timeline says so", async () => {
    install();
    await ready();
    let release;
    const hold = new Promise((r) => { release = r; });
    const base = globalThis.fetch;
    globalThis.fetch = vi.fn(async (url, init) => {
      if (url === "/api/ask") { await hold; }
      return base(url, init);
    });
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    expect(await screen.findByText(/Working out which services to call/)).toBeInTheDocument();
    release();
    await screen.findByText("Rome: rainy");
    expect(screen.queryByText(/Working out which services/)).toBeNull();
  });

  it("an example chip asks that question", async () => {
    install();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Hotels in Berlin" }));
    await screen.findByText("Rome: rainy");
    expect(calls.find((c) => c.url === "/api/ask").body.question).toBe("Hotels in Berlin");
  });

  it("an empty question cannot be sent", async () => {
    install();
    await ready();
    expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
    await userEvent.type(screen.getByLabelText("Your question"), "   ");
    expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
  });

  it("ask again sends the same question fresh and marks it", async () => {
    install();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    await screen.findByText("Rome: rainy");
    await userEvent.click(screen.getByRole("button", { name: /Ask again, fresh/ }));
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/ask")).toHaveLength(2));
    expect(calls.filter((c) => c.url === "/api/ask")[1].body).toEqual({ question: "Weather in Rome?", fresh: true });
    expect(await screen.findByText("asked fresh")).toBeInTheDocument();
    expect(screen.getAllByText("Rome: rainy")).toHaveLength(2);
  });

  it("there is nothing to ask again before the first question", async () => {
    install();
    await ready();
    expect(screen.queryByRole("button", { name: /Ask again/ })).toBeNull();
  });

  it("the break button breaks StayWell and then offers to fix it", async () => {
    install();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Break the hotel service" }));
    await screen.findByRole("button", { name: "Fix the hotel service" });
    expect(calls.find((c) => c.url === "/api/services/hotels_a").body).toEqual({ mode: "error", status: 503 });
    expect(within(screen.getByTestId("service-hotels_a")).getByRole("button", { name: "Broken" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(screen.getByRole("button", { name: "Fix the hotel service" }));
    await screen.findByRole("button", { name: "Break the hotel service" });
    expect(calls.filter((c) => c.url === "/api/services/hotels_a").at(-1).body).toEqual({ mode: "ok" });
  });

  it("both hotel companies can be broken together", async () => {
    install();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Break both hotel companies" }));
    await screen.findByRole("button", { name: "Fix both hotel companies" });
    expect(calls.filter((c) => c.url.startsWith("/api/services/")).map((c) => c.url).sort()).toEqual(["/api/services/hotels_a", "/api/services/hotels_b"]);
  });

  it("each service has its own conditions", async () => {
    install();
    await ready();
    const weather = within(screen.getByTestId("service-weather"));
    await userEvent.click(weather.getByRole("button", { name: "Slow" }));
    expect(calls.at(-2).body).toEqual({ mode: "slow", delay_s: 1 });
    await userEvent.click(weather.getByRole("button", { name: "Flaky" }));
    expect(calls.find((c) => c.body?.mode === "flaky").body).toEqual({ mode: "flaky", every: 2, status: 503 });
    await userEvent.click(weather.getByRole("button", { name: "Overloaded" }));
    expect(calls.find((c) => c.body?.mode === "rate_limit").body).toEqual({ mode: "rate_limit", limit: 0, window_s: 60 });
  });

  it("the settings are sent as they change", async () => {
    install();
    await ready();
    await userEvent.click(screen.getByLabelText("Remember answers (cache)"));
    await waitFor(() => expect(calls.find((c) => c.url === "/api/dials")?.body).toEqual({ cache: false }));
    await waitFor(() => expect(screen.getByLabelText("Remember answers (cache)")).not.toBeChecked());
  });

  it("the model planner is offered only when it is running", async () => {
    install();
    await ready();
    expect(screen.getByRole("option", { name: /Local language model \(not running\)/ })).toBeDisabled();
  });

  it("a refusal from the server is shown in its own words", async () => {
    install();
    await ready();
    const base = globalThis.fetch;
    globalThis.fetch = vi.fn(async (url, init) => (url === "/api/dials" ? { ok: false, status: 422, json: async () => ({ detail: "The network delay must be a number." }) } : base(url, init)));
    await userEvent.click(screen.getByLabelText("Remember answers (cache)"));
    expect(await screen.findByRole("alert")).toHaveTextContent("The network delay must be a number.");
  });

  it("an error event from the server is shown", async () => {
    install({ askEvents: [{ type: "error", message: "Type a question first." }] });
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Type a question first.");
  });

  it("a refused question shows the refusal and no steps", async () => {
    install({ askEvents: [{ type: "plan", planning_s: 0, result: { status: "refused", message: "I cannot book things.", plan: null, planner: "rules" } },
      { type: "result", run: null, ledger: LEDGER, answer: { headline: "I cannot book things.", lines: [], problems: [], checks: [], notes: [], complete: false, cost: "" } }] });
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    expect(await screen.findAllByText("I cannot book things.")).toHaveLength(2);
    expect(screen.queryByTestId("step-s1")).toBeNull();
  });

  it("failed and skipped steps say why, and the answer lists what could not be found", async () => {
    install({ askEvents: [PLAN, { type: "event", event: "failed", step: "s1", status: "failed", kind: "server_error", message: "StayWell is down", t: 0.3 },
      { type: "event", event: "skipped", step: "s2", status: "skipped", kind: "dependency", message: "waiting on s1", t: 0.3 },
      resultFor({ answer: { headline: "Partial.", lines: [], problems: ["Weather: StayWell is down"], checks: [], notes: [], complete: false, cost: "" },
        run: { ok: false, elapsed_s: 0.3, peak_parallel: 1, cost_eur: 0, saved_eur: 0, cache: {}, steps: [
          { id: "s1", status: "failed", service: "weather", message: "StayWell is down", kind: "server_error", retries: 0, started_s: 0, elapsed_s: 0.3 },
          { id: "s2", status: "skipped", message: "waiting on s1", kind: "dependency", started_s: 0.3, elapsed_s: 0 }] } })] });
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    await screen.findByText("Partial.");
    expect(within(screen.getByTestId("step-s1")).getByText("failed")).toBeInTheDocument();
    expect(within(screen.getByTestId("step-s1")).getByText("StayWell is down")).toBeInTheDocument();
    expect(within(screen.getByTestId("step-s2")).getByText("skipped")).toBeInTheDocument();
    expect(within(screen.getByTestId("step-s2")).getByText("waiting on s1")).toBeInTheDocument();
    expect(screen.getByText(/Could not find:/)).toBeInTheDocument();
  });

  it("reset and forget buttons call the server and refresh", async () => {
    install();
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Forget remembered answers" }));
    await userEvent.click(screen.getByRole("button", { name: "Reset everything" }));
    await waitFor(() => expect(calls.map((c) => c.url)).toEqual(expect.arrayContaining(["/api/clear-cache", "/api/reset"])));
    expect(calls.filter((c) => c.url === "/api/state").length).toBeGreaterThanOrEqual(3);
  });

  it("shows the running totals", async () => {
    install();
    await ready();
    state = makeState({ ledger: { ...LEDGER, requests: 12, spent_eur: 0.038, saved_eur: 0.02, entries: 7, hit_rate: 0.5 } });
    await userEvent.click(screen.getByRole("button", { name: "Forget remembered answers" }));
    await screen.findByText("3.8 cents");
    expect(screen.getByText("50%")).toBeInTheDocument();
    expect(screen.getByText("12")).toBeInTheDocument();
  });
});

describe("gaps", () => {

  it("names the model planner when it made the plan", async () => {
    install({ askEvents: [{ ...PLAN, result: { ...PLAN.result, planner: "model" } }, resultFor()] });
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    expect(await screen.findByText(/Planned by the local language model/)).toBeInTheDocument();
  });

  it("only mentions running one after another when it really helped", async () => {
    const run = (peak, elapsed) => resultFor({ run: { ok: true, elapsed_s: elapsed, peak_parallel: peak, cost_eur: 0, saved_eur: 0, cache: {}, steps: [
      { id: "s1", status: "ok", service: "weather", retries: 0, started_s: 0, elapsed_s: 0.3, args: {} },
      { id: "s2", status: "ok", service: "hotels_a", retries: 0, started_s: 0, elapsed_s: 0.3, args: {} }] } });
    install({ askEvents: [PLAN, run(2, 0.3)] });
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    expect(await screen.findByText(/one after another: about 600 ms; up to 2 at once/)).toBeInTheDocument();
  });

  it("does not make a fuss about parallelism when nothing ran in parallel", async () => {
    install({ askEvents: [PLAN, resultFor({ run: { ok: true, elapsed_s: 0.6, peak_parallel: 1, cost_eur: 0, saved_eur: 0, cache: {}, steps: [
      { id: "s1", status: "ok", service: "weather", retries: 0, started_s: 0, elapsed_s: 0.3, args: {} },
      { id: "s2", status: "ok", service: "hotels_a", retries: 0, started_s: 0.3, elapsed_s: 0.3, args: {} }] } })] });
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    await screen.findByText(/600 ms/);
    expect(screen.queryByText(/one after another/)).toBeNull();
  });

  it("a failed step shows no timing or cost, and a finished one shows no failure text", async () => {
    install({ askEvents: [PLAN, resultFor({ run: { ok: false, elapsed_s: 0.3, peak_parallel: 2, cost_eur: 0, saved_eur: 0, cache: {}, steps: [
      { id: "s1", status: "failed", service: "weather", message: "boom", kind: "server_error", retries: 0, cost_eur: 0.5, started_s: 0, elapsed_s: 0.3, args: {} },
      { id: "s2", status: "ok", service: "hotels_a", message: "ignore me", retries: 0, cost_eur: 0.01, started_s: 0, elapsed_s: 0.2, args: {} }] } })] });
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    await screen.findByText("boom");
    const failed = within(screen.getByTestId("step-s1"));
    expect(failed.queryByText(/ ms$/)).toBeNull();
    expect(failed.queryByText(/^cost /)).toBeNull();
    const ok = within(screen.getByTestId("step-s2"));
    expect(ok.queryByText("ignore me")).toBeNull();
    expect(ok.getByText("200 ms")).toBeInTheDocument();
    expect(ok.getByText("cost 1.0 cents")).toBeInTheDocument();
  });

  it("only one hotel company broken still offers to break both", async () => {
    install();
    await ready();
    state = makeState({ services: SERVICES.map((s) => ({ ...s, mode: s.name === "hotels_a" ? "error" : "ok" })) });
    await userEvent.click(screen.getByLabelText("Remember answers (cache)"));
    expect(await screen.findByRole("button", { name: "Break both hotel companies" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Fix the hotel service" })).toBeInTheDocument();
  });

  it("a circuit that opened is shown", async () => {
    install();
    await ready();
    state = makeState({ services: SERVICES.map((s) => ({ ...s, breaker: s.name === "hotels_a" ? "open" : "closed" })) });
    await userEvent.click(screen.getByLabelText("Remember answers (cache)"));
    expect(await screen.findByText("circuit open")).toBeInTheDocument();
  });

  it("the model planner can be chosen when it is running", async () => {
    install();
    await ready();
    state = makeState({ model_available: true });
    await userEvent.click(screen.getByLabelText("Remember answers (cache)"));
    await waitFor(() => expect(screen.getByRole("option", { name: "Local language model" })).not.toBeDisabled());
    await userEvent.selectOptions(screen.getByLabelText("Planner"), "model");
    await waitFor(() => expect(calls.some((c) => c.url === "/api/dials" && c.body.planner === "model")).toBe(true));
  });

  it("a blank question is never sent, even if the form is submitted anyway", async () => {
    install();
    await ready();
    const { fireEvent } = await import("@testing-library/react");
    fireEvent.submit(screen.getByLabelText("Your question").closest("form"));
    expect(calls.some((c) => c.url === "/api/ask")).toBe(false);
    expect(screen.getByLabelText("Your question")).toHaveAttribute("maxlength", "500");
  });

  it("the stripe bar counts from when the plan arrived, not from the click", async () => {
    install();
    let now = 1000;
    vi.spyOn(performance, "now").mockImplementation(() => now);
    const frames = [];
    vi.stubGlobal("requestAnimationFrame", (cb) => { frames.push(cb); return frames.length; });
    vi.stubGlobal("cancelAnimationFrame", () => {});
    let push;
    const queue = [];
    globalThis.fetch = vi.fn(async (url, init) => {
      if (url === "/api/state") return { ok: true, json: async () => state };
      if (url === "/api/ask") {
        return { ok: true, status: 200, body: { getReader: () => ({ read: () => (queue.length ? Promise.resolve(queue.shift()) : new Promise((r) => { push = r; })) }) } };
      }
      return { ok: true, json: async () => ({}) };
    });
    const emit = (events) => { const value = enc.encode(events.map((e) => JSON.stringify(e) + "\n").join("")); if (push) { const p = push; push = null; p({ done: false, value }); } else queue.push({ done: false, value }); };
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    now = 11000;                                                  // the planner took ten seconds
    emit([PLAN, { type: "event", event: "done", step: "s1", status: "ok", service: "weather", t: 1.0 }, { type: "event", event: "start", step: "s2", t: 0 }]);
    await screen.findByTestId("step-s2");
    await waitFor(() => expect(within(screen.getByTestId("step-s2")).getByText("working…")).toBeInTheDocument());
    now = 11500;                                                  // half a second after the plan arrived
    const { act } = await import("@testing-library/react");
    await act(async () => { frames.splice(0).forEach((cb) => cb()); });
    const bar = screen.getByTestId("step-s2").querySelector(".bar");
    expect(parseFloat(bar.style.width)).toBeCloseTo(50, 0);
  });

  it("leaving the page stops the request", async () => {
    install();
    let signal;
    const base = globalThis.fetch;
    globalThis.fetch = vi.fn(async (url, init) => {
      if (url === "/api/ask") { signal = init.signal; return new Promise(() => {}); }
      return base(url, init);
    });
    const { unmount } = render(<App />);
    await screen.findByText("1 · Ask");
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    await waitFor(() => expect(signal).toBeDefined());
    unmount();
    expect(signal.aborted).toBe(true);
  });
});

describe("real or invented data", () => {
  it("says which services use real data and which are invented", async () => {
    install();
    await ready();
    const weather = within(screen.getByTestId("service-weather"));
    expect(weather.getByText("Real data · Provider weather")).toBeInTheDocument();
    expect(within(screen.getByTestId("service-flights")).getByText("Invented data")).toBeInTheDocument();
    expect(within(screen.getByTestId("service-flights")).queryByRole("group", { name: /data source/ })).toBeNull();
    expect(weather.getByRole("button", { name: "Real" })).toHaveAttribute("aria-pressed", "true");
    expect(weather.getByRole("button", { name: "Invented" })).toHaveAttribute("aria-pressed", "false");
  });

  it("switches a service to invented data and back", async () => {
    install();
    await ready();
    const weather = within(screen.getByTestId("service-weather"));
    await userEvent.click(weather.getByRole("button", { name: "Invented" }));
    await waitFor(() => expect(calls.find((c) => c.url === "/api/services/weather/source")?.body).toEqual({ source: "pretend" }));
    expect(await weather.findByText("Invented data")).toBeInTheDocument();
    expect(weather.getByRole("button", { name: "Invented" })).toHaveAttribute("aria-pressed", "true");
    await userEvent.click(weather.getByRole("button", { name: "Invented" }));      // already invented: no request
    expect(calls.filter((c) => c.url === "/api/services/weather/source")).toHaveLength(1);
    await userEvent.click(weather.getByRole("button", { name: "Real" }));
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/services/weather/source").at(-1).body).toEqual({ source: "live" }));
    expect(await weather.findByText("Real data · Provider weather")).toBeInTheDocument();
  });

  it("explains why real data cannot be told to fail", async () => {
    install();
    await ready();
    expect(screen.getByText(/flights and hotels have no free real source/)).toBeInTheDocument();
  });
});

describe("what things cost", () => {
  it("says which services are free and which have an illustrative price", async () => {
    install();
    await ready();
    expect(within(screen.getByTestId("service-weather")).getByText("0 calls · free")).toBeInTheDocument();
    expect(within(screen.getByTestId("service-flights")).getByText(/1\.0 cents a call \(illustrative\)/)).toBeInTheDocument();
  });

  it("marks a finished step from a real source as free", async () => {
    install({ askEvents: [PLAN, { type: "event", event: "start", step: "s1", t: 0 },
      { type: "event", event: "done", step: "s1", status: "ok", service: "weather", source: "live", t: 0.3 }, resultFor()] });
    await ready();
    await userEvent.click(screen.getByRole("button", { name: "Weather in Rome?" }));
    expect(await screen.findAllByText("real data, free")).not.toHaveLength(0);
  });
});
