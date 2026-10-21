/**
 * Компонент расписания и симуляции маршрута дня `DayTimelineSheet`.
 * Использует подкомпонент `DayStopCard` для отображения остановок, двусторонней
 * синхронизации с картой (`scrollIntoView` / `flyTo`), бейджиков `🔀 Альтернатива`,
 * быстрого редактирования времени осмотра (`-15` / `+15` мин) и разрешения конфликтов.
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  BedDouble,
  BookOpen,
  ChevronDown,
  ChevronUp,
  Clock,
  ExternalLink as ExternalLinkIcon,
  Eye,
  RotateCcw,
  Search,
  Sparkles,
  Sunset,
} from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import {
  CalculateRouteResponse,
  HotelLinksResponse,
  Place,
  RouteStopETA,
} from "../types";
import { DayStopCard } from "./DayStopCard";

const BASE_NUM_REGEX = /^\s*(\d+\.\d+)\s*([a-zA-Zа-яА-ЯёЁ])?(?:\.|\b)/;

/** Извлекает базовый номер `X.Y` из названия точки, если он есть. */
function getBaseNumber(name: str): string | null {
  const m = BASE_NUM_REGEX.exec(name);
  return m ? m[1] : null;
}

type str = string;

export interface DayTimelineSheetProps {
  activeDay: number;
  places: Place[];
  routeResult: CalculateRouteResponse | null;
  previewPlaceId: number | null;
  onSetPreviewPlaceId: (id: number | null) => void;
  onTogglePlaceActive: (place: Place, active: boolean) => Promise<void>;
  onSwitchAlternative?: (
    place: Place,
    siblingPlaces: Place[]
  ) => Promise<void>;
  onChangeDuration?: (place: Place, newDurationMin: number) => Promise<void>;
  onRenamePlace?: (place: Place, newName: string) => Promise<void>;
  onDeletePlace?: (place: Place) => Promise<void>;
  onReorderPlaces?: (dayNumber: number, orderedIds: number[]) => Promise<void>;
  onForceKeepPlace: (place: Place) => Promise<void>;

  onSkipPlace: (place: Place, reason: string) => Promise<void>;
  onPostponePlace: (place: Place, targetDay: number) => Promise<void>;
  onRestoreSkippedPlace: (place: Place) => Promise<void>;
  onOpenPlaceModal: (place: Place) => void;
  focusedPlaceId?: number | null;
  selectedLegStopId?: number | null;
  onFocusPlace?: (place: Place) => void;
  onSelectLeg?: (stopPlaceId: number | null) => void;
  hotelLinks: HotelLinksResponse | null;
  onLoadHotelLinks: () => Promise<void>;
  t: TranslationDictionary;
}

/**
 * Отображает панель маршрута выбранного дня (Split-View / Bottom Sheet).
 *
 * @param props Свойства `DayTimelineSheetProps`.
 * @returns JSX-элемент таймлайна дня.
 */
