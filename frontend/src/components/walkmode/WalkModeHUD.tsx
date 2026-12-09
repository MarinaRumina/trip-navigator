/**
 * Полевой интерфейс на ходу «В поездке» (`WalkModeHUD`).
 *
 * При включении `Walk Mode` скрывает панели редактирования (держа карту постоянно смонтированной в DOM)
 * и оставляет чистый экран под управление одной рукой:
 * - Карточка текущей/следующей не посещенной точки маршрута;
 * - Таймер/индикатор времени до `last_entry` или заката (`Astral`);
 * - 4 крупные кнопки под один палец: `Навигация` (от живого GPS через `via`-точки),
 *   `Билет / QR` (мгновенно из офлайн `Cache Storage`), `Аудио-гид` (`TTS`), `Посещено`;
 * - Плавающая кнопка радара «Свободный час / Что рядом».
 */
import React from "react";
import {
  CheckCircle2,
  Compass,
  Navigation,
  QrCode,
  Square,
  Sunset,
  Volume2,
  X,
} from "lucide-react";
import { useOfflineTicketsCache } from "../../hooks/useOfflineTicketsCache";
import { useSpeechGuide } from "../../hooks/useSpeechGuide";
import {
  fetchPlaceTickets,
  getTicketFileDownloadUrl,
} from "../../services/ticketsAndImportsApi";
import { Place } from "../../types";
import {
  CityDayStop,
  CityDayWeatherAndDaylight,
  CityRouteLeg,
} from "../../types/cityMode";

export interface WalkModeHUDProps {
  tripSlug: string;
  stops: CityDayStop[];
  legs: CityRouteLeg[];
  placesById: Record<number, Place>;
  weatherAndDaylight: CityDayWeatherAndDaylight | null;
  onOpenLiveLegNavigation: (legId: number) => Promise<void>;
  onMarkStopVisited: (stopId: number) => Promise<void>;
  onOpenPlaceDetail: (placeId: number) => void;
  onOpenNearbyRadar: () => void;
}

/**
 * Вычисляет остаток времени в формате «ч мин» от текущего часа (или `ETA`) до целевого `HH:MM`.
 */
function formatRemainingWindow(referenceHHMM: string | null, targetHHMM: string | undefined): string | null {
  if (!targetHHMM) return null;
  const now = new Date();
  const refParts = referenceHHMM ? referenceHHMM.split(":").map(Number) : [now.getHours(), now.getMinutes()];
  const tgtParts = targetHHMM.split(":").map(Number);
  if (refParts.length < 2 || tgtParts.length < 2) return null;
  const diffMin = tgtParts[0] * 60 + tgtParts[1] - (refParts[0] * 60 + refParts[1]);
  if (diffMin <= 0) return `Дедлайн ${targetHHMM}`;
  const h = Math.floor(diffMin / 60);
  const m = diffMin % 60;
  return h > 0 ? `До ${targetHHMM} (${h} ч ${m} мин)` : `До ${targetHHMM} (${m} мин)`;
}

/**
 * Рендерит нижний HUD полевого режима и плавающую кнопку «Свободный час».
 */
