/**
 * Строгие TypeScript-интерфейсы сущностей приложения TripPilot.
 * Синхронизированы со схемами Pydantic v2 (`backend/app/schemas.py`) и таблицами SQLite.
 */

export type LayerCategory =
  | "attraction"
  | "viewpoint"
  | "parking"
  | "waypoint"
  | "snack"
  | "meal"
  | "hotel"
  | "entertainment"
  | "shopping"
  | "logistics"
  | "main"
  | "optional"
  | "food"
  | (string & {});

export type TransportMode =
  | "driving"
  | "walking"
  | "pass_through"
  | "transit"
  | "cycling";

export type PlaceStatus = "planned" | "visited" | "skipped" | "postponed";

export type CurrencyCode = "EUR" | "USD" | "ILS";

export type ParticipantName =
  | "Марина"
  | "Дима"
  | "Вика"
  | "Светлана"
  | (string & {});

export type SupportedLocale = "ru" | "he";

/** Профиль авторизованного пользователя TripPilot (Google OAuth) с единственной активной поездкой. */
export interface UserAccount {
  id: number;
  google_sub: string;
  email: string;
  name: string;
  picture_url?: string | null;
  active_trip_slug?: string | null;
  preferred_lang: SupportedLocale;
  preferred_theme: "light" | "dark";
  is_approved?: boolean;
  has_google_sync_token?: boolean;
  created_at?: string;
}

/** Динамический слой / тип точек маршрута (системный или созданный пользователем). */
export interface PlaceLayer {
  id: number;
  slug: string;
  title_ru: string;
  title_he: string;
  icon_name: string;
  color_hex: string;
  default_duration_min: number;
  default_transport_mode: TransportMode;
  is_system: boolean;
}

/** Внешняя ссылка на ресурс точки маршрута. */
export interface ExternalLink {
  title: string;
  url: string;
}

/** Настройки поездки и курсы валют. */
export interface TripSettings {
  id: number;
  name: string;
  slug: string;
  trip_mode?: "city" | "roadtrip";
  map_provider?: "google" | "leaflet";
  base_city_name?: string | null;
  base_lat?: number | null;
  base_lng?: number | null;
  timezone?: string;
  base_currency: CurrencyCode;
  start_date: string;
  end_date: string;
  fx_rates: Record<string, number>;
  google_saved_list_url?: string | null;
  last_list_sync_at?: string | null;
  last_booking_sync_at?: string | null;
}

/** Элемент мультикатегории места (TripPilot 2.0). */
export interface PlaceCategoryBadge {
  category: string;
  is_primary: boolean;
}

/** Окно работы локации внутри дня (поддерживает перерыв на сиесту). */
export interface PlaceTimeInterval {
  open_time: string;
  close_time: string;
}

/** Изолированный блок расписания и логистики места (TripPilot 2.0). */
export interface PlaceLogisticsData {
  weekly_hours?: Record<string, PlaceTimeInterval[]>;
  closed_weekdays?: string[];
  last_entry_offset_min?: number;
  seasonal_or_gated?: boolean;
  access_restrictions?: string[];
  adult_ticket_price?: string | null;
  official_ticket_url?: string | null;
  reservation_required?: boolean;
}

/** Точка маршрута или локация на карте. */
export interface Place {
  id: number;
  slug: string;
  google_place_id?: string | null;
  name: string;
  local_name?: string | null;
  address?: string | null;
  lat: number;
  lng: number;
  environment?: "indoor" | "outdoor" | "mixed";
  elevation_m?: number | null;
  day_number: number | null;
  sort_order: number;
  layer_category: LayerCategory;
  categories?: PlaceCategoryBadge[];
  is_optional?: boolean;
  branch_group?: string | null;
  branch_option?: number | null;
  transport_mode?: TransportMode;
  linked_place_id?: number | null;
  status: PlaceStatus;
  visit_status?: "unvisited" | "visited" | "skipped";
  is_active_in_route: boolean;
  is_unplanned: boolean;
  is_deleted?: boolean;
  skip_reason: string | null;
  postponed_from_day: number | null;
  postponed_to_day: number | null;
  open_time: string | null;
  close_time: string | null;
  requires_daylight: boolean;
  planned_duration_min: number;
  official_website?: string | null;
  google_maps_url?: string | null;
  photo_url?: string | null;
  external_links: ExternalLink[];
  user_notes?: string | null;
  logistics?: PlaceLogisticsData;
  locked_fields?: string[];
  ai_practical_tips?: string | null;
  ai_story?: string | null;
  verification_source?: string;
  ai_verified_at?: string | null;
  source?: string;
  arrived_at: string | null;
  departed_at: string | null;
  actual_duration_min: number | null;
  rating: number | null;
  reviews_count?: number | null;
  price_level?: string | null;
  has_wc?: boolean;
  has_coffee?: boolean;
  metadata_verified_at?: string | null;
  user_review: string | null;
  photos: string[];
  force_keep_despite_conflict: boolean;
  created_by: string;
  updated_by: string;
  updated_at: string;
}

