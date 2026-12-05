import { ApiError, get, url } from "../src/api.js";
import { fail, mockFetch } from "./helpers.js";

test("parameters are encoded and empty ones left out", () => {
  expect(url("/api/report", { period: "range:2026-03-01..2026-03-31", today: "", x: null })).toBe(
    "/api/report?period=range%3A2026-03-01..2026-03-31");
  expect(url("/api/ask", { q: "a & b?" })).toBe("/api/ask?q=a+%26+b%3F");
  expect(url("/api/overview")).toBe("/api/overview");
});

test("an answer is returned, and an error carries the server's own words", async () => {
  mockFetch({ "/api/x": { a: 1 }, "/api/bad": fail(400, "cannot read the period 'x'") });
  expect(await get("/api/x")).toEqual({ a: 1 });
  await expect(get("/api/bad")).rejects.toThrow("cannot read the period 'x'");
  await expect(get("/api/bad")).rejects.toMatchObject({ status: 400 });
});

test("a server that cannot be reached is said plainly", async () => {
  mockFetch({ "/api/x": new TypeError("Failed to fetch") });
  await expect(get("/api/x")).rejects.toThrow("cannot reach the server");
});

test("an error answer that is not JSON still says the status", async () => {
  globalThis.fetch = vi.fn(async () => ({ ok: false, status: 503, json: async () => { throw new SyntaxError("x"); } }));
  await expect(get("/api/x")).rejects.toThrow("the server answered 503");
});

test("a cancelled request stays cancelled", async () => {
  const abort = new DOMException("aborted", "AbortError");
  mockFetch({ "/api/x": abort });
  await expect(get("/api/x")).rejects.toBe(abort);
  expect(new ApiError("m", 1).status).toBe(1);
});