export const WalkModeHUD: React.FC<WalkModeHUDProps> = ({
  tripSlug,
  stops,
  legs,
  placesById,
  weatherAndDaylight,
  onOpenLiveLegNavigation,
  onMarkStopVisited,
  onOpenPlaceDetail,
  onOpenNearbyRadar,
}) => {
  const speech = useSpeechGuide();
  const offlineTickets = useOfflineTicketsCache();

  // Находим текущую/следующую не посещенную остановку (пропуская утренний старт из отеля)
  const activeStop =
    stops.find((st) => {
      if (st.stop_role === "anchor_start") return false;
      const pl = st.place_id ? placesById[st.place_id] : undefined;
      return pl?.visit_status !== "visited";
    }) || stops[stops.length - 1] || null;

  const activePlace = activeStop?.place_id
    ? placesById[activeStop.place_id]
    : undefined;

  // Находим входящий переход к этой остановке для кнопки «Навигация»
  const incomingLeg = activeStop
    ? legs.find((l) => l.to_stop_id === activeStop.id) || legs[0] || null
    : null;

  const deadlineWarning = activeStop?.validation_warnings.find(
    (w) => w.last_entry_time
  );
  const countdownText =
    formatRemainingWindow(
      activeStop?.calculated_eta || null,
      deadlineWarning?.last_entry_time || weatherAndDaylight?.sunset_time
    );

  const handleOpenNavigation = async () => {
    if (incomingLeg) {
      await onOpenLiveLegNavigation(incomingLeg.id);
      return;
    }
    if (activeStop) {
      const url = `https://www.google.com/maps/dir/?api=1&destination=${activeStop.lat},${activeStop.lng}&travelmode=walking`;
      window.open(url, "_blank", "noopener,noreferrer");
    }
  };

  const handleOpenTicketFast = async () => {
    if (!activeStop?.place_id) return;
    try {
      const list = await fetchPlaceTickets(tripSlug, activeStop.place_id);
      const withFile = list.find((t) => Boolean(t.file_path));
      if (withFile) {
        const fileUrl = getTicketFileDownloadUrl(tripSlug, withFile.id);
        await offlineTickets.openTicketOfflineFirst(fileUrl);
        return;
      }
    } catch {
      /* В офлайне откроем карточку места с кэшированными билетами */
    }
    onOpenPlaceDetail(activeStop.place_id);
  };

  const handleToggleAudioGuide = () => {
    if (speech.isPlaying) {
      speech.stopSpeech();
      return;
    }
    const text = [
      activePlace?.ai_practical_tips,
      activePlace?.ai_story,
      activePlace?.user_notes,
    ]
      .filter(Boolean)
      .join("\n\n");
    if (text) {
      speech.playText(text);
    } else if (activeStop?.place_id) {
      onOpenPlaceDetail(activeStop.place_id);
    }
  };

  return (
    <>
      {/* Плавающая кнопка радара «Свободный час / Что рядом» */}
      <button
        type="button"
        data-testid="walk-mode-nearby-radar-btn"
        onClick={onOpenNearbyRadar}
        className="absolute top-3 end-3 z-[520] inline-flex items-center gap-1.5 px-3.5 py-2 rounded-full bg-card hover:bg-muted text-foreground border border-border shadow-lg text-xs font-bold"
      >
        <Compass className="w-4 h-4 text-primary" />
        <span>Свободный час / Что рядом</span>
      </button>

      {/* Нижняя карточка текущего шага с 4 крупными кнопками под один палец */}
      <div
        data-testid="walk-mode-hud"
        className="absolute bottom-3 inset-x-3 sm:max-w-lg sm:mx-auto z-[520] rounded-2xl bg-card/95 backdrop-blur-md border border-border shadow-2xl p-3.5 space-y-3"
      >
        {activeStop ? (
          <>
            <div className="flex items-start justify-between gap-2">
              <div className="min-w-0">
                <div className="text-[11px] font-semibold uppercase tracking-wide text-primary">
                  Следующая цель маршрута
                </div>
                <div className="text-base font-bold text-foreground truncate">
                  {activeStop.title}
                </div>
                <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground mt-0.5">
                  {activeStop.calculated_eta && (
                    <span className="font-semibold text-foreground">
                      ETA {activeStop.calculated_eta}
                    </span>
                  )}
                  {countdownText && (
                    <span className="inline-flex items-center gap-1 text-amber-500 font-semibold">
                      <Sunset className="w-3.5 h-3.5" />
                      <span>{countdownText}</span>
                    </span>
                  )}
                </div>
              </div>
            </div>

            <div className="grid grid-cols-2 sm:grid-cols-4 gap-2 text-xs font-bold">
              <button
                type="button"
                data-testid="walk-btn-navigation"
                onClick={handleOpenNavigation}
                className="flex flex-col items-center justify-center gap-1 py-2.5 px-2 rounded-xl bg-accent text-accent-foreground shadow-sm"
              >
                <Navigation className="w-4 h-4" />
                <span>Навигация</span>
              </button>

              <button
                type="button"
                data-testid="walk-btn-ticket"
                disabled={!activeStop.place_id}
                onClick={handleOpenTicketFast}
                className="flex flex-col items-center justify-center gap-1 py-2.5 px-2 rounded-xl bg-surface hover:bg-muted text-foreground border border-border disabled:opacity-40"
              >
                <QrCode className="w-4 h-4 text-primary" />
                <span>Билет / QR</span>
              </button>

              <button
                type="button"
                data-testid="walk-btn-audio"
                onClick={handleToggleAudioGuide}
                className="flex flex-col items-center justify-center gap-1 py-2.5 px-2 rounded-xl bg-surface hover:bg-muted text-foreground border border-border"
              >
                {speech.isPlaying ? (
                  <>
                    <Square className="w-4 h-4 text-red-500" />
                    <span>Стоп</span>
                  </>
                ) : (
                  <>
                    <Volume2 className="w-4 h-4 text-primary" />
                    <span>Аудио-гид</span>
                  </>
                )}
              </button>

              <button
                type="button"
                data-testid="walk-btn-visited"
                onClick={() => onMarkStopVisited(activeStop.id)}
                className="flex flex-col items-center justify-center gap-1 py-2.5 px-2 rounded-xl bg-surface hover:bg-muted text-green-500 border border-border"
              >
                <CheckCircle2 className="w-4 h-4" />
                <span>Посещено</span>
              </button>
            </div>
          </>
        ) : (
          <div className="text-xs text-muted-foreground text-center py-2">
            В плане этого дня нет активных точек. Нажмите «Свободный час», чтобы найти открытые места рядом.
          </div>
        )}
      </div>

      {/* Мгновенный офлайн-просмотрщик билета прямо из Walk Mode */}
      {offlineTickets.activeViewerUrl && (
        <div className="fixed inset-0 z-[1300] bg-background/90 backdrop-blur-sm flex items-center justify-center p-3">
          <div className="w-full max-w-xl rounded-2xl bg-card border border-border shadow-xl p-3 space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-foreground">
                Билет / QR (офлайн-кэш)
              </span>
              <button
                type="button"
                onClick={offlineTickets.closeViewer}
                className="p-1 rounded-lg bg-surface text-foreground"
              >
                <X className="w-4 h-4" />
              </button>
            </div>
            {offlineTickets.activeViewerMime.includes("pdf") ? (
              <iframe
                title="PDF билет"
                src={offlineTickets.activeViewerUrl}
                className="w-full h-[70vh] rounded-xl border border-border bg-surface"
              />
            ) : (
              <img
                src={offlineTickets.activeViewerUrl}
                alt="QR-код билета"
                className="max-h-[70vh] mx-auto rounded-xl border border-border object-contain"
              />
            )}
          </div>
        </div>
      )}
    </>
  );
};
