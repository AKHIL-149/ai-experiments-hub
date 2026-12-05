import { vi } from "vitest";
import ask from "./fixtures/ask.json";
import forecast from "./fixtures/forecast.json";
import insight from "./fixtures/insight.json";
import insights from "./fixtures/insights.json";
import overview from "./fixtures/overview.json";
import report from "./fixtures/report.json";
import suggest from "./fixtures/suggest.json";

// Real answers from the server for the synthetic person (seed 7), saved by hand from the API.
export const FIXTURES = { ask, forecast, insight, insights, overview, report, suggest };
export const clone = (x) => JSON.parse(JSON.stringify(x));

export function fail(status, error) {
  return { __status: status, error };
}

// routes: path -> answer, fail(...), an Error (the network failing) or a function of the full url. Returns the urls asked for.
export function mockFetch(routes) {
  const calls = [];
  globalThis.fetch = vi.fn(async (url) => {
    calls.push(url);
    const path = url.split("?")[0];
    let hit = routes[path];
    if (hit === undefined) {
      const prefix = Object.keys(routes).find((k) => k.endsWith("*") && path.startsWith(k.slice(0, -1)));
      hit = prefix ? routes[prefix] : undefined;
    }
    if (hit === undefined) return { ok: false, status: 404, json: async () => ({ error: `no such address: ${path}` }) };
    const value = typeof hit === "function" ? hit(url) : hit;
    if (value instanceof Error || value instanceof DOMException) throw value;
    const status = value && value.__status ? value.__status : 200;
    return { ok: status < 400, status, json: async () => (status >= 400 ? { error: value.error } : clone(value)) };
  });
  return calls;
}

export const ALL = {
  "/api/overview": overview, "/api/report": report, "/api/insights": insights, "/api/insights/*": insight,
  "/api/ask": ask, "/api/forecast": forecast, "/api/suggest": suggest,
};
