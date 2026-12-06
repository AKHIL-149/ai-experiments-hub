import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Ask, { EXAMPLES } from "../src/components/Ask.jsx";
import Export, { FILES } from "../src/components/Export.jsx";
import Forecast, { verdict } from "../src/components/Forecast.jsx";
import Suggest, { reason } from "../src/components/Suggest.jsx";
import Table from "../src/components/Table.jsx";
import { FIXTURES, clone, fail, mockFetch } from "./helpers.js";

// ------------------------------------------------------------------------------------------------ ask
test("a question is answered with what it was understood as, notes, a table and the rows behind it", async () => {
  const calls = mockFetch({ "/api/ask": FIXTURES.ask });
  render(<Ask />);
  const ask = screen.getByRole("button", { name: "Ask" });
  expect(ask).toBeDisabled();
  await userEvent.type(screen.getByRole("textbox", { name: "Question" }), "  Which weekday do I have the most meetings?  ");
  await userEvent.click(ask);
  expect(await screen.findByText(`Understood as: ${FIXTURES.ask.understood}`)).toBeInTheDocument();
  expect(calls).toEqual(["/api/ask?q=Which+weekday+do+I+have+the+most+meetings%3F&parser=rules"]);
  expect(screen.getByText(FIXTURES.ask.answer)).toBeInTheDocument();
  expect(screen.queryByText(/^Note:/)).toBeNull();                         // about all the data: 'today' decided nothing
  expect(screen.getByText("The plan (rules) and the rows behind the answer (140)")).toBeInTheDocument();
  const [table, evidence] = screen.getAllByRole("table");
  expect(within(table).getAllByRole("row")).toHaveLength(8);
  expect(within(evidence).getAllByRole("row")).toHaveLength(21);            // 20 shown, the rest behind a button
  expect(screen.getByRole("button", { name: "Show all 140 rows" })).toBeInTheDocument();
  expect(screen.getByRole("textbox", { name: "Question" })).toHaveValue("Which weekday do I have the most meetings?");
});

test("an example is asked at once, with the parser picked, and the model's caveat shown", async () => {
  const calls = mockFetch({ "/api/ask": FIXTURES.ask });
  render(<Ask />);
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Who reads the question" }), "model");
  expect(screen.getByText(/35 of 40 each/)).toBeInTheDocument();
  await userEvent.click(screen.getByRole("button", { name: EXAMPLES[1] }));
  await screen.findByText(FIXTURES.ask.answer);
  expect(calls[0]).toMatch(/&parser=model$/);
});

test("a question that cannot be answered says why, and a blank one is not sent", async () => {
  const calls = mockFetch({ "/api/ask": fail(400, "the question could not be turned into a plan that can be run: x") });
  render(<Ask />);
  const box = screen.getByRole("textbox", { name: "Question" });
  await userEvent.type(box, "   {enter}");
  expect(calls).toEqual([]);
  await userEvent.type(box, "why{enter}");
  expect(await screen.findByRole("alert")).toHaveTextContent("could not be turned into a plan");
  expect(box).toHaveAttribute("maxLength", "300");
});

test("each note is shown once, in its own line", async () => {
  const notes = ["your data ends on 2026-05-24, so 'today' means 2026-05-24", "time on a site is the time the visit owned"];
  mockFetch({ "/api/ask": { ...clone(FIXTURES.ask), notes } });
  render(<Ask />);
  await userEvent.click(screen.getByRole("button", { name: EXAMPLES[0] }));
  expect((await screen.findAllByText(/^Note:/)).map((p) => p.textContent)).toEqual(notes.map((n) => `Note: ${n}`));
});

test("a one-row answer has no table of its own", async () => {
  mockFetch({ "/api/ask": { ...clone(FIXTURES.ask), table: [{ value: 1 }] } });
  render(<Ask />);
  await userEvent.click(screen.getByRole("button", { name: EXAMPLES[0] }));
  await screen.findByText(FIXTURES.ask.answer);
  expect(screen.getAllByRole("table")).toHaveLength(1);
});

