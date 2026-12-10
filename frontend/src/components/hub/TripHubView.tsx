/**
 * Стартовый экран поездок и архива `TripHubView`.
 *
 * Показывается на фоне живой карты (OpenStreetMap / Leaflet за `0` платных `Google Map Loads`),
 * центрированной по текущей геолокации браузера (если доступна), когда у пользователя
 * нет поездок, идущих прямо сегодня или запланированных в будущем (все поездки в архиве или поездок `0`).
 */
import React, { useEffect, useState } from "react";
import { MapContainer, TileLayer, useMap } from "react-leaflet";
import {
  AlertTriangle,
  Archive,
  Calendar,
  Car,
  ChevronRight,
  Compass,
  FolderPlus,
  Landmark,
  Loader2,
  Settings,
  Trash2,
} from "lucide-react";
import { deleteExistingTrip } from "../../api";
import { TripSettings } from "../../types";
import { extractApiErrorMessage } from "../../utils/apiError";
import { classifyTripsByDate, getLocalTodayIso } from "../../utils/tripSelection";

export interface TripHubViewProps {
  trips: TripSettings[];
  todayIso?: string;
  onOpenTrip: (slug: string) => void;
  onOpenCreateWizard: () => void;
  onEditTrip?: (trip: TripSettings) => void;
  onTripDeleted?: (deletedSlug: string) => Promise<void>;
  onNotify?: (msg: string) => void;
}

const HubGeolocationCenterer: React.FC<{ coords: [number, number] | null }> = ({
  coords,
}) => {
  const map = useMap();
  useEffect(() => {
    if (!map || !coords || typeof map.setView !== "function") return;
    try {
      map.setView(coords, 11);
    } catch {
      /* безопасно в JSDOM */
    }
  }, [map, coords]);
  return null;
};

/**
 * Рендерит стартовый хаб поездок на фоне карты с блоками активных/будущих маршрутов и архива.
 */
