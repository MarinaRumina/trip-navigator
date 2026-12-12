/**
 * Строгие TypeScript-интерфейсы для режима городских и комбинированных поездок TripPilot 2.0 (`trip_mode === 'city'`).
 */
import { Place } from "../types";

export type PlaceCategoryCode =
  | "sight"
  | "entertainment"
  | "viewpoint"
  | "food_meal"
  | "food_snack"
  | "shopping"
  | "accommodation"
  | "road_pass"
  | "transport"
  | "luggage"
  | "toilet";

export type CityTransportMode = "walk" | "transit" | "taxi";
export type MapProviderId = "google" | "leaflet";

export type CityMapLayerId =
  | "plan"
  | "active_options"
  | "muted"
  | "food_meal"
  | "food_snack"
  | "entertainment"
  | "shopping"
  | "transport"
  | "toilet"
  | "luggage"
  | "route_line";

/** Безопасный публичный конфиг карт и OAuth, отдаваемый бэкендом через `GET /api/public-config`. */
export interface PublicClientConfig {
  google_maps_frontend_api_key: string;
  google_maps_map_id: string;
  google_oauth_client_id: string;
}

/** Ограничения времени первого и последнего дня по подтвержденным рейсам/поездам прилета и вылета. */
export interface CityDayTransportBounds {
  earliest_start_time: string | null;
  earliest_start_label: string | null;
  departure_deadline_time: string | null;
  departure_deadline_label: string | null;
}

/** Краткая карточка дня в списке дней поездки (`GET /api/trips/{slug}/days`). */
export interface CityTripDaySummary {
  id: number;
  day_number: number;
  trip_date: string;
  title: string | null;
  day_start_time: string | null;
  start_booking_id: number | null;
  end_booking_id: number | null;
  is_accommodation_change_day: boolean;
  stops_count: number;
  schedule_warnings?: DayScheduleOverrideNotice[];
}

/** Информационная пометка о приоритете подтвержденной брони или купленного билета над текстовым расписанием. */
export interface DayScheduleOverrideNotice {
  id: string;
  kind: "day_conflict" | "time_locked";
  place_id: number | null;
  place_name: string;
  doc_day_number: number;
  locked_day_number: number;
  locked_date: string;
  locked_slot_time: string | null;
  message: string;
}

/** Один пункт разобранного расписания в предпросмотре (`Preview -> Apply`). */
export interface ScheduleImportPreviewItem {
  order: number;
  name: string;
  display_title: string;
  local_name: string | null;
  matched_place_id: number | null;
  is_new_place: boolean;
  lat?: number | null;
  lng?: number | null;
  doc_day_number: number | null;
  target_day_number: number | null;
  requested_time: string | null;
  fixed_time_slot: string | null;
  is_locked_by_booking: boolean;
  override_kind: "day_conflict" | "time_locked" | null;
  override_message: string | null;
  is_optional: boolean;
  category: PlaceCategoryCode;
  notes: string | null;
}

/** Ответ эндпоинта `POST /api/trips/{slug}/schedule-import/preview`. */
export interface ScheduleImportPreviewResponse {
  source_label: string;
  intro_logistics_saved?: boolean;
  intro_logistics_notes?: string | null;
  total_items_count: number;
  matched_existing_count: number;
  new_places_to_create_count: number;
  optional_pool_count: number;
  booking_overrides_count: number;
  booking_overrides: DayScheduleOverrideNotice[];
  day_titles?: Record<string, string>;
  days_preview: Array<{
    day_number: number;
    trip_date: string;
    items_count: number;
    existing_matched_count: number;
    new_places_count: number;
    items: ScheduleImportPreviewItem[];
    notices: DayScheduleOverrideNotice[];
  }>;
  items: ScheduleImportPreviewItem[];
}

/** Точка почасовой ленты погоды базового города или выездной локации. */
export interface CityWeatherHourPoint {
  hour: number;
  time: string;
  temp_c: number;
  precip_prob_pct: number;
  precip_mm: number;
  wind_speed_kmh: number;
  condition: "clear" | "cloudy" | "rain" | "snow" | "fog";
  condition_label: string;
  precip_badge?: string;
  rain_warning?: string | null;
  is_remote_excursion?: boolean;
  distance_from_base_km?: number;
  elevation_delta_m?: number;
}

