import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

const CSP_POLICY = [
  "default-src 'self'",
  "script-src 'self'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data: blob: https://*.googleusercontent.com https://tr.rbxcdn.com https://thumbnails.roblox.com https://bloxfruitsvalues.com https://*.supabase.co",
  "connect-src 'self' https://*.supabase.co wss://*.supabase.co https://api.country.is http://127.0.0.1:*",
  "font-src 'self' data:",
  "object-src 'none'",
  "base-uri 'self'",
  "form-action 'self'",
].join("; ");

function buildOnlyCspPlugin(): Plugin {
  return {
    name: "bfv-build-only-csp",
    transformIndexHtml(html, ctx) {
      if (ctx?.server) return html;
      const meta = `    <meta http-equiv="Content-Security-Policy" content="${CSP_POLICY}" />`;
      return html.replace("<head>\n", `<head>\n${meta}\n`);
    },
  };
}

export default defineConfig({
  plugins: [react(), buildOnlyCspPlugin()],
  base: "./",
  build: {
    sourcemap: false,
    minify: "esbuild",
    rollupOptions: {
      output: {
        manualChunks: {
          "vendor-react": ["react", "react-dom"],
          "vendor-supabase": ["@supabase/supabase-js"],
        },
      },
    },
  },
});
