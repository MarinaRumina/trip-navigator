/**
 * Подкомпонент панели вкладок дней, фильтров слоев и поиска на карте `MapToolbar`.
 * Обеспечивает:
 * - Компактную адаптивную полосу дней: `Все дни`, затем текущий и предстоящие дни,
 *   а прошедшие дни (`dayDate < todayIso` или все точки дня посещены) собираются в конце
 *   в выпадающее меню `Архив (N)`.
 * - Горизонтальную однострочную прокрутку чипов слоев на мобильных экранах (`overflow-x-auto no-scrollbar`)
 *   без раздувания шапки в несколько рядов.
 * - Скрытие длинных текстовых подписей на мобильных кнопках (`hidden sm:inline`) с сохранением SVG-иконок и `aria-label`.
 * - Защиту от проваливания кликов сквозь тулбар на карту Leaflet (`L.DomEvent.disableClickPropagation`).
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import {
  Archive,
  ChevronDown,
  Coffee,
  Crosshair,
  Landmark,
  MapPin,
  Search,
  X,
} from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import { LayerCategory, Place, PlaceLayer } from "../types";
import {
  DEFAULT_PLACE_LAYERS,
  LayerIcon,
  WcRestroomIcon,
  getShortLayerLabel,
} from "./PlaceLayerSelector";

export interface PitStopCandidate {
  place: Place;
  distanceKm: number;
}

export interface MapToolbarProps {
  activeDay: number | null;
  nearMeMode: boolean;
  onSelectDay: (day: number | null, nearMe?: boolean) => void;
  tripStartDate?: string;
  places?: Place[];
  todayIsoOverride?: string;
  wcCoffeeCorridorMode?: boolean;
  onToggleWcCoffeeCorridor?: () => void;
  pitStopCandidates?: PitStopCandidate[];
  onSelectPitStop?: (place: Place) => void;
  layers?: PlaceLayer[];
  enabledLayers: Record<string, boolean>;
  onToggleLayer: (cat: LayerCategory) => void;
  dimPrimaryRoute: boolean;
  onToggleDimPrimary: () => void;
  searchQuery: string;
  onChangeSearchQuery: (v: string) => void;
  onSearchSubmit: (e: React.FormEvent) => void;
  fixingGpsMode: boolean;
  onToggleFixingGps: () => void;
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
 * Проверяет, является ли день прошедшим (архивным):
 * - его календарная дата строго меньше сегодняшней (`dayDate < todayIso`) ПРИ УСЛОВИИ,
 *   что сегодняшняя дата (`todayIso`) находится ВНУТРИ диапазона дат самой поездки (`firstDayDate <= todayIso <= lastDayDate`), ИЛИ
 * - в этом дне есть точки маршрута, и все непропущенные точки этого дня явно отмечены как посещенные (`visited` / `arrived_at`).
 *
 * Если вся поездка целиком в прошлом или вся в будущем (`todayIso < firstDayDate` или `todayIso > lastDayDate`),
 * дни не сваливаются в Архив автоматически по дате, а остаются открытыми кнопками в полосе дней.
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
 * Отображает верхнюю панель управления картой (дни с Архивом, слои в 1 строку, поиск, ручная коррекция GPS).
 *
 * @param props Свойства `MapToolbarProps`.
 * @returns JSX-элемент панели управления картой.
 */
