import { useEffect, useState } from "react";
import { get } from "./api.js";

// Fetch path with params whenever either changes; a newer request wins over an older one still on its way.
export function useApi(path, params = {}) {
  const key = path === null ? null : JSON.stringify([path, params]);
  const [state, setState] = useState({ data: null, error: null, loading: path !== null });
  useEffect(() => {
    if (key === null) return undefined;
    const [p, q] = JSON.parse(key);
    const ctrl = new AbortController();
    setState((s) => ({ data: s.data, error: null, loading: true }));
    get(p, q, { signal: ctrl.signal }).then(
      (data) => setState({ data, error: null, loading: false }),
      (error) => {
        if (error && error.name === "AbortError") return;
        setState({ data: null, error, loading: false });
      },
    );
    return () => ctrl.abort();
  }, [key]);
  return state;
}
