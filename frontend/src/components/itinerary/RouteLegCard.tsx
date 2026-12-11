/**
 * Карточка попарного перехода `RouteLegCard` между соседними остановками дня (`Stop A -> Leg -> Stop B`).
 * Поддерживает:
 * - Независимое переключение `Пешком / Транспорт / Такси` (`PATCH /legs/{leg_id}`);
 * - Отображение линий общественного транспорта (`transit_details.lines`);
 * - Предупреждения валидатора сегмента (`steep_climb` > 60 м, `after_last_transit`, `gated_or_weather_closed`);
 * - Управление вложенными транзитными `via`-точками (`pause_duration_min`, клик для вызова `PlaceDetailSheet` / ИИ);
 * - Кнопку живой навигации Google Maps «Только следующий шаг».
 */
import React, { useState } from "react";
import {
  AlertTriangle,
  CarTaxiFront,
  Footprints,
  Mountain,
  Navigation,
  Plus,
  Route,
  TrainFront,
  X,
} from "lucide-react";
import { Place } from "../../types";
import {
  CityLegViaPoint,
  CityRouteLeg,
  CityTransportMode,
} from "../../types/cityMode";

export interface RouteLegCardProps {
  leg: CityRouteLeg;
  availableViaCandidates: Place[];
  onChangeMode: (legId: number, mode: CityTransportMode) => Promise<void>;
  onUpdateViaPoints: (legId: number, viaPoints: CityLegViaPoint[]) => Promise<void>;
  onOpenLiveNavigation: (legId: number) => Promise<void>;
  onCalculateExactLeg?: (legId: number) => Promise<void>;
  onOpenViaPlaceDetails?: (placeId: number) => void;
}

const MODE_OPTIONS: Array<{
  mode: CityTransportMode;
  ariaLabel: string;
  icon: React.ReactNode;
}> = [
  {
    mode: "walk",
    ariaLabel: "Пешком",
    icon: <Footprints className="w-[18px] h-[18px] shrink-0" />,
  },
  {
    mode: "transit",
    ariaLabel: "Общественный транспорт",
    icon: <TrainFront className="w-[18px] h-[18px] shrink-0" />,
  },
  {
    mode: "taxi",
    ariaLabel: "Такси / Авто",
    icon: <CarTaxiFront className="w-[18px] h-[18px] shrink-0" />,
  },
];

/**
 * Рендерит интерактивный сегмент перехода между остановками городского маршрута.
 */