/** Сводка погоды и светового дня (`Astral`) для выбранного дня поездки. */
export interface CityDayWeatherAndDaylight {
  date: string;
  base_city_name?: string | null;
  base_lat: number;
  base_lng: number;
  sunrise_time: string;
  sunset_time: string;
  dusk_time: string;
  hourly_strip: CityWeatherHourPoint[];
  has_daytime_rain_risk: boolean;
}

/** Предупреждение валидатора на остановке или сегменте перехода. */
export interface CityValidationWarning {
  code: string;
  message: string;
  siesta_window?: string;
  last_entry_time?: string;
  close_time?: string;
  visited_day_number?: number;
  elevation_gain_m?: number;
  departure_time?: string;
  last_departure_time?: string;
}

/** Точечное быстрое решение конфликта для конкретной остановки в 1 клик. */
export interface CitySuggestedFix {
  fix_type: "switch_leg_mode" | "swap_stops" | "replace_with_option";
  label: string;
  leg_id?: number;
  from_mode?: CityTransportMode;
  to_mode?: CityTransportMode;
  saved_min?: number;
  projected_eta?: string;
  stop_id?: number;
  swap_with_stop_id?: number;
  swap_with_place_id?: number;
  swap_with_name?: string;
  replacement_place_id?: number;
  replacement_name?: string;
  distance_m?: number;
  environment?: string;
  planned_duration_min?: number;
}

/** Остановка в активном плане городского дня (`day_stops`). */
export interface CityDayStop {
  id: number;
  day_id: number;
  place_id: number | null;
  booking_id: number | null;
  booking_type?: BookingItem["booking_type"] | null;
  title: string;
  lat: number;
  lng: number;
  order_index: number;
  stop_role: "anchor_start" | "checkin_hotel" | "visit" | "meal" | "anchor_end";
  planned_duration_min: number | null;
  fixed_time_slot: string | null;
  calculated_eta: string | null;
  calculated_etd: string | null;
  latest_exit_time?: string | null;
  must_finish_by?: string | null;
  deadline_hint?: string | null;
  flexible_window_hint?: string | null;
  local_weather: CityWeatherHourPoint | null;
  validation_warnings: CityValidationWarning[];
  suggested_fixes: CitySuggestedFix[];
}

/** Транзитная `via`-точка внутри перехода `RouteLeg`. */
export interface CityLegViaPoint {
  id?: number;
  place_id: number;
  name?: string;
  lat?: number;
  lng?: number;
  order_index: number;
  pause_duration_min: number;
}

/** Линия общественного транспорта на сегменте `TRANSIT`. */
export interface TransitLineSummary {
  line: string;
  vehicle_type: string;
  from_stop?: string;
  to_stop?: string;
  headsign?: string;
  stop_count?: number;
}

/** Попарный переход между соседними остановками дня (`route_legs`). */
export interface CityRouteLeg {
  id: number;
  day_id: number;
  from_stop_id: number;
  to_stop_id: number;
  transport_mode: CityTransportMode;
  duration_min: number | null;
  travel_duration_min?: number;
  via_pause_min?: number;
  distance_m: number | null;
  elevation_gain_m: number | null;
  encoded_polyline: string | null;
  transit_details?: {
    lines?: TransitLineSummary[];
    last_departure_time?: string;
    estimation_source?: string;
  };
  leg_warnings: CityValidationWarning[];
  via_points: CityLegViaPoint[];
  estimation_source?: string;
}

/** Элемент приглушенного серого слоя неактуальных/закрытых/посещенных точек. */
export interface MutedPlaceEntry {
  place: Place;
  reason_code: "already_visited" | "closed_on_day" | "weather_or_gated_closed";
  visited_day_number?: number;
  badge: string;
}

