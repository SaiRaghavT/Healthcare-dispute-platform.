import { defineConfig, loadEnv, type Plugin } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { shouldAttachA02DevToken } from "./devProxyAuth";

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "");
  const backendTarget = env.VITE_BACKEND_TARGET || "http://127.0.0.1:8000";
  const a02DevProxyToken = env.A02_DEV_PROXY_TOKEN?.trim();

  const a02DevProxyWarning: Plugin = {
    name: "a02-dev-proxy-token-warning",
    configureServer(server) {
      if (!a02DevProxyToken) {
        server.config.logger.warn(
          "A02_DEV_PROXY_TOKEN is not set; local A02 execution requests will not include a bearer token."
        );
      }
    },
  };

  return {
    plugins: [react(), tailwindcss(), a02DevProxyWarning],
    server: {
      port: 5173,
      proxy: {
        "/api": {
          target: backendTarget,
          changeOrigin: true,
          configure: (proxy) => {
            proxy.on("proxyReq", (proxyRequest, request) => {
              if (
                a02DevProxyToken &&
                shouldAttachA02DevToken(request.method, request.url)
              ) {
                proxyRequest.setHeader(
                  "Authorization",
                  `Bearer ${a02DevProxyToken}`
                );
              }
            });
          },
        },
        "/health": {
          target: backendTarget,
          changeOrigin: true,
        },
      },
    },
  };
});
