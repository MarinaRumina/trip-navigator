/**
 * Компонент расписания и симуляции маршрута дня `DayTimelineSheet`.
 * Использует подкомпонент `DayStopCard` для отображения остановок, двусторонней
 * синхронизации с картой (`scrollIntoView` / `flyTo`), бейджиков `Альтернатива`,
 * быстрого редактирования времени осмотра (`-15` / `+15` мин) и разрешения конфликтов.
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  BedDouble,
  BookOpen,
  Check,
  CheckSquare,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  Clock,
  CloudSun,
  ExternalLink as ExternalLinkIcon,
  Eye,
  MessageCircle,
  RotateCcw,
  Route,
  Search,
  Send,
  Sparkles,
  Sunset,
  Undo2,
  X,
} from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import {
  CalculateRouteResponse,
  HotelLinksResponse,
  LayerCategory,
  Place,
  PlaceLayer,
  RouteSegmentGroup,
  RouteStopETA,
  StopWeatherInfo,
  TransportMode,
} from "../types";
import { NavCoord } from "../utils/navigationLinks";
import { BranchPresetBar } from "./BranchPresetBar";
import { DayStopCard } from "./DayStopCard";
import { SHOW_WHATSAPP_SHARE } from "./MorningBriefingModal";
import { PlaceRatingPriceBadges } from "./PlaceLayerSelector";
import {
  cleanPlaceTitle,
  FollowingStopOption,
  getContinuousGroupPlaces,
  ROUTE_GROUP_COLORS,
  RouteGroupHeader,
  RouteMultiSelectBar,
} from "./RouteGroupBar";

const BASE_NUM_REGEX = /^\s*(\d+\.\d+)\s*([a-zA-Zа-яА-ЯёЁ])?(?:\.|\b)/;

/** Извлекает базовый номер `X.Y` из названия точки, если он есть. */
function getBaseNumber(name: str): string | null {
  const m = BASE_NUM_REGEX.exec(name);
  return m ? m[1] : null;
}

type str = string;

/** Допустимые фиксированные положения высоты нижней шторки (Bottom Sheet) на мобильных экранах (% vh). */
export type BottomSheetSnap = 30 | 50 | 100;

/**
 * Вычисляет следующую ступень высоты шторки (`30 -> 50 -> 100 -> 30`) при быстром тапе по ручке.
 *
 * @param current Текущее положение шторки (`30`, `50` или `100`).
 * @returns Следующее положение шторки `BottomSheetSnap`.
 */
export function getNextSheetSnapOnTap(
  current: BottomSheetSnap
): BottomSheetSnap {
  if (current === 30) return 50;
  if (current === 50) return 100;
  return 30;
}

/**
 * Вычисляет новое положение шторки (`30`, `50` или `100`) по вертикальному смещению пальца/мыши (`deltaY = startY - currentY`).
 *
 * @param startSnap Исходное положение шторки до начала перетаскивания.
 * @param deltaY Вертикальное смещение в пикселях (`> 0` — вверх, `< 0` — вниз).
 * @returns Новое положение шторки `BottomSheetSnap`.
 */
export function resolveSheetSnapFromDrag(
  startSnap: BottomSheetSnap,
  deltaY: number
): BottomSheetSnap {
  if (Math.abs(deltaY) < 12) {
    return getNextSheetSnapOnTap(startSnap);
  }
  if (deltaY >= 140) return 100;
  if (deltaY <= -140) return 30;
  if (deltaY > 0) {
    return startSnap === 30 ? 50 : 100;
  }
  return startSnap === 100 ? 50 : 30;
}

export interface DayTimelineSheetProps {
  activeDay: number;
  places: Place[];
  weatherByPlaceId?: Record<number, StopWeatherInfo>;
  layers?: PlaceLayer[];
  routeResult: CalculateRouteResponse | null;
  previewPlaceId: number | null;
  onSetPreviewPlaceId: (id: number | null) => void;
  onAcceptPreviewPlace?: (placeId: number) => Promise<void>;
  onTogglePlaceActive: (place: Place, active: boolean) => Promise<void>;
  onSwitchAlternative?: (
    place: Place,
    siblingPlaces: Place[]
  ) => Promise<void>;
  onApplyBranchPreset?: (
    branchGroup: string,
    mode: "option1" | "option2" | "both",
    groupPlaces: Place[]
  ) => Promise<void>;
  onChangeDuration?: (place: Place, newDurationMin: number) => Promise<void>;
  onChangeLayer?: (place: Place, newLayerSlug: LayerCategory) => Promise<void>;
  onCreateCustomLayer?: (payload: {
    title_ru: string;
    default_duration_min: number;
    default_transport_mode: TransportMode;
  }) => Promise<PlaceLayer | void>;
  onChangeTransportMode?: (
    place: Place,
    nextMode: TransportMode
  ) => Promise<void>;
  onRenamePlace?: (place: Place, newName: string) => Promise<void>;
  onDeletePlace?: (place: Place) => Promise<void>;
  onReorderPlaces?: (dayNumber: number, orderedIds: number[]) => Promise<void>;
  onUnloopDay?: (dayNumber: number) => Promise<void>;
  onForceKeepPlace: (place: Place) => Promise<void>;

