/**
 * Модульный REST API клиент для городского режима TripPilot 2.0 (`trip_mode === 'city'`).
 * Покрывает публичный конфиг карт, дни поездки, контекст слоев Дня N, остановки,
 * попарные переходы `route_legs`, живую навигацию, `Autocomplete` с `session_token`,
 * принудительное ИИ-обогащение и радар «Свободный час».
 */
import { Place, TripSettings } from "../types";
import {
  AutocompleteSuggestion,
  CityLegViaPoint,
  CityPresetItem,
  CityTransportMode,
  CityTripDaySummary,
  DayContextResponse,
  MapProviderId,
  NativeMapPoiDetails,
  NearbyOpenItem,
  PublicClientConfig,
} from "../types/cityMode";
import { throwApiHttpError } from "../utils/apiError";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";

async function requestCityJson<T>(path: string, options?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    credentials: "include",
    headers: {
      "Content-Type": "application/json",
      ...(options?.headers || {}),
    },
    ...options,
  });
  if (!res.ok) {
    await throwApiHttpError(res);
  }
  return res.json() as Promise<T>;
}

/** Загружает безопасный публичный конфиг карт и OAuth с бэкенда (`GET /api/public-config`). */
export async function fetchPublicClientConfig(): Promise<PublicClientConfig> {
  return requestCityJson<PublicClientConfig>("/api/public-config");
}

/** Обновляет настройки поездки (`map_provider`, `trip_mode`, `base_city_name` и др.). */
export async function patchTripSettingsV2(
  tripSlug: string,
  payload: Partial<{
    map_provider: MapProviderId;
    trip_mode: "city" | "roadtrip";
    base_city_name: string | null;
    timezone: string;
    google_saved_list_url: string | null;
  }>
): Promise<TripSettings> {
  return requestCityJson<TripSettings>(`/api/trips/${tripSlug}/settings`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** Ищет координаты и timezone базового города без расхода платных квот (`GET /api/trips/city-presets`). */
export async function fetchCityPresets(query: string): Promise<CityPresetItem[]> {
  const qs = query.trim() ? `?q=${encodeURIComponent(query.trim())}` : "";
  return requestCityJson<CityPresetItem[]>(`/api/trips/city-presets${qs}`);
}

/** Явно рассчитывает точный маршрут и высоты дня (или одного сегмента `legId`) через Google Routes / Elevation API. */
export async function calculateExactCityDayRoute(
  tripSlug: string,
  dayNumber: number,
  legId?: number
): Promise<DayContextResponse> {
  const qs = legId !== undefined ? `?leg_id=${legId}` : "";
  return requestCityJson<DayContextResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/calculate-exact-route${qs}`,
    { method: "POST" }
  );
}

/** Переносит остановку из `dayNumber` в другой день `targetDayNumber` в черновом режиме за 0 вызовов Google. */
export async function moveCityStopToDay(
  tripSlug: string,
  dayNumber: number,
  stopId: number,
  targetDayNumber: number
): Promise<DayContextResponse> {
  return requestCityJson<DayContextResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/stops/${stopId}/move-to-day`,
    {
      method: "POST",
      body: JSON.stringify({ target_day_number: targetDayNumber }),
    }
  );
}

/** Дублирует остановку в том же дне (`position='after'` — сразу ниже `order_index + 1`, `'end'` — в конец перед вечерним отелем) за `0` вызовов Google. */
export async function duplicateCityDayStop(
  tripSlug: string,
  dayNumber: number,
  stopId: number,
  position: "after" | "end" = "after"
): Promise<DayContextResponse> {
  return requestCityJson<DayContextResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/stops/${stopId}/duplicate?position=${position}`,
    { method: "POST" }
  );
}

/** Загружает мягко удаленные пользователем места (`is_deleted === true`) для раздела «Удаленные (N) -> Восстановить». */
export async function fetchDeletedCityPlaces(
  tripSlug: string
): Promise<Place[]> {
  const all = await requestCityJson<Place[]>(
    `/api/trips/${tripSlug}/places?include_deleted=true`
  );
  return (all || []).filter((p) => Boolean(p.is_deleted));
}

/** Запускает локальную черновую автогруппировку нераспределенных опций по дням поездки (`0` вызовов API). */
export async function runDraftAutoGroupingByDays(
  tripSlug: string,
  activeDayNumber: number
): Promise<{
  assigned_count: number;
  days_updated: number[];
  context: DayContextResponse | null;
}> {
  return requestCityJson(
    `/api/trips/${tripSlug}/days/auto-group-draft?active_day_number=${activeDayNumber}`,
    { method: "POST" }
  );
}

/** Загружает календарь всех дней поездки (`GET /api/trips/{slug}/days`). */
export async function fetchCityTripDays(tripSlug: string): Promise<CityTripDaySummary[]> {
  return requestCityJson<CityTripDaySummary[]>(`/api/trips/${tripSlug}/days`);
}

/** Загружает единый сводный контекст слоев и таймлайна выбранного Дня N. */
export async function fetchCityDayContext(
  tripSlug: string,
  dayNumber: number
): Promise<DayContextResponse> {
  return requestCityJson<DayContextResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/context`
  );
}