export const DayTimelineSheet: React.FC<DayTimelineSheetProps> = ({
  activeDay,
  places,
  routeResult,
  previewPlaceId,
  onSetPreviewPlaceId,
  onTogglePlaceActive,
  onSwitchAlternative,
  onChangeDuration,
  onRenamePlace,
  onDeletePlace,
  onReorderPlaces,
  onForceKeepPlace,
  onSkipPlace,
  onPostponePlace,
  onRestoreSkippedPlace,
  onOpenPlaceModal,
  focusedPlaceId = null,
  selectedLegStopId = null,
  onFocusPlace,
  onSelectLeg,
  hotelLinks,
  onLoadHotelLinks,
  t,
}) => {
  const [showSkipped, setShowSkipped] = useState(false);
  const [draggedPlaceId, setDraggedPlaceId] = useState<number | null>(null);
  const [dragOverPlaceId, setDragOverPlaceId] = useState<number | null>(null);
  const cardRefs = useRef<Record<number, HTMLDivElement | null>>({});


  const stopEtaMap = new Map<number, RouteStopETA>();
  routeResult?.stops.forEach((s) => stopEtaMap.set(s.place_id, s));

  const selectedLegStop =
    selectedLegStopId !== null ? stopEtaMap.get(selectedLegStopId) : undefined;
  const legEndpointIds = new Set<number>();
  if (selectedLegStop) {
    legEndpointIds.add(selectedLegStop.place_id);
    if (selectedLegStop.prev_place_id) {
      legEndpointIds.add(selectedLegStop.prev_place_id);
    }
  }

  useEffect(() => {
    const targetId = selectedLegStopId ?? focusedPlaceId;
    if (!targetId) return;
    const el = cardRefs.current[targetId];
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [focusedPlaceId, selectedLegStopId]);

  const dayPlaces = useMemo(
    () =>
      places
        .filter(
          (p) =>
            p.day_number === activeDay ||
            p.postponed_from_day === activeDay ||
            p.id === previewPlaceId
        )
        .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id),
    [places, activeDay, previewPlaceId]
  );

  // Группируем точки с одинаковым номером X.Y (например 1.4/1.4а, 3.14а/3.14б) как взаимоисключающие альтернативы
  const baseNumGroups = useMemo(() => {
    const map = new Map<string, Place[]>();
    for (const p of dayPlaces) {
      const bnum = getBaseNumber(p.name);
      if (bnum) {
        const arr = map.get(bnum) || [];
        arr.push(p);
        map.set(bnum, arr);
      }
    }
    return map;
  }, [dayPlaces]);

  const getAlternativeInfo = (
    place: Place
  ): { label: string | null; siblings: Place[] } => {
    const bnum = getBaseNumber(place.name);
    const siblings = bnum ? baseNumGroups.get(bnum) || [] : [];
    const nLow = place.name.toLowerCase();
    const hasAltKeyword =
      /опц\s*\d|опция|вариант\s*\d|альтернатив|\bили\b/.test(nLow);

    if (siblings.length >= 2) {
      return {
        label: `Альтернатива ${bnum}`,
        siblings: siblings.filter((s) => s.id !== place.id),
      };
    }
    if (hasAltKeyword) {
      return { label: "Альтернатива", siblings: [] };
    }
    return { label: null, siblings: [] };
  };

  const visiblePlaces = dayPlaces.filter(
    (p) => p.status !== "skipped" || showSkipped
  );
  const skippedPlaces = dayPlaces.filter((p) => p.status === "skipped");

  const handleDropOnCard = async (targetPlaceId: number) => {
    setDragOverPlaceId(null);
    if (
      draggedPlaceId === null ||
      draggedPlaceId === targetPlaceId ||
      !onReorderPlaces
    ) {
      setDraggedPlaceId(null);
      return;
    }
    const ids = visiblePlaces.map((p) => p.id);
    const fromIdx = ids.indexOf(draggedPlaceId);
    const toIdx = ids.indexOf(targetPlaceId);
    setDraggedPlaceId(null);
    if (fromIdx === -1 || toIdx === -1) return;

    const nextIds = [...ids];
    const [moved] = nextIds.splice(fromIdx, 1);
    nextIds.splice(toIdx, 0, moved);
    await onReorderPlaces(activeDay, nextIds);
  };


  const extraCandidates = places.filter(
    (p) =>
      (p.day_number === activeDay || p.day_number === 0) &&
      p.layer_category !== "main" &&
      p.layer_category !== "parking" &&
      !p.is_active_in_route &&
      p.status !== "skipped"
  );

  return (
    <aside className="w-full lg:w-[430px] bg-card border-t lg:border-t-0 lg:border-s border-border flex flex-col max-h-[52vh] lg:max-h-full overflow-y-auto p-3 gap-3">
      <div className="flex flex-wrap items-center justify-between gap-2 bg-surface p-2.5 rounded-xl border border-border">
        <div>
          <h2 className="font-bold text-sm text-foreground">
            {t.dayPrefix} {activeDay}{" "}
            {routeResult?.date_str ? `(${routeResult.date_str})` : ""}
          </h2>
          <div className="flex items-center gap-3 text-xs text-muted-foreground mt-0.5">
            <span className="flex items-center gap-1">
              <Clock className="w-3.5 h-3.5 text-primary" />
              {routeResult ? `${routeResult.total_drive_min} мин в пути` : "—"} (
              {routeResult ? `${routeResult.total_distance_km} км` : "0 км"})
            </span>
            <span className="flex items-center gap-1 text-amber-500 font-medium">
              <Sunset className="w-3.5 h-3.5" />
              Закат: {routeResult?.sunset_time || "16:45"}
            </span>
          </div>
        </div>

        <button
          type="button"
          onClick={onLoadHotelLinks}
          className="flex items-center gap-1 bg-card hover:bg-muted text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold"
        >
          <BedDouble className="w-3.5 h-3.5 text-primary" />
          <span>{t.findEveningHotel}</span>
        </button>
      </div>

      {previewPlaceId && routeResult && (
        <div className="bg-surface border border-border rounded-xl p-2.5 flex items-center justify-between text-xs">
          <div className="flex items-center gap-1.5">
            <Search className="w-3.5 h-3.5 text-primary shrink-0" />
            <span className="font-bold text-primary">Симуляция What-If:</span>{" "}
            <span className="text-foreground font-semibold">
              +{routeResult.detour_delta_min} мин крюк (+
              {routeResult.detour_delta_km} км)
            </span>
          </div>
          <button
            type="button"
            onClick={() => onSetPreviewPlaceId(null)}
            className="text-muted-foreground hover:text-foreground underline ms-2"
          >
            Сбросить
          </button>
        </div>
      )}

      {hotelLinks && hotelLinks.day_number === activeDay && (
        <div className="bg-surface border border-border rounded-xl p-2.5 text-xs flex flex-col gap-1.5">
          <div className="font-semibold text-foreground flex items-center gap-1.5">
            <BedDouble className="w-3.5 h-3.5 text-primary shrink-0" />
            <span>
              Ночлег у «{hotelLinks.anchor_place_name}» (4 взр.,{" "}
              {hotelLinks.checkin}):
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <a
              href={hotelLinks.booking_url}
              target="_blank"
              rel="noreferrer"
              className="flex items-center gap-1 bg-card hover:bg-muted text-primary border border-border rounded-lg px-2.5 py-1 font-semibold"
            >
              <span>Booking.com (4 взр.)</span>
              <ExternalLinkIcon className="w-3 h-3" />
            </a>
            <a
              href={hotelLinks.google_hotels_url}
              target="_blank"
              rel="noreferrer"
              className="flex items-center gap-1 bg-card hover:bg-muted text-primary border border-border rounded-lg px-2.5 py-1 font-semibold"
            >
              <span>Google Hotels</span>
              <ExternalLinkIcon className="w-3 h-3" />
            </a>
          </div>
        </div>
      )}

      <div className="flex flex-col gap-2">
        {visiblePlaces.map((place) => {
          const altInfo = getAlternativeInfo(place);
          return (
            <DayStopCard
              key={place.id}
              place={place}
              activeDay={activeDay}
              etaInfo={stopEtaMap.get(place.id)}
              previewPlaceId={previewPlaceId}
              isHighlighted={
                focusedPlaceId === place.id || legEndpointIds.has(place.id)
              }
              isLegSelected={selectedLegStopId === place.id}
              isDragOver={
                dragOverPlaceId === place.id && draggedPlaceId !== place.id
              }
              alternativeLabel={altInfo.label}
              cardRef={(el) => {
                cardRefs.current[place.id] = el;
              }}
              onFocusPlace={(pl) => onFocusPlace?.(pl)}
              onSelectLeg={(pid) =>
                onSelectLeg?.(selectedLegStopId === pid ? null : pid)
              }
              onTogglePlaceActive={onTogglePlaceActive}
              onSwitchAlternative={
                onSwitchAlternative
                  ? (pl) => onSwitchAlternative(pl, altInfo.siblings)
                  : undefined
              }
              onChangeDuration={onChangeDuration}
              onRenamePlace={onRenamePlace}
              onDeletePlace={onDeletePlace}
              onDragStartCard={(pid) => setDraggedPlaceId(pid)}
              onDragOverCard={(e, pid) => {
                e.preventDefault();
                if (dragOverPlaceId !== pid) setDragOverPlaceId(pid);
              }}
              onDropOnCard={handleDropOnCard}
              onDragEndCard={() => {
                setDraggedPlaceId(null);
                setDragOverPlaceId(null);
              }}
              onForceKeepPlace={onForceKeepPlace}

              onSkipPlace={onSkipPlace}
              onPostponePlace={onPostponePlace}
              onOpenPlaceModal={onOpenPlaceModal}
              t={t}
            />
          );
        })}
      </div>

      {extraCandidates.length > 0 && (
        <div className="border-t border-border pt-2">
          <div className="text-xs font-semibold text-muted-foreground mb-1.5 flex items-center gap-1">
            <Sparkles className="w-3.5 h-3.5 text-primary shrink-0" />
            <span>Опции, колыбы и развлечения ({t.tryInRoute}):</span>
          </div>
          <div className="flex flex-col gap-1.5">
            {extraCandidates.map((cand) => {
              const isPreviewed = previewPlaceId === cand.id;
              return (
                <div
                  key={cand.id}
                  className={`flex items-center justify-between gap-2 bg-surface border rounded-lg px-2.5 py-1.5 text-xs ${
                    isPreviewed ? "border-primary ring-1 ring-primary" : "border-border"
                  }`}
                >
                  <button
                    type="button"
                    onClick={() => onFocusPlace?.(cand)}
                    className="font-medium text-foreground hover:text-primary text-start truncate"
                  >
                    {cand.name}
                  </button>
                  <div className="flex items-center gap-1 shrink-0">
                    <button
                      type="button"
                      onClick={() => onOpenPlaceModal(cand)}
                      className="flex items-center gap-1 bg-card hover:bg-muted text-foreground border border-border rounded px-1.5 py-0.5 font-medium"
                    >
                      <BookOpen className="w-3 h-3 text-primary" />
                      <span>Гид</span>
                    </button>
                    <button
                      type="button"
                      onClick={() =>
                        onSetPreviewPlaceId(isPreviewed ? null : cand.id)
                      }
                      className={`flex items-center gap-1 border rounded px-2 py-0.5 font-semibold transition-colors ${
                        isPreviewed
                          ? "bg-accent text-primary-foreground border-primary"
                          : "bg-card hover:bg-muted text-primary border-border"
                      }`}
                    >
                      <Sparkles className="w-3 h-3" />
                      <span>
                        {isPreviewed ? t.removeFromPreview : t.tryInRoute}
                      </span>
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      )}

      <div className="border-t border-border pt-2 flex flex-col gap-2">
        <button
          type="button"
          onClick={() => setShowSkipped((v) => !v)}
          className="flex items-center justify-between w-full bg-surface hover:bg-muted text-muted-foreground border border-border rounded-lg px-3 py-1.5 text-xs font-medium"
        >
          <span className="flex items-center gap-1.5">
            <Eye className="w-3.5 h-3.5" />
            {t.showSkipped} ({skippedPlaces.length})
          </span>
          {showSkipped ? (
            <ChevronUp className="w-3.5 h-3.5" />
          ) : (
            <ChevronDown className="w-3.5 h-3.5" />
          )}
        </button>

        {showSkipped &&
          skippedPlaces.map((sp) => (
            <div
              key={sp.id}
              className="flex items-center justify-between bg-surface border border-border rounded-lg px-2.5 py-1.5 text-xs"
            >
              <div>
                <div className="font-semibold text-foreground">{sp.name}</div>
                <div className="text-muted-foreground">
                  Причина: {sp.skip_reason || "Пропущено"}
                </div>
              </div>
              <button
                type="button"
                onClick={() => onRestoreSkippedPlace(sp)}
                className="flex items-center gap-1 bg-card hover:bg-muted text-green-500 border border-border rounded px-2 py-1 font-semibold"
              >
                <RotateCcw className="w-3 h-3" />
                <span>Вернуть</span>
              </button>
            </div>
          ))}
      </div>
    </aside>
  );
};