export const MapToolbar: React.FC<MapToolbarProps> = ({
  activeDay,
  nearMeMode,
  onSelectDay,
  tripStartDate,
  places,
  todayIsoOverride,
  wcCoffeeCorridorMode = false,
  onToggleWcCoffeeCorridor,
  pitStopCandidates = [],
  onSelectPitStop,
  layers = DEFAULT_PLACE_LAYERS,
  enabledLayers,
  onToggleLayer,
  dimPrimaryRoute,
  onToggleDimPrimary,
  searchQuery,
  onChangeSearchQuery,
  onSearchSubmit,
  fixingGpsMode,
  onToggleFixingGps,
  t,
}) => {
  const toolbarRef = useRef<HTMLDivElement | null>(null);
  const archiveContainerRef = useRef<HTMLDivElement | null>(null);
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

  const { upcomingDays, archivedDays } = useMemo(
    () =>
      partitionTripDays(DEFAULT_DAYS, {
        tripStartDate,
        places,
        todayIso: todayIsoOverride,
      }),
    [tripStartDate, places, todayIsoOverride]
  );

  const isArchivedDayActive =
    activeDay !== null && !nearMeMode && archivedDays.includes(activeDay);

  const effectiveLayers = (
    layers.length > 0 ? layers : DEFAULT_PLACE_LAYERS
  ).filter((l) => l.slug !== "attraction");

  return (
    <div
      ref={toolbarRef}
      onClick={(e) => e.stopPropagation()}
      className="z-20 relative"
    >
      {/* Первая полоса: Все дни -> Актуальный и предстоящие дни -> Рядом -> Кофе+М|Ж -> Архив (N) */}
      <div className="bg-card border-b border-border px-2.5 py-1 flex items-center gap-1 relative">
        <div className="flex items-center gap-1 overflow-x-auto no-scrollbar flex-1 min-w-0 py-0.5">
          <button
            type="button"
            onClick={() => onSelectDay(null, false)}
            className={`px-2 py-1 rounded-lg text-xs font-semibold shrink-0 border transition-colors ${
              activeDay === null && !nearMeMode
                ? "bg-accent text-primary-foreground border-border"
                : "bg-surface text-muted-foreground border-border hover:bg-muted"
            }`}
          >
            {t.allDays}
          </button>

          {upcomingDays.map((day) => (
            <button
              key={day}
              type="button"
              onClick={() => onSelectDay(day, false)}
              className={`px-2 py-1 rounded-lg text-xs font-semibold shrink-0 border transition-colors ${
                activeDay === day && !nearMeMode
                  ? "bg-accent text-primary-foreground border-border"
                  : "bg-surface text-foreground border-border hover:bg-muted"
              }`}
            >
              {t.dayPrefix} {day}
            </button>
          ))}

          <button
            type="button"
            onClick={() => onSelectDay(null, true)}
            title={t.nearMe}
            aria-label={t.nearMe}
            className={`inline-flex items-center gap-1 px-2 py-1 rounded-lg text-xs font-semibold shrink-0 border transition-colors ${
              nearMeMode
                ? "bg-accent text-primary-foreground border-border"
                : "bg-surface text-primary border-border hover:bg-muted"
            }`}
          >
            <MapPin className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden sm:inline">{t.nearMe}</span>
          </button>

          {onToggleWcCoffeeCorridor && (
            <button
              type="button"
              onClick={onToggleWcCoffeeCorridor}
              data-testid="wc-coffee-filter-btn"
              aria-label="Санитарные остановки по пути"
              title="Найти ближайшие по курсу движения кафе, заправки или салаши с туалетом и кофе в радиусе 5 км"
              className={`inline-flex items-center gap-1 px-2 py-1 rounded-lg text-xs font-semibold shrink-0 border transition-colors ${
                wcCoffeeCorridorMode
                  ? "bg-accent text-primary-foreground border-primary"
                  : "bg-surface text-primary border-border hover:bg-muted"
              }`}
            >
              <Coffee className="w-3.5 h-3.5 shrink-0" />
              <span>+</span>
              <WcRestroomIcon className="w-3.5 h-3.5 shrink-0" />
              <span className="hidden sm:inline">по пути</span>
            </button>
          )}
        </div>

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
                className="absolute end-0 top-full mt-1 z-50 w-44 bg-card text-foreground border border-border rounded-xl shadow-xl p-1.5 space-y-0.5 text-xs"
              >
                {archivedDays.map((day) => {
                  const isSel = activeDay === day && !nearMeMode;
                  const dateIso = computeDayDateIso(tripStartDate, day);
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
                      <span>
                        {t.dayPrefix} {day}
                      </span>
                      {dateIso && (
                        <span
                          className={`text-[10px] ${
                            isSel
                              ? "text-primary-foreground/85"
                              : "text-muted-foreground"
                          }`}
                        >
                          {dateIso.slice(5)}
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            )}
          </div>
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

      {/* Вторая полоса: компактный горизонтальный скролл слоев в 1 тонкую строку + поиск и коррекция GPS */}
      <div className="bg-surface border-b border-border px-2.5 py-1 flex items-center justify-between gap-2 text-xs">
        <div
          data-testid="layers-chip-strip"
          className="flex items-center gap-1 overflow-x-auto no-scrollbar flex-nowrap flex-1 min-w-0 py-0.5"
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
        </div>

        <div className="flex items-center gap-1 shrink-0">
          <form onSubmit={onSearchSubmit} className="flex items-center gap-1">
            <div className="relative flex items-center">
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => onChangeSearchQuery(e.target.value)}
                placeholder="Поиск..."
                aria-label="Поиск места на карте"
                className="w-24 sm:w-40 bg-card text-foreground border border-border rounded-lg ps-2 pe-5 py-1 text-xs"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => onChangeSearchQuery("")}
                  aria-label="Очистить поиск"
                  title="Очистить поиск"
                  className="absolute end-1 text-muted-foreground hover:text-foreground font-bold"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
            <button
              type="submit"
              aria-label="Найти место"
              title="Найти место"
              className="bg-card hover:bg-muted text-foreground border border-border rounded-lg p-1.5"
            >
              <Search className="w-3.5 h-3.5" />
            </button>
          </form>

          <button
            type="button"
            onClick={onToggleFixingGps}
            title={t.fixGpsPosition}
            aria-label={t.fixGpsPosition}
            className={`flex items-center gap-1 px-2 py-1 rounded-lg border border-border font-semibold ${
              fixingGpsMode
                ? "bg-accent text-primary-foreground"
                : "bg-card text-primary"
            }`}
          >
            <Crosshair className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden sm:inline">{t.fixGpsPosition}</span>
          </button>
        </div>
      </div>
    </div>
  );
};
