/**
 * Плавающие контролы карты в едином визуальном стиле (`MapFloatingControls`).
 * Размещаются в левом верхнем углу карты (`top-3 start-3 z-[400]`) в одном вертикальном блоке:
 * 1. Сворачиваемый Поиск (`SearchControl`): слот фиксированного размера `w-10 h-10 relative`,
 *    при клике поле ввода раскрывается абсолютно вправо (`absolute start-0 top-0 z-10 h-10 w-72 sm:w-80`),
 *    чтобы кнопки под ним никогда не сдвигались вниз.
 * 2. Кнопка Прицела геопозиции (`LocateFixed`).
 * 3. Кнопка Увеличить масштаб (`+` -> `map.zoomIn()`).
 * 4. Кнопка Уменьшить масштаб (`−` -> `map.zoomOut()`).
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import {
  Crosshair,
  LocateFixed,
  MapPin,
  Minus,
  Plus,
  Search,
  X,
} from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import { Place } from "../types";

export interface MapFloatingControlsProps {
  /** Текущий поисковый запрос. */
  searchQuery: string;
  /** Колбэк изменения поискового запроса. */
  onChangeSearchQuery: (val: string) => void;
  /** Колбэк отправки формы поиска. */
  onSearchSubmit: (e: React.FormEvent) => void;
  /** Список точек маршрута для автодополнения поиска. */
  places: Place[];
  /** Колбэк выбора точки из выпадающих подсказок поиска. */
  onSelectSearchPlace: (place: Place) => void;
  /** Активен ли режим ручного указания геопозиции кликом на карте. */
  fixingGpsMode: boolean;
  /** Колбэк переключения режима ручной коррекции геопозиции. */
  onToggleFixingGps: () => void;
  /** Колбэк центрирования карты на текущей геопозиции пользователя. */
  onCenterUserLocation: () => void;
  /** Колбэк увеличения масштаба карты (`map.zoomIn()`). */
  onZoomIn?: () => void;
  /** Колбэк уменьшения масштаба карты (`map.zoomOut()`). */
  onZoomOut?: () => void;
  /** Словарь переводов. */
  t: TranslationDictionary;
}

/** Единый визуальный класс для всех 4 кнопок управления картой (Поиск, Прицел, +, −). */
export const MAP_CONTROL_BTN_CLASS =
  "w-10 h-10 rounded-xl bg-surface/95 backdrop-blur border border-border shadow-md text-text hover:bg-surface-muted flex items-center justify-center transition-colors";

/**
 * Отображает блок из 4 плавающих контролов (Поиск, Прицел, +, −) в левом верхнем углу карты.
 *
 * @param props Свойства `MapFloatingControlsProps`.
 * @returns JSX-элемент плавающих контролов карты.
 */
