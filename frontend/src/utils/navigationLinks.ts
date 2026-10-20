/**
 * Набор чистых вспомогательных функций для генерации навигационных Deep Links
 * (Waze, Google Maps, Mapy.cz), очистки Markdown для голосового синтеза TTS
 * и вычисления расстояния между GPS-координатами.
 */

export interface NavigationDeepLinks {
  waze: string;
  googleDriving: string;
  googleWalking: string;
  mapyCz: string;
}

/**
 * Генерирует прямые ссылки 1-клик навигации (Waze, Google Maps, Mapy.cz) по координатам.
 *
 * @param lat Географическая широта точки назначения.
 * @param lng Географическая долгота точки назначения.
 * @returns Объект со ссылками для Waze, Google Maps (авто и пешком) и Mapy.cz (тропы).
 */
export function buildNavigationLinks(lat: number, lng: number): NavigationDeepLinks {
  return {
    waze: `https://waze.com/ul?ll=${lat},${lng}&navigate=yes`,
    googleDriving: `https://www.google.com/maps/dir/?api=1&destination=${lat},${lng}&travelmode=driving`,
    googleWalking: `https://www.google.com/maps/dir/?api=1&destination=${lat},${lng}&travelmode=walking`,
    mapyCz: `https://mapy.cz/zakladni?x=${lng}&y=${lat}&z=16`,
  };
}

/**
 * Очищает Markdown-разметку до чистого текста для естественного чтения через Web Speech API (TTS).
 * Удаляет символы заголовков `#`, жирного/курсивного текста `**`, ссылок `[text](url)` и списков.
 *
 * @param markdown Исходная строка в формате Markdown.
 * @returns Чистый текст без служебных символов Markdown.
 */
export function stripMarkdownForSpeech(markdown: string): string {
  if (!markdown) return "";
  return markdown
    .replace(/```[\s\S]*?```/g, "")
    .replace(/`([^`]+)`/g, "$1")
    .replace(/!\[[^\]]*\]\([^)]*\)/g, "")
    .replace(/\[([^\]]+)\]\([^)]*\)/g, "$1")
    .replace(/^#{1,6}\s+/gm, "")
    .replace(/[*_~]{1,3}/g, "")
    .replace(/^\s*[-*+]\s+/gm, "")
    .replace(/\n{2,}/g, ". ")
    .replace(/\s+/g, " ")
    .trim();
}

/**
 * Вычисляет расстояние в метрах между двумя координатами по формуле гаверсинуса.
 * Используется для фильтрации режима «Рядом со мной» и троттлинга GPS (> 100 метров).
 *
 * @param lat1 Широта первой точки.
 * @param lng1 Долгота первой точки.
 * @param lat2 Широта второй точки.
 * @param lng2 Долгота второй точки.
 * @returns Расстояние между точками в метрах.
 */
export function calculateDistanceMeters(
  lat1: number,
  lng1: number,
  lat2: number,
  lng2: number
): number {
  const toRad = (deg: number) => (deg * Math.PI) / 180;
  const r = 6371000;
  const dLat = toRad(lat2 - lat1);
  const dLng = toRad(lng2 - lng1);
  const a =
    Math.sin(dLat / 2) ** 2 +
    Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLng / 2) ** 2;
  return 2 * r * Math.asin(Math.sqrt(a));
}
