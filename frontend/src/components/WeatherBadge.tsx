/**
 * Компактный переиспользуемый компонент погодного бейджа `WeatherBadge` с векторными SVG-иконками.
 * Используется в `DayStopCard`, `PlaceCardModal` и `MorningBriefingModal`.
 */
import React from "react";
import {
  AlertTriangle,
  CloudFog,
  CloudRain,
  CloudSun,
  Snowflake,
  Sun,
} from "lucide-react";
import { StopWeatherForecast, WeatherCondition } from "../types";

/**
 * Отображает векторную SVG-иконку погоды `lucide-react` по нормализованному коду условия.
 *
 * @param props Код погоды `condition` и CSS-класс `className`.
 * @returns Векторная SVG-иконка погоды.
 */
export const WeatherConditionIcon: React.FC<{
  condition: WeatherCondition | string;
  className?: string;
}> = ({ condition, className = "w-3.5 h-3.5 shrink-0" }) => {
  switch (condition) {
    case "clear":
      return <Sun className={`${className} text-amber-500`} />;
    case "rain":
      return <CloudRain className={`${className} text-primary`} />;
    case "snow":
      return <Snowflake className={`${className} text-primary`} />;
    case "fog":
      return <CloudFog className={`${className} text-muted-foreground`} />;
    case "cloudy":
    default:
      return <CloudSun className={`${className} text-amber-500`} />;
  }
};

/** Форматирует температуру со знаком `+` для положительных значений (`+13°C`, `0°C`, `-2°C`). */
export function formatSignedTemp(tempC: number): string {
  const rounded = Math.round(tempC);
  return rounded > 0 ? `+${rounded}°C` : `${rounded}°C`;
}

export interface WeatherBadgeProps {
  weather?: StopWeatherForecast | null;
  showRainAdvisory?: boolean;
}

/**
 * Отображает компактный бейдж погоды на час прибытия (`+13°C` или `+6°C • 80% дождь`)
 * и мягкую предупреждающую плашку при дожде на открытой природной точке.
 *
 * @param props Свойства `WeatherBadgeProps`.
 * @returns JSX-элемент бейджа погоды или `null`, если прогноз отсутствует.
 */
export const WeatherBadge: React.FC<WeatherBadgeProps> = ({
  weather,
  showRainAdvisory = true,
}) => {
  if (!weather) return null;

  const isRainyOrSnowy =
    weather.condition === "rain" ||
    weather.condition === "snow" ||
    weather.precip_prob_pct >= 50;
  const hasOutdoorWarning = Boolean(weather.rain_warning);
  const tempLabel = formatSignedTemp(weather.temp_c);
  const precipText =
    weather.precip_prob_pct >= 25
      ? ` • ${weather.precip_prob_pct}% ${
          weather.condition === "snow" ? "снег" : "дождь"
        }`
      : "";

  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <span
        data-testid={`weather-badge-${weather.place_id}`}
        title={
          weather.rain_warning ||
          `Прогноз на ${weather.eta}: ${tempLabel}, ${weather.condition_label}, осадки ${weather.precip_prob_pct}%, ветер ${weather.wind_speed_kmh} км/ч`
        }
        className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-semibold border ${
          hasOutdoorWarning
            ? "bg-surface text-amber-500 border-amber-500/60"
            : isRainyOrSnowy
            ? "bg-surface text-primary border-border"
            : "bg-surface text-foreground border-border"
        }`}
      >
        <WeatherConditionIcon
          condition={weather.condition}
          className="w-3 h-3 shrink-0"
        />
        <span>
          {tempLabel}
          {precipText}
        </span>
      </span>

      {showRainAdvisory && weather.rain_warning && (
        <span
          data-testid={`weather-rain-advisory-${weather.place_id}`}
          title={weather.rain_warning}
          className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-medium bg-surface text-amber-500 border border-amber-500/50"
        >
          <AlertTriangle className="w-3 h-3 shrink-0" />
          <span>Дождь на открытой точке — крытая альтернатива / термы</span>
        </span>
      )}
    </span>
  );
};
