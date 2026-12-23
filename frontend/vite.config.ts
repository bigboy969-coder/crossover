import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In development, the browser calls /api/... on the Vite server (port 5173),
// and Vite forwards those calls to the FastAPI backend on port 8000.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    host: true, // also reachable from a phone on the same Wi-Fi
    proxy: {
      "/api": "http://127.0.0.1:8000",
    },
  },
});