/** Обновляет опциональное время старта дня (`day_start_time` может быть `null` для свободного графика), буфер выезда или заголовок. */
export async function patchCityDayMeta(
  tripSlug: string,
  dayNumber: number,
  payload: {
    day_start_time?: string | null;
    title?: string | null;
    departure_buffer_min?: number;
  }
): Promise<DayContextResponse> {
  return requestCityJson<DayContextResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

/** Добавляет место из пула опций или бронь в план дня (`POST /days/{day}/stops`). */
export async function addStopToCityDay(
  tripSlug: string,
  dayNumber: number,
  payload: {
    place_id?: number;
    booking_id?: number;
    order_index?: number;
    stop_role?: "anchor_start" | "checkin_hotel" | "visit" | "meal" | "anchor_end";
    planned_duration_min?: number | null;
    fixed_time_slot?: string | null;
  }
): Promise<DayContextResponse> {
  return requestCityJson<DayContextResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/stops`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

/** Меняет порядок остановок дня после Drag-and-Drop (`PUT /days/{day}/stops/reorder`). */
export async function reorderCityDayStops(
  tripSlug: string,
  dayNumber: number,
  stopIds: number[]
): Promise<DayContextResponse> {
  return requestCityJson<DayContextResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/stops/reorder`,
    {
      method: "PUT",
      body: JSON.stringify({ stop_ids: stopIds }),
    }
  );
}

