import { useEffect, useState } from "react";

// Light and dark each have their own colours (validated for colour vision in step 6); 'auto' follows the system.
export const MODES = ["auto", "light", "dark"];
const KEY = "pa-theme";

export function resolve(mode, prefersDark) {
  return mode === "auto" ? (prefersDark ? "dark" : "light") : mode;
}

export function useTheme() {
  const [mode, setModeState] = useState(() => {
    const saved = window.localStorage.getItem(KEY);
    return MODES.includes(saved) ? saved : "auto";
  });
  const media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  const [prefersDark, setPrefersDark] = useState(() => Boolean(media && media.matches));
  useEffect(() => {
    if (!media) return undefined;
    const on = (e) => setPrefersDark(e.matches);
    media.addEventListener("change", on);
    return () => media.removeEventListener("change", on);
  }, [media]);
  const name = resolve(mode, prefersDark);
  useEffect(() => {
    document.documentElement.dataset.theme = name;
  }, [name]);
  const setMode = (m) => {
    if (!MODES.includes(m)) return;
    window.localStorage.setItem(KEY, m);
    setModeState(m);
  };
  return { mode, setMode, name };
}