export const MapFloatingControls: React.FC<MapFloatingControlsProps> = ({
  searchQuery,
  onChangeSearchQuery,
  onSearchSubmit,
  places,
  onSelectSearchPlace,
  fixingGpsMode,
  onToggleFixingGps,
  onCenterUserLocation,
  onZoomIn,
  onZoomOut,
  t,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const [isSearchExpanded, setIsSearchExpanded] = useState(false);
  const [isLocateTooltipOpen, setIsLocateTooltipOpen] = useState(false);

  useEffect(() => {
    if (containerRef.current && L?.DomEvent?.disableClickPropagation) {
      L.DomEvent.disableClickPropagation(containerRef.current);
    }
  }, []);

  useEffect(() => {
    if (isSearchExpanded) {
      searchInputRef.current?.focus();
    }
  }, [isSearchExpanded]);

  useEffect(() => {
    if (!isSearchExpanded && !isLocateTooltipOpen) return;
    const handleOutside = (e: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(e.target as Node)
      ) {
        if (!searchQuery.trim()) {
          setIsSearchExpanded(false);
        }
        if (!fixingGpsMode) {
          setIsLocateTooltipOpen(false);
        }
      }
    };
    window.addEventListener("mousedown", handleOutside);
    return () => window.removeEventListener("mousedown", handleOutside);
  }, [isSearchExpanded, isLocateTooltipOpen, searchQuery, fixingGpsMode]);

  const matchingSuggestions = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return [];
    const stem = q.length >= 5 ? q.slice(0, -1) : q;
    return places
      .filter((p) => {
        const lower = p.name.toLowerCase();
        return lower.includes(q) || lower.includes(stem);
      })
      .slice(0, 6);
  }, [places, searchQuery]);

  return (
    <div
      ref={containerRef}
      data-testid="map-floating-controls"
      onClick={(e) => e.stopPropagation()}
      className="absolute top-3 start-3 z-[400] flex flex-col items-start gap-2 pointer-events-none"
    >
      {/* 1. Слот кнопки Поиска строго фиксированного размера w-10 h-10 relative (не толкает нижние кнопки при раскрытии) */}
      <div
        data-testid="map-search-slot"
        className="w-10 h-10 relative pointer-events-auto shrink-0"
      >
        <button
          type="button"
          data-testid="map-search-toggle-btn"
          aria-label="Поиск места на карте"
          title="Поиск места на карте"
          onClick={() => setIsSearchExpanded(true)}
          className={MAP_CONTROL_BTN_CLASS}
        >
          <Search className="w-4 h-4 text-primary shrink-0" />
        </button>

        {isSearchExpanded && (
          <div
            data-testid="map-search-expanded"
            className="absolute start-0 top-0 z-10 h-10 w-72 sm:w-80 bg-surface/95 backdrop-blur text-text border border-border rounded-xl shadow-md px-1.5 flex items-center transition-all"
          >
            <form
              onSubmit={onSearchSubmit}
              data-testid="map-search-form"
              className="flex items-center gap-1 w-full h-full"
            >
              <button
                type="submit"
                aria-label="Найти место"
                title="Найти место"
                className="p-1.5 rounded-lg text-primary hover:bg-surface-muted shrink-0"
              >
                <Search className="w-4 h-4 shrink-0" />
              </button>
              <input
                ref={searchInputRef}
                type="text"
                value={searchQuery}
                onChange={(e) => onChangeSearchQuery(e.target.value)}
                placeholder="Поиск места на карте..."
                aria-label="Поиск места на карте"
                data-testid="map-search-input"
                className="flex-1 min-w-0 bg-transparent text-foreground text-xs px-1 py-1 focus:outline-none"
              />
              <button
                type="button"
                data-testid="map-search-close-btn"
                aria-label="Очистить и свернуть поиск"
                title="Очистить и свернуть поиск"
                onClick={() => {
                  onChangeSearchQuery("");
                  setIsSearchExpanded(false);
                }}
                className="p-1.5 rounded-lg text-muted-foreground hover:text-foreground hover:bg-surface-muted shrink-0"
              >
                <X className="w-3.5 h-3.5 shrink-0" />
              </button>
            </form>

            {matchingSuggestions.length > 0 && (
              <div
                role="listbox"
                aria-label="Подсказки поиска"
                data-testid="map-search-suggestions"
                className="absolute start-0 top-full mt-1 z-[900] w-72 sm:w-80 bg-card text-foreground border border-border rounded-xl shadow-xl p-1.5 max-h-48 overflow-y-auto space-y-0.5 text-xs"
              >
                {matchingSuggestions.map((place) => (
                  <button
                    key={place.id}
                    type="button"
                    role="option"
                    aria-selected={false}
                    data-testid={`map-search-suggestion-${place.id}`}
                    onClick={() => {
                      onSelectSearchPlace(place);
                      setIsSearchExpanded(false);
                    }}
                    className="w-full flex items-center justify-between gap-2 px-2 py-1.5 rounded-lg hover:bg-muted text-start transition-colors"
                  >
                    <span className="inline-flex items-center gap-1.5 min-w-0">
                      <MapPin className="w-3.5 h-3.5 text-primary shrink-0" />
                      <span className="truncate font-medium text-foreground">
                        {place.name}
                      </span>
                    </span>
                    {place.day_number && (
                      <span className="text-[10px] font-bold text-muted-foreground shrink-0">
                        Д{place.day_number}
                      </span>
                    )}
                  </button>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* 2. Кнопка Прицела геопозиции (LocateFixed) в едином стиле */}
      <div
        data-testid="map-locate-slot"
        className="w-10 h-10 relative pointer-events-auto shrink-0"
      >
        <button
          type="button"
          data-testid="map-locate-control-btn"
          aria-label={t.fixGpsPosition}
          title={t.fixGpsPosition}
          onClick={() => {
            onCenterUserLocation();
            setIsLocateTooltipOpen((prev) => !prev);
          }}
          className={`${MAP_CONTROL_BTN_CLASS} ${
            fixingGpsMode ? "ring-2 ring-primary text-primary" : ""
          }`}
        >
          <LocateFixed
            className={`w-4 h-4 shrink-0 ${
              fixingGpsMode ? "text-primary" : "text-primary"
            }`}
          />
        </button>

        {(isLocateTooltipOpen || fixingGpsMode) && (
          <div
            data-testid="map-locate-tooltip"
            className="absolute start-full ms-2 top-0 z-[900] bg-card text-foreground border border-border rounded-xl shadow-lg px-2.5 py-1.5 text-xs flex items-center gap-2 whitespace-nowrap"
          >
            <button
              type="button"
              data-testid="map-manual-gps-toggle-btn"
              onClick={onToggleFixingGps}
              className={`inline-flex items-center gap-1.5 px-2 py-1 rounded-lg font-semibold border transition-colors ${
                fixingGpsMode
                  ? "bg-accent text-primary-foreground border-primary"
                  : "bg-surface hover:bg-muted text-foreground border-border"
              }`}
            >
              <Crosshair className="w-3.5 h-3.5 shrink-0" />
              <span>
                {fixingGpsMode
                  ? "Кликните на карте (активно)"
                  : "Указать мою геопозицию кликом на карте"}
              </span>
            </button>
            <button
              type="button"
              aria-label="Скрыть меню геопозиции"
              onClick={() => {
                if (fixingGpsMode) {
                  onToggleFixingGps();
                }
                setIsLocateTooltipOpen(false);
              }}
              className="text-muted-foreground hover:text-foreground p-0.5"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        )}
      </div>

      {/* 3. Кнопка Увеличить масштаб (+) в едином стиле */}
      <button
        type="button"
        data-testid="map-zoom-in-btn"
        aria-label="Увеличить масштаб карты"
        title="Увеличить масштаб (+)"
        onClick={() => onZoomIn?.()}
        className={`${MAP_CONTROL_BTN_CLASS} pointer-events-auto shrink-0`}
      >
        <Plus className="w-4 h-4 shrink-0" />
      </button>

      {/* 4. Кнопка Уменьшить масштаб (−) в едином стиле */}
      <button
        type="button"
        data-testid="map-zoom-out-btn"
        aria-label="Уменьшить масштаб карты"
        title="Уменьшить масштаб (−)"
        onClick={() => onZoomOut?.()}
        className={`${MAP_CONTROL_BTN_CLASS} pointer-events-auto shrink-0`}
      >
        <Minus className="w-4 h-4 shrink-0" />
      </button>
    </div>
  );
};
