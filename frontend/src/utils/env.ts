/**
 * Утилиты определения окружения запуска фронтенда TripPilot.
 */

/**
 * Проверяет, запущено ли приложение локально в режиме разработки (`localhost` / `127.0.0.1` / `DEV`).
 * Используется для отображения диагностического бейджа `model_used` (сработавшей ИИ-модели)
 * только при локальном запуске.
 *
 * @returns `true`, если приложение открыто локально или в Vite DEV-режиме.
 */
export function isLocalDev(): boolean {
  const host =
    typeof window !== "undefined" && window.location
      ? window.location.hostname
      : "";
  return (
    host === "localhost" ||
    host === "127.0.0.1" ||
    Boolean(import.meta.env && import.meta.env.DEV)
  );
}
