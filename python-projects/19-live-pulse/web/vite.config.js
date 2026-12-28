import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `python -m src web` serves web/dist and the API on :8020. `npm run dev` serves the source on :5173 and forwards to it.
export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", emptyOutDir: true, sourcemap: false },
  server: { host: "127.0.0.1", port: 5173, proxy: { "/api": "http://127.0.0.1:8020", "/ws": { target: "ws://127.0.0.1:8020", ws: true, changeOrigin: true } } },
  test: { environment: "jsdom", globals: true, setupFiles: ["./tests/setup.js"], css: false, restoreMocks: true },
});
