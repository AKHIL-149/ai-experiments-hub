import React from "react";
import { act, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import App from "../src/App.jsx";
import Chart from "../src/Chart.jsx";
import Replay, { STEP_MS } from "../src/Replay.jsx";
import Topics, { filled } from "../src/Topics.jsx";
import { follow } from "../src/api.js";
import { rates, versusUsual } from "../src/format.js";

// Every word and number here is made up.
const T = 1_800_000_000;
const picture = (over = {}) => ({
  at: T, live: true,
  series: { bluesky: [[T - 120, 600, 60], [T - 60, 900, 60], [T, 3, 2]] },
  sources: { bluesky: { delivering: true, last: T }, wikipedia: { delivering: false, last: T - 600 },
             news: { delivering: true, last: T }, webhook: { delivering: true, last: T } },
  trends: [{ term: "comet", people: 42, times: 3.21, learning: false, mood: 0.4, sources: ["bluesky"] }],
  learning: [],
  alerts: [{ opened: T - 60, open: true, kind: "story", text: "a made-up story", note: "a made-up note", headlines: ["Comet Vey seen"] },
           { opened: T - 90, open: false, kind: "spike", text: "a made-up spike", note: "", headlines: [], same: ["another made-up spike"] }],
  stretches: [[T - 3600, T], [T - 90000, T - 89940]],
  forecasts: ["bluesky now 900 a minute. No forecast: not enough."],
  ...over,
});

function socketStub() {
  const made = [];
  class Stub { constructor(url) { this.url = url; made.push(this); } close() { this.closed = true; } }
  vi.stubGlobal("WebSocket", Stub);
  return made;
}
const push = (socket, message) => act(() => socket.onmessage({ data: JSON.stringify(message) }));
const answer = (body) => vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: () => Promise.resolve(body) }));

describe("the numbers", () => {
  it("leaves a partly heard or unheard minute as a gap", () => {
    expect(rates([[1, 110, 55], [2, 50, 54], [3, null, 0], [4, 0, 60]])).toEqual([[1, 120], [2, null], [3, null], [4, 0]]);
  });
  it("says when usual is not known", () => {
    expect([versusUsual({ learning: true, times: 2 }), versusUsual({ times: null }), versusUsual({ times: 2 })]).toEqual(["still learning", "new", "2.0×"]);
  });
  it("counts a heard minute without mentions as none, and an unheard one as a gap", () => {
    const got = filled([[T - 60, "news", 2], [T - 60, "bluesky", 7]], "bluesky", T + 30, [T - 120]);
    expect(got).toHaveLength(60);
    expect(got.slice(-4)).toEqual([[T - 180, null], [T - 120, 0], [T - 60, 7], [T, null]]);
  });
});

describe("a chart", () => {
  it("breaks the line at a gap", () => {
    const { container } = render(<Chart points={[[1, 1], [2, 2], [3, null], [4, 3], [5, 4], [6, null], [7, 1]]} unit="a minute" label="x" />);
    expect(container.querySelectorAll("polyline")).toHaveLength(2);
    expect(container.querySelectorAll("circle.dot")).toHaveLength(1);
  });
  it("says so when there is nothing", () => {
    render(<Chart points={[[1, null]]} unit="a minute" label="x" />);
    expect(screen.getByText(/nothing recorded/)).toBeInTheDocument();
  });
});

describe("the socket", () => {
  it("reconnects after a drop, and not after being closed", () => {
    vi.useFakeTimers();
    const made = [];
    const states = [];
    const stop = follow(() => {}, (s) => states.push(s), () => { const s = { close: vi.fn(function () { this.onclose(); }) }; made.push(s); return s; });
    made[0].onopen();
    made[0].onclose();
    vi.advanceTimersByTime(2000);
    expect(made).toHaveLength(2);
    stop();
    vi.advanceTimersByTime(10000);
    expect(made).toHaveLength(2);
    expect(states).toEqual([true, false]);
    vi.useRealTimers();
  });
});