/** Расчетный тайминг остановки в цепочке маршрута OSRM. */
export interface RouteStopETA {
  place_id: number;
  name: string;
  lat: number;
  lng: number;
  eta: string;
  etd: string;
  planned_duration_min: number;
  effective_duration_min?: number;
  drive_from_prev_min: number;
  distance_from_prev_km: number;
  transport_mode?: TransportMode;
  elevation_gain_m?: number;
  slope_warning?: string | null;
  return_to_car_min?: number;
  return_to_car_km?: number;
  return_to_car_warning?: string | null;
  prev_place_id?: number | null;
  prev_place_name?: string | null;
  leg_coords?: [number, number][];
  sunset_time: string;
  close_time: string | null;
  requires_daylight: boolean;
  has_conflict: boolean;
  conflict_type: "closing" | "sunset" | "airport_deadline" | null;
  conflict_reason: string | null;
  recommended_postpone_day: number | null;
  recommended_postpone_detour_km: number | null;
}

/** Полный ответ расчета маршрута дня через OSRM. */
export interface CalculateRouteResponse {
  day_number: number;
  date_str: string;
  sunset_time: string;
  total_drive_min: number;
  total_distance_km: number;
  detour_delta_min: number;
  detour_delta_km: number;
  geometry_coords: [number, number][];
  stops: RouteStopETA[];
  warnings?: string[];
}

/** Обнаруженная фоновая остановка (Stay-Point >= 4 мин). */
export interface UnconfirmedStop {
  id: number;
  lat: number;
  lng: number;
  started_at: string;
  ended_at: string;
  duration_min: number;
  suggested_name: string | null;
  status: "pending" | "promoted_to_place" | "discarded";
  detected_by_user: string;
}

/** Консенсусная геопозиция группы. */
export interface ConsensusLocation {
  user_name: string;
  lat: number;
  lng: number;
  accuracy_meters: number;
  is_manual_override: boolean;
  updated_at?: string | null;
}

/** Запись о расходе с конвертацией в базовую валюту. */
export interface ExpenseItem {
  id: number;
  place_id: number | null;
  day_number: number;
  title: string;
  category: string;
  amount_original: number;
  currency_original: CurrencyCode;
  amount_base: number;
  exchange_rate_used: number;
  created_by: string;
  created_at: string;
}

/** Сводка расходов по поездке или точке. */
export interface ExpensesSummary {
  items: ExpenseItem[];
  total_base_eur: number;
  by_category_eur: Record<string, number>;
  by_original_currency: Record<string, number>;
}

/** Сообщение в чате с ИИ-штурманом Gemini. */
export interface ChatMessageItem {
  id: number;
  user_name: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string | null;
  model_used?: string | null;
}

/** Ссылки быстрого поиска отелей на вечер. */
export interface HotelLinksResponse {
  day_number: number;
  anchor_place_name: string;
  lat: number;
  lng: number;
  checkin: string;
  checkout: string;
  adults: number;
  booking_url: string;
  google_hotels_url: string;
}

/** Полный отчет по поездке для модального окна статистики и экспорта. */
export interface TripStatsReport {
  trip_name: string;
  base_currency: string;
  visited_count: number;
  skipped_count: number;
  unplanned_count: number;
  planned_total_min: number;
  actual_total_min: number;
  total_spent_base: number;
  days: Array<{
    day_number: number;
    visited_count: number;
    skipped_count: number;
    planned_count: number;
    planned_duration_min: number;
    actual_duration_min: number;
    expenses_base_eur: number;
  }>;
  skipped_places: Array<{
    id: number;
    name: string;
    day_number: number | null;
    skip_reason: string | null;
  }>;
  markdown_report: string;
}

