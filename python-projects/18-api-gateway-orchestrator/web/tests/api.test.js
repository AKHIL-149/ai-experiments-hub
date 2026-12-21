import { ApiError, ask, clearCache, getState, resetAll, setDials, setService, setSource, splitLines } from "../src/api.js";

const enc = new TextEncoder();

function streamOf(chunks) {
  let i = 0;
  return { ok: true, status: 200, body: { getReader: () => ({ read: async () => (i < chunks.length ? { done: false, value: enc.encode(chunks[i++]) } : { done: true }) }) } };
}

describe("splitLines", () => {
  it("keeps the unfinished tail", () => {
    expect(splitLines("", 'a\nb\nc')).toEqual({ lines: ["a", "b"], rest: "c" });
    expect(splitLines("c", "d\n")).toEqual({ lines: ["cd"], rest: "" });
    expect(splitLines("", "\n\n")).toEqual({ lines: [], rest: "" });
    expect(splitLines("", "")).toEqual({ lines: [], rest: "" });
  });
});

describe("ask", () => {
  it("sends the question and hands over every event, even across chunk edges", async () => {
    const seen = [];
    globalThis.fetch = vi.fn().mockResolvedValue(streamOf(['{"type":"plan"}\n{"type":"ev', 'ent","step":"s1"}\n', '{"type":"result"}']));
    await ask("hi", true, (e) => seen.push(e), undefined);
    expect(seen).toEqual([{ type: "plan" }, { type: "event", step: "s1" }, { type: "result" }]);
    const [url, init] = fetch.mock.calls[0];
    expect(url).toBe("/api/ask");
    expect(JSON.parse(init.body)).toEqual({ question: "hi", fresh: true });
    expect(init.method).toBe("POST");
  });

  it("skips damaged lines and non-objects", async () => {
    const seen = [];
    globalThis.fetch = vi.fn().mockResolvedValue(streamOf(['not json\n5\n"x"\nnull\n{"type":"ok"}\n']));
    await ask("q", false, (e) => seen.push(e));
    expect(seen).toEqual([{ type: "ok" }]);
  });

  it("fresh is always a real boolean", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue(streamOf([]));
    await ask("q", undefined, () => {});
    expect(JSON.parse(fetch.mock.calls[0][1].body).fresh).toBe(false);
  });

  it("says plainly when the server is not there", async () => {
    globalThis.fetch = vi.fn().mockRejectedValue(new TypeError("fail"));
    await expect(ask("q", false, () => {})).rejects.toThrow(/Cannot reach the demo server/);
  });

  it("a stopped request ends quietly", async () => {
    globalThis.fetch = vi.fn().mockRejectedValue(Object.assign(new Error("x"), { name: "AbortError" }));
    await expect(ask("q", false, () => {})).resolves.toBeUndefined();
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: true, body: { getReader: () => ({ read: async () => { throw Object.assign(new Error("x"), { name: "AbortError" }); } }) } });
    await expect(ask("q", false, () => {})).resolves.toBeUndefined();
  });

  it("a broken connection mid-answer is an ApiError", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: true, body: { getReader: () => ({ read: async () => { throw new Error("reset"); } }) } });
    await expect(ask("q", false, () => {})).rejects.toBeInstanceOf(ApiError);
  });

  it("uses the server's words for an error status", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: false, status: 413, json: async () => ({ detail: "too large" }) });
    await expect(ask("q", false, () => {})).rejects.toThrow("too large");
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: false, status: 500, json: async () => { throw new Error("no"); } });
    await expect(ask("q", false, () => {})).rejects.toThrow("The server answered 500.");
  });
});

describe("the other calls", () => {
  it("get the state", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({ a: 1 }) });
    expect(await getState()).toEqual({ a: 1 });
    expect(fetch.mock.calls[0][0]).toBe("/api/state");
  });

  it("post what they are given, with the service name encoded", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    await setService("a/b", "error", { status: 503 });
    expect(fetch.mock.calls[0][0]).toBe("/api/services/a%2Fb");
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ mode: "error", status: 503 });
    await setDials({ cache: false });
    expect(fetch.mock.calls[1][0]).toBe("/api/dials");
    expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ cache: false });
    await clearCache();
    await resetAll();
    expect(fetch.mock.calls.map((c) => c[0]).slice(2)).toEqual(["/api/clear-cache", "/api/reset"]);
    expect(fetch.mock.calls[2][1].method).toBe("POST");
  });

  it("explain a refusal in the server's words and an unreadable one in ours", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: false, status: 422, json: async () => ({ detail: "Pick a mode." }) });
    await expect(setDials({})).rejects.toThrow("Pick a mode.");
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: false, status: 502, json: async () => { throw new Error("html"); } });
    await expect(getState()).rejects.toThrow("The server answered 502.");
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: false, status: 422, json: async () => ({ detail: [1] }) });
    await expect(getState()).rejects.toThrow("The server answered 422.");
    globalThis.fetch = vi.fn().mockRejectedValue(new TypeError("x"));
    await expect(getState()).rejects.toThrow(/Cannot reach/);
  });
});

describe("text split across chunks", () => {
  it("a multi-byte character cut in two is still read right", async () => {
    const bytes = enc.encode('{"type":"x","t":"é"}\n');
    const cut = bytes.indexOf(0xc3) + 1;                       // between the two bytes of é
    let i = 0;
    const parts = [bytes.slice(0, cut), bytes.slice(cut)];
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: true, body: { getReader: () => ({ read: async () => (i < 2 ? { done: false, value: parts[i++] } : { done: true }) }) } });
    const seen = [];
    await ask("q", false, (e) => seen.push(e));
    expect(seen).toEqual([{ type: "x", t: "é" }]);
  });
});

describe("setSource", () => {
  it("posts the chosen source to the service's own address, with the name encoded", async () => {
    globalThis.fetch = vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) });
    await setSource("a/b", "pretend");
    expect(fetch.mock.calls[0][0]).toBe("/api/services/a%2Fb/source");
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ source: "pretend" });
  });
});