/** Единый контекст выбранного Дня N (`GET /api/trips/{slug}/days/{day}/context`). */
export interface DayContextResponse {
  day: {
    id: number;
    day_number: number;
    trip_date: string;
    title: string | null;
    day_start_time: string | null;
    start_booking_id: number | null;
    end_booking_id: number | null;
    is_accommodation_change_day: boolean;
    suggest_luggage_layer?: boolean;
    transport_bounds?: CityDayTransportBounds;
    schedule_warnings?: DayScheduleOverrideNotice[];
  };
  weather_and_daylight: CityDayWeatherAndDaylight;
  stops: CityDayStop[];
  legs: CityRouteLeg[];
  draft_legs_count?: number;
  active_options?: Place[];
  muted_places?: MutedPlaceEntry[];
  category_layers?: Record<string, Place[]>;
  planned_days_by_place_id?: Record<string, number[]>;
}

/** Пресет базового города для Визарда создания поездки (`GET /api/trips/city-presets`). */
export interface CityPresetItem {
  city: string;
  country: string;
  lat: number;
  lng: number;
  timezone: string;
}

/** Запись входного билета или ваучера из `Ticket Vault`. */
export interface TicketItem {
  id: number;
  place_id: number;
  status: "not_required" | "need_to_buy" | "purchased";
  slot_date: string | null;
  slot_time: string | null;
  cost_amount: number | null;
  cost_currency: string;
  expense_id: number | null;
  booking_url: string | null;
  file_path: string | null;
  qr_payload: string | null;
  notes: string | null;
  created_at: string;
}

/** Подтвержденная бронь жилья, перелета, поезда или входного билета (`bookings`). */
export interface BookingItem {
  id: number;
  booking_type:
    | "accommodation"
    | "flight"
    | "train"
    | "ferry"
    | "car_rental"
    | "event_ticket"
    | "other";
  status: "confirmed" | "draft" | "cancelled";
  source: string;
  title: string;
  confirmation_code: string | null;
  provider_name: string | null;
  address: string | null;
  lat: number | null;
  lng: number | null;
  terminal?: string | null;
  origin_city?: string | null;
  origin_code?: string | null;
  destination_city?: string | null;
  destination_code?: string | null;
  pickup_location?: string | null;
  dropoff_location?: string | null;
  dropoff_lat?: number | null;
  dropoff_lng?: number | null;
  start_datetime: string;
  end_datetime: string | null;
  checkin_time?: string | null;
  checkout_time?: string | null;
  quantity?: number | null;
  price_amount: number | null;
  price_currency: string | null;
  attachment_path: string | null;
  notes: string | null;
}

/** Конфликт чернового отеля с подтвержденной бронью жилья. */
export interface BookingConflictItem {
  conflict_type: "draft_booking" | "draft_place_hotel";
  draft_booking_id: number | null;
  draft_place_id: number | null;
  draft_title: string;
  confirmed_booking_id: number;
  confirmed_title: string;
  overlap_dates: string;
  suggested_action: string;
}

/** Участник поездки из `trip_members`. */
export interface TripMemberItem {
  trip_slug: string;
  user_id: number;
  email: string;
  name: string;
  picture_url?: string;
  role: "owner" | "editor" | "viewer";
  display_name_alias?: string | null;
  joined_at: string;
}

/** Подсказка живого поиска `Places Autocomplete`. */
export interface AutocompleteSuggestion {
  google_place_id: string;
  main_text: string;
  secondary_text: string;
  full_text: string;
  types: string[];
}

/** Детали нативного объекта POI на подложке Google Maps (`GET /places/google-details` или клиентский `google.maps.places`). */
export interface NativeMapPoiDetails {
  google_place_id: string;
  name: string;
  local_name?: string | null;
  address: string | null;
  lat: number | null;
  lng: number | null;
  official_website: string | null;
  google_maps_url?: string | null;
  rating?: number | null;
  user_rating_count?: number | null;
  open_now?: boolean | null;
  weekday_descriptions?: string[];
  editorial_summary?: string | null;
  logistics?: {
    weekly_hours?: Record<
      string,
      Array<{ open_time: string; close_time: string }>
    >;
    closed_weekdays?: string[];
    official_ticket_url?: string | null;
  } | null;
  types: string[];
  suggested_category: PlaceCategoryCode;
  data_source?: "google_places" | "browser_google_sdk" | "openstreetmap" | string;
  existing_place_id: number | null;
}

/** Результат радара «Свободный час / Что открыто рядом сейчас». */
export interface NearbyOpenItem {
  place: Place;
  distance_m: number;
  walk_min: number;
  categories: string[];
}