  onSkipPlace: (place: Place, reason: string) => Promise<void>;
  onPostponePlace: (place: Place, targetDay: number) => Promise<void>;
  onRestoreSkippedPlace: (place: Place) => Promise<void>;
  onOpenPlaceModal: (place: Place) => void;
  onOpenMorningBriefing?: () => void;
  onShareDayWhatsApp?: () => void;
  onShareDayTelegram?: () => void;
  focusedPlaceId?: number | null;
  selectedLegStopId?: number | null;
  onFocusPlace?: (place: Place) => void;
  onSelectLeg?: (stopPlaceId: number | null) => void;
  routeGroups?: RouteSegmentGroup[];
  selectedPlaceIds?: number[];
  selectedGroupId?: number | null;
  isMultiSelectMode?: boolean;
  onToggleMultiSelectMode?: () => void;
  onSelectPlaceMulti?: (
    place: Place,
    modifiers: { ctrlKey: boolean; metaKey: boolean; shiftKey: boolean }
  ) => void;
  onLongPressPlace?: (place: Place) => void;
  onClearMultiSelect?: () => void;
  onSelectGroup?: (groupId: number | null) => void;
  onCreateRouteGroup?: (
    title: string,
    color: string,
    placeIds: number[]
  ) => Promise<void>;
  onAddPlacesToGroup?: (groupId: number, placeIds: number[]) => Promise<void>;
  onRemovePlaceFromGroup?: (groupId: number, placeId: number) => Promise<void>;
  onToggleCollapseGroup?: (group: RouteSegmentGroup) => Promise<void>;
  onDeleteRouteGroup?: (group: RouteSegmentGroup) => Promise<void>;
  canUndo?: boolean;
  undoLabel?: string | null;
  onUndo?: () => void;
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
  weatherByPlaceId,
  layers,
  routeResult,
  previewPlaceId,
  onSetPreviewPlaceId,
  onAcceptPreviewPlace,
  onTogglePlaceActive,
  onSwitchAlternative,
  onApplyBranchPreset,
  onChangeDuration,
  onChangeLayer,
  onCreateCustomLayer,
  onChangeTransportMode,
  onRenamePlace,
  onDeletePlace,
  onReorderPlaces,
  onUnloopDay,
  onForceKeepPlace,
  onSkipPlace,
  onPostponePlace,
  onRestoreSkippedPlace,
  onOpenPlaceModal,
  onOpenMorningBriefing,
  onShareDayWhatsApp,
  onShareDayTelegram,
  focusedPlaceId = null,
  selectedLegStopId = null,
  onFocusPlace,
  onSelectLeg,
  routeGroups = [],
  selectedPlaceIds = [],
  selectedGroupId = null,
  isMultiSelectMode = false,
  onToggleMultiSelectMode,
  onSelectPlaceMulti,
  onLongPressPlace,
  onClearMultiSelect,
  onSelectGroup,
  onCreateRouteGroup,
  onAddPlacesToGroup,
  onRemovePlaceFromGroup,
  onToggleCollapseGroup,
  onDeleteRouteGroup,
  canUndo = false,
  undoLabel = null,
  onUndo,
  hotelLinks,
  onLoadHotelLinks,
  t,
}) => {
  const [showSkipped, setShowSkipped] = useState(false);
  const [draggedPlaceId, setDraggedPlaceId] = useState<number | null>(null);
  const [dragOverPlaceId, setDragOverPlaceId] = useState<number | null>(null);
  const [sheetSnap, setSheetSnap] = useState<BottomSheetSnap>(50);
  const [isDesktopCollapsed, setIsDesktopCollapsed] = useState(false);
  const sheetDragStartYRef = useRef<number | null>(null);
  const sheetDragStartSnapRef = useRef<BottomSheetSnap>(50);
  const handledByPointerRef = useRef(false);
  const cardRefs = useRef<Record<number, HTMLDivElement | null>>({});

  const dayGroups = useMemo(
    () => routeGroups.filter((g) => g.day_number === activeDay),
    [routeGroups, activeDay]
  );

  const selectedSet = useMemo(
    () => new Set<number>(selectedPlaceIds),
    [selectedPlaceIds]
  );

  const activeGroupObj = useMemo(
    () => dayGroups.find((g) => g.id === selectedGroupId) || null,
    [dayGroups, selectedGroupId]
  );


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

  // Если выбраны 2 или более точек (например #5 и #8), участок всегда включает непрерывную цепочку между ними
  const selectedPlacesOrdered = useMemo(() => {
    const matchingIndices: number[] = [];
    visiblePlaces.forEach((p, idx) => {
      if (selectedSet.has(p.id)) {
        matchingIndices.push(idx);
      }
    });
    if (matchingIndices.length < 2) {
      return matchingIndices.map((i) => visiblePlaces[i]);
    }
    const firstIdx = Math.min(...matchingIndices);
    const lastIdx = Math.max(...matchingIndices);
    return visiblePlaces.slice(firstIdx, lastIdx + 1).filter((p, idx) => {
      const absIdx = firstIdx + idx;
      if (absIdx === firstIdx || absIdx === lastIdx) return true;
      const isPostponed =
        p.postponed_from_day === activeDay && p.day_number !== activeDay;
      return (
        !isPostponed &&
        p.status !== "skipped" &&
        (Boolean(p.is_active_in_route) || p.id === previewPlaceId)
      );
    });
  }, [visiblePlaces, selectedSet, activeDay, previewPlaceId]);

  // Непрерывные цепочки точек для каждой группы участка маршрута (от #Start до #End без пропусков)
  const continuousPlacesByGroupId = useMemo(() => {
    const map = new Map<number, Place[]>();
    for (const grp of dayGroups) {
      map.set(
        grp.id,
        getContinuousGroupPlaces(grp, visiblePlaces, previewPlaceId)
      );
    }
    return map;
  }, [dayGroups, visiblePlaces, previewPlaceId]);

  const activeGroupPlaceIds = useMemo(() => {
    if (!activeGroupObj) return new Set<number>();
    const contPlaces =
      continuousPlacesByGroupId.get(activeGroupObj.id) || [];
    return new Set<number>(
      contPlaces.length > 0
        ? contPlaces.map((p) => p.id)
        : activeGroupObj.place_ids
    );
  }, [activeGroupObj, continuousPlacesByGroupId]);

  // Сквозная порядковая нумерация (#1, #2, #3...) для активных точек маршрута дня
  const stopOrderMap = useMemo(() => {
    const map = new Map<number, number>();
    let seq = 1;
    for (const p of visiblePlaces) {
      const isPostponed =
        p.postponed_from_day === activeDay && p.day_number !== activeDay;
      if (
        !isPostponed &&
        p.status !== "skipped" &&
        (p.is_active_in_route || p.id === previewPlaceId)
      ) {
        map.set(p.id, seq++);
      }
    }
    return map;
  }, [visiblePlaces, activeDay, previewPlaceId]);

  const activeStopsOrdered = useMemo<FollowingStopOption[]>(() => {
    const res: FollowingStopOption[] = [];
    for (const p of visiblePlaces) {
      const stopNum = stopOrderMap.get(p.id);
      if (stopNum != null) {
        res.push({ place: p, stopNumber: stopNum });
      }
    }
    return res;
  }, [visiblePlaces, stopOrderMap]);

  const isMultiSelectFrameActive =
    isMultiSelectMode || selectedPlacesOrdered.length >= 2;
  const hasAnyActiveSelection =
    isMultiSelectMode ||
    selectedPlacesOrdered.length > 0 ||
    selectedGroupId !== null ||
    focusedPlaceId !== null ||
    selectedLegStopId !== null;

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
      (p.is_optional ||
        !["attraction", "main", "parking", "waypoint", "logistics"].includes(
          p.layer_category
        )) &&
      !p.is_active_in_route &&
      p.status !== "skipped"
  );

  // Группировка по branch_group для кнопок пресетов [Вариант 1] | [Вариант 2] | [Включить оба]
  const branchGroupsMap = useMemo(() => {
    const map = new Map<string, Place[]>();
    for (const p of visiblePlaces) {
      if (p.branch_group) {
        const list = map.get(p.branch_group) || [];
        list.push(p);
        map.set(p.branch_group, list);
      }
    }
    return map;
  }, [visiblePlaces]);

  const placeByIdMap = useMemo(() => {
    const map = new Map<number, Place>();
    for (const p of places) map.set(p.id, p);
    return map;
  }, [places]);

  const airportDeadlineWarning = useMemo(() => {
    if (!routeResult) return null;
    const fromWarnings = routeResult.warnings?.find((w) =>
      w.toUpperCase().includes("АЭРОПОРТ")
    );
    if (fromWarnings) return fromWarnings;
    const stopWarn = routeResult.stops.find(
      (s) => s.conflict_type === "airport_deadline"
    );
    return stopWarn?.conflict_reason || null;
  }, [routeResult]);

  const renderedBranchGroups = new Set<string>();

  const handleSheetPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if ((e.target as HTMLElement)?.closest("[data-snap-btn]")) return;
    sheetDragStartYRef.current = e.clientY;
    sheetDragStartSnapRef.current = sheetSnap;
    handledByPointerRef.current = false;
  };

  const handleSheetPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (sheetDragStartYRef.current === null) return;
    const deltaY = sheetDragStartYRef.current - e.clientY;
    if (Math.abs(deltaY) >= 40) {
      setSheetSnap(
        resolveSheetSnapFromDrag(sheetDragStartSnapRef.current, deltaY)
      );
    }
  };

  const handleSheetPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (sheetDragStartYRef.current === null) return;
    const deltaY = sheetDragStartYRef.current - e.clientY;
    sheetDragStartYRef.current = null;
    handledByPointerRef.current = true;
    setSheetSnap(
      resolveSheetSnapFromDrag(sheetDragStartSnapRef.current, deltaY)
    );
  };

  return (
    <div
      data-testid="day-timeline-container"
      className={`fixed inset-x-0 bottom-0 z-30 lg:static lg:z-auto flex items-stretch transition-all duration-200 ${
        sheetSnap === 30
          ? "h-[30vh] max-h-[30vh]"
          : sheetSnap === 50
          ? "h-[50vh] max-h-[50vh]"
          : "h-[92vh] max-h-[92vh]"
      } lg:h-full lg:max-h-full`}
    >
      {/* Кнопка-переключатель боковой панели на больших экранах (lg: справа) */}
      <button
        type="button"
        data-testid="desktop-sidebar-toggle-btn"
        onClick={() => setIsDesktopCollapsed((prev) => !prev)}
        aria-label={
          isDesktopCollapsed
            ? "Развернуть панель точек маршрута"
            : "Свернуть панель точек маршрута вправо"
        }
        title={
          isDesktopCollapsed
            ? "Показать список точек дня"
            : "Скрыть панель вправо (100% экрана под карту)"
        }
        className="hidden lg:flex items-center justify-center self-center -ms-3 z-30 w-6 h-14 rounded-s-xl bg-card hover:bg-muted text-primary border border-e-0 border-border shadow-md transition-colors shrink-0"
      >
        {isDesktopCollapsed ? (
          <ChevronLeft className="w-4 h-4 shrink-0" />
        ) : (
          <ChevronRight className="w-4 h-4 shrink-0" />
        )}
      </button>

      <aside
        data-testid="day-timeline-sheet"
        data-sheet-snap={sheetSnap}
        data-desktop-collapsed={isDesktopCollapsed}
        className={`w-full bg-card border-t lg:border-t-0 lg:border-s flex flex-col h-full overflow-y-auto rounded-t-2xl lg:rounded-none shadow-2xl lg:shadow-none transition-all duration-200 ${
          isDesktopCollapsed
            ? "lg:w-0 lg:p-0 lg:overflow-hidden lg:border-0"
            : "lg:w-[450px] p-3 gap-3"
        } ${
          isMultiSelectFrameActive
            ? "border-primary ring-2 ring-primary/35"
            : "border-border"
        }`}
      >
        {/* Область захвата пальцем (Bottom Sheet Drag Handle) для мобильных и планшетов (< lg) */}
        <div
          data-testid="bottom-sheet-drag-handle"
          onPointerDown={handleSheetPointerDown}
          onPointerMove={handleSheetPointerMove}
          onPointerUp={handleSheetPointerUp}
          className="lg:hidden sticky top-0 z-20 -mx-3 -mt-3 px-3 pt-2 pb-1.5 bg-card border-b border-border flex items-center justify-between gap-2 select-none touch-none cursor-grab active:cursor-grabbing"
        >
          <button
            type="button"
            data-testid="bottom-sheet-tap-pill"
            aria-label="Переключить высоту панели маршрута (30% / 50% / 100%)"
            title="Потяните вверх/вниз или нажмите для переключения высоты (30% -> 50% -> 100%)"
            onClick={() => {
              if (handledByPointerRef.current) {
                handledByPointerRef.current = false;
                return;
              }
              setSheetSnap((prev) => getNextSheetSnapOnTap(prev));
            }}
            className="flex-1 flex flex-col items-center justify-center py-1"
          >
            <span className="w-10 h-1.5 rounded-full bg-muted-foreground/40" />
          </button>

          <div
            data-snap-btn="true"
            className="flex items-center gap-1 shrink-0"
            onClick={(e) => e.stopPropagation()}
          >
            {([30, 50, 100] as BottomSheetSnap[]).map((snapVal) => (
              <button
                key={snapVal}
                type="button"
                data-snap-btn="true"
                data-testid={`sheet-snap-${snapVal}`}
                onClick={() => setSheetSnap(snapVal)}
                className={`px-1.5 py-0.5 rounded text-[10px] font-bold border transition-colors ${
                  sheetSnap === snapVal
                    ? "bg-accent text-primary-foreground border-primary"
                    : "bg-surface text-muted-foreground border-border hover:text-foreground"
                }`}
              >
                {snapVal}%
              </button>
            ))}
          </div>
        </div>

        <div
          className={`flex flex-wrap items-center justify-between gap-2 bg-surface p-2.5 rounded-xl border transition-colors ${
            isMultiSelectFrameActive
              ? "border-primary ring-1 ring-primary/30"
              : "border-border"
          }`}
        >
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
              <span className="flex items-center gap-1 text-amber-800 dark:text-amber-300 font-semibold">
                <Sunset className="w-3.5 h-3.5" />
                Закат: {routeResult?.sunset_time || "16:45"}
              </span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {onOpenMorningBriefing && (
              <button
                type="button"
                onClick={onOpenMorningBriefing}
                data-testid="day-header-briefing-btn"
                aria-label="Сводка дня"
                title="Открыть сводку погоды и маршрута дня"
                className="flex items-center gap-1 bg-card hover:bg-muted text-primary border border-primary/40 rounded-lg px-2 py-1.5 text-xs font-semibold transition-colors"
              >
                <CloudSun className="w-3.5 h-3.5 shrink-0" />
                <span className="hidden sm:inline">Сводка дня</span>
              </button>
            )}

            {SHOW_WHATSAPP_SHARE && onShareDayWhatsApp && (
              <button
                type="button"
                onClick={onShareDayWhatsApp}
                data-testid="day-header-whatsapp-btn"
                aria-label="Отправить сводку дня в WhatsApp"
                title="Отправить сводку дня в WhatsApp"
                className="flex items-center gap-1 bg-card hover:bg-muted text-foreground border border-border rounded-lg px-2 py-1.5 text-xs font-semibold transition-colors"
              >
                <MessageCircle className="w-3.5 h-3.5 text-primary shrink-0" />
                <span className="hidden sm:inline">В WhatsApp</span>
              </button>
            )}

            {onShareDayTelegram && (
              <button
                type="button"
                onClick={onShareDayTelegram}
                data-testid="day-header-telegram-btn"
                aria-label="Отправить сводку дня в Telegram"
                title="Отправить сводку дня в Telegram"
                className="flex items-center gap-1 bg-card hover:bg-muted text-foreground border border-border rounded-lg px-2 py-1.5 text-xs font-semibold transition-colors"
              >
                <Send className="w-3.5 h-3.5 text-primary shrink-0" />
                <span className="hidden sm:inline">В Telegram</span>
              </button>
            )}

            {onUnloopDay && (
              <button
                type="button"
                onClick={() => onUnloopDay(activeDay)}
                aria-label="Распутать петли маршрута"
                title="Автоматически распутать возвратные петли (2-opt), сохраняя старт и финиш дня"
                className="flex items-center gap-1 bg-card hover:bg-muted text-foreground border border-border rounded-lg px-2 py-1.5 text-xs font-semibold transition-colors"
              >
                <Route className="w-3.5 h-3.5 text-primary shrink-0" />
                <span className="hidden sm:inline">Распутать петли</span>
              </button>
            )}

            {onUndo && (
              <button
                type="button"
                onClick={onUndo}
                disabled={!canUndo}
                aria-label="Отменить последнее действие"
                title={
                  undoLabel
                    ? `Отменить: ${undoLabel} (Ctrl+Z / Cmd+Z)`
                    : "Отменить последнее действие (Ctrl+Z / Cmd+Z)"
                }
                className={`flex items-center gap-1 border rounded-lg px-2 py-1.5 text-xs font-semibold transition-colors ${
                  canUndo
                    ? "bg-card hover:bg-muted text-primary border-primary/50"
                    : "bg-card text-muted-foreground border-border opacity-50 cursor-not-allowed"
                }`}
              >
                <Undo2 className="w-3.5 h-3.5 shrink-0" />
                <span className="hidden sm:inline">Отменить</span>
              </button>
            )}

            {onToggleMultiSelectMode && (
              <button
                type="button"
                onClick={onToggleMultiSelectMode}
                aria-label="Режим выбора точек"
                title="Режим выбора нескольких точек для создания участка"
                className={`flex items-center gap-1 border rounded-lg px-2 py-1.5 text-xs font-semibold transition-colors ${
                  isMultiSelectMode
                    ? "bg-accent text-primary-foreground border-primary"
                    : "bg-card hover:bg-muted text-foreground border-border"
                }`}
              >
                <CheckSquare className="w-3.5 h-3.5 shrink-0" />
                <span className="hidden sm:inline">Выбор</span>
              </button>
            )}

            {hasAnyActiveSelection && onClearMultiSelect && (
              <button
                type="button"
                onClick={onClearMultiSelect}
                aria-label="Снять выделение"
                title="Снять выделение точек, сегмента или группы (Esc)"
                className="flex items-center gap-1 bg-card hover:bg-muted text-muted-foreground hover:text-foreground border border-border rounded-lg px-2 py-1.5 text-xs font-semibold"
              >
                <X className="w-3.5 h-3.5 shrink-0" />
                <span className="hidden sm:inline">Снять выделение</span>
              </button>
            )}

            <button
              type="button"
              onClick={onLoadHotelLinks}
              aria-label={t.findEveningHotel}
              title={t.findEveningHotel}
              className="flex items-center gap-1 bg-card hover:bg-muted text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold"
            >
              <BedDouble className="w-3.5 h-3.5 text-primary shrink-0" />
              <span className="hidden sm:inline">{t.findEveningHotel}</span>
            </button>
          </div>
        </div>

      {selectedPlacesOrdered.length >= 2 &&
        onCreateRouteGroup &&
        onAddPlacesToGroup &&
        onClearMultiSelect && (
          <RouteMultiSelectBar
            selectedPlaces={selectedPlacesOrdered}
            routeStops={routeResult?.stops || []}
            dayGroups={dayGroups}
            onCreateGroup={onCreateRouteGroup}
            onAddPlacesToGroup={onAddPlacesToGroup}
            onClearSelection={onClearMultiSelect}
          />
        )}

      {airportDeadlineWarning && (
        <div
          role="alert"
          className="bg-surface border-2 border-red-500 rounded-xl p-2.5 text-xs flex items-center gap-2 text-red-500 font-bold"
        >
          <AlertTriangle className="w-4 h-4 shrink-0" />
          <span>{airportDeadlineWarning}</span>
        </div>
      )}

      {previewPlaceId && routeResult && (
        <div className="bg-surface border border-primary rounded-xl p-2.5 flex flex-wrap items-center justify-between gap-2 text-xs">
          <div className="flex items-center gap-1.5">
            <Search className="w-3.5 h-3.5 text-primary shrink-0" />
            <span className="font-bold text-primary">Симуляция What-If:</span>{" "}
            <span className="text-foreground font-semibold">
              +{routeResult.detour_delta_min} мин крюк (+
              {routeResult.detour_delta_km} км)
            </span>
          </div>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={async () => {
                if (onAcceptPreviewPlace) {
                  await onAcceptPreviewPlace(previewPlaceId);
                } else {
                  const found = places.find((p) => p.id === previewPlaceId);
                  if (found) {
                    await onTogglePlaceActive(found, true);
                  }
                  onSetPreviewPlaceId(null);
                }
              }}
              className="inline-flex items-center gap-1 bg-accent text-primary-foreground rounded-lg px-2.5 py-1 font-semibold"
            >
              <Check className="w-3.5 h-3.5 shrink-0" />
              <span>Принять в маршрут</span>
            </button>
            <button
              type="button"
              onClick={() => onSetPreviewPlaceId(null)}
              className="text-muted-foreground hover:text-foreground underline"
            >
              Сбросить
            </button>
          </div>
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
        {visiblePlaces.map((place, idx) => {
          const altInfo = getAlternativeInfo(place);
          const bGroup = place.branch_group || null;
          let showBranchBar = false;
          if (bGroup && !renderedBranchGroups.has(bGroup)) {
            renderedBranchGroups.add(bGroup);
            showBranchBar = true;
          }

          const stopNum = stopOrderMap.get(place.id) ?? null;

          // Группы участков маршрута, начинающиеся на этой точке (включая стыковочные точки)
          const groupsStartingHere = dayGroups.filter((grp) => {
            const orderedInVis = continuousPlacesByGroupId.get(grp.id) || [];
            return orderedInVis.length > 0 && orderedInVis[0].id === place.id;
          });

          const memberGroups = dayGroups.filter((grp) => {
            const orderedInVis = continuousPlacesByGroupId.get(grp.id) || [];
            return orderedInVis.some((vp) => vp.id === place.id);
          });
          const isCollapsedInsideGroup =
            memberGroups.length > 0 &&
            memberGroups.every((grp) => grp.is_collapsed);

          // Следующие активные точки дня для создания непрерывного участка от текущей точки (#Start -> #End)
          const followingActiveStops =
            stopNum !== null
              ? activeStopsOrdered.filter((item) => item.stopNumber > stopNum)
              : [];

          // Если точка уже является стартовой или промежуточной внутри существующего участка, не дублируем кнопку [В группу].
          // Конечная точка участка (#End) остается полностью доступной как начальная точка следующего участка (#End -> #Next)!
          const isStartOrIntermediateInExistingGroup = dayGroups.some((grp) => {
            const gPlaces = continuousPlacesByGroupId.get(grp.id) || [];
            const pos = gPlaces.findIndex((gp) => gp.id === place.id);
            return pos !== -1 && pos < gPlaces.length - 1;
          });
          const canStartNewSegment = Boolean(
            stopNum !== null &&
              followingActiveStops.length > 0 &&
              !isStartOrIntermediateInExistingGroup &&
              onCreateRouteGroup
          );

          // Собираем транзитные точки слоя waypoint перед целевой точкой для передачи в Google Maps
          const precedingWaypoints: NavCoord[] = [];
          for (let j = idx - 1; j >= 0; j--) {
            const prev = visiblePlaces[j];
            if (!prev.is_active_in_route && prev.id !== previewPlaceId) continue;
            if (prev.layer_category === "waypoint") {
              precedingWaypoints.unshift({ lat: prev.lat, lng: prev.lng });
            } else {
              break;
            }
          }

          let originCoord: NavCoord | null = null;
          for (let j = idx - 1; j >= 0; j--) {
            const prev = visiblePlaces[j];
            if (prev.is_active_in_route || prev.id === previewPlaceId) {
              originCoord = { lat: prev.lat, lng: prev.lng };
              break;
            }
          }

          const linkedPartner = place.linked_place_id
            ? placeByIdMap.get(place.linked_place_id) || null
            : null;
          const linkedParkingPlace =
            linkedPartner && linkedPartner.layer_category === "parking"
              ? linkedPartner
              : null;

          return (
            <React.Fragment key={place.id}>
              {groupsStartingHere.map((grp) => {
                const grpPlaces = continuousPlacesByGroupId.get(grp.id) || [];
                return (
                  <RouteGroupHeader
                    key={`grp-hdr-${grp.id}`}
                    group={grp}
                    groupPlaces={grpPlaces}
                    routeStops={routeResult?.stops || []}
                    stopOrderMap={stopOrderMap}
                    isSelected={selectedGroupId === grp.id}
                    onSelectGroup={(gid) =>
                      onSelectGroup?.(selectedGroupId === gid ? null : gid)
                    }
                    onToggleCollapse={async (g) => {
                      await onToggleCollapseGroup?.(g);
                    }}
                    onDeleteGroup={async (g) => {
                      await onDeleteRouteGroup?.(g);
                    }}
                    onDropPlaceOnGroup={
                      draggedPlaceId !== null && onAddPlacesToGroup
                        ? async (gid) => {
                            await onAddPlacesToGroup(gid, [draggedPlaceId]);
                            setDraggedPlaceId(null);
                          }
                        : undefined
                    }
                  />
                );
              })}

              {showBranchBar && bGroup && onApplyBranchPreset && (
                <BranchPresetBar
                  branchGroup={bGroup}
                  groupPlaces={branchGroupsMap.get(bGroup) || []}
                  onApplyPreset={(bg, mode) =>
                    onApplyBranchPreset(bg, mode, branchGroupsMap.get(bg) || [])
                  }
                />
              )}

              {!isCollapsedInsideGroup && (
                <DayStopCard
                  place={place}
                  activeDay={activeDay}
                  stopOrderNumber={stopNum}
                  followingActiveStops={followingActiveStops}
                  canStartNewSegment={canStartNewSegment}
                  etaInfo={stopEtaMap.get(place.id)}
                  weatherInfo={weatherByPlaceId?.[place.id]}
                  previewPlaceId={previewPlaceId}
                  isHighlighted={
                    focusedPlaceId === place.id ||
                    legEndpointIds.has(place.id) ||
                    selectedSet.has(place.id) ||
                    activeGroupPlaceIds.has(place.id)
                  }
                  isLegSelected={selectedLegStopId === place.id}
                  isSelectedInMulti={selectedSet.has(place.id)}
                  isMultiSelectMode={isMultiSelectMode}
                  memberGroups={memberGroups}
                  allDayGroups={dayGroups}
                  isDragOver={
                    dragOverPlaceId === place.id && draggedPlaceId !== place.id
                  }
                  alternativeLabel={altInfo.label}
                  layers={layers}
                  precedingWaypoints={precedingWaypoints}
                  linkedParkingPlace={linkedParkingPlace}
                  originCoord={originCoord}
                  cardRef={(el) => {
                    cardRefs.current[place.id] = el;
                  }}
                  onFocusPlace={(pl) => onFocusPlace?.(pl)}
                  onSelectLeg={(pid) =>
                    onSelectLeg?.(selectedLegStopId === pid ? null : pid)
                  }
                  onCardSelectClick={onSelectPlaceMulti}
                  onCardLongPress={onLongPressPlace}
                  onSelectGroup={(gid) =>
                    onSelectGroup?.(selectedGroupId === gid ? null : gid)
                  }
                  onCreateContinuousSegment={
                    onCreateRouteGroup
                      ? async (startPl, endPl) => {
                          const sNum = stopOrderMap.get(startPl.id) ?? 1;
                          const eNum = stopOrderMap.get(endPl.id) ?? sNum;
                          const lo = Math.min(sNum, eNum);
                          const hi = Math.max(sNum, eNum);
                          const continuousIds = activeStopsOrdered
                            .filter(
                              (item) =>
                                item.stopNumber >= lo && item.stopNumber <= hi
                            )
                            .map((item) => item.place.id);
                          const segTitle = `Участок: #${lo} ${cleanPlaceTitle(
                            startPl.name
                          )} → #${hi} ${cleanPlaceTitle(endPl.name)}`;
                          await onCreateRouteGroup(
                            segTitle,
                            ROUTE_GROUP_COLORS[
                              dayGroups.length % ROUTE_GROUP_COLORS.length
                            ],
                            continuousIds
                          );
                        }
                      : undefined
                  }
                  onAddPlaceToGroup={
                    onAddPlacesToGroup
                      ? (gid, pid) => onAddPlacesToGroup(gid, [pid])
                      : undefined
                  }
                  onRemovePlaceFromGroup={onRemovePlaceFromGroup}
                  onCreateGroupFromSinglePlace={
                    onCreateRouteGroup
                      ? (pl) =>
                          onCreateRouteGroup(
                            `Участок ${dayGroups.length + 1}`,
                            ROUTE_GROUP_COLORS[
                              dayGroups.length % ROUTE_GROUP_COLORS.length
                            ],
                            [pl.id]
                          )
                      : undefined
                  }
                  onTogglePlaceActive={onTogglePlaceActive}
                  onSwitchAlternative={
                    onSwitchAlternative
                      ? (pl) => onSwitchAlternative(pl, altInfo.siblings)
                      : undefined
                  }
                  onChangeDuration={onChangeDuration}
                  onChangeLayer={onChangeLayer}
                  onCreateCustomLayer={onCreateCustomLayer}
                  onChangeTransportMode={onChangeTransportMode}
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
              )}
            </React.Fragment>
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
                  <div className="flex items-center gap-1.5 min-w-0 flex-1">
                    <button
                      type="button"
                      onClick={() => onFocusPlace?.(cand)}
                      className="font-medium text-foreground hover:text-primary text-start truncate"
                    >
                      {cand.name}
                    </button>
                    <PlaceRatingPriceBadges
                      rating={cand.rating}
                      reviewsCount={cand.reviews_count}
                      priceLevel={cand.price_level}
                      hasWc={cand.has_wc}
                      hasCoffee={cand.has_coffee}
                    />
                  </div>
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
                className="flex items-center gap-1 text-emerald-900 dark:text-emerald-200 bg-emerald-100/90 dark:bg-emerald-950/60 border border-emerald-300 dark:border-emerald-700 hover:bg-emerald-200/80 dark:hover:bg-emerald-900/70 rounded px-2 py-1 font-semibold"
              >
                <RotateCcw className="w-3 h-3" />
                <span>Вернуть</span>
              </button>
            </div>
          ))}
      </div>
      </aside>
    </div>
  );
};
