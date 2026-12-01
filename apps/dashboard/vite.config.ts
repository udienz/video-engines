import { defineConfig } from "vite";

// In development the API runs beside Vite; "/api" is stripped, as the ingress does.
export default defineConfig({
  server: {
    host: "127.0.0.1",
    proxy: {
      "/api": { target: "http://127.0.0.1:8000", rewrite: (path) => path.replace(/^\/api/, "") },
    },
  },
});
