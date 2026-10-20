import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

/**
 * Конфигурация сборщика Vite и тестового раннера Vitest.
 * Настраивает проксирование `/api` и `/uploads` на FastAPI бэкенд (порт 8000)
 * и среду `jsdom` для модульного и интеграционного тестирования React-компонентов.
 */
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
      "/uploads": {
        target: "http://localhost:8000",
        changeOrigin: true,
      },
    },
  },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: "./src/setupTests.ts",
    include: ["src/__tests__/**/*.test.{ts,tsx}"],
  },
});
