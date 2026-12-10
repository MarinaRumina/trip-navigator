/**
 * Верхняя контекстная панель дня городского режима (`CityDayTopBar`).
 * Содержит:
 * - Переключатель календарных дней поездки (`День 1..N`);
 * - Компактную почасовую ленту погоды базового города (`09:00..21:00`) + время заката/сумерек (`Astral`);
 * - Индикатор дня смены жилья (`is_accommodation_change_day`) с быстрой кнопкой включения слоя `Багаж`;
 * - Кнопку импорта/участников и переключатель режима `Планирование` <-> `В поездке` (`Walk Mode`).
 */
import React from "react";
import {
  Cloud,
  CloudRain,
  Compass,
  Footprints,
  Luggage,
  Settings2,
  Sun,
  Sunset,
} from "lucide-react";
import {
  CityDayWeatherAndDaylight,
  CityTripDaySummary,
} from "../../types/cityMode";

export interface CityDayTopBarProps {
  days: CityTripDaySummary[];
  activeDayNumber: number;
  onSelectDay: (dayNum: number) => void;
  weatherAndDaylight: CityDayWeatherAndDaylight | null;
  isAccommodationChangeDay: boolean;
  isLuggageLayerEnabled: boolean;
  onEnableLuggageLayer: () => void;
  isWalkMode: boolean;
  onToggleWalkMode: (walk: boolean) => void;
  onOpenImportsAndMembers: () => void;
}

const WeatherConditionIcon: React.FC<{ condition: string }> = ({ condition }) => {
  if (condition === "rain" || condition === "snow") {
    return <CloudRain className="w-3.5 h-3.5 text-primary shrink-0" />;
  }
  if (condition === "clear") {
    return <Sun className="w-3.5 h-3.5 text-amber-500 shrink-0" />;
  }
  return <Cloud className="w-3.5 h-3.5 text-muted-foreground shrink-0" />;
};

function formatShortDate(isoDate: string): string {
  const parts = (isoDate || "").split("-");
  if (parts.length === 3) {
    return `${parts[2]}.${parts[1]}`;
  }
  return isoDate;
}

/**
 * Отображает верхнюю панель выбранного дня в режиме `city`.
 */
export const CityDayTopBar: React.FC<CityDayTopBarProps> = ({
  days,
  activeDayNumber,
  onSelectDay,
  weatherAndDaylight,
  isAccommodationChangeDay,
  isLuggageLayerEnabled,
  onEnableLuggageLayer,
  isWalkMode,
  onToggleWalkMode,
  onOpenImportsAndMembers,
}) => {
  return (
    <div
      data-testid="city-day-top-bar"
      className="w-full bg-card border-b border-border px-3 py-2 flex flex-wrap items-center justify-between gap-2 z-[550]"
    >
      {/* 1. Вкладки дней поездки */}
      <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar max-w-full">
        {days.map((d) => {
          const isSelected = d.day_number === activeDayNumber;
          return (
            <button
              key={d.id}
              type="button"
              data-testid={`city-day-tab-${d.day_number}`}
              onClick={() => onSelectDay(d.day_number)}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-bold border transition-colors whitespace-nowrap ${
                isSelected
                  ? "bg-accent text-accent-foreground border-border shadow-sm"
                  : "bg-surface hover:bg-muted text-foreground border-border"
              }`}
            >
              <span>Д{d.day_number}</span>
              <span className="opacity-80 font-normal">
                {formatShortDate(d.trip_date)}
              </span>
            </button>
          );
        })}
      </div>

      {/* 2. Почасовая лента погоды базового города + закат Astral + индикатор смены жилья */}
      <div className="flex items-center gap-2 overflow-x-auto no-scrollbar ms-auto">
        {isAccommodationChangeDay && (
          <button
            type="button"
            data-testid="accommodation-change-luggage-btn"
            title="День смены жилья: показать камеры хранения багажа на карте"
            onClick={onEnableLuggageLayer}
            className={`inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-semibold border shadow-sm transition-colors ${
              isLuggageLayerEnabled
                ? "bg-primary text-primary-foreground border-primary"
                : "bg-card hover:bg-surface text-foreground border-amber-500"
            }`}
          >
            <Luggage className="w-3.5 h-3.5 shrink-0" />
            <span>Багаж</span>
            {!isLuggageLayerEnabled && (
              <span
                aria-hidden="true"
                className="w-1.5 h-1.5 rounded-full bg-amber-500"
              />
            )}
          </button>
        )}

        {weatherAndDaylight && (
          <div
            data-testid="city-hourly-weather-strip"
            className="hidden md:flex items-center gap-2 px-2.5 py-1 rounded-xl bg-surface border border-border text-[11px]"
          >
            {weatherAndDaylight.hourly_strip.map((pt) => (
              <span
                key={pt.hour}
                className="inline-flex items-center gap-1 text-foreground whitespace-nowrap"
                title={`${pt.time}: ${pt.condition_label}, ${pt.precip_prob_pct}%`}
              >
                <span className="text-muted-foreground">{pt.hour}ч</span>
                <WeatherConditionIcon condition={pt.condition} />
                <span className="font-semibold">{Math.round(pt.temp_c)}°</span>
              </span>
            ))}
            <span
              data-testid="city-sunset-badge"
              className="inline-flex items-center gap-1 ps-2 border-s border-border text-foreground font-semibold"
              title={`Сумерки: ${weatherAndDaylight.dusk_time}`}
            >
              <Sunset className="w-3.5 h-3.5 text-amber-500" />
              <span>{weatherAndDaylight.sunset_time}</span>
            </span>
          </div>
        )}

        {/* Кнопка Импорт / Брони / Участники */}
        <button
          type="button"
          data-testid="open-city-imports-modal-btn"
          onClick={onOpenImportsAndMembers}
          title="Импорт броней, списков Google Maps и участники"
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl text-xs font-semibold bg-surface hover:bg-muted text-foreground border border-border"
        >
          <Settings2 className="w-3.5 h-3.5 text-primary" />
          <span className="hidden sm:inline">Импорт</span>
        </button>

        {/* Переключатель Планирование <-> В поездке (Walk Mode) */}
        <div
          data-testid="city-mode-view-switch"
          className="inline-flex items-center rounded-xl bg-surface border border-border p-0.5 text-xs font-semibold"
        >
          <button
            type="button"
            data-testid="switch-planning-mode-btn"
            onClick={() => onToggleWalkMode(false)}
            className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg transition-colors ${
              !isWalkMode
                ? "bg-card text-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <Compass className="w-3.5 h-3.5 text-primary" />
            <span>Планирование</span>
          </button>
          <button
            type="button"
            data-testid="switch-walk-mode-btn"
            onClick={() => onToggleWalkMode(true)}
            className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-lg transition-colors ${
              isWalkMode
                ? "bg-accent text-accent-foreground shadow-sm"
                : "text-muted-foreground hover:text-foreground"
            }`}
          >
            <Footprints className="w-3.5 h-3.5" />
            <span>В поездке</span>
          </button>
        </div>
      </div>
    </div>
  );
};
