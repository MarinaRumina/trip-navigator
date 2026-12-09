/**
 * Горизонтальная лента чипсов-слоев поверх верха карты (`CityLayerChipsBar`)
 * с переключателем провайдера карты (`Google` <-> `OSM`) и кнопкой «Показать весь день».
 * Строго использует векторные SVG-иконки `lucide-react`, семантические цвета и логические отступы RTL/LTR.
 */
import React from "react";
import {
  Bath,
  Coffee,
  EyeOff,
  Globe,
  Layers,
  ListOrdered,
  Luggage,
  Map as MapIcon,
  Maximize2,
  Route,
  ShoppingBag,
  Sparkles,
  TrainFront,
  Utensils,
} from "lucide-react";
import { SupportedLocale } from "../../types";
import { CityMapLayerId, MapProviderId } from "../../types/cityMode";

export interface CityLayerChipsBarProps {
  enabledLayers: Record<CityMapLayerId, boolean>;
  onToggleLayer: (layerId: CityMapLayerId) => void;
  mapProvider: MapProviderId;
  hasGoogleMapsKey: boolean;
  onChangeMapProvider: (provider: MapProviderId) => void;
  onFitEntireDay: () => void;
  locale?: SupportedLocale;
}

interface LayerChipConfig {
  id: CityMapLayerId;
  labelRu: string;
  labelHe: string;
  icon: React.ReactNode;
}

const LAYER_CHIPS: LayerChipConfig[] = [
  {
    id: "plan",
    labelRu: "План дня",
    labelHe: "תוכנית יום",
    icon: <ListOrdered className="w-3.5 h-3.5 shrink-0" />,
  },
  {
    id: "active_options",
    labelRu: "Актуальные опции",
    labelHe: "אפשרויות פתוחות",
    icon: <Layers className="w-3.5 h-3.5 shrink-0" />,
  },
  {
    id: "muted",
    labelRu: "Неактуальные / Закрытые",
    labelHe: "סגור / ביקרנו",
    icon: <EyeOff className="w-3.5 h-3.5 shrink-0" />,
  },
  {
    id: "food_meal",
    labelRu: "Обед/Ужин",
    labelHe: "מסעדות",
    icon: <Utensils className="w-3.5 h-3.5 shrink-0" />,
  },
  {
    id: "food_snack",
    labelRu: "Кофе/Перекус",
    labelHe: "קפה",
    icon: <Coffee className="w-3.5 h-3.5 shrink-0" />,
  },
  {
    id: "entertainment",
    labelRu: "Развлечения",
    labelHe: "בילויים",
    icon: <Sparkles className="w-3.5 h-3.5 shrink-0" />,
  },
  {
    id: "shopping",
    labelRu: "Покупки",
    labelHe: "קניות",
    icon: <ShoppingBag className="w-3.5 h-3.5 shrink-0" />,
  },
  {
    id: "transport",
    labelRu: "Транспорт",
    labelHe: "תחבורה",
    icon: <TrainFront className="w-3.5 h-3.5 shrink-0" />,
  },
  {
    id: "toilet",
    labelRu: "Туалеты",
    labelHe: "שירותים",
    icon: <Bath className="w-3.5 h-3.5 shrink-0" />,
  },
  {
    id: "luggage",
    labelRu: "Багаж",
    labelHe: "מזוודות",
    icon: <Luggage className="w-3.5 h-3.5 shrink-0" />,
  },
  {
    id: "route_line",
    labelRu: "Линия маршрута",
    labelHe: "קו מסלול",
    icon: <Route className="w-3.5 h-3.5 shrink-0" />,
  },
];

/**
 * Отображает панель переключения контекстных слоев Дня N поверх карты.
 */
export const CityLayerChipsBar: React.FC<CityLayerChipsBarProps> = ({
  enabledLayers,
  onToggleLayer,
  mapProvider,
  hasGoogleMapsKey,
  onChangeMapProvider,
  onFitEntireDay,
  locale = "ru",
}) => {
  return (
    <div
      data-testid="city-layer-chips-bar"
      className="absolute top-2.5 start-2.5 end-2.5 z-[450] flex items-center justify-between gap-2 pointer-events-none"
    >
      {/* Горизонтальная карусель чипсов-слоев */}
      <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar py-1 px-1 pointer-events-auto max-w-full">
        {LAYER_CHIPS.map((chip) => {
          const isActive = Boolean(enabledLayers[chip.id]);
          const label = locale === "he" ? chip.labelHe : chip.labelRu;
          return (
            <button
              key={chip.id}
              type="button"
              data-testid={`city-layer-chip-${chip.id}`}
              aria-pressed={isActive}
              onClick={() => onToggleLayer(chip.id)}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-full text-xs font-semibold border shadow-sm whitespace-nowrap transition-colors ${
                isActive
                  ? "bg-accent text-accent-foreground border-border"
                  : "bg-card/95 hover:bg-surface text-foreground border-border"
              }`}
            >
              {chip.icon}
              <span>{label}</span>
            </button>
          );
        })}
      </div>

      {/* Кнопка «Показать весь день» и переключатель провайдера карты (Google / OSM) */}
      <div className="flex items-center gap-1.5 shrink-0 pointer-events-auto">
        <button
          type="button"
          data-testid="city-fit-day-btn"
          onClick={onFitEntireDay}
          title={locale === "he" ? "הצג את כל היום" : "Показать весь день"}
          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-full text-xs font-semibold bg-card hover:bg-surface text-foreground border border-border shadow-sm"
        >
          <Maximize2 className="w-3.5 h-3.5 text-primary" />
          <span className="hidden sm:inline">
            {locale === "he" ? "כל היום" : "Весь день"}
          </span>
        </button>

        <div
          data-testid="map-provider-switch"
          className="inline-flex items-center rounded-full bg-card border border-border p-0.5 shadow-sm text-[11px] font-bold"
        >
          <button
            type="button"
            data-testid="map-provider-google-btn"
            onClick={() => onChangeMapProvider("google")}
            title={
              hasGoogleMapsKey
                ? "Google Maps Vector"
                : "Google Maps (без ключа включится фоллбэк OSM)"
            }
            className={`inline-flex items-center gap-1 px-2 py-1 rounded-full transition-colors ${
              mapProvider === "google"
                ? "bg-accent text-accent-foreground"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <Globe className="w-3 h-3" />
            <span>G</span>
          </button>
          <button
            type="button"
            data-testid="map-provider-leaflet-btn"
            onClick={() => onChangeMapProvider("leaflet")}
            title="OpenStreetMap / Leaflet"
            className={`inline-flex items-center gap-1 px-2 py-1 rounded-full transition-colors ${
              mapProvider === "leaflet"
                ? "bg-accent text-accent-foreground"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <MapIcon className="w-3 h-3" />
            <span>OSM</span>
          </button>
        </div>
      </div>
    </div>
  );
};
