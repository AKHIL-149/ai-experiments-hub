import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Overview, { kpiDelta } from "../src/components/Overview.jsx";
import { FIXTURES, clone, mockFetch } from "./helpers.js";

const DATA = FIXTURES.overview.data;

function show(period = "last_days:28", report = FIXTURES.report) {
  const calls = mockFetch({ "/api/report": report });
  const onPeriod = vi.fn();
  const view = render(<Overview period={period} onPeriod={onPeriod} theme="light" data={DATA} />);
  return { calls, onPeriod, view };
}

test("the numbers are the server's, each against the same days before", async () => {
  const { calls } = show();
  expect(await screen.findByText("2026-04-27 to 2026-05-24 (28 days)")).toBeInTheDocument();
  expect(calls).toEqual(["/api/report?period=last_days%3A28"]);
  const tile = screen.getByText("Commits (in 28 days)").closest(".tile");
  expect(within(tile).getByText("86")).toBeInTheDocument();
  expect(within(tile).getByText("▲ 30% against 66 the 28 days before")).toBeInTheDocument();
  const active = screen.getByText("Active time a day (average)").closest(".tile");
  expect(within(active).getByText("2 h 52 min")).toBeInTheDocument();
  expect(within(active).getByText("▲ 24% against 2 h 19 min the 28 days before")).toBeInTheDocument();
  expect(screen.getByText(/^Note: your data ends on 2026-05-24/)).toBeInTheDocument();
});

test("kpi wording when there is nothing to compare with", () => {
  const r = { previous: {}, days: 7 };
  expect(kpiDelta({ previous: 0, value: 0 }, r)).toBe("none in the period before");
  expect(kpiDelta({ previous: 0, value: 3 }, r)).toBe("up from none in the period before");
  expect(kpiDelta({ previous: 10, value: 5, change: -0.5, unit: "count" }, r)).toBe("▼ 50% against 10 the 7 days before");
  expect(kpiDelta({ previous: 10, value: 10, change: 0, unit: "count" }, r)).toBe("= 0% against 10 the 7 days before");
  expect(kpiDelta({ previous: 10, value: 5 }, { previous: null })).toBe("no earlier period to compare");
});

test("four charts are drawn in the theme's colours, each with a table of the same numbers", async () => {
  show();
  await screen.findByText("Commits (in 28 days)");
  await waitFor(() => expect(window.Plotly.react).toHaveBeenCalledTimes(4));
  const layouts = window.Plotly.react.mock.calls.map(([, , layout]) => layout);
  expect(layouts.map((l) => l.meta.title)).toEqual(Object.values(FIXTURES.report.figures).map((f) => f.layout.meta.title));
  expect(layouts.every((l) => l.paper_bgcolor === FIXTURES.report.themes.light.surface)).toBe(true);
  expect(screen.getAllByRole("img").map((e) => e.getAttribute("aria-label"))).toEqual(layouts.map((l) => l.meta.title));
  const tables = screen.getAllByRole("table");
  expect(tables).toHaveLength(4);
  expect(within(tables[0]).getAllByRole("row")).toHaveLength(29);          // a header and the 28 days
  expect(within(tables[0]).getByText("Mon 2026-04-27")).toBeInTheDocument();
  expect(within(tables[1]).getAllByRole("row")).toHaveLength(8);           // a header and the 7 weekdays
});

test("without plotly.js the tables still have the numbers", async () => {
  delete window.Plotly;
  show();
  expect(await screen.findAllByText(/This chart needs plotly.js, which did not load/)).toHaveLength(4);
  expect(screen.getAllByRole("table")).toHaveLength(4);
});

test("findings link to their evidence", async () => {
  show();
  const link = await screen.findByRole("link", { name: "z = +4.7 · evidence" });
  expect(link).toHaveAttribute("href", "#/insights/day%3Acommits%3A2026-05-07");
  expect(screen.getByRole("heading", { name: "Across all the data" })).toBeInTheDocument();
});

test("no findings are said as such", async () => {
  const r = clone(FIXTURES.report);
  r.findings = [];
  r.spanning = [];
  show("last_days:28", r);
  expect(await screen.findByText("No finding dated inside this period passed its test.")).toBeInTheDocument();
  expect(screen.getByText("No trend or weekly rhythm passed its test.")).toBeInTheDocument();
});

test("a preset, a month or a range of days changes the period", async () => {
  const { onPeriod } = show();
  await screen.findByText("Commits (in 28 days)");
  await userEvent.selectOptions(screen.getByRole("combobox", { name: /Period/ }), "all");
  expect(onPeriod).toHaveBeenLastCalledWith("all");
  const month = screen.getByLabelText(/Month/);
  expect(month).toHaveAttribute("min", "2026-01");
  expect(month).toHaveAttribute("max", "2026-05");
  await userEvent.type(month, "2026-03");
  expect(onPeriod).toHaveBeenLastCalledWith("month:2026-03");
  const button = screen.getByRole("button", { name: "Show these days" });
  expect(button).toBeDisabled();
  await userEvent.type(screen.getByLabelText(/From/), "2026-03-10");
  await userEvent.type(screen.getByLabelText(/^to/), "2026-03-01");
  expect(button).toBeDisabled();                                            // the end before the start
  await userEvent.clear(screen.getByLabelText(/^to/));
  await userEvent.type(screen.getByLabelText(/^to/), "2026-03-20");
  await userEvent.click(button);
  expect(onPeriod).toHaveBeenLastCalledWith("range:2026-03-10..2026-03-20");
});

test("a range from the address fills the picker", () => {
  show("range:2026-03-10..2026-03-20");
  expect(screen.getByLabelText(/From/)).toHaveValue("2026-03-10");
  expect(screen.getByLabelText(/^to/)).toHaveValue("2026-03-20");
  expect(screen.getByRole("combobox", { name: /Period/ })).toHaveValue("custom");
});
