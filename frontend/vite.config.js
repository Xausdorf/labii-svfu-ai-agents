import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

export default defineConfig({
  plugins: [vue()],
  server: { proxy: { "/api": "http://127.0.0.1:8765" } },
  build: {
    outDir: "../teaching_assistant/static/dist",
    emptyOutDir: true,
    rolldownOptions: {
      input: {
        teacher: fileURLToPath(new URL("./index.html", import.meta.url)),
        submission: fileURLToPath(new URL("./submit/index.html", import.meta.url)),
      },
    },
  },
});
