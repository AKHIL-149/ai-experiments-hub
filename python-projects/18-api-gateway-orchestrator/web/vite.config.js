import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `python -m src.webapp` serves web/dist at "/" and the API under /api (all from this computer).
// `npm run dev` serves the source with hot reload on :5173 and forwards /api to that server on :8018.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false },
  server: { host: "127.0.0.1", port: 5173, proxy: { "/api": "http://127.0.0.1:8018" } },
  test: { environment: "jsdom", globals: true, setupFiles: ["./tests/setup.js"], css: false, restoreMocks: true },
});
