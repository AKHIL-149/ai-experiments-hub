import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "../src/App.jsx";
import { ALL, FIXTURES, clone, fail, mockFetch } from "./helpers.js";

const go = (hash) => act(() => { window.location.hash = hash; window.dispatchEvent(new HashChangeEvent("hashchange")); });

test("the header says what data there is, and every screen is a link", async () => {
  mockFetch(ALL);
  render(<App />);
  expect(await screen.findByText("2026-01-05 to 2026-05-24 · 140 days · 5 sources")).toBeInTheDocument();
  const nav = screen.getByRole("navigation", { name: "Screens" });
  expect(within(nav).getAllByRole("link").map((a) => a.getAttribute("href"))).toEqual(
    ["#/overview", "#/insights", "#/ask", "#/forecast", "#/suggest", "#/export"]);
  expect(within(nav).getByRole("link", { name: "Overview" })).toHaveAttribute("aria-current", "page");
});

test("with no data yet it says how to import, and asks for nothing else", async () => {
  const calls = mockFetch({ "/api/overview": { ...clone(FIXTURES.overview), data: null, sources: [] } });
  render(<App />);
  expect(await screen.findByRole("heading", { name: "No data yet" })).toBeInTheDocument();
  expect(screen.getByText("no data yet")).toBeInTheDocument();
  expect(calls).toEqual(["/api/overview"]);
});

test("a server that cannot be reached is said plainly", async () => {
  mockFetch({ "/api/overview": new TypeError("Failed to fetch") });
  render(<App />);
  expect(await screen.findByRole("alert")).toHaveTextContent("cannot reach the server: is `python -m src.cli serve` running?");
});

test("the address picks the screen, and the back button works", async () => {
  mockFetch(ALL);
  render(<App />);
  await screen.findByRole("heading", { name: "Overview" });
  go("#/export");
  expect(await screen.findByRole("heading", { name: "Export" })).toBeInTheDocument();
  go("#/insights/day%3Acommits%3A2026-05-07");
  expect(await screen.findByRole("heading", { name: /far more commits than usual/ })).toBeInTheDocument();
  go("#/overview");
  expect(await screen.findByRole("heading", { name: "Overview" })).toBeInTheDocument();
});

test("the colours setting is kept, and the page and charts follow it", async () => {
  mockFetch(ALL);
  const { unmount } = render(<App />);
  await screen.findByText("Commits (in 28 days)");
  await waitFor(() => expect(window.Plotly.react).toHaveBeenCalled());
  expect(document.documentElement.dataset.theme).toBe("light");
  window.Plotly.react.mockClear();
  await userEvent.selectOptions(screen.getByRole("combobox", { name: /Colours/ }), "dark");
  expect(window.localStorage.getItem("pa-theme")).toBe("dark");
  expect(document.documentElement.dataset.theme).toBe("dark");
  await waitFor(() => expect(window.Plotly.react).toHaveBeenCalledTimes(4));
  expect(window.Plotly.react.mock.calls.every(([, , layout]) => layout.paper_bgcolor === "#191919")).toBe(true);
  unmount();
  render(<App />);
  expect(screen.getByRole("combobox", { name: /Colours/ })).toHaveValue("dark");
});

test("'as the system' follows the system's dark setting, and an unknown saved value is ignored", async () => {
  window.matchMedia = vi.fn().mockReturnValue({ matches: true, addEventListener: vi.fn(), removeEventListener: vi.fn() });
  window.localStorage.setItem("pa-theme", "neon");
  mockFetch(ALL);
  render(<App />);
  expect(screen.getByRole("combobox", { name: /Colours/ })).toHaveValue("auto");
  expect(document.documentElement.dataset.theme).toBe("dark");
});

test("a failing screen shows the server's reason", async () => {
  mockFetch({ ...ALL, "/api/report": fail(400, "no data from 2020-01-01 to 2020-01-31") });
  window.location.hash = "#/overview/month%3A2020-01";
  render(<App />);
  expect(await screen.findByRole("alert")).toHaveTextContent("no data from 2020-01-01 to 2020-01-31");
});

test("unknown screens fall back to the overview", async () => {
  const calls = mockFetch(ALL);
  window.location.hash = "#/settings";
  render(<App />);
  await screen.findByText("Commits (in 28 days)");
  expect(calls).toContain("/api/report?period=last_days%3A28");
  fireEvent.click(screen.getByRole("link", { name: "Ask" }));
});
