import { href, parseHash } from "../src/router.js";

test("screens and their argument come from the address", () => {
  expect(parseHash("")).toEqual({ screen: "overview", arg: null });
  expect(parseHash("#/ask")).toEqual({ screen: "ask", arg: null });
  expect(parseHash("#/forecast/last_hour")).toEqual({ screen: "forecast", arg: "last_hour" });
  expect(parseHash("#/nowhere/x")).toEqual({ screen: "overview", arg: null });
  expect(parseHash("#/insights/%E0%A4%A")).toEqual({ screen: "insights", arg: null });
});

test("an argument with colons, dots and slashes survives the round trip", () => {
  for (const arg of ["day:commits:2026-05-07", "range:2026-03-01..2026-03-31", "a/b c"]) {
    expect(parseHash(href("insights", arg))).toEqual({ screen: "insights", arg });
  }
  expect(href("overview")).toBe("#/overview");
  expect(href("insights", "week:visits:2026-04-06")).toBe("#/insights/week%3Avisits%3A2026-04-06");
});
