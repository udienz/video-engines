import tailwindcss from "@tailwindcss/vite";
import { defineConfig } from "vite";

export const alias = { "@": new URL("./src", import.meta.url).pathname };

// In development the API runs beside Vite; "/api" is stripped, as the ingress does.
export default defineConfig({
  plugins: [tailwindcss()],
  resolve: { alias },
  // The content security policy only allows files from this origin, so no asset becomes a data: URL.
  build: {
    assetsInlineLimit: 0,
    rolldownOptions: {
      // "use client" in the component libraries means nothing to a client-only build.
      onLog(level, log, handler) {
        if (log.code !== "MODULE_LEVEL_DIRECTIVE") handler(level, log);
      },
    },
  },
  server: {
    host: "127.0.0.1",
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", rewrite: (path) => path.replace(/^\/api/, "") },
    },
  },
});
