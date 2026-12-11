/**
 * Чистые функции контекстной фильтрации маркеров карты выбранного Дня N
 * с поддержкой мультикатегорийности (`place_categories`).
 *
 * Правило мультикатегорийности (Раздел 7.1 ТЗ):
 * Мультикатегорийная точка видна на карте, пока включен ХОТЯ БЫ ОДИН из принадлежащих ей слоев,
 * и получает основную категорию (`primaryCategory`) + индикатор второй категории (`secondaryCategory`).
 */
import { Place } from "../types";
import {
  BookingItem,
  CityMapLayerId,
  DayContextResponse,
  PlaceCategoryCode,
} from "../types/cityMode";

export interface ResolvedCityMapPin {
  key: string;
  placeId: number | null;
  bookingId: number | null;
  stopId: number | null;
  title: string;
  lat: number;
  lng: number;
  kind: "plan_stop" | "booking_anchor" | "active_option" | "muted" | "category";
  orderNumber?: number;
  primaryCategory: PlaceCategoryCode;
  secondaryCategory: PlaceCategoryCode | null;
  mutedBadge?: string;
  place?: Place;
}

export const DEFAULT_ENABLED_CITY_LAYERS: Record<CityMapLayerId, boolean> = {
  plan: true,
  active_options: true,
  muted: false,
  food_meal: false,
  food_snack: false,
  entertainment: false,
  shopping: false,
  transport: false,
  toilet: false,
  luggage: false,
  route_line: true,
};

const CATEGORY_LAYER_IDS: CityMapLayerId[] = [
  "food_meal",
  "food_snack",
  "entertainment",
  "shopping",
  "transport",
  "toilet",
  "luggage",
];

/**
 * Извлекает отсортированный список категорий места (первичная идет первой).
 *
 * @param place Объект места `Place`.
 * @returns Массив кодов категорий v2.
 */
export function extractPlaceCategories(place: Place | undefined): PlaceCategoryCode[] {
  if (!place) return ["sight"];
  if (place.categories && place.categories.length > 0) {
    const sorted = [...place.categories].sort(
      (a, b) => Number(b.is_primary) - Number(a.is_primary)
    );
    return sorted.map((c) => c.category as PlaceCategoryCode);
  }
  const fallbackMap: Record<string, PlaceCategoryCode> = {
    attraction: "sight",
    viewpoint: "viewpoint",
    entertainment: "entertainment",
    meal: "food_meal",
    food: "food_meal",
    snack: "food_snack",
    shopping: "shopping",
    hotel: "accommodation",
    accommodation: "accommodation",
    parking: "transport",
    logistics: "transport",
    waypoint: "road_pass",
  };
  return [fallbackMap[place.layer_category] || "sight"];
}

/**
 * Формирует дедуплицированный массив видимых пинов карты для выбранного Дня N
 * согласно состоянию чипсов-переключателей `enabledLayers`.
 *
 * @param context Ответ `DayContextResponse` выбранного дня.
 * @param enabledLayers Состояние тумблеров слоев карты.
 * @param placesById Индекс всех точек поездки по `id`.
 * @param bookingsById Индекс всех броней поездки по `id`.
 * @returns Упорядоченный список маркеров `ResolvedCityMapPin[]` для рендера адаптером карты.
 */