describe("the page", () => {
  it("shows what arrives, and which feed is down", () => {
    const made = socketStub();
    render(<App />);
    expect(screen.getByText("Loading…")).toBeInTheDocument();
    push(made[0], picture());
    const bluesky = within(screen.getByRole("region", { name: "Bluesky posts" }));
    expect(bluesky.getByText("● receiving")).toBeInTheDocument();
    expect(bluesky.getByText("900")).toBeInTheDocument();            // the last whole minute, not the two seconds of this one
    expect(within(screen.getByRole("region", { name: "Wikipedia edits" })).getByText(/not receiving since/)).toBeInTheDocument();
    const stories = within(screen.getByRole("region", { name: "Stories in more than one source" }));
    expect(stories.getByText(/a made-up story/)).toBeInTheDocument();
    expect(stories.getByText("Headline: Comet Vey seen")).toBeInTheDocument();
    expect(stories.getByText(/Local model’s guess: a made-up note/)).toBeInTheDocument();
    expect(stories.queryByText(/made-up spike/)).not.toBeInTheDocument();
    expect(screen.getByText(/No forecast: not enough/)).toBeInTheDocument();
    expect(screen.getByText("3.2×")).toBeInTheDocument();
    expect(screen.queryByText(/Start the recorder/)).not.toBeInTheDocument();
  });

  it("says when nothing is being received, when the database cannot be read and when the server is gone", () => {
    const made = socketStub();
    render(<App />);
    const quiet = { delivering: false, last: null };
    push(made[0], picture({ sources: { bluesky: quiet, wikipedia: quiet, news: quiet, webhook: quiet } }));
    expect(screen.getByText(/Start the recorder/)).toBeInTheDocument();
    push(made[0], { problem: "cannot read the database: X" });
    expect(screen.getByText(/cannot read the database/)).toBeInTheDocument();
    act(() => made[0].onclose());
    expect(screen.getByText(/server is not answering/)).toBeInTheDocument();
  });

  it("replays a recorded moment, marked as a replay, and returns to live", async () => {
    const made = socketStub();
    answer(picture({ live: false, at: T - 300, forecasts: [], alerts: [] }));
    render(<App />);
    push(made[0], picture());
    const select = screen.getByRole("combobox", { name: "Recorded stretch" });
    expect(within(select).getAllByRole("option")).toHaveLength(2);       // a one-minute stretch is not offered
    await act(async () => { fireEvent.change(select, { target: { value: String(T - 3600) } }); });
    expect(fetch).toHaveBeenCalledWith(`/api/snapshot?at=${T}`);
    expect(screen.getByText(/Replay of what was recorded/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Forecast" })).not.toBeInTheDocument();
    expect(screen.getAllByText("● was receiving")).toHaveLength(3);
    expect(screen.getByText(/was not receiving since/)).toBeInTheDocument();
    push(made[0], picture({ trends: [] }));                              // live keeps arriving and must not take over
    expect(screen.getByText(/Replay of what was recorded/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back to live" }));
    expect(screen.getByText(/Live, updated/)).toBeInTheDocument();
  });
});

describe("playing", () => {
  it("steps a minute at a time and stops at the end of the stretch", () => {
    vi.useFakeTimers();
    const choose = vi.fn();
    const play = vi.fn();
    const props = { stretches: [[T, T + 600]], playing: true, choose, play, live: () => {} };
    const { rerender } = render(<Replay {...props} at={T} />);
    act(() => vi.advanceTimersByTime(STEP_MS));
    expect(choose).toHaveBeenCalledWith(T + 60);
    rerender(<Replay {...props} at={T + 600} />);
    act(() => vi.advanceTimersByTime(STEP_MS));
    expect(play).toHaveBeenCalledWith(false);
    expect(choose).toHaveBeenCalledTimes(1);
    vi.useRealTimers();
  });
});

describe("looking up a topic", () => {
  it("charts each source that mentions it", async () => {
    answer({ term: "comet", at: T, series: [[T - 60, "news", 1, 0], [T, "bluesky", 5, 0.2]], heard: {} });
    render(<Topics trends={[]} learning={[]} at={T} />);
    fireEvent.change(screen.getByRole("textbox", { name: "Topic" }), { target: { value: " Comet " } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Show" })); });
    expect(fetch).toHaveBeenCalledWith(`/api/topic?term=Comet&at=${T}`);
    expect(screen.getAllByRole("img").map((i) => i.getAttribute("aria-label"))).toEqual(["comet on bluesky, last hour", "comet on news, last hour"]);
  });
  it("says when nothing was saved about it", async () => {
    answer({ term: "nothing", at: T, series: [], heard: {} });
    render(<Topics trends={[]} learning={[]} at={T} />);
    fireEvent.change(screen.getByRole("textbox", { name: "Topic" }), { target: { value: "nothing" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Show" })); });
    expect(screen.getByText(/No saved mentions/)).toBeInTheDocument();
  });

  it("folds the other alerts about the same thing under one entry", () => {
    const made = socketStub();
    render(<App />);
    push(made[0], picture());
    expect(screen.getByText("1 more alert about the same thing")).toBeInTheDocument();
    expect(screen.getByText("another made-up spike")).toBeInTheDocument();
    expect(screen.getAllByRole("group")).toHaveLength(1);        // only where there is something folded
  });
});
