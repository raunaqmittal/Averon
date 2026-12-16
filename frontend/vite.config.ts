import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      // Proxy API calls to the FastAPI backend in development
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
      // The health checks live outside /api. Without these, /ready is answered by
      // Vite itself and the app thinks a stopped backend is ready.
      "/demo": { target: "http://localhost:8000", changeOrigin: true },
      "/ready": { target: "http://localhost:8000", changeOrigin: true },
      "/health": { target: "http://localhost:8000", changeOrigin: true },
    },
  },
  build: {
    outDir: "dist",
  },
});
