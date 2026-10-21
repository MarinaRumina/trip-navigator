/**
 * Ненавязчивый баннер обнаруженных фоновых остановок `UnplannedStopsBar`.
 * Отображает кластеры остановок длительностью >= 4 минут (Stay-Point Cluster)
 * с дедупликацией в радиусе 350 метров и позволяет сохранить их или отклонить.
 */
import React from "react";
import { Check, MapPin, X } from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import { UnconfirmedStop } from "../types";
import { calculateDistanceMeters } from "../utils/navigationLinks";

export interface UnplannedStopsBarProps {
  stops: UnconfirmedStop[];
  onPromote: (stop: UnconfirmedStop) => Promise<void>;
  onDiscard: (stopId: number) => Promise<void>;
  t: TranslationDictionary;
}

/**
 * Отображает уведомление о найденных 4+ минутных остановках по GPS-треку
 * с фильтрацией дубликатов ближе 350 метров.
 *
 * @param props Свойства компонента `UnplannedStopsBarProps`.
 * @returns JSX-элемент баннера или `null`, если буфер остановок пуст.
 */
export const UnplannedStopsBar: React.FC<UnplannedStopsBarProps> = ({
  stops,
  onPromote,
  onDiscard,
  t,
}) => {
  if (!stops || stops.length === 0) return null;

  const uniqueStops: UnconfirmedStop[] = [];
  for (const s of stops) {
    const isDuplicate = uniqueStops.some(
      (existing) =>
        calculateDistanceMeters(existing.lat, existing.lng, s.lat, s.lng) <= 350
    );
    if (!isDuplicate) {
      uniqueStops.push(s);
    }
  }

  if (uniqueStops.length === 0) return null;

  return (
    <div
      role="region"
      aria-label="Незапланированные остановки"
      className="fixed top-14 inset-x-0 mx-auto z-[1000] max-w-2xl w-[calc(100%-1.5rem)] bg-card/95 backdrop-blur-md border border-border rounded-2xl shadow-lg px-3.5 py-2 flex flex-wrap items-center justify-between gap-2"
    >
      <div className="flex items-center gap-2 text-xs font-semibold text-foreground">
        <MapPin className="w-4 h-4 text-amber-500 shrink-0" />
        <span>
          {t.unplannedStopsBanner} ({uniqueStops.length}):
        </span>
      </div>


      <div className="flex flex-wrap items-center gap-2">
        {uniqueStops.map((stop) => (
          <div
            key={stop.id}
            className="flex items-center gap-2 bg-card border border-border rounded-lg px-2.5 py-1 text-xs"
          >
            <span className="font-medium text-foreground">
              {stop.suggested_name || "Живописная остановка"} ({stop.duration_min} мин)
            </span>
            <button
              type="button"
              onClick={() => onPromote(stop)}
              title="Сохранить как посещенное место"
              className="flex items-center gap-1 bg-muted hover:bg-surface text-green-500 px-2 py-0.5 rounded font-semibold"
            >
              <Check className="w-3.5 h-3.5" />
              <span>Сохранить</span>
            </button>
            <button
              type="button"
              onClick={() => onDiscard(stop.id)}
              title="Скрыть остановку"
              className="flex items-center text-muted-foreground hover:text-red-500 p-0.5"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        ))}
      </div>
    </div>
  );
};