// ------------------------------------------------------------------------------------------------ forecast
const LABELS = FIXTURES.forecast.labels;

test("a kept method's verdict: its error, the baseline's, and the weeks it won", () => {
  const m = FIXTURES.forecast.metrics.find((x) => x.metric === "commits");
  expect(verdict(m, LABELS)).toBe(`kept: ${LABELS.weekday_median_4w}. Off by 1.5 a day against 1.9, 19% less; better in 4 of 6 held-out weeks.`);
  const clock = FIXTURES.forecast.metrics.find((x) => x.metric === "last_hour");
  expect(verdict(clock, LABELS)).toBe(`kept: ${LABELS.weekday_mean_since_change}. Off by 50 min a day against 1 h 08 min, 27% less; better in 5 of 6 held-out weeks.`);
});

test("a dropped method's verdict says the baseline is used and why", () => {
  const m = { ...clone(FIXTURES.forecast.metrics[0]), kept: false, used: "mean_28", gain: 0.03 };
  expect(verdict(m, LABELS)).toMatch(new RegExp(`^baseline: ${LABELS.mean_28}\\. The best other method \\(${LABELS.weekday_median_4w}\\) was only 3% better on the held-out weeks \\(`));
  expect(verdict({ ...m, gain: -0.2 }, LABELS)).toContain("was no better on the held-out weeks");
  expect(verdict({ ...m, gain: null }, LABELS)).toContain("was no better");
});

test("the forecast screen: the rule, a summary of every metric, and one chart a metric", async () => {
  mockFetch({ "/api/forecast": FIXTURES.forecast });
  render(<Forecast metric={null} theme="dark" />);
  expect(await screen.findByText(/2026-05-25 to 2026-05-31, the 7 days after your data ends/)).toHaveTextContent(
    "at least 5% below the better plain baseline's");
  const summary = screen.getAllByRole("table")[0];
  const rows = within(summary).getAllByRole("row");
  expect(rows).toHaveLength(10);
  expect(rows[1]).toHaveTextContent("active timekept method45% lower3 of 698%");
  await waitFor(() => expect(window.Plotly.react).toHaveBeenCalledTimes(9));
  expect(window.Plotly.react.mock.calls[0][1].map((t) => t.name)).toEqual(["What happened", "80% range", "Forecast (kept method)"]);
  expect(window.Plotly.react.mock.calls[0][2].paper_bgcolor).toBe(FIXTURES.forecast.themes.dark.surface);
  expect(screen.getAllByText(/The 80% range held \d+% of held-out days\./)).toHaveLength(9);
});

test("one metric from the address, with a way back to all", async () => {
  mockFetch({ "/api/forecast": FIXTURES.forecast });
  render(<Forecast metric="last_hour" theme="light" />);
  expect(await screen.findByRole("heading", { level: 2 })).toHaveTextContent("last activity");
  expect(screen.getByRole("link", { name: "← Every metric" })).toHaveAttribute("href", "#/forecast");
  const m = FIXTURES.forecast.metrics.find((x) => x.metric === "last_hour");
  const days = screen.getAllByRole("table")[1];
  expect(within(days).getAllByRole("row")).toHaveLength(8);
  expect(within(days).getByText("Mon 2026-05-25")).toBeInTheDocument();
  const weeks = screen.getAllByRole("table")[2];
  expect(within(weeks).getAllByRole("row")).toHaveLength(m.weekly_errors.length + 1);
  expect(within(weeks).getAllByText("judge").length).toBeGreaterThan(0);
});

test("a metric that did worse than the baseline is shown as higher, not lower", async () => {
  const f = clone(FIXTURES.forecast);
  Object.assign(f.metrics[0], { kept: false, used: "seasonal_naive", gain: -0.12 });
  mockFetch({ "/api/forecast": f });
  render(<Forecast metric="active_min" theme="light" />);
  const row = (await screen.findAllByRole("row"))[1];
  expect(row).toHaveTextContent("active timebaseline+12% higher");
  await waitFor(() => expect(window.Plotly.react).toHaveBeenCalled());
  expect(window.Plotly.react.mock.calls[0][1][2].name).toBe("Forecast (baseline)");
});