/** Обновляет опциональную длительность (`null` — без часов), `fixed_time_slot` или `visit_status` конкретной остановки дня. */
export async function patchCityDayStop(
  tripSlug: string,
  dayNumber: number,
  stopId: number,
  payload: {
    planned_duration_min?: number | null;
    fixed_time_slot?: string | null;
    visit_status?: "unvisited" | "visited" | "skipped";
  }
): Promise<DayContextResponse> {
  return requestCityJson<DayContextResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/stops/${stopId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

/** Удаляет остановку из плана дня обратно в пул опций. */
export async function deleteCityDayStop(
  tripSlug: string,
  dayNumber: number,
  stopId: number
): Promise<DayContextResponse> {
  return requestCityJson<DayContextResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/stops/${stopId}`,
    { method: "DELETE" }
  );
}

/** Переключает вид транспорта (`walk` | `transit` | `taxi`) или `via`-точки на переходе `RouteLeg`. */
export async function patchCityRouteLeg(
  tripSlug: string,
  legId: number,
  payload: {
    transport_mode?: CityTransportMode;
    via_points?: CityLegViaPoint[];
    last_departure_time?: string;
  }
): Promise<DayContextResponse> {
  return requestCityJson<DayContextResponse>(
    `/api/trips/${tripSlug}/legs/${legId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

/** Запрашивает Deep Link живой навигации Google Maps от текущего GPS смартфона через `via`-точки сегмента. */
export async function fetchLegLiveNavigationLink(
  tripSlug: string,
  legId: number,
  currentCoords?: { lat: number; lng: number } | null
): Promise<{ navigation_url: string; transport_mode: string; via_count: number }> {
  const params = new URLSearchParams();
  if (currentCoords) {
    params.set("current_lat", String(currentCoords.lat));
    params.set("current_lng", String(currentCoords.lng));
  }
  const qs = params.toString() ? `?${params.toString()}` : "";
  return requestCityJson(`/api/trips/${tripSlug}/legs/${legId}/navigation-link${qs}`);
}

/** Живой поиск `Places Autocomplete` с единым `session_token` на всю сессию ввода. */
export async function fetchPlacesAutocomplete(
  tripSlug: string,
  query: string,
  sessionToken: string,
  lang = "ru"
): Promise<AutocompleteSuggestion[]> {
  const params = new URLSearchParams({
    q: query,
    session_token: sessionToken,
    lang,
  });
  const res = await requestCityJson<{ suggestions: AutocompleteSuggestion[] }>(
    `/api/trips/${tripSlug}/places/autocomplete?${params.toString()}`
  );
  return res.suggestions || [];
}

/** Получает детали нативного POI по клику на подложке Google Maps (`Quota Guard` + 30-дневный кэш). */
export async function fetchGoogleNativePoiDetails(
  tripSlug: string,
  googlePlaceId: string,
  coords?: { lat: number; lng: number } | null,
  lang = "ru"
): Promise<NativeMapPoiDetails> {
  const params = new URLSearchParams({
    google_place_id: googlePlaceId,
    lang,
  });
  if (coords) {
    params.set("lat", String(coords.lat));
    params.set("lng", String(coords.lng));
  }
  return requestCityJson<NativeMapPoiDetails>(
    `/api/trips/${tripSlug}/places/google-details?${params.toString()}`
  );
}

/** Бесплатный резервный фоллбэк деталей POI через OpenStreetMap (Overpass 30 м + Nominatim с кэшем в SQLite). */
export async function fetchOsmPoiFallbackDetails(
  tripSlug: string,
  coords: { lat: number; lng: number },
  googlePlaceId?: string | null,
  lang = "ru"
): Promise<NativeMapPoiDetails> {
  const params = new URLSearchParams({
    lat: String(coords.lat),
    lng: String(coords.lng),
    lang,
  });
  if (googlePlaceId && googlePlaceId.trim()) {
    params.set("google_place_id", googlePlaceId.trim());
  }
  return requestCityJson<NativeMapPoiDetails>(
    `/api/trips/${tripSlug}/places/osm-fallback?${params.toString()}`
  );
}

/** Создает новую точку в поездке (из Autocomplete, нативного POI или клика на карте `source='map_pin'`). */
export async function createCityPlace(
  tripSlug: string,
  payload: {
    name: string;
    lat: number;
    lng: number;
    google_place_id?: string | null;
    address?: string | null;
    official_website?: string | null;
    google_maps_url?: string | null;
    rating?: number | null;
    logistics?: Record<string, unknown> | null;
    categories?: string[];
    primary_category?: string;
    user_notes?: string | null;
    source?: string;
    is_active_in_route?: boolean;
    day_number?: number;
  }
): Promise<Place> {
  return requestCityJson<Place>(`/api/trips/${tripSlug}/places`, {
    method: "POST",
    body: JSON.stringify({
      day_number: 0,
      is_active_in_route: false,
      ...payload,
    }),
  });
}

/** Обновляет мультикатегории, `user_notes`, `logistics` (с авто-блокировкой замков) или `unlock_fields`. */
export async function patchCityPlace(
  tripSlug: string,
  placeId: number,
  payload: Record<string, unknown>
): Promise<Place> {
  return requestCityJson<Place>(`/api/trips/${tripSlug}/places/${placeId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** Принудительное ИИ-обогащение (`POST /places/{id}/enrich`) для абсолютно любой точки, включая `via` и транспорт. */
export async function forceEnrichCityPlace(
  tripSlug: string,
  placeId: number,
  payload: {
    enrich_logistics: boolean;
    enrich_practical_tips: boolean;
    enrich_story: boolean;
    promote_via_to_place?: boolean;
  }
): Promise<Place> {
  return requestCityJson<Place>(
    `/api/trips/${tripSlug}/places/${placeId}/enrich`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

/** Вызывает радар «Свободный час / Что открыто рядом сейчас» (`GET /nearby-now`). */
export async function fetchNearbyOpenNow(
  tripSlug: string,
  lat: number,
  lng: number,
  maxWalkMin = 15,
  atDatetime?: string
): Promise<NearbyOpenItem[]> {
  const params = new URLSearchParams({
    lat: String(lat),
    lng: String(lng),
    max_walk_min: String(maxWalkMin),
  });
  if (atDatetime) params.set("at_datetime", atDatetime);
  const res = await requestCityJson<{ items: NearbyOpenItem[] }>(
    `/api/trips/${tripSlug}/nearby-now?${params.toString()}`
  );
  return res.items || [];
}
