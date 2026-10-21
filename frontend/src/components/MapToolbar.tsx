/**
 * Подкомпонент панели вкладок дней, фильтров слоев и поиска на карте `MapToolbar`.
 * Обеспечивает выбор дня (`Все дни`, `День 1`..`8`, `Рядом со мной`),
 * приглушение основного маршрута (40% opacity), переключение слоев, кнопку «Поправить геопозицию»
 * и защиту от проваливания кликов сквозь тулбар на карту Leaflet (`L.DomEvent.disableClickPropagation`).
 */
import React, { useEffect, useRef } from "react";
import L from "leaflet";
import {
  Crosshair,
  EyeOff,
  Landmark,
  MapPin,
  Search,
  X,
} from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import { LayerCategory, PlaceLayer } from "../types";
import {
  DEFAULT_PLACE_LAYERS,
  LayerIcon,
  getShortLayerLabel,
} from "./PlaceLayerSelector";

export interface MapToolbarProps {
  activeDay: number | null;
  nearMeMode: boolean;
  onSelectDay: (day: number | null, nearMe?: boolean) => void;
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

/**
 * Отображает верхнюю панель управления картой (дни, слои, поиск, ручная коррекция GPS).
 *
 * @param props Свойства `MapToolbarProps`.
 * @returns JSX-элемент панели управления картой.
 */
export const MapToolbar: React.FC<MapToolbarProps> = ({
  activeDay,
  nearMeMode,
  onSelectDay,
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

  useEffect(() => {
    if (toolbarRef.current && L?.DomEvent?.disableClickPropagation) {
      L.DomEvent.disableClickPropagation(toolbarRef.current);
    }
  }, []);

  const effectiveLayers = (layers.length > 0 ? layers : DEFAULT_PLACE_LAYERS).filter(
    (l) => l.slug !== "attraction"
  );

  return (
    <div
      ref={toolbarRef}
      onClick={(e) => e.stopPropagation()}
      className="z-20 relative"
    >
      <div className="bg-card border-b border-border px-3 py-1.5 flex items-center gap-1.5 overflow-x-auto">
        <button
          type="button"
          onClick={() => onSelectDay(null, false)}
          className={`px-2.5 py-1 rounded-lg text-xs font-semibold shrink-0 border ${
            activeDay === null && !nearMeMode
              ? "bg-accent text-primary-foreground border-border"
              : "bg-surface text-muted-foreground border-border"
          }`}
        >
          {t.allDays}
        </button>

        {[1, 2, 3, 4, 5, 6, 7, 8].map((day) => (
          <button
            key={day}
            type="button"
            onClick={() => onSelectDay(day, false)}
            className={`px-2.5 py-1 rounded-lg text-xs font-semibold shrink-0 border ${
              activeDay === day && !nearMeMode
                ? "bg-accent text-primary-foreground border-border"
                : "bg-surface text-foreground border-border"
            }`}
          >
            {t.dayPrefix} {day}
          </button>
        ))}

        <button
          type="button"
          onClick={() => onSelectDay(null, true)}
          className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg text-xs font-semibold shrink-0 border ${
            nearMeMode
              ? "bg-accent text-primary-foreground border-border"
              : "bg-surface text-primary border-border"
          }`}
        >
          <MapPin className="w-3.5 h-3.5 shrink-0" />
          <span>{t.nearMe}</span>
        </button>
      </div>

      <div className="bg-surface border-b border-border px-3 py-1.5 flex flex-wrap items-center justify-between gap-2 text-xs">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-card border border-border font-semibold text-foreground">
            <Landmark className="w-3.5 h-3.5 text-primary shrink-0" />
            <span>{t.layerMain}</span>
          </span>

          <button
            type="button"
            onClick={onToggleDimPrimary}
            title={t.dimPrimaryRoute}
            className={`flex items-center gap-1 px-2 py-1 rounded-lg border border-border font-medium ${
              dimPrimaryRoute
                ? "bg-accent text-primary-foreground"
                : "bg-card text-muted-foreground"
            }`}
          >
            <EyeOff className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden md:inline">{t.dimPrimaryRoute}</span>
          </button>

          {effectiveLayers.map((layer) => {
            const isEnabled = enabledLayers[layer.slug] !== false;
            const shortLabel = getShortLayerLabel(layer.slug, layers);
            return (
              <button
                key={layer.slug}
                type="button"
                title={layer.title_ru}
                onClick={() => onToggleLayer(layer.slug)}
                className={`inline-flex items-center gap-1 px-2 py-1 rounded-lg border border-border font-medium ${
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

        <div className="flex items-center gap-1.5">
          <form onSubmit={onSearchSubmit} className="flex items-center gap-1">
            <div className="relative flex items-center">
              <input
                type="text"
                value={searchQuery}
                onChange={(e) => onChangeSearchQuery(e.target.value)}
                placeholder="Поиск места на карте..."
                className="bg-card text-foreground border border-border rounded-lg ps-2.5 pe-6 py-1 text-xs"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={() => onChangeSearchQuery("")}
                  aria-label="Очистить поиск"
                  title="Очистить поиск"
                  className="absolute end-1.5 text-muted-foreground hover:text-foreground font-bold"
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
            className={`flex items-center gap-1 px-2.5 py-1 rounded-lg border border-border font-semibold ${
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
