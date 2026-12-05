import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import Insights, { KIND_NAMES, score } from "../src/components/Insights.jsx";
import { FIXTURES, clone, fail, mockFetch } from "./helpers.js";

const found = FIXTURES.insights.found;

test("every finding is listed under its kind, with its score and a link to the evidence", async () => {
  const calls = mockFetch({ "/api/insights": FIXTURES.insights });
  render(<Insights id={null} />);
  expect(await screen.findByText(new RegExp(`^${found.length} findings from ${FIXTURES.insights.tests} tests over 140 days`))).toBeInTheDocument();
  expect(calls).toEqual(["/api/insights"]);
  const kinds = Object.keys(KIND_NAMES).filter((k) => found.some((i) => i.kind === k));
  expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(kinds.map((k) => KIND_NAMES[k]));
  const links = screen.getAllByRole("link", { name: /evidence$/ });
  expect(links).toHaveLength(found.length);
  expect(links.map((a) => a.getAttribute("href")).sort()).toEqual(found.map((i) => `#/insights/${encodeURIComponent(i.id)}`).sort());
});

test("the kind filter shows one kind, and says when none passed", async () => {
  const data = clone(FIXTURES.insights);
  data.found = data.found.filter((i) => i.kind !== "trend");
  mockFetch({ "/api/insights": data });
  render(<Insights id={null} />);
  const select = await screen.findByRole("combobox", { name: /Show/ });
  await userEvent.selectOptions(select, "day");
  expect(screen.getAllByRole("link", { name: /evidence$/ })).toHaveLength(found.filter((i) => i.kind === "day").length);
  expect(screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent)).toEqual(["Unusual days"]);
  await userEvent.selectOptions(select, "trend");
  expect(screen.getByText("No finding of this kind passed its test.")).toBeInTheDocument();
});

test("scores: q for tested patterns, z for unusual days", () => {
  expect(score({ q: 0.01234, z: 2 })).toBe("q = 0.012");
  expect(score({ q: null, z: 4.72 })).toBe("z = +4.7");
  expect(score({ q: null, z: -3.96 })).toBe("z = -4.0");
  expect(score({ q: null, z: null })).toBe("");
});

test("one finding: its method, size, place and every evidence row", async () => {
  const calls = mockFetch({ "/api/insights/*": FIXTURES.insight });
  render(<Insights id="day:commits:2026-05-07" />);
  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(FIXTURES.insight.statement);
  expect(calls).toEqual(["/api/insights/day%3Acommits%3A2026-05-07"]);
  expect(screen.getByText("day:commits:2026-05-07").parentElement).toHaveTextContent("day:commits:2026-05-07 · reported");
  expect(screen.getByText("z = 4.72")).toBeInTheDocument();
  expect(screen.queryByText("Significance")).toBeNull();
  expect(screen.getByText(/value 10, usual 3, diff 7, typical 3/)).toHaveTextContent("big enough to matter: yes");
  expect(screen.getByRole("heading", { name: "Evidence (7 rows)" })).toBeInTheDocument();
  const rows = within(screen.getByRole("table")).getAllByRole("row");
  expect(rows).toHaveLength(8);
  expect(rows[1]).toHaveTextContent("2026-05-0710this day");
  expect(screen.getByRole("link", { name: "← All findings" })).toHaveAttribute("href", "#/insights");
});

test("a tested pattern shows p and q", async () => {
  const one = { ...clone(FIXTURES.insight), p: 0.001, q: 0.0123, z: null, significant: false };
  mockFetch({ "/api/insights/*": one });
  render(<Insights id="x" />);
  expect(await screen.findByText("p = 0.0010 from the shuffles; q = 0.0123 after the correction")).toBeInTheDocument();
  expect(screen.getByText(/tested, not reported/)).toBeInTheDocument();
});

test("an unknown finding says so", async () => {
  mockFetch({ "/api/insights/*": fail(404, "no finding 'nothing'") });
  render(<Insights id="nothing" />);
  expect(await screen.findByRole("alert")).toHaveTextContent("no finding 'nothing'");
});

test("text from the data is shown as text, never as markup", async () => {
  const one = { ...clone(FIXTURES.insight), statement: "<img src=x onerror=alert(1)>", evidence: [{ title: "<b>bold</b>" }] };
  mockFetch({ "/api/insights/*": one });
  const { container } = render(<Insights id="x" />);
  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent("<img src=x onerror=alert(1)>");
  expect(container.querySelector("img")).toBeNull();
  expect(container.querySelector("b")).toBeNull();
  expect(screen.getByText("<b>bold</b>")).toBeInTheDocument();
});
