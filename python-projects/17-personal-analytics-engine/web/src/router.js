import { useEffect, useState } from "react";

// Screens live in the address after '#', so the back button and a bookmark work: #/insights/weekday:commits:Tue
export const SCREENS = ["overview", "insights", "ask", "forecast", "suggest", "export"];
export const TITLES = { overview: "Overview", insights: "Insights", ask: "Ask", forecast: "Forecast", suggest: "Suggestions",
  export: "Export" };

export function parseHash(hash) {
  const h = (hash || "").replace(/^#\/?/, "");
  const cut = h.indexOf("/");
  const screen = cut < 0 ? h : h.slice(0, cut);
  let arg = cut < 0 ? null : h.slice(cut + 1);
  try {
    arg = arg ? decodeURIComponent(arg) : null;
  } catch {
    arg = null;
  }
  return SCREENS.includes(screen) ? { screen, arg } : { screen: "overview", arg: null };
}

export function href(screen, arg) {
  return `#/${screen}${arg ? `/${encodeURIComponent(arg)}` : ""}`;
}

export function useRoute() {
  const [route, setRoute] = useState(() => parseHash(window.location.hash));
  useEffect(() => {
    const on = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}