// ------------------------------------------------------------------------------------------------ suggestions
test("when nothing passed, it says so and gives each comparison's reason", async () => {
  mockFetch({ "/api/suggest": FIXTURES.suggest });
  render(<Suggest />);
  expect(await screen.findByText("Nothing to suggest: no comparison passed.")).toBeInTheDocument();
  const items = screen.getAllByRole("listitem");
  expect(items).toHaveLength(3);
  expect(items[0]).toHaveTextContent("too few days: before 2026-04-13: 64 days in the group and 6 not; from then: 30 and 0 (5 needed on each side)");
  expect(items[1]).toHaveTextContent("not clear on the earlier weeks: q = 0.26 after the correction");
  expect(screen.queryByText(FIXTURES.suggest.note)).toBeNull();
});

test("a comparison that passed is shown with its advice and the caution", async () => {
  const s = clone(FIXTURES.suggest);
  Object.assign(s.comparisons[2], { shown: true, status: "shown", advice: "Try to stop before 23:00 on work nights." });
  Object.assign(s.comparisons[1], { status: "did not hold on the later weeks" });
  s.comparisons[1].later.diff = -0.0457;
  mockFetch({ "/api/suggest": s });
  render(<Suggest />);
  expect(await screen.findByText("Try to stop before 23:00 on work nights.")).toBeInTheDocument();
  expect(screen.getByText(s.comparisons[2].statement)).toHaveClass("big");
  expect(screen.getByText(FIXTURES.suggest.note)).toBeInTheDocument();
  expect(screen.getAllByRole("listitem")[1]).toHaveTextContent("From 2026-04-13 the difference was -0.05, against 0.19 before.");
});

test("a shown comparison going the other way says there is no advice", async () => {
  const s = clone(FIXTURES.suggest);
  Object.assign(s.comparisons[0], { shown: true, status: "shown", advice: null });
  mockFetch({ "/api/suggest": s });
  render(<Suggest />);
  expect(await screen.findByText(/No suggestion: the difference goes the other way/)).toBeInTheDocument();
  expect(reason({ status: "shown", statement: "x" }, "d")).toBe("x");
});

// ------------------------------------------------------------------------------------------------ export and tables
test("export: one link to the zip, and what each file holds", () => {
  render(<Export />);
  const link = screen.getByRole("link", { name: "Download everything (.zip)" });
  expect(link).toHaveAttribute("href", "/api/export");
  expect(link).toHaveAttribute("download");
  expect(within(screen.getByRole("table")).getAllByRole("row")).toHaveLength(FILES.length + 1);
  expect(FILES.map(([f]) => f)).toEqual(["events.csv", "sources.csv", "days.csv", "insights.json", "report.json", "forecast.json",
    "suggest.json"]);
});

test("a long table shows its first rows and the rest on request, with plain formatting", async () => {
  const rows = Array.from({ length: 60 }, (_, i) => ({ n: i * 1000, x: i / 3, s: null, o: { a: i } }));
  render(<Table rows={rows} />);
  expect(screen.getAllByRole("row")).toHaveLength(51);
  expect(screen.getAllByRole("row")[2]).toHaveTextContent("1,0000.33–{\"a\":1}");
  await userEvent.click(screen.getByRole("button", { name: "Show all 60 rows" }));
  expect(screen.getAllByRole("row")).toHaveLength(61);
  await userEvent.click(screen.getByRole("button", { name: "Show the first 50" }));
  expect(screen.getAllByRole("row")).toHaveLength(51);
});

test("an empty table says so", () => {
  render(<Table rows={[]} />);
  expect(screen.getByText("No rows.")).toBeInTheDocument();
});
