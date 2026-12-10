/**
 * Расчет смещения камеры карты с учетом перекрытия правой (LTR) или левой (RTL) панелью описания `PlaceDetailSheet`.
 *
 * Проблема:
 * Когда открыта панель `PlaceDetailSheet` (`fixed inset-y-0 end-0 w-full max-w-lg`, ширина `512px`),
 * она перекрывает правую часть контейнера карты (`end-0`). Если просто вызвать `map.panTo({ lat, lng })`,
 * выбранная точка оказывается в геометрическом центре всего контейнера карты и прячется прямо ПОД открытой панелью!
 *
 * Решение (Web Mercator pixel offset):
 * Чтобы выбранная точка `(lat, lng)` оказалась ровно в центре **видимого (незакрытого) поля карты**:
 * - В LTR (`dir="ltr"`, панель перекрывает `overlayPx` справа): видимая часть карты смещена влево на `-overlayPx / 2`,
 *   значит геометрический центр камеры нужно сдвинуть вправо (на восток) на `+overlayPx / 2` пикселей (`panBy(+overlayPx / 2, 0)`).
 * - В RTL (`dir="rtl"`, `end-0` — панель перекрывает `overlayPx` слева): видимая часть карты смещена вправо на `+overlayPx / 2`,
 *   значит геометрический центр камеры нужно сдвинуть влево (на запад) на `-overlayPx / 2` пикселей (`panBy(-overlayPx / 2, 0)`).
 * - На узких мобильных экранах, где панель занимает почти всю ширину карты (`overlayPx >= mapWidth - 64`),
 *   горизонтальный сдвиг отключается (`0`), чтобы не уводить камеру в пустоту при закрытии шторки.
 */

export const PLACE_DETAIL_SHEET_MAX_WIDTH_PX = 512; // Tailwind max-w-lg = 32rem = 512px
const MIN_UNCOVERED_MAP_WIDTH_PX = 80;
const TILE_SIZE_PX = 256;

export interface VisibleMapOffsetInput {
  isDetailSheetOpen: boolean;
  mapContainerWidthPx: number;
  viewportWidthPx: number;
  isRtl?: boolean;
  detailSheetMaxWidthPx?: number;
}

/**
 * Вычисляет горизонтальное смещение центра камеры `cameraShiftX` в пикселях экрана,
 * на которое нужно сдвинуть центр карты (`panBy(cameraShiftX, 0)` после `panTo`),
 * чтобы точка встала ровно посередине видимого (не перекрытого панелью) участка карты.
 */
export function computeVisibleMapCameraShiftPx(
  input: VisibleMapOffsetInput
): number {
  if (!input.isDetailSheetOpen) return 0;

  const mapW = Math.max(0, input.mapContainerWidthPx || 0);
  const vpW = Math.max(0, input.viewportWidthPx || mapW);
  if (mapW <= 0 || vpW <= 0) return 0;

  const sheetWidth = Math.min(
    input.detailSheetMaxWidthPx ?? PLACE_DETAIL_SHEET_MAX_WIDTH_PX,
    vpW
  );

  // Поскольку контейнер карты в Split-View прижат к тому же краю `end-0`, что и `PlaceDetailSheet`,
  // ширина перекрытия карты равна min(sheetWidth, mapW).
  const overlapPx = Math.min(sheetWidth, mapW);
  const uncoveredWidthPx = mapW - overlapPx;

  // Если на смартфоне карточка закрыла карту целиком (осталось < 80px), оставляем обычный центр (0)
  if (uncoveredWidthPx < MIN_UNCOVERED_MAP_WIDTH_PX) {
    return 0;
  }

  // Центр открытого окна карты находится на X_vis = uncoveredWidthPx / 2 (в LTR),
  // тогда как геометрический центр контейнера карты X_full = mapW / 2.
  // Разница X_full - X_vis = overlapPx / 2 -> камеру нужно сместить на +overlapPx / 2 в LTR и -overlapPx / 2 в RTL.
  const magnitude = Math.round(overlapPx / 2);
  return input.isRtl ? -magnitude : magnitude;
}

/**
 * Переводит географические координаты `(lat, lng)` со сдвигом центра камеры на `(shiftXPx, shiftYPx)` пикселей
 * на заданном уровне зума `zoom` (проекция Web Mercator, размер тайла `256px`).
 *
 * Позволяет выполнить плавный единый `panTo` / `flyTo` сразу в смещенную точку без рывка из двух анимаций!
 */
export function offsetLatLngByPixels(
  lat: number,
  lng: number,
  shiftXPx: number,
  shiftYPx: number,
  zoom: number
): [number, number] {
  if (!shiftXPx && !shiftYPx) {
    return [lat, lng];
  }
  const safeZoom = Number.isFinite(zoom) ? Math.max(1, Math.min(22, zoom)) : 15;
  const worldSizePx = TILE_SIZE_PX * Math.pow(2, safeZoom);

  // Долгота линейна по пикселям X в проекции Web Mercator
  const nextLng = lng + (shiftXPx / worldSizePx) * 360;

  // Широта по оси Y в проекции Web Mercator
  const clampedLat = Math.max(-85.05112878, Math.min(85.05112878, lat));
  const sinLat = Math.sin((clampedLat * Math.PI) / 180);
  const worldY =
    (0.5 - Math.log((1 + sinLat) / (1 - sinLat)) / (4 * Math.PI)) * worldSizePx;
  const targetWorldY = Math.max(0, Math.min(worldSizePx, worldY + shiftYPx));
  const n = Math.PI - (2 * Math.PI * targetWorldY) / worldSizePx;
  const nextLat = (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));

  return [nextLat, nextLng];
}
