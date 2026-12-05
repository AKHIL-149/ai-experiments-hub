import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach, beforeEach, vi } from "vitest";

// A stand-in for plotly.js (the real one is served by the Python server): records what each chart was drawn with.
beforeEach(() => {
  window.Plotly = { react: vi.fn(), purge: vi.fn() };
  window.localStorage.clear();
  window.location.hash = "";
  window.matchMedia = vi.fn().mockReturnValue({ matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() });
});
afterEach(() => cleanup());
