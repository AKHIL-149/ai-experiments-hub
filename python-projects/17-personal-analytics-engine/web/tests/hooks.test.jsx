import { act, fireEvent, render, screen } from "@testing-library/react";
import Ask from "../src/components/Ask.jsx";
import Overview from "../src/components/Overview.jsx";
import Plot from "../src/components/Plot.jsx";
import { FIXTURES, clone } from "./helpers.js";

// The 28-day report answers at once; any other period waits until its request is cancelled.
function slowOtherPeriods() {
  globalThis.fetch = vi.fn((url, { signal }) => {
    if (url.includes("last_days%3A28")) return Promise.resolve({ ok: true, status: 200, json: async () => clone(FIXTURES.report) });
    return new Promise((_, reject) => signal.addEventListener("abort", () => reject(new DOMException("aborted", "AbortError"))));
  });
}

const overview = (period) => <Overview period={period} onPeriod={() => {}} theme="light" data={FIXTURES.overview.data} />;

test("while a new period loads, the old numbers stay on screen, marked busy", async () => {
  slowOtherPeriods();
  const { rerender, container } = render(overview("last_days:28"));
  await screen.findByText("Commits (in 28 days)");
  rerender(overview("last_days:7"));
  await act(async () => {});
  expect(screen.getByText("Commits (in 28 days)")).toBeInTheDocument();
  expect(container.querySelector("[aria-busy]")).toHaveAttribute("aria-busy", "true");
});

test("a request cancelled by a newer one is not shown as an error", async () => {
  slowOtherPeriods();
  const { rerender } = render(overview("last_days:7"));
  rerender(overview("this_month"));
  await act(async () => {});
  expect(globalThis.fetch).toHaveBeenCalledTimes(2);
  expect(screen.queryByRole("alert")).toBeNull();
  expect(screen.getByRole("status")).toHaveTextContent("Working out the report");
});

test("a blank question is not sent, even if the form is submitted directly", () => {
  globalThis.fetch = vi.fn();
  const { container } = render(<Ask />);
  fireEvent.change(screen.getByRole("textbox", { name: "Question" }), { target: { value: "   " } });
  fireEvent.submit(container.querySelector("form"));
  expect(globalThis.fetch).not.toHaveBeenCalled();
});

test("a chart is cleaned up when its screen goes away", () => {
  const { unmount } = render(<Plot figure={{ data: [], layout: {} }} label="x" />);
  const el = screen.getByRole("img", { name: "x" });
  expect(window.Plotly.react).toHaveBeenCalledWith(el, [], {}, expect.any(Object));
  unmount();
  expect(window.Plotly.purge).toHaveBeenCalledWith(el);
});
