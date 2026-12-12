/**
 * Модульный REST API клиент для хранилища билетов (`Ticket Vault`),
 * синхронизации броней (Gmail / Calendar / PDF), списков Google Maps и участников `trip_members`.
 */
import {
  BookingConflictItem,
  BookingItem,
  DayContextResponse,
  ScheduleImportPreviewItem,
  ScheduleImportPreviewResponse,
  TicketItem,
  TripMemberItem,
} from "../types/cityMode";
import { throwApiHttpError } from "../utils/apiError";

const API_BASE = import.meta.env.VITE_API_BASE_URL || "";

async function requestVaultJson<T>(path: string, options?: RequestInit): Promise<T> {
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

/** Формирует URL скачивания/кэширования файла билета в `Ticket Vault`. */
export function getTicketFileDownloadUrl(tripSlug: string, ticketId: number): string {
  return `${API_BASE}/api/trips/${tripSlug}/tickets/${ticketId}/file`;
}

/** Загружает билеты поездки (или конкретной точки `placeId`). */
export async function fetchPlaceTickets(
  tripSlug: string,
  placeId?: number
): Promise<TicketItem[]> {
  const qs = placeId !== undefined ? `?place_id=${placeId}` : "";
  return requestVaultJson<TicketItem[]>(`/api/trips/${tripSlug}/tickets${qs}`);
}

/** Создает запись билета с опциональной синхронизацией в расходы и `fixed_time_slot`. */
export async function createPlaceTicket(
  tripSlug: string,
  payload: {
    place_id: number;
    status: "not_required" | "need_to_buy" | "purchased";
    slot_date?: string | null;
    slot_time?: string | null;
    cost_amount?: number | null;
    cost_currency?: string;
    sync_to_expenses?: boolean;
    payment_date?: string | null;
    booking_url?: string | null;
    qr_payload?: string | null;
    notes?: string | null;
  }
): Promise<TicketItem> {
  return requestVaultJson<TicketItem>(`/api/trips/${tripSlug}/tickets`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Обновляет существующий билет. */
export async function patchPlaceTicket(
  tripSlug: string,
  ticketId: number,
  payload: Record<string, unknown>
): Promise<TicketItem> {
  return requestVaultJson<TicketItem>(
    `/api/trips/${tripSlug}/tickets/${ticketId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    }
  );
}

/** Загружает PDF или изображение QR-кода для билета. */
export async function uploadTicketAttachment(
  tripSlug: string,
  ticketId: number,
  file: File,
  qrPayload?: string
): Promise<TicketItem> {
  const form = new FormData();
  form.append("file", file);
  if (qrPayload && qrPayload.trim()) {
    form.append("qr_payload", qrPayload.trim());
  }
  const res = await fetch(
    `${API_BASE}/api/trips/${tripSlug}/tickets/${ticketId}/file`,
    {
      method: "POST",
      credentials: "include",
      body: form,
    }
  );
  if (!res.ok) {
    await throwApiHttpError(res);
  }
  return res.json() as Promise<TicketItem>;
}

/** Удаляет билет из `Ticket Vault`. */
export async function removePlaceTicket(
  tripSlug: string,
  ticketId: number
): Promise<void> {
  await requestVaultJson(`/api/trips/${tripSlug}/tickets/${ticketId}`, {
    method: "DELETE",
  });
}

/** Выполняет дельта-синхронизацию папки сохраненных мест Google Maps (`POST /places/sync-google-list`). */
export async function syncGoogleMapsSavedList(
  tripSlug: string,
  url: string
): Promise<{
  created_count: number;
  skipped_existing_count: number;
  enrichment_deferred: boolean;
}> {
  return requestVaultJson(`/api/trips/${tripSlug}/places/sync-google-list`, {
    method: "POST",
    body: JSON.stringify({ url }),
  });
}

/** Запрашивает URL авторизации Google OAuth (`mode='login'` для Auth Gate или `mode='sync'` для Gmail + Calendar). */
export async function fetchGoogleOfflineConsentUrl(params?: {
  loginHint?: string | null;
  frontendOrigin?: string;
  tripSlug?: string;
  mode?: "login" | "sync";
}): Promise<{ authorization_url: string; scopes: string[]; state: string }> {
  const search = new URLSearchParams();
  if (params?.loginHint) search.set("login_hint", params.loginHint);
  if (params?.frontendOrigin) search.set("frontend_origin", params.frontendOrigin);
  if (params?.tripSlug) search.set("trip_slug", params.tripSlug);
  if (params?.mode) search.set("mode", params.mode);
  const qs = search.toString() ? `?${search.toString()}` : "";
  return requestVaultJson(`/api/auth/google/consent-url${qs}`);
}

/** Обменивает OAuth `code` на зашифрованный `google_refresh_token_enc` в профиле пользователя. */
export async function exchangeGoogleOfflineAuthCode(code: string): Promise<void> {
  await requestVaultJson("/api/auth/google/exchange-code", {
    method: "POST",
    body: JSON.stringify({ code }),
  });
}

/** Загружает список броней поездки и конфликты черновых отелей. */
export async function fetchTripBookings(tripSlug: string): Promise<{
  items: BookingItem[];
  conflicts: BookingConflictItem[];
}> {
  return requestVaultJson(`/api/trips/${tripSlug}/bookings`);
}

/** Запускает автоимпорт броней и билетов из подключенных Gmail и Google Calendar. */
export async function syncTripBookingsFromGoogle(tripSlug: string): Promise<{
  imported_count: number;
  imported_tickets_count?: number;
  synced_places_count?: number;
  skipped_duplicates: number;
  imported: BookingItem[];
  conflicts: BookingConflictItem[];
}> {
  return requestVaultJson(`/api/trips/${tripSlug}/bookings/sync-google`, {
    method: "POST",
  });
}

/** Выполняет семантическую склейку и удаление дублей среди существующих броней поездки (`POST /bookings/deduplicate`). */
export async function deduplicateTripBookings(tripSlug: string): Promise<{
  merged_duplicates_count: number;
  synced_places_count: number;
  items: BookingItem[];
  conflicts: BookingConflictItem[];
}> {
  return requestVaultJson(`/api/trips/${tripSlug}/bookings/deduplicate`, {
    method: "POST",
  });
}

/** Результат импорта документа/скриншота брони (`POST /bookings/import-document`). */
export interface ImportBookingDocumentResponse {
  resolution_required?: boolean;
  booking?: BookingItem;
  deduplicated: boolean;
  dates_extended?: boolean;
  ticket_ingested?: boolean;
  ticket_id?: number | null;
  proposed_booking?: Record<string, unknown>;
  existing_candidates?: BookingItem[];
  changed_fields_summary?: string[];
  conflicts: BookingConflictItem[];
}

/** Импортирует бронь или входной PDF-билет из загруженного файла или текста письма. */
export async function importTripBookingDocument(
  tripSlug: string,
  params: { file?: File | null; rawText?: string }
): Promise<ImportBookingDocumentResponse> {
  const form = new FormData();
  if (params.file) form.append("file", params.file);
  if (params.rawText && params.rawText.trim()) {
    form.append("raw_text", params.rawText.trim());
  }
  const res = await fetch(
    `${API_BASE}/api/trips/${tripSlug}/bookings/import-document`,
    {
      method: "POST",
      credentials: "include",
      body: form,
    }
  );
  if (!res.ok) await throwApiHttpError(res);
  return res.json();
}

/** Создает бронь или планируемый переезд вручную (`POST /bookings`). */
export async function createTripBookingManual(
  tripSlug: string,
  payload: Record<string, unknown>
): Promise<{ booking: BookingItem; deduplicated: boolean; conflicts: BookingConflictItem[] }> {
  return requestVaultJson(`/api/trips/${tripSlug}/bookings`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Применяет выбор пользователя при совпадении броней/билетов (`POST /bookings/resolve-import`). */
export async function resolveTripBookingImport(
  tripSlug: string,
  payload: {
    keep_existing_ids: number[];
    remove_existing_ids: number[];
    cancel_existing_ids?: number[];
    include_new: boolean;
    proposed_booking: Record<string, unknown>;
  }
): Promise<{
  status: string;
  booking: BookingItem | null;
  items: BookingItem[];
  dates_extended?: boolean;
  ticket_ingested?: boolean;
  conflicts: BookingConflictItem[];
}> {
  return requestVaultJson(`/api/trips/${tripSlug}/bookings/resolve-import`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Сдвигает даты поездки без потери мест (`PATCH /api/trips/{slug}/dates`). */
export async function shiftTripDates(
  tripSlug: string,
  newStartDate: string,
  newEndDate: string
): Promise<{
  start_date: string;
  end_date: string;
  days_count: number;
  cancelled_dates: string[];
  returned_to_pool_count: number;
  returned_place_names: string[];
  outdated_bookings: Array<{
    id: number;
    booking_type: string;
    title: string;
    start_datetime: string;
    end_datetime: string | null;
  }>;
}> {
  return requestVaultJson(`/api/trips/${tripSlug}/dates`, {
    method: "PATCH",
    body: JSON.stringify({
      new_start_date: newStartDate,
      new_end_date: newEndDate,
    }),
  });
}

/** Обновляет бронь поездки (`PATCH /bookings/{id}`). */
export async function patchTripBooking(
  tripSlug: string,
  bookingId: number,
  payload: Record<string, unknown>
): Promise<{ booking: BookingItem; conflicts: BookingConflictItem[] }> {
  return requestVaultJson(`/api/trips/${tripSlug}/bookings/${bookingId}`, {
    method: "PATCH",
    body: JSON.stringify(payload),
  });
}

/** Удаляет бронь поездки (`DELETE /bookings/{id}`) и возвращает обновленные конфликты. */
export async function deleteTripBooking(
  tripSlug: string,
  bookingId: number
): Promise<{ status: string; id: number; conflicts: BookingConflictItem[] }> {
  return requestVaultJson(`/api/trips/${tripSlug}/bookings/${bookingId}`, {
    method: "DELETE",
  });
}

/** Загружает состав участников поездки (`trip_members`). */
export async function fetchTripMembersList(
  tripSlug: string
): Promise<TripMemberItem[]> {
  return requestVaultJson<TripMemberItem[]>(`/api/trips/${tripSlug}/members`);
}

/** Добавляет существующего пользователя в поездку по email с назначением роли. */
export async function addTripMemberByEmail(
  tripSlug: string,
  email: string,
  role: "owner" | "editor" | "viewer" = "editor"
): Promise<TripMemberItem> {
  return requestVaultJson<TripMemberItem>(`/api/trips/${tripSlug}/members`, {
    method: "POST",
    body: JSON.stringify({ email, role }),
  });
}

/** Изменяет роль доступа участника поездки (`owner` | `editor` | `viewer`). */
export async function updateTripMemberRole(
  tripSlug: string,
  targetUserId: number,
  role: "owner" | "editor" | "viewer"
): Promise<TripMemberItem> {
  return requestVaultJson<TripMemberItem>(
    `/api/trips/${tripSlug}/members/${targetUserId}`,
    {
      method: "PATCH",
      body: JSON.stringify({ role }),
    }
  );
}

/** Удаляет участника из состава поездки (`DELETE /api/trips/{tripSlug}/members/{targetUserId}`). */
export async function removeTripMemberById(
  tripSlug: string,
  targetUserId: number
): Promise<{ status: string; user_id: number }> {
  return requestVaultJson(`/api/trips/${tripSlug}/members/${targetUserId}`, {
    method: "DELETE",
  });
}

/** Строит предпросмотр (`Preview`) автораспределения расписания из текста, файла (.txt/.md/.docx/.pdf) или ссылки Google Docs. */
export async function previewTripScheduleImport(
  tripSlug: string,
  params: {
    rawText?: string;
    googleDocUrl?: string;
    file?: File | null;
  }
): Promise<ScheduleImportPreviewResponse> {
  const form = new FormData();
  if (params.rawText && params.rawText.trim()) {
    form.append("raw_text", params.rawText.trim());
  }
  if (params.googleDocUrl && params.googleDocUrl.trim()) {
    form.append("google_doc_url", params.googleDocUrl.trim());
  }
  if (params.file) {
    form.append("file", params.file);
  }
  const res = await fetch(
    `${API_BASE}/api/trips/${tripSlug}/schedule-import/preview`,
    {
      method: "POST",
      credentials: "include",
      body: form,
    }
  );
  if (!res.ok) await throwApiHttpError(res);
  return res.json() as Promise<ScheduleImportPreviewResponse>;
}

/** Применяет предпросмотр расписания к дням поездки строго в `Draft Leg Mode` (`0` вызовов Google Routes API). */
export async function applyTripScheduleImport(
  tripSlug: string,
  payload: {
    items: ScheduleImportPreviewItem[];
    apply_mode: "append" | "rebuild";
    active_day_number?: number;
    intro_logistics_notes?: string | null;
    day_titles?: Record<string, string>;
  }
): Promise<{
  apply_mode: "append" | "rebuild";
  assigned_stops_count: number;
  created_places_count: number;
  matched_places_count: number;
  days_updated: number[];
  booking_overrides_applied: number;
  context: DayContextResponse | null;
}> {
  return requestVaultJson(`/api/trips/${tripSlug}/schedule-import/apply`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Очищает остановки выбранного дня (`DELETE /days/{day}/stops?keep_purchased_tickets=...`), возвращая точки в пул опций. */
export async function clearCityDayStopsApi(
  tripSlug: string,
  dayNumber: number,
  keepPurchasedTickets = true
): Promise<{
  removed_stops_count: number;
  context: DayContextResponse;
}> {
  const qs = `?keep_purchased_tickets=${keepPurchasedTickets ? "true" : "false"}`;
  return requestVaultJson(
    `/api/trips/${tripSlug}/days/${dayNumber}/stops${qs}`,
    { method: "DELETE" }
  );
}

/** Сбрасывает последствия импорта расписания по всей поездке (`POST /schedule-import/reset`). */
export async function resetTripScheduleImportApi(
  tripSlug: string,
  payload?: {
    delete_imported_places?: boolean;
    keep_purchased_tickets?: boolean;
    active_day_number?: number;
  }
): Promise<{
  removed_stops_count: number;
  removed_places_count: number;
  context: DayContextResponse | null;
}> {
  return requestVaultJson(`/api/trips/${tripSlug}/schedule-import/reset`, {
    method: "POST",
    body: JSON.stringify(payload || {}),
  });
}

export interface TripLogisticsReconciliation {
  pre_arrival: {
    has_issues: boolean;
    actual_arrival_date: string | null;
    actual_arrival_time: string | null;
    arrival_booking_title: string | null;
    skipped_days: Array<{
      day_number: number;
      trip_date: string;
      walk_stops_count: number;
    }>;
    impossible_stops: Array<{
      stop_id: number;
      day_number: number;
      title: string;
      fixed_time_slot: string;
    }>;
    impossible_bookings: Array<{
      id: number;
      booking_type: string;
      title: string;
      start_datetime: string;
    }>;
  };
  intercity_gaps: Array<{
    day_number: number;
    trip_date: string;
    arrival_booking_id: number;
    from_label: string;
    to_label: string;
    distance_km: number;
    arrival_time: string;
    suggested_departure_time: string;
    estimated_ride_min: number;
    estimated_total_min: number;
  }>;
  slot_feasibility: Array<{
    day_number: number;
    trip_date: string;
    stop_id: number;
    place_name: string;
    slot_time: string;
    eta_with_hotel: string;
    eta_direct: string;
    delay_with_hotel_min: number;
    can_make_direct: boolean;
    has_hotel_checkin: boolean;
  }>;
}

/** Загружает аудит логистики поездки (`GET /logistics/reconciliation`). */
export async function fetchTripLogisticsReconciliation(
  tripSlug: string
): Promise<TripLogisticsReconciliation> {
  return requestVaultJson(`/api/trips/${tripSlug}/logistics/reconciliation`);
}

/** Синхронизирует план с фактическим временем прилёта (`POST /logistics/sync-pre-arrival`). */
export async function syncPreArrivalLogistics(
  tripSlug: string,
  cancelImpossibleBookings = true
): Promise<{
  updated_days: number;
  returned_stops: number;
  cancelled_bookings: number;
  reconciliation: TripLogisticsReconciliation;
}> {
  return requestVaultJson(`/api/trips/${tripSlug}/logistics/sync-pre-arrival`, {
    method: "POST",
    body: JSON.stringify({ cancel_impossible_bookings: cancelImpossibleBookings }),
  });
}

/** Создает межгородской переезд из `Intercity Gap Detector` (`POST /logistics/intercity-transfer`). */
export async function createIntercityTransfer(
  tripSlug: string,
  payload: {
    day_number: number;
    transfer_kind: "high_speed_train" | "train" | "bus" | "car";
    departure_time?: string | null;
    arrival_time?: string | null;
    status?: "draft" | "confirmed";
  }
): Promise<{ booking: BookingItem; reconciliation: TripLogisticsReconciliation }> {
  return requestVaultJson(`/api/trips/${tripSlug}/logistics/intercity-transfer`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

/** Запускает идемпотентную сверку целостности БД поездки (`POST /logistics/reconcile-integrity`). */
export async function reconcileTripIntegrityApi(tripSlug: string): Promise<{
  merged_duplicate_places: number;
  removed_duplicate_stops: number;
  cancelled_old_flights: number;
  reconciliation: TripLogisticsReconciliation;
}> {
  return requestVaultJson(`/api/trips/${tripSlug}/logistics/reconcile-integrity`, {
    method: "POST",
  });
}

/** Пропускает заезд в отель перед вечерним слотом (`POST /logistics/days/{day}/skip-checkin`). */
export async function skipDayCheckinBeforeSlot(
  tripSlug: string,
  dayNumber: number
): Promise<{ status: string; reconciliation: TripLogisticsReconciliation }> {
  return requestVaultJson(
    `/api/trips/${tripSlug}/logistics/days/${dayNumber}/skip-checkin`,
    { method: "POST" }
  );
}

/** Скрывает информационную пометку о переносе точки по брони в выбранном дне (`DELETE /days/{day}/schedule-warnings/{id}`). */
export async function dismissDayScheduleWarning(
  tripSlug: string,
  dayNumber: number,
  warningId: string
): Promise<DayContextResponse> {
  return requestVaultJson<DayContextResponse>(
    `/api/trips/${tripSlug}/days/${dayNumber}/schedule-warnings/${encodeURIComponent(
      warningId
    )}`,
    { method: "DELETE" }
  );
}