export const RouteLegCard: React.FC<RouteLegCardProps> = ({
  leg,
  availableViaCandidates,
  onChangeMode,
  onUpdateViaPoints,
  onOpenLiveNavigation,
  onCalculateExactLeg,
  onOpenViaPlaceDetails,
}) => {
  const [isAddingVia, setIsAddingVia] = useState(false);
  const [selectedViaPlaceId, setSelectedViaPlaceId] = useState<string>("");
  const [viaPauseMin, setViaPauseMin] = useState<number>(5);

  const distKm = leg.distance_m ? (leg.distance_m / 1000).toFixed(2) : "0.0";
  const transitLines = leg.transit_details?.lines || [];
  const isDraftLeg =
    leg.estimation_source === "draft_haversine" ||
    leg.estimation_source === "haversine_fallback";

  const handleAddVia = async () => {
    const pid = Number(selectedViaPlaceId);
    if (!pid) return;
    const nextVias: CityLegViaPoint[] = [
      ...(leg.via_points || []),
      {
        place_id: pid,
        order_index: (leg.via_points || []).length,
        pause_duration_min: Math.max(0, viaPauseMin),
      },
    ];
    await onUpdateViaPoints(leg.id, nextVias);
    setSelectedViaPlaceId("");
    setIsAddingVia(false);
  };

  const handleRemoveVia = async (idxToRemove: number) => {
    const nextVias = (leg.via_points || [])
      .filter((_, idx) => idx !== idxToRemove)
      .map((v, i) => ({ ...v, order_index: i }));
    await onUpdateViaPoints(leg.id, nextVias);
  };

  return (
    <div
      data-testid={`route-leg-card-${leg.id}`}
      className="ms-4 my-1 ps-3 border-s-2 border-border py-1 space-y-1 text-xs"
    >
      <div
        data-testid={`route-leg-main-row-${leg.id}`}
        className="flex items-center justify-between gap-2"
      >
        {/* Компактный переключатель иконок способа передвижения (18px SVG без текстовых подписей) */}
        <div className="inline-flex items-center rounded-xl bg-surface border border-border p-0.5 shrink-0">
          {MODE_OPTIONS.map((opt) => {
            const active = leg.transport_mode === opt.mode;
            return (
              <button
                key={opt.mode}
                type="button"
                title={opt.ariaLabel}
                aria-label={opt.ariaLabel}
                data-testid={`leg-${leg.id}-mode-${opt.mode}`}
                onClick={() => onChangeMode(leg.id, opt.mode)}
                className={`inline-flex items-center justify-center p-1.5 rounded-lg transition-colors ${
                  active
                    ? "bg-accent text-accent-foreground shadow-sm"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                {opt.icon}
              </button>
            );
          })}
        </div>

        {/* Длительность, дистанция и набор высоты в одной строке */}
        <div className="flex items-center gap-1.5 min-w-0 truncate">
          <span className="font-semibold text-foreground whitespace-nowrap">
            {isDraftLeg ? "~" : ""}
            {leg.duration_min ?? 0} мин • {distKm} км
          </span>
          {leg.elevation_gain_m !== null && leg.elevation_gain_m > 0 && (
            <span
              data-testid={`leg-${leg.id}-elevation`}
              className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md bg-surface border border-border text-muted-foreground whitespace-nowrap"
            >
              <Mountain className="w-3 h-3 text-amber-500 shrink-0" />
              <span>+{leg.elevation_gain_m} м</span>
            </span>
          )}
          {isDraftLeg && (
            <span
              data-testid={`leg-${leg.id}-draft-badge`}
              title="Локальная черновая оценка Haversine * 1.3 (0 запросов к Google API)"
              className="hidden sm:inline-block px-1.5 py-0.5 rounded-md bg-surface border border-border text-[10px] font-semibold text-amber-500 whitespace-nowrap"
            >
              Черновик
            </span>
          )}
        </div>

        {/* Компактные кнопки перехода («Уточнить» / «В путь») */}
        <div className="flex items-center gap-1 ms-auto shrink-0">
          {isDraftLeg && onCalculateExactLeg && (
            <button
              type="button"
              data-testid={`leg-${leg.id}-calc-exact-btn`}
              onClick={() => onCalculateExactLeg(leg.id)}
              title="Рассчитать точный переход через Google Routes API"
              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-surface hover:bg-muted text-primary border border-border text-[11px] font-semibold whitespace-nowrap"
            >
              <Route className="w-3 h-3 shrink-0" />
              <span>Уточнить</span>
            </button>
          )}
          <button
            type="button"
            data-testid={`leg-${leg.id}-nav-btn`}
            onClick={() => onOpenLiveNavigation(leg.id)}
            title="Живая навигация от текущего GPS"
            className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-surface hover:bg-muted text-primary border border-border font-semibold whitespace-nowrap"
          >
            <Navigation className="w-3 h-3 shrink-0" />
            <span>В путь</span>
          </button>
        </div>
      </div>

      {/* Бейджи линий общественного транспорта */}
      {leg.transport_mode === "transit" && transitLines.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          {transitLines.map((ln, idx) => (
            <span
              key={`${ln.line}-${idx}`}
              className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-surface border border-border text-foreground font-semibold text-[11px]"
            >
              <TrainFront className="w-3 h-3 text-primary" />
              <span>{ln.line}</span>
              {ln.from_stop && ln.to_stop && (
                <span className="text-muted-foreground font-normal">
                  ({ln.from_stop} - {ln.to_stop})
                </span>
              )}
            </span>
          ))}
        </div>
      )}

      {/* Вложенные транзитные via-точки */}
      <div className="flex flex-wrap items-center gap-1.5">
        {(leg.via_points || []).map((vp, idx) => (
          <span
            key={`${vp.place_id}-${idx}`}
            data-testid={`leg-${leg.id}-via-${vp.place_id}`}
            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg bg-surface border border-border text-foreground text-[11px]"
          >
            <button
              type="button"
              onClick={() => onOpenViaPlaceDetails?.(vp.place_id)}
              className="font-semibold hover:text-primary text-start"
            >
              через: {vp.name || `#${vp.place_id}`}
            </button>
            {vp.pause_duration_min > 0 && (
              <span className="text-muted-foreground">
                (+{vp.pause_duration_min} мин)
              </span>
            )}
            <button
              type="button"
              aria-label="Удалить транзитную точку"
              onClick={() => handleRemoveVia(idx)}
              className="text-muted-foreground hover:text-red-500"
            >
              <X className="w-3 h-3" />
            </button>
          </span>
        ))}

        {!isAddingVia ? (
          <button
            type="button"
            data-testid={`leg-${leg.id}-add-via-toggle`}
            onClick={() => setIsAddingVia(true)}
            className="inline-flex items-center gap-1 text-[11px] text-muted-foreground hover:text-primary font-medium"
          >
            <Plus className="w-3 h-3" />
            <span>Транзитная точка (via)</span>
          </button>
        ) : (
          <div className="flex flex-wrap items-center gap-1.5 bg-surface p-1.5 rounded-xl border border-border w-full">
            <select
              value={selectedViaPlaceId}
              onChange={(e) => setSelectedViaPlaceId(e.target.value)}
              className="flex-1 min-w-[130px] bg-card text-foreground border border-border rounded-lg px-2 py-1 text-xs"
            >
              <option value="">Выберите точку прохода...</option>
              {availableViaCandidates.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
            <input
              type="number"
              min={0}
              max={60}
              value={viaPauseMin}
              onChange={(e) => setViaPauseMin(Number(e.target.value))}
              className="w-16 bg-card text-foreground border border-border rounded-lg px-1.5 py-1 text-xs"
              title="Пауза в минутах (0 — чистый проход)"
            />
            <button
              type="button"
              onClick={handleAddVia}
              className="px-2 py-1 rounded-lg bg-accent text-accent-foreground font-semibold"
            >
              OK
            </button>
            <button
              type="button"
              onClick={() => setIsAddingVia(false)}
              className="px-1.5 py-1 text-muted-foreground hover:text-foreground"
            >
              Отмена
            </button>
          </div>
        )}
      </div>

      {/* Предупреждения на переходе (крутой подъем > 60 м, последний поезд, перекрытие) */}
      {(leg.leg_warnings || []).map((w, idx) => (
        <div
          key={`${w.code}-${idx}`}
          data-testid={`leg-${leg.id}-warning-${w.code}`}
          className="flex items-start gap-1.5 px-2.5 py-1.5 rounded-xl bg-surface border border-border text-amber-500 text-[11px] font-medium"
        >
          <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
          <span>{w.message}</span>
        </div>
      ))}
    </div>
  );
};
