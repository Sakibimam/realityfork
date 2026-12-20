import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  // VITE_BASE lets the same static build deploy under a sub path, e.g.
  // GitHub Pages project pages at /realityfork/ (VITE_BASE=/realityfork/).
  base: process.env.VITE_BASE || "/",
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.VITE_PROXY_TARGET || `http://127.0.0.1:${process.env.REALITYFORK_API_PORT || "8789"}`,
        changeOrigin: true,
      },
    },
  },
});
