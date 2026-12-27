import { existsSync, readFileSync, watchFile } from "node:fs";
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

const backend = "http://127.0.0.1:" + (process.env.QNA_AGENT_PORT || "28766");
const ingest = "http://127.0.0.1:" + (process.env.QNA_INGEST_PORT || "8766");
const speech = "http://127.0.0.1:" + (process.env.QNA_SPEECH_PORT || "8767");
const proxy = {
  "/api/assistant": backend,
  "/api/knowledge": ingest,
  "/api/speech": { target: speech, ws: true },
};

// 证书由 scripts/start-tls.sh 申请和续期。没有证书时用 HTTP。
const { QNA_TLS_CERT: cert, QNA_TLS_KEY: key } = process.env;
const https = cert && key && existsSync(cert) && existsSync(key) ? { cert, key } : undefined;

const reloadCertificate = {
  name: "reload-certificate",
  configurePreviewServer(server) {
    if (!https) return;
    watchFile(cert, { interval: 60_000, persistent: false }, () => {
      try {
        server.httpServer.setSecureContext({ cert: readFileSync(cert), key: readFileSync(key) });
        console.log("已换上新证书");
      } catch (error) {
        console.error("ERROR: 新证书无法使用，继续用旧证书：" + error.message);
      }
    });
  },
};

export default defineConfig({
  plugins: [react(), tailwindcss(), reloadCertificate],
  server: { proxy, watch: { ignored: ["**/src-tauri/**"] } },
  preview: { proxy, https },
});
