/**
 * Типизированный HTTP-клиент для взаимодействия фронтенда TripPilot с FastAPI-бэкендом.
 * Предоставляет функции для работы с поездками, локациями, маршрутами OSRM,
 * GPS-трекингом, мультивалютными расходами и ИИ-штурманом Gemini.
 */
import {
  CalculateRouteResponse,
  ChatMessageItem,
  CurrencyCode,
  DayWeatherResponse,
  ExpenseItem,
  ExpensesSummary,
  HotelLinksResponse,
  InsertionCandidate,
  MorningBriefingResponse,
  Place,
  PlaceLayer,
  RouteSegmentGroup,
  SendBriefingResponse,
  TelegramConfigState,
  TelegramDetectChatResult,
  TransportMode,
  TripSettings,
  TripStatsReport,
  SupportedLocale,
  UserAccount,
} from "./types";
import { throwApiHttpError } from "./utils/apiError";


const API_BASE = import.meta.env.VITE_API_BASE_URL || "";

/**
 * Вспомогательная обертка над `fetch` с проверкой HTTP-статуса и разбором JSON.
 *
 * @param path Относительный путь эндпоинта API.
 * @param options Стандартные параметры `RequestInit`.
 * @returns Распарсенный JSON-ответ заданного типа `T`.
 */
