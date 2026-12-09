/**
 * Подкомпонент панели вкладок дней и фильтров слоев на карте `MapToolbar`.
 * Обеспечивает:
 * - Две независимые горизонтальные карусели (`HorizontalDragScroll`) на всю ширину экрана:
 *   1) Полоса Дней: кнопка выпадающего календаря `[Календарь ▾]`, `Все дни`, дни с датами
 *      в формате без года (`Д1 • 24.10`, `Д2 • 25.10` или `День 1`) с автопрокруткой к активному дню
 *      и выпадающий `Архив (N)` для прошедших дней.
 *   2) Полоса Слоев: `Основной план` и все слои категорий точек без перекрытия поиском или GPS-кнопками.
 * - Защиту от проваливания кликов сквозь тулбар на карту Leaflet (`L.DomEvent.disableClickPropagation`).
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { Archive, ChevronDown, Coffee, Landmark } from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import { LayerCategory, Place, PlaceLayer } from "../types";
import { HorizontalDragScroll } from "./HorizontalDragScroll";
import {
  DEFAULT_PLACE_LAYERS,
  LayerIcon,
  WcRestroomIcon,
  getShortLayerLabel,
} from "./PlaceLayerSelector";
import { TripCalendarPopover } from "./TripCalendarPopover";

export interface PitStopCandidate {
  place: Place;
  distanceKm: number;
}

export interface MapToolbarProps {
  activeDay: number | null;
  nearMeMode: boolean;
  onSelectDay: (day: number | null, nearMe?: boolean) => void;
  tripStartDate?: string;
  tripEndDate?: string;
  isArchivedTrip?: boolean;
  showArchivedGpsMarkers?: boolean;
  onToggleArchivedGpsMarkers?: () => void;
  places?: Place[];
  todayIsoOverride?: string;
  totalDaysCount?: number;
  wcCoffeeCorridorMode?: boolean;
  onToggleWcCoffeeCorridor?: () => void;
  pitStopCandidates?: PitStopCandidate[];
  onSelectPitStop?: (place: Place) => void;
  layers?: PlaceLayer[];
  enabledLayers: Record<string, boolean>;
  onToggleLayer: (cat: LayerCategory) => void;
  dimPrimaryRoute: boolean;
  onToggleDimPrimary: () => void;
  searchQuery?: string;
  onChangeSearchQuery?: (v: string) => void;
  onSearchSubmit?: (e: React.FormEvent) => void;
  fixingGpsMode?: boolean;
  onToggleFixingGps?: () => void;
  t: TranslationDictionary;
}

const DEFAULT_DAYS = [1, 2, 3, 4, 5, 6, 7, 8];

/**
 * Вычисляет календарную дату `YYYY-MM-DD` для указанного номера дня маршрута относительно `tripStartDate`.
 *
 * @param tripStartDate Дата начала поездки в формате `YYYY-MM-DD`.
 * @param dayNumber Номер дня (1..N).
 * @returns Строка `YYYY-MM-DD` или `null`, если дата старта не задана.
 */
export function computeDayDateIso(
  tripStartDate: string | undefined,
  dayNumber: number
): string | null {
  if (!tripStartDate || !/^\d{4}-\d{2}-\d{2}$/.test(tripStartDate)) {
    return null;
  }
  const [y, m, d] = tripStartDate.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + (dayNumber - 1)));
  return dt.toISOString().slice(0, 10);
}

/**
 * Форматирует подпись для кнопки дня в полосе дней:
 * - если известна календарная дата (`YYYY-MM-DD`), возвращает компактный формат `Д{N} • ДД.ММ` без года (например `Д1 • 24.10`);
 * - если дата поездки не задана, возвращает `{dayPrefix} {N}` (например `День 1`).
 *
 * @param dayNumber Номер дня маршрута (1..N).
 * @param tripStartDate Дата начала поездки `YYYY-MM-DD`.
 * @param dayPrefix Локализованный префикс дня (по умолчанию `"День"`).
 * @returns Компактная строка подписи кнопки дня.
 */
