/**
 * Строгие TypeScript-интерфейсы сущностей приложения TripPilot.
 * Синхронизированы со схемами Pydantic v2 (`backend/app/schemas.py`) и таблицами SQLite.
 */

export type LayerCategory =
  | "main"
  | "optional"
  | "food"
  | "entertainment"
  | "hotel"
  | "parking";

export type PlaceStatus = "planned" | "visited" | "skipped" | "postponed";

export type CurrencyCode = "EUR" | "USD" | "ILS";

export type ParticipantName = "Марина" | "Дима" | "Вика" | "Светлана";

export type SupportedLocale = "ru" | "he";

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
  base_currency: CurrencyCode;
  start_date: string;
  end_date: string;
  fx_rates: Record<string, number>;
}

/** Точка маршрута или локация на карте. */
export interface Place {
  id: number;
  slug: string;
  name: string;
  lat: number;
  lng: number;
  day_number: number | null;
  sort_order: number;
  layer_category: LayerCategory;
  status: PlaceStatus;
  is_active_in_route: boolean;
  is_unplanned: boolean;
  skip_reason: string | null;
  postponed_from_day: number | null;
  postponed_to_day: number | null;
  open_time: string | null;
  close_time: string | null;
  requires_daylight: boolean;
  planned_duration_min: number;
  external_links: ExternalLink[];
  arrived_at: string | null;
  departed_at: string | null;
  actual_duration_min: number | null;
  rating: number | null;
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
  prev_place_id?: number | null;
  prev_place_name?: string | null;
  leg_coords?: [number, number][];
  sunset_time: string;
  close_time: string | null;
  requires_daylight: boolean;
  has_conflict: boolean;
  conflict_type: "closing" | "sunset" | null;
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

/** Элемент всплывающего Toast-уведомления о действии пользователя (живет 4 сек или до закрытия при persistent=true). */
export interface ActionToastItem {
  id: string;
  message: string;
  createdAtMs: number;
  persistent?: boolean;
}