/** Кандидат для географически оптимальной вставки новой точки в маршрут дня. */
export interface InsertionCandidate {
  day_number: number;
  sort_order: number;
  detour_km: number;
  position_type: "between" | "before_first" | "after_last";
  prev_place_name: string | null;
  next_place_name: string | null;
  label: string;
}

/** Элемент всплывающего Toast-уведомления о действии пользователя (ошибки удерживаются 15 сек и поддерживают копирование). */
export interface ActionToastItem {
  id: string;
  message: string;
  createdAtMs: number;
  tone?: "info" | "success" | "error";
  persistent?: boolean;
  onUndo?: () => void;
  actionLabel?: string;
  actionUrl?: string;
  onAction?: () => void;
}

/** Элемент стека отмены действий (Undo — Ctrl+Z / Cmd+Z, до 15 шагов). */
export interface UndoHistoryEntry {
  id: string;
  label: string;
  undo: () => Promise<void>;
}

/** Группа точек маршрута («Участок маршрута») внутри дня с поддержкой общих граничных точек. */
export interface RouteSegmentGroup {
  id: number;
  day_number: number;
  title: string;
  color: string;
  place_ids: number[];
  is_collapsed: boolean;
  created_at: string;
  updated_at: string;
}

/** Нормализованный код погодных условий из Open-Meteo. */
export type WeatherCondition = "clear" | "cloudy" | "rain" | "snow" | "fog";

/** Почасовой прогноз погоды Open-Meteo для конкретной остановки маршрута на час прибытия (ETA). */
export interface StopWeatherForecast {
  place_id: number;
  name: string;
  lat: number;
  lng: number;
  eta: string;
  etd: string;
  hour: number;
  temp_c: number;
  precip_prob_pct: number;
  precip_mm?: number;
  precip_intensity_label?: string;
  wind_speed_kmh: number;
  condition: WeatherCondition;
  condition_label: string;
  is_outdoor: boolean;
  is_visited?: boolean;
  rain_warning?: string | null;
}

/** Сводка погоды по точкам маршрута дня с температурами на утро/день/вечер и анализом высот. */
export interface DayWeatherResponse {
  day_number: number;
  date_str: string;
  trip_date_str?: string;
  date_mode?: "trip_date" | "today";
  sunset_time: string;
  min_temp_c: number;
  max_temp_c: number;
  max_precip_prob_pct: number;
  max_precip_mm?: number;
  dominant_condition: WeatherCondition;
  morning_temp_c: number;
  afternoon_temp_c: number;
  evening_temp_c: number;
  elevation_delta_note: string;
  stops: StopWeatherForecast[];
}

/** Полная сводка погоды и маршрута дня с ссылками для WhatsApp и Telegram. */
export interface MorningBriefingResponse {
  day_number: number;
  date_str: string;
  trip_date_str?: string;
  date_mode?: "trip_date" | "today";
  day_start_time?: string | null;
  total_planned_stops?: number;
  sunset_time: string;
  total_drive_min: number;
  total_distance_km: number;
  weather: DayWeatherResponse;
  warnings: string[];
  share_text: string;
  whatsapp_url: string;
  telegram_url: string;
}

/** Текущие настройки Telegram-бота и расписания утренней/вечерней авто-рассылки. */
export interface TelegramConfigState {
  configured: boolean;
  bot_token: string;
  chat_id: string;
  morning_briefing_time: string;
  evening_briefing_enabled?: boolean;
  evening_briefing_time?: string;
}

/** Результат авто-определения `chat_id` семейного чата через `getUpdates`. */
export interface TelegramDetectChatResult {
  ok: boolean;
  chat_id: string;
  chat_title: string;
  detail: string;
}

/** Краткое описание плана дня для утренней сводки. */
export interface DayPlan {
  day_number: number;
  date: string;
  title: string;
  region: string;
  start_time?: string | null;
}

/** Псевдоним типа прогноза погоды для точки маршрута. */
export type StopWeatherInfo = StopWeatherForecast;

/** Результат отправки утренней сводки в Telegram Bot API и/или WhatsApp Webhook. */
export interface SendBriefingResponse {
  status: string;
  telegram_sent: boolean;
  whatsapp_webhook_sent: boolean;
  chat_id?: string;
  chat_title?: string;
  share_text: string;
  whatsapp_url: string;
  telegram_url: string;
  detail: string;
}


