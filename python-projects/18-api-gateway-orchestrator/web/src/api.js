// Everything the page asks of the server. One place, so the tests can replace `fetch`.

export class ApiError extends Error {}

const UNREACHABLE = "Cannot reach the demo server. Is it running?";

async function json(path, options) {
  let res;
  try {
    res = await fetch(path, options);
  } catch {
    throw new ApiError(UNREACHABLE);
  }
  let body = null;
  try {
    body = await res.json();
  } catch {
    /* not JSON */
  }
  if (!res.ok) {
    throw new ApiError(body && typeof body.detail === "string" ? body.detail : `The server answered ${res.status}.`);
  }
  return body;
}

const post = (path, data) =>
  json(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(data ?? {}) });

export const getState = () => json("/api/state");
export const setService = (name, mode, extra = {}) => post(`/api/services/${encodeURIComponent(name)}`, { mode, ...extra });
export const setSource = (name, source) => post(`/api/services/${encodeURIComponent(name)}/source`, { source });
export const setDials = (dials) => post("/api/dials", dials);
export const clearCache = () => post("/api/clear-cache");
export const resetAll = () => post("/api/reset");

// Splits streamed text into complete lines, keeping the unfinished tail for the next chunk.
export function splitLines(buffer, chunk) {
  const parts = (buffer + chunk).split("\n");
  const rest = parts.pop();
  return { lines: parts.filter((l) => l.trim() !== ""), rest };
}

// Asks a question; calls onEvent for every happening as it arrives. Resolves when the stream ends.
export async function ask(question, fresh, onEvent, signal) {
  let res;
  try {
    res = await fetch("/api/ask", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ question, fresh: !!fresh }),
      signal,
    });
  } catch (e) {
    if (e && e.name === "AbortError") return;
    throw new ApiError(UNREACHABLE);
  }
  if (!res.ok) {
    let detail = `The server answered ${res.status}.`;
    try {
      const b = await res.json();
      if (typeof b.detail === "string") detail = b.detail;
    } catch {
      /* ignore */
    }
    throw new ApiError(detail);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let rest = "";
  const handle = (line) => {
    let event;
    try {
      event = JSON.parse(line);
    } catch {
      return;                                  // a damaged line is skipped, not fatal
    }
    if (event && typeof event === "object") onEvent(event);
  };
  for (;;) {
    let r;
    try {
      r = await reader.read();
    } catch (e) {
      if (e && e.name === "AbortError") return;
      throw new ApiError("The connection broke while answering.");
    }
    if (r.done) break;
    const out = splitLines(rest, decoder.decode(r.value, { stream: true }));
    rest = out.rest;
    out.lines.forEach(handle);
  }
  rest += decoder.decode();
  if (rest.trim()) handle(rest);
}
