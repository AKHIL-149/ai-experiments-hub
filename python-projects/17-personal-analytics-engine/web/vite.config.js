import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `python -m src.cli serve` serves web/dist at "/", the API under /api and plotly.js at /vendor (all from this computer).
// `npm run dev` serves the source with hot reload on :5173 and forwards /api and /vendor to that server on :8017.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false },
  server: { host: "127.0.0.1", port: 5173, proxy: { "/api": "http://127.0.0.1:8017", "/vendor": "http://127.0.0.1:8017" } },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./tests/setup.js"],
    css: false,
    restoreMocks: true,
  },
});
