import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vitest/config";

// In dev, /api is proxied to the local stack (Caddy on 127.0.0.1:8080).
// The API only accepts state-changing requests whose Origin equals SIMAI_PUBLIC_URL,
// so the proxy presents that origin. Browsers cannot forge Origin; this only
// affects the local development proxy.
const API_TARGET = process.env.SIMAI_DEV_API_TARGET ?? "http://localhost:8080";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  resolve: { alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) } },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: API_TARGET,
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on("proxyReq", (req) => {
            if (req.getHeader("origin")) req.setHeader("origin", API_TARGET);
          });
        },
      },
    },
  },
  build: { sourcemap: false, target: "es2023" },
  test: { environment: "jsdom", include: ["src/**/*.test.ts?(x)"] },
});
