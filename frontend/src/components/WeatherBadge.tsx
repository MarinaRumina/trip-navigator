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
      return <Sun className={`${className} text-amber-600 dark:text-amber-400`} />;
    case "rain":
      return <CloudRain className={`${className} text-primary`} />;
    case "snow":
      return <Snowflake className={`${className} text-primary`} />;
    case "fog":
      return <CloudFog className={`${className} text-muted-foreground`} />;
    case "cloudy":
    default:
      return <CloudSun className={`${className} text-amber-600 dark:text-amber-400`} />;
  }
};

/** Форматирует температуру со знаком `+` для положительных значений (`+13°C`, `0°C`, `-2°C`). */
export function formatSignedTemp(tempC: number): string {
  const rounded = Math.round(tempC);
  return rounded > 0 ? `+${rounded}°C` : `${rounded}°C`;
}

/**
 * Классифицирует и форматирует интенсивность осадков для компактного погодного бейджа.
 * Если вероятность `< 25%` и осадки `< 0.2 мм/ч` — возвращает пустую строку.
 *
 * @param weather Прогноз погоды точки маршрута.
 * @returns Подпись вида `'35% слабый дождь'`, `'65% умеренный дождь (1.8 мм)'` или `''`.
 */
export function formatPrecipitationBadgeLabel(
  weather: StopWeatherForecast
): string {
  if (weather.precip_intensity_label && weather.precip_intensity_label.trim()) {
    return weather.precip_intensity_label.trim();
  }
  const prob = weather.precip_prob_pct ?? 0;
  const mm = weather.precip_mm ?? 0;
  if (prob < 25 && mm < 0.2) {
    return "";
  }
  const isSnow = weather.condition === "snow";
  let intensityWord = isSnow ? "слабый снег" : "слабый дождь";
  if (isSnow) {
    if (mm >= 2.5) intensityWord = "сильный снегопад";
    else if (mm >= 0.8) intensityWord = "умеренный снег";
  } else {
    if (mm >= 4.0 || prob >= 85) intensityWord = "сильный ливень";
    else if (mm >= 1.0 || prob >= 55) intensityWord = "умеренный дождь";
  }
  if (mm >= 0.5) {
    return `${prob}% ${intensityWord} (${mm.toFixed(1)} мм)`;
  }
  return `${prob}% ${intensityWord}`;
}

export interface WeatherBadgeProps {
  weather?: StopWeatherForecast | null;
  showRainAdvisory?: boolean;
}

/**
 * Отображает компактный бейдж погоды на час прибытия (`+13°C`, `+10°C • 35% слабый дождь`
 * или `+8°C • 65% умеренный дождь (1.8 мм)`) и предупреждающую плашку при реальном дожде на открытой точке.
 *
 * @param props Свойства `WeatherBadgeProps`.
 * @returns JSX-элемент бейджа погоды или `null`, если прогноз отсутствует.
 */
export const WeatherBadge: React.FC<WeatherBadgeProps> = ({
  weather,
  showRainAdvisory = true,
}) => {
  if (!weather) return null;

  const precipLabel = formatPrecipitationBadgeLabel(weather);
  const isRainyOrSnowy = Boolean(precipLabel);
  const hasOutdoorWarning = Boolean(weather.rain_warning);
  const tempLabel = formatSignedTemp(weather.temp_c);
  const precipText = precipLabel ? ` • ${precipLabel}` : "";

  return (
    <span className="inline-flex flex-wrap items-center gap-1.5">
      <span
        data-testid={`weather-badge-${weather.place_id}`}
        title={
          weather.rain_warning ||
          `Прогноз на ${weather.eta}: ${tempLabel}, ${weather.condition_label}, осадки ${weather.precip_prob_pct}% (${(
            weather.precip_mm ?? 0
          ).toFixed(1)} мм/ч), ветер ${weather.wind_speed_kmh} км/ч`
        }
        className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-semibold border ${
          hasOutdoorWarning
            ? "text-amber-900 dark:text-amber-200 bg-amber-100/90 dark:bg-amber-950/60 border-amber-300 dark:border-amber-700"
            : isRainyOrSnowy
            ? "bg-surface text-primary border-border"
            : "bg-surface text-foreground border-border"
        }`}
      >
        <WeatherConditionIcon
          condition={isRainyOrSnowy ? weather.condition : weather.condition === "rain" || weather.condition === "snow" ? "cloudy" : weather.condition}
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
          className="inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 text-[11px] font-semibold text-amber-900 dark:text-amber-200 bg-amber-100/90 dark:bg-amber-950/60 border border-amber-300 dark:border-amber-700"
        >
          <AlertTriangle className="w-3 h-3 shrink-0" />
          <span>Дождь на открытой точке — крытая альтернатива / термы</span>
        </span>
      )}
    </span>
  );
};
