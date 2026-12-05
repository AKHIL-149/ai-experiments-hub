// The one way the app talks to the server: GET requests to /api on the same origin. Nothing else is ever fetched.

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

export function url(path, params = {}) {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  }
  const s = q.toString();
  return s ? `${path}?${s}` : path;
}

export async function get(path, params = {}, { signal } = {}) {
  let res;
  try {
    res = await fetch(url(path, params), { headers: { Accept: "application/json" }, signal });
  } catch (e) {
    if (e && e.name === "AbortError") throw e;
    throw new ApiError("cannot reach the server: is `python -m src.cli serve` running?", 0);
  }
  let body = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  if (!res.ok) throw new ApiError((body && body.error) || `the server answered ${res.status}`, res.status);
  return body;
}
