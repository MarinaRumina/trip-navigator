/**
 * Контроллер стабильного зума карты (`useMapZoomLock`) — устраняет скачки масштаба v1.0.
 *
 * Строгие правила Раздела 7.2 ТЗ:
 * 1. `fitBounds` вызывается ТОЛЬКО при переключении вкладки дня (`dayKey`)
 *    или по явному нажатию кнопки «Показать весь день» (`fitBoundsTrigger`).
 * 2. Клик по пину на карте (`source === 'pin'`) открывает карточку БЕЗ изменения уровня зума и БЕЗ `fitBounds`.
 * 3. Клик по карточке в списке (`source === 'list'`) делает плавный `panTo`,
 *    а зум поднимается до уличного (`15`) ТОЛЬКО если текущий зум был мелким обзорным (`< 14`).
 */

export type FocusSelectionSource = "pin" | "list";

export interface CameraControlDriver {
  getZoom: () => number;
  panTo: (lat: number, lng: number) => void;
  panAndZoomTo: (lat: number, lng: number, targetZoom: number) => void;
  fitBounds: (points: [number, number][]) => void;
}

/**
 * Применяет правило камеры при выборе точки пользователем (с карты или из списка).
 *
 * @param driver Абстракция камеры активного адаптера (`Google Maps` или `Leaflet`).
 * @param lat Широта выбранной точки.
 * @param lng Долгота выбранной точки.
 * @param source Источник выбора: `'pin'` (клик по маркеру) или `'list'` (клик по элементу списка).
 */
export function applyStableFocusCameraRule(
  driver: CameraControlDriver,
  lat: number,
  lng: number,
  source: FocusSelectionSource
): void {
  // Клик по пину на карте: масштаб и положение камеры остаются неподвижными!
  if (source === "pin") {
    return;
  }

  // Клик по карточке в списке: мягкий panTo; зум увеличиваем до 15 ТОЛЬКО если был обзорным (< 14)
  const currentZoom = driver.getZoom();
  if (currentZoom < 14) {
    driver.panAndZoomTo(lat, lng, 15);
  } else {
    driver.panTo(lat, lng);
  }
}

/**
 * Определяет, разрешено ли вызвать `fitBounds` в текущем цикле рендера.
 * Возвращает `true` строго при смене `dayKey` или инкременте явной кнопки `fitTrigger`.
 *
 * @param prevState Предыдущие запомненные ключи `{ dayKey, fitTrigger }`.
 * @param nextDayKey Текущий ключ активного дня (`{tripSlug}:{dayNumber}`).
 * @param nextFitTrigger Счетчик нажатий кнопки «Показать весь день».
 * @param pointsCount Число точек для вписывания в экран.
 * @returns `true`, если необходимо выполнить однократный `fitBounds`.
 */
export function shouldTriggerExplicitFitBounds(
  prevState: { dayKey: string | null; fitTrigger: number },
  nextDayKey: string,
  nextFitTrigger: number,
  pointsCount: number
): boolean {
  if (pointsCount === 0) {
    return false;
  }
  if (nextFitTrigger > prevState.fitTrigger) {
    return true;
  }
  if (prevState.dayKey !== nextDayKey) {
    return true;
  }
  return false;
}
