/**
 * Набор чистых вспомогательных функций для генерации навигационных Deep Links
 * (Waze, Google Maps, Mapy.cz), очистки Markdown для голосового синтеза TTS
 * и вычисления расстояния между GPS-координатами.
 */

import { Place, RouteStopETA, TransportMode } from "../types";

export interface NavCoord {
  lat: number;
  lng: number;
}

export interface BuildNavigationLinksOptions {
  /** Промежуточные точки трассы (слоя `waypoint`) перед целевой точкой. */
  waypoints?: NavCoord[];
  /** Режим достижения точки (`driving` | `walking` | `pass_through`). */
  transportMode?: TransportMode;
  /** Координаты предыдущей точки маршрута (для пешего перехода). */
  origin?: NavCoord | null;
  /** Координаты привязанной парковки (если целевая точка — пешеходный замок/объект). */
  parkingCoords?: NavCoord | null;
}

export interface NavigationDeepLinks {
  waze: string;
  googleDriving: string;
  googleWalking: string;
  mapyCz: string;
  walkingFromParkingUrl?: string | null;
  isWalkingPrimary?: boolean;
}

/**
 * Генерирует прямые ссылки 1-клик навигации (Waze, Google Maps, Mapy.cz) по координатам
 * с поддержкой транзитных точек трассы (`waypoints`), пешеходного режима (`travelmode=walking`)
 * и привязанной парковки (`parkingCoords` -> авто до парковки + пешком от парковки до замка).
 *
 * @param lat Географическая широта точки назначения.
 * @param lng Географическая долгота точки назначения.
 * @param options Дополнительные параметры маршрута (транзитные точки, режим движения, парковка).
 * @returns Объект со ссылками для Waze, Google Maps (авто и пешком) и Mapy.cz (тропы).
 */
export function buildNavigationLinks(
  lat: number,
  lng: number,
  options?: BuildNavigationLinksOptions
): NavigationDeepLinks {
  const driveDestLat = options?.parkingCoords ? options.parkingCoords.lat : lat;
  const driveDestLng = options?.parkingCoords ? options.parkingCoords.lng : lng;

  const waypointsParam =
    options?.waypoints && options.waypoints.length > 0
      ? `&waypoints=${options.waypoints
          .map((wp) => `${wp.lat},${wp.lng}`)
          .join("|")}`
      : "";

  const walkOrigin = options?.parkingCoords || options?.origin || null;
  const originParam = walkOrigin
    ? `&origin=${walkOrigin.lat},${walkOrigin.lng}`
    : "";
  const driveOriginParam =
    options?.origin && !options?.parkingCoords
      ? `&origin=${options.origin.lat},${options.origin.lng}`
      : "";

  const isWalking = options?.transportMode === "walking";
  const walkingUrl = `https://www.google.com/maps/dir/?api=1${originParam}&destination=${lat},${lng}&travelmode=walking`;

  return {
    waze: `https://waze.com/ul?ll=${driveDestLat},${driveDestLng}&navigate=yes`,
    googleDriving: `https://www.google.com/maps/dir/?api=1${driveOriginParam}&destination=${driveDestLat},${driveDestLng}&travelmode=driving${waypointsParam}`,
    googleWalking: walkingUrl,
    mapyCz: isWalking
      ? `https://mapy.cz/turisticka?x=${lng}&y=${lat}&z=17`
      : `https://mapy.cz/zakladni?x=${lng}&y=${lat}&z=16`,
    walkingFromParkingUrl: options?.parkingCoords ? walkingUrl : null,
    isWalkingPrimary: isWalking,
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

export interface RouteSegmentStats {
  pointCount: number;
  driveMin: number;
  distanceKm: number;
  formattedSummary: string;
}

/**
 * Рассчитывает суммарное время в пути и километраж выбранного участка маршрута или группы точек
 * от первой до последней точки участка (например: `3 т. • 1 ч 12 м • 64 км`).
 *
 * @param orderedPlaces Упорядоченный список точек участка маршрута.
 * @param routeStops Список рассчитанных сегментов дня из OSRM.
 * @returns Суммарная статистика участка (`RouteSegmentStats`).
 */
export function computeRouteSegmentStats(
  orderedPlaces: Place[],
  routeStops: RouteStopETA[] = []
): RouteSegmentStats {
  const count = orderedPlaces.length;
  if (count < 2) {
    return {
      pointCount: count,
      driveMin: 0,
      distanceKm: 0,
      formattedSummary: `${count} т. • 0 м • 0 км`,
    };
  }

  const firstPlace = orderedPlaces[0];
  const lastPlace = orderedPlaces[count - 1];
  const startIdx = routeStops.findIndex((s) => s.place_id === firstPlace.id);
  const endIdx = routeStops.findIndex((s) => s.place_id === lastPlace.id);

  let totalMin = 0;
  let totalKm = 0;

  if (startIdx !== -1 && endIdx !== -1 && endIdx > startIdx) {
    for (let i = startIdx + 1; i <= endIdx; i++) {
      totalMin += routeStops[i].drive_from_prev_min || 0;
      totalKm += routeStops[i].distance_from_prev_km || 0;
    }
  } else {
    const stopMap = new Map<number, RouteStopETA>();
    for (const s of routeStops) stopMap.set(s.place_id, s);

    for (let j = 1; j < orderedPlaces.length; j++) {
      const prev = orderedPlaces[j - 1];
      const curr = orderedPlaces[j];
      const eta = stopMap.get(curr.id);
      if (eta && eta.prev_place_id === prev.id) {
        totalMin += eta.drive_from_prev_min || 0;
        totalKm += eta.distance_from_prev_km || 0;
      } else {
        const rawM = calculateDistanceMeters(
          prev.lat,
          prev.lng,
          curr.lat,
          curr.lng
        );
        if (rawM > 1) {
          const km = Number(((rawM / 1000) * 1.28).toFixed(2));
          const min = Math.max(1, Math.round((km / 50) * 60));
          totalMin += min;
          totalKm += km;
        }
      }
    }
  }

  const roundedKm = Number(totalKm.toFixed(1));
  const timeStr =
    totalMin >= 60
      ? `${Math.floor(totalMin / 60)} ч ${totalMin % 60} м`
      : `${totalMin} м`;

  return {
    pointCount: count,
    driveMin: totalMin,
    distanceKm: roundedKm,
    formattedSummary: `${count} т. • ${timeStr} • ${roundedKm} км`,
  };
}

