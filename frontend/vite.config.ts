import tailwind from "@tailwindcss/vite";
import vue from "@vitejs/plugin-vue";
import { resolve } from "node:path";
import { defineConfig } from "vite";

export default defineConfig({
  root: resolve(__dirname, "src/renderer"),
  plugins: [vue(), tailwind()],
  resolve: {
    alias: {
      "@": resolve(__dirname, "src/renderer"),
    },
  },
  server: {
    host: "127.0.0.1",
    port: 4173,
    // Reading and playback positions use localStorage, whose origin includes the port.
    // Fail on a busy port instead of opening a different, empty storage origin.
    strictPort: true,
    watch: {
      usePolling: true,
      interval: 150,
    },
  },
  build: {
    outDir: resolve(__dirname, "dist"),
    emptyOutDir: true,
  },
});