export function formatDayButtonLabel(
  dayNumber: number,
  tripStartDate?: string,
  dayPrefix: string = "День"
): string {
  const iso = computeDayDateIso(tripStartDate, dayNumber);
  if (!iso) {
    return `${dayPrefix} ${dayNumber}`;
  }
  const mm = iso.slice(5, 7);
  const dd = iso.slice(8, 10);
  return `Д${dayNumber} • ${dd}.${mm}`;
}

/**
 * Определяет полный массив номеров дней поездки (поддерживает 8, 20+ и любое количество дней).
 *
 * @param places Точки маршрута поездки.
 * @param totalDaysCount Явно заданное количество дней поездки (опционально).
 * @returns Массив номеров дней `[1..N]`.
 */
export function resolveTripDaysList(
  places?: Place[],
  totalDaysCount?: number
): number[] {
  let maxDay = totalDaysCount && totalDaysCount > 0 ? totalDaysCount : 8;
  if (places && places.length > 0) {
    for (const p of places) {
      if (p.day_number && p.day_number > maxDay) {
        maxDay = p.day_number;
      }
    }
  }
  return Array.from({ length: maxDay }, (_, idx) => idx + 1);
}

/**
 * Проверяет, является ли день прошедшим (архивным):
 * - его календарная дата строго меньше сегодняшней (`dayDate < todayIso`) ПРИ УСЛОВИИ,
 *   что сегодняшняя дата (`todayIso`) находится ВНУТРИ диапазона дат самой поездки (`firstDayDate <= todayIso <= lastDayDate`), ИЛИ
 * - в этом дне есть точки маршрута, и все непропущенные точки этого дня явно отмечены как посещенные (`visited` / `arrived_at`).
 *
 * @param dayNumber Номер дня маршрута.
 * @param options Параметры проверки (`tripStartDate`, `places`, `todayIso`, `totalDays`).
 * @returns `true`, если день относится к архиву прошедших дней.
 */
export function isDayArchived(
  dayNumber: number,
  options: {
    tripStartDate?: string;
    places?: Place[];
    todayIso?: string;
    totalDays?: number;
  }
): boolean {
  const todayIso =
    options.todayIso || new Date().toISOString().slice(0, 10);
  const totalDays = options.totalDays || DEFAULT_DAYS.length;
  const firstDayDate = computeDayDateIso(options.tripStartDate, 1);
  const lastDayDate = computeDayDateIso(options.tripStartDate, totalDays);
  const dayDate = computeDayDateIso(options.tripStartDate, dayNumber);

  const isTodayWithinTrip =
    firstDayDate !== null &&
    lastDayDate !== null &&
    firstDayDate <= todayIso &&
    todayIso <= lastDayDate;

  if (isTodayWithinTrip && dayDate !== null && dayDate < todayIso) {
    return true;
  }

  if (options.places && options.places.length > 0) {
    const dayPlaces = options.places.filter(
      (p) => p.day_number === dayNumber && p.status !== "skipped"
    );
    if (
      dayPlaces.length > 0 &&
      dayPlaces.every((p) => p.status === "visited" || Boolean(p.arrived_at))
    ) {
      return true;
    }
  }
  return false;
}

/**
 * Разделяет список дней поездки на актуальные/предстоящие (`upcomingDays`) и прошедшие (`archivedDays`).
 *
 * @param days Массив номеров дней поездки.
 * @param options Параметры (`tripStartDate`, `places`, `todayIso`, `totalDays`).
 * @returns Объект с массивами `upcomingDays` и `archivedDays`.
 */
export function partitionTripDays(
  days: number[],
  options: {
    tripStartDate?: string;
    places?: Place[];
    todayIso?: string;
    totalDays?: number;
  }
): { upcomingDays: number[]; archivedDays: number[] } {
  const upcomingDays: number[] = [];
  const archivedDays: number[] = [];
  const totalDays = options.totalDays || days.length || DEFAULT_DAYS.length;
  for (const day of days) {
    if (isDayArchived(day, { ...options, totalDays })) {
      archivedDays.push(day);
    } else {
      upcomingDays.push(day);
    }
  }
  return { upcomingDays, archivedDays };
}