export function resolveVisibleCityMapPins(
  context: DayContextResponse | null,
  enabledLayers: Record<CityMapLayerId, boolean>,
  placesById: Record<number, Place>,
  bookingsById: Record<number, BookingItem> = {}
): ResolvedCityMapPin[] {
  if (!context) return [];
  const pins: ResolvedCityMapPin[] = [];
  const seenPlaceIds = new Set<number>();
  const seenBookingIds = new Set<number>();

  // 1. Слой «План дня» (пронумерованные остановки + якорные отели старта/финиша этого дня)
  if (enabledLayers.plan) {
    context.stops.forEach((st, idx) => {
      const pl = st.place_id ? placesById[st.place_id] : undefined;
      const cats = extractPlaceCategories(pl);
      if (st.place_id) seenPlaceIds.add(st.place_id);
      if (st.booking_id) seenBookingIds.add(st.booking_id);
      pins.push({
        key: `stop-${st.id}`,
        placeId: st.place_id,
        bookingId: st.booking_id,
        stopId: st.id,
        title: st.title,
        lat: st.lat,
        lng: st.lng,
        kind: "plan_stop",
        orderNumber: idx + 1,
        primaryCategory: cats[0] || "sight",
        secondaryCategory: cats[1] || null,
        place: pl,
      });
    });

    const anchorIds = [context.day.start_booking_id, context.day.end_booking_id].filter(
      (id): id is number => id !== null && !seenBookingIds.has(id)
    );
    Array.from(new Set(anchorIds)).forEach((bid) => {
      const bk = bookingsById[bid];
      if (bk && bk.lat !== null && bk.lng !== null) {
        seenBookingIds.add(bid);
        pins.push({
          key: `booking-${bid}`,
          placeId: null,
          bookingId: bid,
          stopId: null,
          title: bk.title,
          lat: bk.lat,
          lng: bk.lng,
          kind: "booking_anchor",
          primaryCategory:
            bk.booking_type === "accommodation" ? "accommodation" : "transport",
          secondaryCategory: null,
        });
      }
    });
  }

  // Собираем индекс мест из категорийных слоев и active_options для проверки мультикатегорийности
  const candidateMap = new Map<number, Place>();
  Object.values(placesById).forEach((pl) => {
    if (seenPlaceIds.has(pl.id) || pl.is_deleted) return;
    const cats = extractPlaceCategories(pl);
    if (cats.includes("accommodation") && (enabledLayers.plan || enabledLayers.active_options)) {
      candidateMap.set(pl.id, pl);
    }
  });
  if (enabledLayers.active_options) {
    (context.active_options || []).forEach((pl) => {
      if (!seenPlaceIds.has(pl.id)) candidateMap.set(pl.id, pl);
    });
  }

  CATEGORY_LAYER_IDS.forEach((layerId) => {
    if (!enabledLayers[layerId]) return;
    const directList = context.category_layers?.[layerId] || [];
    directList.forEach((pl) => {
      if (!seenPlaceIds.has(pl.id)) candidateMap.set(pl.id, pl);
    });
    // Также проверяем точки из общего индекса placesById, имеющие данную категорию (например entertainment)
    Object.values(placesById).forEach((pl) => {
      if (seenPlaceIds.has(pl.id)) return;
      if (pl.visit_status === "visited" || pl.status === "visited") return;
      const cats = extractPlaceCategories(pl);
      if (cats.includes(layerId as PlaceCategoryCode)) {
        candidateMap.set(pl.id, pl);
      }
    });
  });

  const activeOptIds = new Set((context.active_options || []).map((p) => p.id));
  const mutedIds = new Set((context.muted_places || []).map((m) => m.place.id));

  candidateMap.forEach((pl) => {
    // Если точка закрыта/посещена (в mutedIds) и не включен её специальный слой, а только active_options — она уже отфильтрована бэкендом;
    // если включен категорийный тумблер (например food_snack), мультикатегорийная точка показывается, пока включен хотя бы один её слой!
    if (mutedIds.has(pl.id) && !CATEGORY_LAYER_IDS.some((lid) => enabledLayers[lid] && extractPlaceCategories(pl).includes(lid as PlaceCategoryCode))) {
      return;
    }
    const cats = extractPlaceCategories(pl);
    seenPlaceIds.add(pl.id);
    pins.push({
      key: `opt-${pl.id}`,
      placeId: pl.id,
      bookingId: null,
      stopId: null,
      title: pl.name,
      lat: pl.lat,
      lng: pl.lng,
      kind: activeOptIds.has(pl.id) && enabledLayers.active_options ? "active_option" : "category",
      primaryCategory: cats[0] || "sight",
      secondaryCategory: cats[1] || null,
      place: pl,
    });
  });

  // 3. Приглушенный серый слой «Неактуальные / Закрытые» (выкл. по умолчанию)
  if (enabledLayers.muted) {
    (context.muted_places || []).forEach((entry) => {
      if (seenPlaceIds.has(entry.place.id)) return;
      const cats = extractPlaceCategories(entry.place);
      seenPlaceIds.add(entry.place.id);
      pins.push({
        key: `muted-${entry.place.id}`,
        placeId: entry.place.id,
        bookingId: null,
        stopId: null,
        title: entry.place.name,
        lat: entry.place.lat,
        lng: entry.place.lng,
        kind: "muted",
        primaryCategory: cats[0] || "sight",
        secondaryCategory: cats[1] || null,
        mutedBadge: entry.badge,
        place: entry.place,
      });
    });
  }

  return pins;
}
