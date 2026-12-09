/**
 * Чистые функции умного выбора стартовой поездки при входе, классификации архива
 * и определения стартового дня маршрута без жесткой привязки к зашитому slug.
 */
import { TripSettings } from "../types";

export interface InitialTripEntryResolution {
  mode: "open_trip" | "trip_hub";
  tripSlug: string | null;
  initialDayNumber: number;
}

export interface ClassifiedTrips {
  activeTrips: TripSettings[];
  upcomingTrips: TripSettings[];
  archivedTrips: TripSettings[];
}

/**
 * Возвращает текущую локальную дату в формате `YYYY-MM-DD`.
 */
export function getLocalTodayIso(): string {
  const now = new Date();
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, "0");
  const d = String(now.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

/**
 * Вычисляет разницу в полных календарных сутках между `startIso` и `targetIso`.
 */
export function diffCalendarDays(startIso: string, targetIso: string): number {
  const [sy, sm, sd] = startIso.split("-").map(Number);
  const [ty, tm, td] = targetIso.split("-").map(Number);
  const startUtc = Date.UTC(sy, (sm || 1) - 1, sd || 1);
  const targetUtc = Date.UTC(ty, (tm || 1) - 1, td || 1);
  return Math.round((targetUtc - startUtc) / 86400000);
}

/**
 * Проверяет, завершена ли поездка (`end_date < todayIso`).
 */
export function isTripArchived(
  trip: Pick<TripSettings, "end_date"> | null | undefined,
  todayIso: string = getLocalTodayIso()
): boolean {
  if (!trip?.end_date || !/^\d{4}-\d{2}-\d{2}$/.test(trip.end_date)) {
    return false;
  }
  return trip.end_date < todayIso;
}

/**
 * Определяет стартовый номер дня при открытии поездки:
 * - если поездка идет прямо сегодня (`start_date <= todayIso <= end_date`), возвращает сегодняшний номер дня `1..N`;
 * - если текущая дата вне диапазона поездки (архивная или будущая поездка), строго возвращает `1` (`День 1`).
 */
export function resolveDefaultDayForOpenedTrip(
  trip: Pick<TripSettings, "start_date" | "end_date"> | null | undefined,
  todayIso: string = getLocalTodayIso()
): number {
  if (
    !trip?.start_date ||
    !trip?.end_date ||
    !/^\d{4}-\d{2}-\d{2}$/.test(trip.start_date) ||
    !/^\d{4}-\d{2}-\d{2}$/.test(trip.end_date)
  ) {
    return 1;
  }
  if (trip.start_date <= todayIso && todayIso <= trip.end_date) {
    const totalDays = Math.max(1, diffCalendarDays(trip.start_date, trip.end_date) + 1);
    const offset = diffCalendarDays(trip.start_date, todayIso) + 1;
    return Math.min(Math.max(1, offset), totalDays);
  }
  return 1;
}

/**
 * Разделяет все поездки на идущие сегодня (`activeTrips`), будущие (`upcomingTrips`) и завершенные (`archivedTrips`).
 */
export function classifyTripsByDate(
  trips: TripSettings[],
  todayIso: string = getLocalTodayIso()
): ClassifiedTrips {
  const activeTrips: TripSettings[] = [];
  const upcomingTrips: TripSettings[] = [];
  const archivedTrips: TripSettings[] = [];

  for (const tr of trips) {
    const s = tr.start_date || "";
    const e = tr.end_date || "";
    if (s && e && s <= todayIso && todayIso <= e) {
      activeTrips.push(tr);
    } else if (s && s > todayIso) {
      upcomingTrips.push(tr);
    } else {
      archivedTrips.push(tr);
    }
  }

  activeTrips.sort((a, b) => a.start_date.localeCompare(b.start_date));
  upcomingTrips.sort((a, b) => a.start_date.localeCompare(b.start_date));
  archivedTrips.sort((a, b) => b.end_date.localeCompare(a.end_date));

  return { activeTrips, upcomingTrips, archivedTrips };
}

/**
 * Умный выбор стартового экрана при входе во фронтенд:
 * 1) Если есть активная поездка сегодня (`start_date <= today <= end_date`) — открывает её на сегодняшнем номере дня;
 * 2) Иначе если есть будущие поездки (`start_date > today`) — открывает ближайшую будущую поездку на `Дне 1`;
 * 3) Иначе (поездок 0 или все поездки в архиве `end_date < today`) — открывает стартовый экран `Trip Hub`.
 */
export function resolveInitialTripEntry(
  trips: TripSettings[],
  todayIso: string = getLocalTodayIso()
): InitialTripEntryResolution {
  const { activeTrips, upcomingTrips } = classifyTripsByDate(trips, todayIso);

  if (activeTrips.length > 0) {
    const current = activeTrips[0];
    return {
      mode: "open_trip",
      tripSlug: current.slug,
      initialDayNumber: resolveDefaultDayForOpenedTrip(current, todayIso),
    };
  }

  if (upcomingTrips.length > 0) {
    const nearest = upcomingTrips[0];
    return {
      mode: "open_trip",
      tripSlug: nearest.slug,
      initialDayNumber: 1,
    };
  }

  return {
    mode: "trip_hub",
    tripSlug: null,
    initialDayNumber: 1,
  };
}