/**
 * Отображает двухполосную панель управления картой (Полоса Дней с Календарем и Архивом + Полоса Слоев).
 *
 * @param props Свойства `MapToolbarProps`.
 * @returns JSX-элемент панели управления картой.
 */
export const MapToolbar: React.FC<MapToolbarProps> = ({
  activeDay,
  nearMeMode,
  onSelectDay,
  tripStartDate,
  tripEndDate,
  isArchivedTrip = false,
  showArchivedGpsMarkers = false,
  onToggleArchivedGpsMarkers,
  places,
  todayIsoOverride,
  totalDaysCount,
  wcCoffeeCorridorMode = false,
  pitStopCandidates = [],
  onSelectPitStop,
  layers = DEFAULT_PLACE_LAYERS,
  enabledLayers,
  onToggleLayer,
  dimPrimaryRoute,
  onToggleDimPrimary,
  t,
}) => {
  const toolbarRef = useRef<HTMLDivElement | null>(null);
  const archiveContainerRef = useRef<HTMLDivElement | null>(null);
  const dayButtonRefs = useRef<Record<number, HTMLButtonElement | null>>({});
  const [isArchiveOpen, setIsArchiveOpen] = useState(false);

  useEffect(() => {
    if (toolbarRef.current && L?.DomEvent?.disableClickPropagation) {
      L.DomEvent.disableClickPropagation(toolbarRef.current);
    }
  }, []);

  useEffect(() => {
    if (!isArchiveOpen) return;
    const handleOutside = (e: MouseEvent) => {
      if (
        archiveContainerRef.current &&
        !archiveContainerRef.current.contains(e.target as Node)
      ) {
        setIsArchiveOpen(false);
      }
    };
    window.addEventListener("mousedown", handleOutside);
    return () => window.removeEventListener("mousedown", handleOutside);
  }, [isArchiveOpen]);

  const allTripDays = useMemo(
    () => resolveTripDaysList(places, totalDaysCount),
    [places, totalDaysCount]
  );

  const { upcomingDays, archivedDays } = useMemo(
    () => {
      if (
        isArchivedTrip ||
        (tripEndDate &&
          tripEndDate < (todayIsoOverride || new Date().toISOString().slice(0, 10)))
      ) {
        return { upcomingDays: allTripDays, archivedDays: [] };
      }
      return partitionTripDays(allTripDays, {
        tripStartDate,
        places,
        todayIso: todayIsoOverride,
        totalDays: allTripDays.length,
      });
    },
    [allTripDays, tripStartDate, tripEndDate, isArchivedTrip, places, todayIsoOverride]
  );

  // Автоматическая плавная докрутка ленты дней к выбранной кнопке дня
  useEffect(() => {
    if (activeDay === null || nearMeMode) return;
    const btn = dayButtonRefs.current[activeDay];
    if (btn && typeof btn.scrollIntoView === "function") {
      try {
        btn.scrollIntoView({
          behavior: "smooth",
          inline: "center",
          block: "nearest",
        });
      } catch {
        /* ignore in jsdom */
      }
    }
  }, [activeDay, nearMeMode]);

  const isArchivedDayActive =
    activeDay !== null && !nearMeMode && archivedDays.includes(activeDay);

  const effectiveLayers = (
    layers.length > 0 ? layers : DEFAULT_PLACE_LAYERS
  ).filter((l) => l.slug !== "attraction");

  return (
    <div
      ref={toolbarRef}
      data-testid="map-toolbar"
      onClick={(e) => e.stopPropagation()}
      className="z-[600] relative"
    >
      {/* Первая полоса: [Календарь ▾] -> Горизонтальная карусель Дней (Все дни, Д1 • 24.10 ...) -> [Архив (N) ▾] */}
      <div className="bg-card border-b border-border px-2.5 py-1 flex items-center gap-1.5 relative">
        <TripCalendarPopover
          days={allTripDays}
          activeDay={activeDay}
          nearMeMode={nearMeMode}
          tripStartDate={tripStartDate}
          todayIso={todayIsoOverride}
          onSelectDay={onSelectDay}
        />

        <HorizontalDragScroll
          dataTestId="days-scroll-strip"
          ariaLabel="Полоса дней маршрута"
          className="flex-1 min-w-0"
        >
          <button
            type="button"
            data-testid="day-tab-all"
            onClick={() => onSelectDay(null, false)}
            className={`px-2 py-1 rounded-lg text-xs font-semibold shrink-0 border transition-colors ${
              activeDay === null && !nearMeMode
                ? "bg-accent text-primary-foreground border-border"
                : "bg-surface text-muted-foreground border-border hover:bg-muted"
            }`}
          >
            {t.allDays}
          </button>

          {upcomingDays.map((day) => {
            const label = formatDayButtonLabel(day, tripStartDate, t.dayPrefix);
            return (
              <button
                key={day}
                ref={(el) => {
                  dayButtonRefs.current[day] = el;
                }}
                type="button"
                data-testid={`day-tab-btn-${day}`}
                onClick={() => onSelectDay(day, false)}
                className={`px-2 py-1 rounded-lg text-xs font-semibold shrink-0 border transition-colors ${
                  activeDay === day && !nearMeMode
                    ? "bg-accent text-primary-foreground border-border"
                    : "bg-surface text-foreground border-border hover:bg-muted"
                }`}
              >
                {label}
              </button>
            );
          })}
        </HorizontalDragScroll>

        {/* Выпадающий список прошедших дней [Архив (N) ▾] в конце полосы */}
        {archivedDays.length > 0 && (
          <div ref={archiveContainerRef} className="relative shrink-0">
            <button
              type="button"
              data-testid="days-archive-dropdown-btn"
              aria-expanded={isArchiveOpen}
              aria-label={`Архив прошедших дней (${archivedDays.length})`}
              onClick={() => setIsArchiveOpen((prev) => !prev)}
              className={`inline-flex items-center gap-1 px-2 py-1 rounded-lg text-xs font-semibold border transition-colors ${
                isArchivedDayActive
                  ? "bg-accent text-primary-foreground border-primary"
                  : "bg-surface hover:bg-muted text-muted-foreground hover:text-foreground border-border"
              }`}
            >
              <Archive className="w-3.5 h-3.5 shrink-0" />
              <span>
                Архив ({archivedDays.length})
                {isArchivedDayActive ? ` • ${t.dayPrefix} ${activeDay}` : ""}
              </span>
              <ChevronDown className="w-3 h-3 shrink-0" />
            </button>

            {isArchiveOpen && (
              <div
                role="menu"
                aria-label="Архив прошедших дней"
                data-testid="days-archive-dropdown-menu"
                className="absolute end-0 top-full mt-1 z-[900] w-44 bg-card text-foreground border border-border rounded-xl shadow-xl p-1.5 space-y-0.5 text-xs"
              >
                {archivedDays.map((day) => {
                  const isSel = activeDay === day && !nearMeMode;
                  const label = formatDayButtonLabel(
                    day,
                    tripStartDate,
                    t.dayPrefix
                  );
                  return (
                    <button
                      key={day}
                      type="button"
                      role="menuitem"
                      data-testid={`archive-day-option-${day}`}
                      onClick={() => {
                        onSelectDay(day, false);
                        setIsArchiveOpen(false);
                      }}
                      className={`w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg transition-colors text-start ${
                        isSel
                          ? "bg-accent text-primary-foreground font-bold"
                          : "hover:bg-muted text-foreground font-medium"
                      }`}
                    >
                      <span>{label}</span>
                    </button>
                  );
                })}
              </div>
            )}
          </div>
        )}
        {/* Необязательный тумблер последней GPS-точки для завершенных архивных поездок (выкл. по умолчанию) */}
        {isArchivedTrip && onToggleArchivedGpsMarkers && (
          <button
            type="button"
            data-testid="toggle-archived-gps-btn"
            aria-pressed={showArchivedGpsMarkers}
            onClick={onToggleArchivedGpsMarkers}
            title="В архивных поездках live-маркеры группы скрыты по умолчанию"
            className={`inline-flex items-center gap-1 px-2 py-1 rounded-lg text-xs font-semibold border shrink-0 transition-colors ${
              showArchivedGpsMarkers
                ? "bg-accent text-accent-foreground border-border"
                : "bg-surface hover:bg-muted text-muted-foreground border-border"
            }`}
          >
            <Archive className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden sm:inline">
              {showArchivedGpsMarkers ? "Скрыть GPS" : "Последний GPS"}
            </span>
          </button>
        )}
      </div>

      {wcCoffeeCorridorMode && (
        <div
          data-testid="wc-coffee-corridor-bar"
          className="bg-surface border-b border-primary/40 px-3 py-1.5 flex items-center gap-2 overflow-x-auto no-scrollbar text-xs"
        >
          <span className="inline-flex items-center gap-1 font-bold text-primary shrink-0">
            <Coffee className="w-3.5 h-3.5" />
            <span>+</span>
            <WcRestroomIcon className="w-3.5 h-3.5" />
            <span>Санитарные остановки (≤5 км по пути):</span>
          </span>
          {pitStopCandidates.length === 0 ? (
            <span className="text-muted-foreground shrink-0">
              В радиусе 5 км от текущего маршрута нет отмеченных точек WC + Кофе
            </span>
          ) : (
            pitStopCandidates.map((item) => (
              <button
                key={item.place.id}
                type="button"
                onClick={() => onSelectPitStop?.(item.place)}
                className="inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-lg bg-card hover:bg-muted border border-border text-foreground font-semibold shrink-0"
              >
                <span>{item.place.name}</span>
                <span className="text-[11px] text-primary">
                  ({item.distanceKm.toFixed(1)} км)
                </span>
              </button>
            ))
          )}
        </div>
      )}

      {/* Вторая полоса: Горизонтальная карусель Слоев на всю ширину экрана */}
      <div className="bg-surface border-b border-border px-2.5 py-1 flex items-center text-xs">
        <HorizontalDragScroll
          dataTestId="layers-chip-strip"
          ariaLabel="Полоса слоев карты"
          className="w-full"
        >
          <button
            type="button"
            onClick={onToggleDimPrimary}
            data-testid="primary-plan-layer-btn"
            aria-pressed={dimPrimaryRoute}
            title={
              dimPrimaryRoute
                ? "Вернуть яркость основного плана (100%)"
                : t.dimPrimaryRoute
            }
            className={`inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-border shrink-0 transition-opacity ${
              dimPrimaryRoute
                ? "bg-muted text-muted-foreground opacity-60 font-medium"
                : "bg-card text-foreground font-semibold"
            }`}
          >
            <Landmark className="w-3.5 h-3.5 text-primary shrink-0" />
            <span>{t.layerMain}</span>
            {dimPrimaryRoute && (
              <span
                data-testid="primary-plan-dim-badge"
                className="text-[10px] font-bold text-muted-foreground"
              >
                (40%)
              </span>
            )}
          </button>

          {effectiveLayers.map((layer) => {
            const isEnabled = enabledLayers[layer.slug] !== false;
            const shortLabel = getShortLayerLabel(layer.slug, layers);
            return (
              <button
                key={layer.slug}
                type="button"
                title={layer.title_ru}
                aria-label={layer.title_ru}
                onClick={() => onToggleLayer(layer.slug)}
                className={`inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-border font-medium shrink-0 ${
                  isEnabled
                    ? "bg-card text-foreground"
                    : "bg-muted text-muted-foreground opacity-50"
                }`}
              >
                <LayerIcon
                  slug={layer.slug}
                  className="w-3.5 h-3.5 text-primary shrink-0"
                />
                <span>{shortLabel}</span>
              </button>
            );
          })}
        </HorizontalDragScroll>
      </div>
    </div>
  );
};