async function requestJson<T>(path: string, options?: RequestInit): Promise<T> {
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

/** Получает список всех поездок. */
export async function fetchTrips(): Promise<TripSettings[]> {
  return requestJson<TripSettings[]>("/api/trips");
}

/** Создает новую поездку (`city` по умолчанию в v2 или `roadtrip`). */
export async function createNewTrip(payload: {
  name: string;
  slug?: string;
  trip_mode?: "city" | "roadtrip";
  map_provider?: "google" | "leaflet";
  base_city_name?: string | null;
  base_lat?: number | null;
  base_lng?: number | null;
  timezone?: string;
  base_currency?: CurrencyCode;
  start_date?: string;
  end_date?: string;
  google_saved_list_url?: string | null;
  creator_email?: string | null;
  member_emails?: string[];
  confirm_duplicate?: boolean;
}): Promise<TripSettings> {
  return requestJson<TripSettings>("/api/trips", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Редактирует параметры существующей поездки (`PATCH /api/trips/{tripSlug}`). */
export async function updateExistingTrip(
  tripSlug: string,
  payload: {
    name?: string;
    trip_mode?: "city" | "roadtrip";
    map_provider?: "google" | "leaflet";
    base_city_name?: string | null;
    base_lat?: number | null;
    base_lng?: number | null;
    timezone?: string;
    base_currency?: CurrencyCode;
    start_date?: string;
    end_date?: string;
    google_saved_list_url?: string | null;
  }
): Promise<TripSettings> {
  return requestJson<TripSettings>(`/api/trips/${tripSlug}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** Полностью удаляет поездку, её директорию данных и записи участников (`DELETE /api/trips/{tripSlug}`). */
export async function deleteExistingTrip(
  tripSlug: string
): Promise<{ status: string; slug: string }> {
  return requestJson<{ status: string; slug: string }>(
    `/api/trips/${tripSlug}`,
    { method: "DELETE" }
  );
}

/** Загружает KML-карту для неразрушающего Upsert. */
export async function importKmlFile(
  tripSlug: string,
  file: File,
  updatedBy: string
): Promise<{ created: number; updated: number; total_parsed: number }> {
  const form = new FormData();
  form.append("file", file);
  form.append("updated_by", updatedBy);
  const res = await fetch(`${API_BASE}/api/trips/${tripSlug}/import-kml`, {
    method: "POST",
    credentials: "include",
    body: form,
  });
  if (!res.ok) await throwApiHttpError(res);
  return res.json();
}

/** Получает все доступные слои/типы точек (PlaceLayer) поездки. */
export async function fetchPlaceLayers(tripSlug: string): Promise<PlaceLayer[]> {
  return requestJson<PlaceLayer[]>(`/api/trips/${tripSlug}/layers`);
}

/** Создает новый пользовательский слой точек (PlaceLayer) в БД поездки. */
export async function createPlaceLayer(
  tripSlug: string,
  payload: {
    title_ru: string;
    title_he?: string;
    slug?: string;
    icon_name?: string;
    color_hex?: string;
    default_duration_min?: number;
    default_transport_mode?: TransportMode;
  }
): Promise<PlaceLayer> {
  return requestJson<PlaceLayer>(`/api/trips/${tripSlug}/layers`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Получает все точки маршрута поездки. */
export async function fetchPlaces(tripSlug: string): Promise<Place[]> {
  return requestJson<Place[]>(`/api/trips/${tripSlug}/places`);
}

/** Создает новую точку (включая Unplanned точку с карты или точку трассы строго после `insert_after_place_id`). */
export async function createPlace(
  tripSlug: string,
  payload: Partial<Place> & {
    name: string;
    lat: number;
    lng: number;
    insert_after_place_id?: number | null;
    generate_ai_guide?: boolean;
  }
): Promise<Place> {
  return requestJson<Place>(`/api/trips/${tripSlug}/places`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Частично обновляет точку маршрута (чекбокс, статус, перенос, рейтинг, отзыв). */
export async function updatePlace(
  tripSlug: string,
  placeId: number,
  payload: Record<string, unknown>
): Promise<Place> {
  return requestJson<Place>(`/api/trips/${tripSlug}/places/${placeId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** Читает Markdown-гид локации `places/{slug}.md`. */
export async function fetchPlaceGuide(
  tripSlug: string,
  placeId: number
): Promise<{ place_id: number; slug: string; markdown_content: string }> {
  return requestJson(`/api/trips/${tripSlug}/places/${placeId}/guide`);
}

/** Сохраняет отредактированный вручную или дополненный из чата Markdown-гид локации. */
export async function savePlaceGuide(
  tripSlug: string,
  placeId: number,
  markdownContent: string,
  updatedBy: string,
  append: boolean = false
): Promise<{ markdown_content: string }> {
  return requestJson(`/api/trips/${tripSlug}/places/${placeId}/guide`, {
    method: "PUT",
    body: JSON.stringify({
      markdown_content: markdownContent,
      updated_by: updatedBy,
      append,
    }),
  });
}

/** Генерирует или дополняет гид локации через Gemini + Google Search Grounding. */
export async function generateAiPlaceGuide(
  tripSlug: string,
  placeId: number,
  mode: "generate" | "append",
  userName: string
): Promise<{ markdown_content: string; model_used?: string | null }> {
  return requestJson(`/api/trips/${tripSlug}/places/${placeId}/generate-guide`, {
    method: "POST",
    body: JSON.stringify({ mode, user_name: userName }),
  });
}

/** Загружает фотографию пользователя к точке маршрута. */
export async function uploadPlacePhoto(
  tripSlug: string,
  placeId: number,
  file: File,
  uploadedBy: string
): Promise<Place> {
  const form = new FormData();
  form.append("file", file);
  form.append("uploaded_by", uploadedBy);
  const res = await fetch(
    `${API_BASE}/api/trips/${tripSlug}/places/${placeId}/photos`,
    {
      method: "POST",
      body: form,
    }
  );
  if (!res.ok) await throwApiHttpError(res);
  return res.json();
}

/** Рассчитывает маршрут дня через OSRM и проверяет конфликты с закатом/закрытием. */
export async function calculateDayRoute(
  tripSlug: string,
  payload: {
    day_number: number;
    start_time?: string;
    start_lat?: number;
    start_lng?: number;
    preview_place_id?: number | null;
  }
): Promise<CalculateRouteResponse> {
  return requestJson<CalculateRouteResponse>(
    `/api/trips/${tripSlug}/calculate-route`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

/** Получает ссылки на отели вокруг финальной точки дня. */
export async function fetchEveningHotelLinks(
  tripSlug: string,
  dayNumber: number
): Promise<HotelLinksResponse> {
  return requestJson<HotelLinksResponse>(
    `/api/trips/${tripSlug}/hotel-links?day_number=${dayNumber}&adults=4`
  );
}

/** Отправляет GPS-пинг участника или ручную коррекцию на сервер. */
export async function sendGpsPing(
  tripSlug: string,
  payload: {
    user_name: string;
    lat: number;
    lng: number;
    accuracy_meters?: number;
    is_manual_override?: boolean;
  }
): Promise<Record<string, unknown>> {
  return requestJson(`/api/trips/${tripSlug}/gps-ping`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Получает текущую консенсусную геопозицию, буфер остановок и парковку. */
export async function fetchGpsState(tripSlug: string): Promise<{
  consensus: {
    user_name: string;
    lat: number;
    lng: number;
    accuracy_meters: number;
    is_manual_override: boolean;
  } | null;
  unconfirmed_stops: Array<{
    id: number;
    lat: number;
    lng: number;
    started_at: string;
    ended_at: string;
    duration_min: number;
    suggested_name: string | null;
    status: "pending" | "promoted_to_place" | "discarded";
    detected_by_user: string;
  }>;
  parking: Place | null;
}> {
  return requestJson(`/api/trips/${tripSlug}/gps-state`);
}

/** Превращает обнаруженную 4+ мин остановку в посещенную точку маршрута. */
export async function promoteUnconfirmedStop(
  tripSlug: string,
  stopId: number,
  payload: { name?: string; day_number?: number; user_name?: string }
): Promise<Place> {
  return requestJson(
    `/api/trips/${tripSlug}/unconfirmed-stops/${stopId}/promote`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

/** Отклоняет обнаруженную фоновую остановку. */
export async function discardUnconfirmedStop(
  tripSlug: string,
  stopId: number
): Promise<{ status: string }> {
  return requestJson(
    `/api/trips/${tripSlug}/unconfirmed-stops/${stopId}/discard`,
    {
      method: "POST",
    }
  );
}

/** Сохраняет пин парковки автомобиля («Где мы припарковались») с опциональным таймером паркомата. */
export async function saveParkingLocation(
  tripSlug: string,
  payload: {
    lat: number;
    lng: number;
    note?: string;
    user_name: string;
    duration_min?: number | null;
    paid_until?: string | null;
  }
): Promise<Place> {
  return requestJson<Place>(`/api/trips/${tripSlug}/parking`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Получает список категорий расходов. */
export async function fetchExpenseCategories(tripSlug: string): Promise<string[]> {
  return requestJson<string[]>(`/api/trips/${tripSlug}/expense-categories`);
}

/** Получает расходы и мультивалютную сводку бюджета. */
export async function fetchExpenses(
  tripSlug: string,
  placeId?: number
): Promise<ExpensesSummary> {
  const query = placeId ? `?place_id=${placeId}` : "";
  return requestJson<ExpensesSummary>(`/api/trips/${tripSlug}/expenses${query}`);
}

/** Создает новую запись о расходе. */
export async function createExpense(
  tripSlug: string,
  payload: {
    place_id?: number | null;
    day_number: number;
    title: string;
    category: string;
    amount_original: number;
    currency_original: CurrencyCode;
    created_by: string;
  }
): Promise<ExpenseItem> {
  return requestJson<ExpenseItem>(`/api/trips/${tripSlug}/expenses`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Получает историю чата с ИИ-штурманом Gemini с опциональным поиском по ключевым словам и дате. */
export async function fetchChatHistory(
  tripSlug: string,
  query?: string,
  date?: string
): Promise<ChatMessageItem[]> {
  const params = new URLSearchParams();
  if (query && query.trim()) params.set("q", query.trim());
  if (date && date.trim()) params.set("date", date.trim());
  const qs = params.toString();
  return requestJson<ChatMessageItem[]>(
    `/api/trips/${tripSlug}/chat${qs ? `?${qs}` : ""}`
  );
}

/** Отправляет вопрос в ИИ-штурман Gemini. */
export async function sendChatMessage(
  tripSlug: string,
  payload: {
    user_name: string;
    message: string;
    current_lat?: number;
    current_lng?: number;
    active_day?: number;
    use_google_search?: boolean;
  }
): Promise<{
  reply: string;
  model_used?: string | null;
  message: ChatMessageItem;
}> {
  return requestJson(`/api/trips/${tripSlug}/chat`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Удаляет конкретное сообщение из истории чата ИИ-штурмана. */
export async function deleteChatMessage(
  tripSlug: string,
  messageId: number
): Promise<{ status: string; id: number }> {
  return requestJson(`/api/trips/${tripSlug}/chat/${messageId}`, {
    method: "DELETE",
  });
}

/** Очищает текущую историю чата ИИ-штурмана в БД (архив chat_history.md сохраняется). */
export async function clearChatHistory(
  tripSlug: string
): Promise<{ status: string; deleted_count: number }> {
  return requestJson(`/api/trips/${tripSlug}/chat`, {
    method: "DELETE",
  });
}

/** Получает полный статистический отчет по поездке (или конкретному дню) для экспорта в MD/JSON. */
export async function fetchTripStatsReport(
  tripSlug: string,
  dayNumber?: number | null
): Promise<TripStatsReport> {
  const qs =
    dayNumber !== undefined && dayNumber !== null
      ? `?day_number=${dayNumber}`
      : "";
  return requestJson<TripStatsReport>(`/api/trips/${tripSlug}/stats-export${qs}`);
}

/** Удаляет точку маршрута из поездки и пересчитывает порядковые номера дня. */
export async function deletePlace(
  tripSlug: string,
  placeId: number,
  deletedBy: string = "Марина"
): Promise<{ status: string; id: number; name: string }> {
  const params = new URLSearchParams({ deleted_by: deletedBy });
  return requestJson(`/api/trips/${tripSlug}/places/${placeId}?${params}`, {
    method: "DELETE",
  });
}

/** Обновляет порядок точек дня после перетаскивания (Drag-and-Drop). */
export async function reorderDayPlaces(
  tripSlug: string,
  dayNumber: number,
  placeIds: number[],
  updatedBy: string = "Марина"
): Promise<Place[]> {
  return requestJson<Place[]>(`/api/trips/${tripSlug}/days/${dayNumber}/reorder`, {
    method: "PUT",
    body: JSON.stringify({ place_ids: placeIds, updated_by: updatedBy }),
  });
}

/** Автоматически распутывает возвратные петли и развороты на 180° в маршруте дня (2-opt / Or-opt). */
export async function unloopDayPlaces(
  tripSlug: string,
  dayNumber: number,
  updatedBy: string = "Марина"
): Promise<Place[]> {
  const params = new URLSearchParams({ updated_by: updatedBy });
  return requestJson<Place[]>(
    `/api/trips/${tripSlug}/days/${dayNumber}/unloop?${params}`,
    {
      method: "POST",
    }
  );
}

/** Запрашивает топ-3 лучших места для гео-вставки новой точки по всем дням маршрута. */
export async function suggestPlaceInsertions(
  tripSlug: string,
  lat: number,
  lng: number,
  topK: number = 3
): Promise<{ candidates: InsertionCandidate[] }> {
  return requestJson(`/api/trips/${tripSlug}/suggest-insertions`, {
    method: "POST",
    body: JSON.stringify({ lat, lng, top_k: topK }),
  });
}

/** Выполняет быстрое обратное геокодирование координат клика на карте через Nominatim. */
export async function reverseGeocodePoint(
  tripSlug: string,
  lat: number,
  lng: number
): Promise<{
  name: string;
  formatted_title?: string;
  place_type_label?: string;
  lat: number;
  lng: number;
  category?: string;
  type?: string;
  suggested_layer_category?: string;
  rating?: number | null;
  reviews_count?: number | null;
  price_level?: string | null;
  has_wc?: boolean;
  has_coffee?: boolean;
}> {
  return requestJson(
    `/api/trips/${tripSlug}/reverse-geocode?lat=${lat}&lng=${lng}`
  );
}

/** Запускает пакетное ИИ-обогащение точек маршрута (всего маршрута или конкретного дня). */
export async function enrichPlacesWithAI(
  tripSlug: string,
  payload: {
    day_number?: number | null;
    force_refresh?: boolean;
    user_name?: string;
  } = {}
): Promise<{
  status: string;
  day_number: number | null;
  processed_count: number;
  updated_count: number;
  model_used?: string | null;
  places: Place[];
}> {
  return requestJson(`/api/trips/${tripSlug}/enrich-places-ai`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Получает список групп участков маршрута (`RouteSegmentGroup`) для поездки или дня. */
export async function fetchRouteGroups(
  tripSlug: string,
  dayNumber?: number
): Promise<RouteSegmentGroup[]> {
  const qs = dayNumber !== undefined ? `?day_number=${dayNumber}` : "";
  return requestJson<RouteSegmentGroup[]>(
    `/api/trips/${tripSlug}/route-groups${qs}`
  );
}

/** Создает новую группу участков маршрута из выбранных `place_ids`. */
export async function createRouteGroup(
  tripSlug: string,
  payload: {
    day_number: number;
    title: string;
    color?: string;
    place_ids: number[];
    is_collapsed?: boolean;
    created_by?: string;
  }
): Promise<RouteSegmentGroup> {
  return requestJson<RouteSegmentGroup>(`/api/trips/${tripSlug}/route-groups`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Обновляет группу участков маршрута (название, цвет, сворачивание, добавление/удаление точки). */
export async function updateRouteGroup(
  tripSlug: string,
  groupId: number,
  payload: {
    title?: string;
    color?: string;
    place_ids?: number[];
    add_place_id?: number;
    remove_place_id?: number;
    is_collapsed?: boolean;
    updated_by?: string;
  }
): Promise<RouteSegmentGroup> {
  return requestJson<RouteSegmentGroup>(
    `/api/trips/${tripSlug}/route-groups/${groupId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

/** Разгруппировывает (удаляет) группу участков маршрута, сохраняя сами точки. */
export async function deleteRouteGroup(
  tripSlug: string,
  groupId: number,
  deletedBy: string = "Марина"
): Promise<{ status: string; id: number; title: string }> {
  const params = new URLSearchParams({ deleted_by: deletedBy });
  return requestJson(
    `/api/trips/${tripSlug}/route-groups/${groupId}?${params}`,
    {
      method: "DELETE",
    }
  );
}

/** Получает почасовой прогноз погоды Open-Meteo по точкам маршрута дня на час их ETA. */
export async function fetchDayWeather(
  tripSlug: string,
  dayNumber: number,
  startTime: string = "09:00",
  dateMode: "trip_date" | "today" = "trip_date"
): Promise<DayWeatherResponse> {
  const params = new URLSearchParams({
    start_time: startTime,
    date_mode: dateMode,
  });
  return requestJson<DayWeatherResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/weather?${params}`
  );
}

/** Получает полную сводку погоды и маршрута дня с готовым текстом для WhatsApp и Telegram. */
export async function fetchMorningBriefing(
  tripSlug: string,
  dayNumber: number,
  startTime: string = "09:00",
  dateMode: "trip_date" | "today" = "trip_date"
): Promise<MorningBriefingResponse> {
  const params = new URLSearchParams({
    start_time: startTime,
    date_mode: dateMode,
  });
  return requestJson<MorningBriefingResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/briefing?${params}`
  );
}

/** Отправляет сводку погоды и маршрута дня через Telegram Bot API / WhatsApp Webhook. */
export async function sendMorningBriefing(
  tripSlug: string,
  dayNumber: number,
  userName: string = "Марина",
  startTime: string = "09:00",
  dateMode: "trip_date" | "today" = "trip_date"
): Promise<SendBriefingResponse> {
  return requestJson<SendBriefingResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/send-briefing`,
    {
      method: "POST",
      body: JSON.stringify({
        user_name: userName,
        start_time: startTime,
        date_mode: dateMode,
      }),
    }
  );
}

/** Загружает текущие настройки Telegram-бота и времени утренней рассылки. */
export async function fetchTelegramConfig(
  tripSlug: string
): Promise<TelegramConfigState> {
  return requestJson<TelegramConfigState>(
    `/api/trips/${tripSlug}/telegram/config`
  );
}

/** Автоматически определяет Chat ID семейного чата через `getUpdates` Telegram Bot API. */
export async function detectTelegramChat(
  tripSlug: string,
  botToken: string
): Promise<TelegramDetectChatResult> {
  return requestJson<TelegramDetectChatResult>(
    `/api/trips/${tripSlug}/telegram/detect-chat`,
    {
      method: "POST",
      body: JSON.stringify({ bot_token: botToken }),
    }
  );
}

/** Сохраняет настройки Telegram-бота и отправляет тестовую сводку в семейный чат. */
export async function saveTelegramConfig(
  tripSlug: string,
  payload: {
    bot_token: string;
    chat_id: string;
    morning_briefing_time: string;
    evening_briefing_enabled?: boolean;
    evening_briefing_time?: string;
    day_number: number;
    date_mode?: "trip_date" | "today";
    send_test?: boolean;
    user_name?: string;
  }
): Promise<SendBriefingResponse> {
  return requestJson<SendBriefingResponse>(
    `/api/trips/${tripSlug}/telegram/config`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

/** Находит ближайшие по курсу движения проверенные точки с туалетом и кофе (`WC + Кофе`) в радиусе 5 км. */
export async function fetchPitstopsAlongRoute(
  tripSlug: string,
  params: {
    day_number?: number | null;
    lat?: number | null;
    lng?: number | null;
    radius_km?: number;
  }
): Promise<Place[]> {
  const qs = new URLSearchParams();
  if (params.day_number != null) qs.set("day_number", String(params.day_number));
  if (params.lat != null) qs.set("lat", String(params.lat));
  if (params.lng != null) qs.set("lng", String(params.lng));
  if (params.radius_km != null) qs.set("radius_km", String(params.radius_km));
  return requestJson<Place[]>(`/api/trips/${tripSlug}/pitstops?${qs}`);
}

/** Авторизует пользователя через Google ID Token или данные профиля (dev-режим на localhost). */
export async function loginWithGoogle(payload: {
  id_token?: string;
  google_sub?: string;
  email?: string;
  name?: string;
  picture_url?: string;
  active_trip_slug?: string;
  preferred_lang?: SupportedLocale;
  preferred_theme?: "light" | "dark";
}): Promise<UserAccount> {
  return requestJson<UserAccount>("/api/auth/google", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Получает текущий профиль авторизованного пользователя и его активную поездку (`active_trip_slug`). */
export async function fetchCurrentUser(userId?: number): Promise<UserAccount> {
  const qs = userId != null ? `?user_id=${userId}` : "";
  return requestJson<UserAccount>(`/api/auth/me${qs}`);
}

/** Сохраняет в БД пользователя единственную выбранную (активную) поездку (`active_trip_slug`) со звездочкой. */
export async function updateUserActiveTrip(payload: {
  active_trip_slug: string | null;
  preferred_lang?: SupportedLocale;
  preferred_theme?: "light" | "dark";
  user_id?: number;
  email?: string;
}): Promise<UserAccount> {
  return requestJson<UserAccount>("/api/auth/me/active-trip", {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** Выходит из аккаунта пользователя. */
export async function logoutUserAccount(): Promise<{ status: string }> {
  return requestJson<{ status: string }>("/api/auth/logout", {
    method: "POST",
  });
}


