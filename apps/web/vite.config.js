import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const backend = "http://127.0.0.1:" + (process.env.QNA_AGENT_PORT || "28766");
const ingest = "http://127.0.0.1:" + (process.env.QNA_INGEST_PORT || "8766");
const proxy = { "/api/assistant": backend, "/api/knowledge": ingest };

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: { proxy, watch: { ignored: ["**/src-tauri/**"] } },
  preview: { proxy },
});