export const TripHubView: React.FC<TripHubViewProps> = ({
  trips,
  todayIso = getLocalTodayIso(),
  onOpenTrip,
  onOpenCreateWizard,
  onEditTrip,
  onTripDeleted,
  onNotify,
}) => {
  const [browserCoords, setBrowserCoords] = useState<[number, number] | null>(
    null
  );
  const [confirmDeleteTrip, setConfirmDeleteTrip] =
    useState<TripSettings | null>(null);
  const [deletingSlug, setDeletingSlug] = useState<string | null>(null);

  useEffect(() => {
    if (typeof navigator === "undefined" || !navigator.geolocation) return;
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setBrowserCoords([pos.coords.latitude, pos.coords.longitude]);
      },
      () => {
        /* Геолокация отключена — остается обзорная карта */
      },
      { enableHighAccuracy: false, timeout: 4000, maximumAge: 120000 }
    );
  }, []);

  const { activeTrips, upcomingTrips, archivedTrips } = classifyTripsByDate(
    trips,
    todayIso
  );
  const currentAndFuture = [...activeTrips, ...upcomingTrips];

  const handleDeleteTripConfirmed = async (tr: TripSettings) => {
    setDeletingSlug(tr.slug);
    try {
      await deleteExistingTrip(tr.slug);
      setConfirmDeleteTrip(null);
      onNotify?.(`Поездка «${tr.name}» удалена`);
      if (onTripDeleted) {
        await onTripDeleted(tr.slug);
      }
    } catch (err) {
      onNotify?.(`Не удалось удалить поездку: ${extractApiErrorMessage(err)}`);
    } finally {
      setDeletingSlug(null);
    }
  };

  const renderTripRow = (tr: TripSettings, isArchive: boolean) => {
    const isCity = tr.trip_mode === "city";
    const isConfirming = confirmDeleteTrip?.slug === tr.slug;
    return (
      <div key={tr.slug} className="space-y-1.5">
        <div className="w-full p-3 rounded-xl bg-surface hover:bg-muted border border-border flex items-center justify-between gap-2 transition-colors">
          <button
            type="button"
            data-testid={`hub-trip-card-${tr.slug}`}
            onClick={() => onOpenTrip(tr.slug)}
            className="flex-1 min-w-0 space-y-1 text-start"
          >
            <div className="flex items-center gap-1.5">
              {isCity ? (
                <Landmark className="w-4 h-4 text-primary shrink-0" />
              ) : (
                <Car className="w-4 h-4 text-primary shrink-0" />
              )}
              <span className="text-sm font-bold text-foreground truncate">
                {tr.name}
              </span>
              <span className="px-1.5 py-0.5 rounded-md bg-card border border-border text-[10px] font-semibold text-muted-foreground shrink-0">
                {isCity ? "City" : "Roadtrip"}
              </span>
            </div>
            <div className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
              <Calendar className="w-3.5 h-3.5 shrink-0" />
              <span>
                {tr.start_date} — {tr.end_date}
              </span>
              {tr.base_city_name && <span>• {tr.base_city_name}</span>}
            </div>
          </button>

          <div className="flex items-center gap-1.5 shrink-0">
            {onEditTrip && (
              <button
                type="button"
                aria-label={`Настройки ${tr.name}`}
                data-testid={`hub-edit-trip-${tr.slug}`}
                onClick={() => onEditTrip(tr)}
                className="p-1.5 rounded-lg bg-card hover:bg-surface text-muted-foreground hover:text-foreground border border-border"
              >
                <Settings className="w-3.5 h-3.5" />
              </button>
            )}
            {onTripDeleted && (
              <button
                type="button"
                aria-label={`Удалить ${tr.name}`}
                data-testid={`hub-delete-trip-${tr.slug}`}
                onClick={() =>
                  setConfirmDeleteTrip((prev) =>
                    prev?.slug === tr.slug ? null : tr
                  )
                }
                className="p-1.5 rounded-lg bg-card hover:bg-surface text-red-500 border border-border"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            )}
            <button
              type="button"
              onClick={() => onOpenTrip(tr.slug)}
              className="inline-flex items-center gap-1 text-xs font-semibold text-primary ps-1"
            >
              <span>{isArchive ? "Архив (Д1)" : "Открыть"}</span>
              <ChevronRight className="w-4 h-4" />
            </button>
          </div>
        </div>

        {isConfirming && (
          <div
            data-testid={`hub-confirm-delete-${tr.slug}`}
            className="p-2.5 rounded-xl bg-card border border-red-500/60 flex flex-wrap items-center justify-between gap-2 text-xs"
          >
            <span className="inline-flex items-center gap-1.5 font-semibold text-red-500">
              <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
              <span>Удалить поездку «{tr.name}» навсегда?</span>
            </span>
            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={() => setConfirmDeleteTrip(null)}
                className="px-2.5 py-1 rounded-lg bg-surface text-foreground border border-border font-semibold"
              >
                Отмена
              </button>
              <button
                type="button"
                data-testid={`hub-confirm-delete-yes-${tr.slug}`}
                disabled={deletingSlug === tr.slug}
                onClick={() => void handleDeleteTripConfirmed(tr)}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-accent text-accent-foreground font-bold disabled:opacity-50"
              >
                {deletingSlug === tr.slug && (
                  <Loader2 className="w-3 h-3 animate-spin" />
                )}
                <span>Удалить</span>
              </button>
            </div>
          </div>
        )}
      </div>
    );
  };

  return (
    <section
      data-testid="trip-hub-view"
      className="relative flex-1 w-full h-full overflow-hidden bg-surface flex items-center justify-center p-4"
    >
      {/* Фоновая карта без расхода Google Map Loads */}
      <div className="absolute inset-0 z-0 opacity-45 pointer-events-none">
        <MapContainer
          center={browserCoords || [45.4642, 12.3155]}
          zoom={6}
          zoomControl={false}
          attributionControl={false}
          className="w-full h-full"
        >
          <TileLayer url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png" />
          <HubGeolocationCenterer coords={browserCoords} />
        </MapContainer>
      </div>

      {/* Центральная карточка Trip Hub */}
      <div className="relative z-10 w-full max-w-xl max-h-[86vh] overflow-y-auto rounded-2xl bg-card/95 backdrop-blur-md border border-border shadow-2xl p-5 space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
          <div className="space-y-1">
            <div className="inline-flex items-center gap-2 text-lg font-bold text-foreground">
              <Compass className="w-5 h-5 text-primary" />
              <span>Trip Hub — Ваши путешествия</span>
            </div>
            <p className="text-xs text-muted-foreground">
              Создайте новую городскую или автомобильную поездку либо откройте маршрут из архива.
            </p>
          </div>

          <button
            type="button"
            data-testid="hub-create-trip-btn"
            onClick={onOpenCreateWizard}
            className="w-full sm:w-auto inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl bg-accent text-accent-foreground text-xs font-bold shadow-sm"
          >
            <FolderPlus className="w-4 h-4 shrink-0" />
            <span>Создать новую поездку</span>
          </button>
        </div>

        {/* Секция 1: Активные и будущие поездки */}
        {currentAndFuture.length > 0 && (
          <div
            data-testid="hub-upcoming-section"
            className="space-y-2"
          >
            <h2 className="text-xs font-bold uppercase tracking-wide text-primary">
              Активные и будущие поездки ({currentAndFuture.length})
            </h2>
            <div className="space-y-2">
              {currentAndFuture.map((tr) => renderTripRow(tr, false))}
            </div>
          </div>
        )}

        {/* Секция 2: Архив прошлых поездок */}
        <div
          data-testid="hub-archive-section"
          className="space-y-2"
        >
          <h2 className="inline-flex items-center gap-1.5 text-xs font-bold uppercase tracking-wide text-muted-foreground">
            <Archive className="w-3.5 h-3.5" />
            <span>Архив прошлых поездок ({archivedTrips.length})</span>
          </h2>
          {archivedTrips.length === 0 ? (
            <div className="p-4 rounded-xl bg-surface border border-border text-xs text-muted-foreground text-center">
              В архиве пока нет завершенных поездок.
            </div>
          ) : (
            <div className="space-y-2">
              {archivedTrips.map((tr) => renderTripRow(tr, true))}
            </div>
          )}
        </div>
      </div>
    </section>
  );
};
