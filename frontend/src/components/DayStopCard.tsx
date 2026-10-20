/**
 * Карточка отдельной остановки в расписании дня (`DayStopCard`).
 * Поддерживает:
 * - Фокус на карте (`flyTo`) при клике по карточке или названию места.
 * - Бейджик `🔀 Альтернатива` для взаимоисключающих вариантов (`Опция 1/2`, `1.9а/1.9б`, `3.14а/3.14б`)
 *   с переключением активного варианта в 1 клик.
 * - Инлайн-редактирование времени осмотра кнопками `-15` / `+15` мин или вводом числа прямо в строке.
 * - Отдельную кнопку «📖 Гид / Детали» для открытия модального окна `PlaceCardModal`.
 * - Интерактивную плашку переезда `🚗 +X мин (Y км)`, подсвечивающую сегмент дороги `A -> B` и обе точки.
 */
import React, { useState } from "react";
import { BookOpen } from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import { Place, RouteStopETA } from "../types";
import { buildNavigationLinks } from "../utils/navigationLinks";
import { ConflictDecisionCard } from "./ConflictDecisionCard";

export interface DayStopCardProps {
  place: Place;
  activeDay: number;
  etaInfo?: RouteStopETA;
  previewPlaceId: number | null;
  isHighlighted: boolean;
  isLegSelected: boolean;
  alternativeLabel?: string | null;
  cardRef?: (el: HTMLDivElement | null) => void;
  onFocusPlace: (place: Place) => void;
  onSelectLeg: (stopPlaceId: number) => void;
  onTogglePlaceActive: (place: Place, active: boolean) => Promise<void>;
  onSwitchAlternative?: (place: Place) => Promise<void>;
  onChangeDuration?: (place: Place, newDurationMin: number) => Promise<void>;
  onForceKeepPlace: (place: Place) => Promise<void>;
  onSkipPlace: (place: Place, reason: string) => Promise<void>;
  onPostponePlace: (place: Place, targetDay: number) => Promise<void>;
  onOpenPlaceModal: (place: Place) => void;
  t: TranslationDictionary;
}

/**
 * Отображает карточку точки маршрута внутри `DayTimelineSheet` с быстрым изменением времени и альтернатив.
 *
 * @param props Свойства `DayStopCardProps`.
 * @returns JSX-элемент карточки места.
 */
export const DayStopCard: React.FC<DayStopCardProps> = ({
  place,
  activeDay,
  etaInfo,
  previewPlaceId,
  isHighlighted,
  isLegSelected,
  alternativeLabel = null,
  cardRef,
  onFocusPlace,
  onSelectLeg,
  onTogglePlaceActive,
  onSwitchAlternative,
  onChangeDuration,
  onForceKeepPlace,
  onSkipPlace,
  onPostponePlace,
  onOpenPlaceModal,
  t,
}) => {
  const [editingDuration, setEditingDuration] = useState(false);
  const [durationDraft, setDurationDraft] = useState(
    String(place.planned_duration_min ?? 60)
  );

  const isPostponedAway =
    place.postponed_from_day === activeDay && place.day_number !== activeDay;
  const navLinks = buildNavigationLinks(place.lat, place.lng);
  const currentDuration = place.planned_duration_min ?? 60;

  const handleStepDuration = (delta: number) => {
    const nextVal = Math.max(0, currentDuration + delta);
    onChangeDuration?.(place, nextVal);
  };

  const handleCommitDraft = () => {
    setEditingDuration(false);
    const parsed = parseInt(durationDraft, 10);
    if (!Number.isNaN(parsed) && parsed >= 0 && parsed !== currentDuration) {
      onChangeDuration?.(place, parsed);
    } else {
      setDurationDraft(String(currentDuration));
    }
  };

  return (
    <div
      ref={cardRef}
      data-place-id={place.id}
      onClick={() => onFocusPlace(place)}
      className={`rounded-xl border p-2.5 transition-all cursor-pointer ${
        isHighlighted
          ? "border-primary ring-2 ring-primary bg-surface"
          : "border-border"
      } ${
        isPostponedAway || place.status === "skipped"
          ? "bg-surface opacity-55"
          : isHighlighted
          ? "bg-surface"
          : "bg-card"
      }`}
    >
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-start gap-2">
          {!isPostponedAway && place.status !== "skipped" && (
            <input
              type="checkbox"
              aria-label={`Включить ${place.name} в маршрут`}
              checked={place.is_active_in_route || place.id === previewPlaceId}
              onClick={(e) => e.stopPropagation()}
              onChange={(e) => onTogglePlaceActive(place, e.target.checked)}
              className="mt-1 h-4 w-4 rounded border-border"
            />
          )}
          <div className="text-start">
            <div className="flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  onFocusPlace(place);
                }}
                className="font-semibold text-sm text-foreground hover:text-primary text-start"
              >
                {place.name}
              </button>

              {alternativeLabel && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    if (onSwitchAlternative) {
                      onSwitchAlternative(place);
                    } else {
                      onTogglePlaceActive(place, !place.is_active_in_route);
                    }
                  }}
                  title="Взаимоисключающий вариант: нажмите, чтобы переключить маршрут на эту альтернативу"
                  className={`inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full font-semibold border transition-colors ${
                    place.is_active_in_route
                      ? "bg-accent text-primary-foreground border-primary"
                      : "bg-surface hover:bg-muted text-primary border-border"
                  }`}
                >
                  <span>🔀 {alternativeLabel}</span>
                </button>
              )}

              {isPostponedAway && (
                <span className="inline-block bg-muted text-muted-foreground text-[11px] px-2 py-0.5 rounded-full">
                  Перенесено на День {place.day_number}
                </span>
              )}
            </div>

            <div
              className="text-xs text-muted-foreground mt-1 flex flex-wrap items-center gap-2"
              onClick={(e) => e.stopPropagation()}
            >
              {etaInfo && (
                <span className="font-semibold text-foreground">
                  {etaInfo.eta} — {etaInfo.etd}
                </span>
              )}

              <div className="inline-flex items-center gap-1 bg-surface border border-border rounded-md px-1.5 py-0.5">
                <button
                  type="button"
                  aria-label={`Уменьшить время осмотра ${place.name} на 15 минут`}
                  onClick={() => handleStepDuration(-15)}
                  className="text-muted-foreground hover:text-foreground font-bold px-1"
                >
                  −15
                </button>
                {editingDuration ? (
                  <input
                    type="number"
                    min={0}
                    max={600}
                    step={5}
                    value={durationDraft}
                    onChange={(e) => setDurationDraft(e.target.value)}
                    onBlur={handleCommitDraft}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") handleCommitDraft();
                    }}
                    className="w-12 bg-card text-foreground text-center border border-border rounded px-1 py-0 text-xs font-semibold"
                    autoFocus
                  />
                ) : (
                  <button
                    type="button"
                    onClick={() => {
                      setDurationDraft(String(currentDuration));
                      setEditingDuration(true);
                    }}
                    title="Нажмите, чтобы ввести точное время осмотра в минутах"
                    className="font-medium text-foreground hover:text-primary px-0.5"
                  >
                    ({currentDuration} мин осмотр)
                  </button>
                )}
                <button
                  type="button"
                  aria-label={`Увеличить время осмотра ${place.name} на 15 минут`}
                  onClick={() => handleStepDuration(15)}
                  className="text-muted-foreground hover:text-foreground font-bold px-1"
                >
                  +15
                </button>
              </div>

              {etaInfo && etaInfo.drive_from_prev_min > 0 && (
                <button
                  type="button"
                  onClick={() => onSelectLeg(place.id)}
                  title={
                    etaInfo.prev_place_name
                      ? `Показать переезд от «${etaInfo.prev_place_name}»`
                      : "Показать участок маршрута на карте"
                  }
                  className={`rounded-md px-1.5 py-0.5 font-semibold border transition-colors ${
                    isLegSelected
                      ? "bg-accent text-primary-foreground border-primary"
                      : "bg-surface hover:bg-muted text-primary border-border"
                  }`}
                >
                  🚗 +{etaInfo.drive_from_prev_min} мин (
                  {etaInfo.distance_from_prev_km} км)
                </button>
              )}
            </div>
          </div>
        </div>

        <div
          className="flex flex-wrap items-center justify-end gap-1 shrink-0"
          onClick={(e) => e.stopPropagation()}
        >
          <button
            type="button"
            onClick={() => onOpenPlaceModal(place)}
            className="flex items-center gap-1 bg-surface hover:bg-muted text-primary border border-border rounded px-1.5 py-0.5 text-[11px] font-semibold"
          >
            <BookOpen className="w-3 h-3" />
            <span>📖 Гид / Детали</span>
          </button>
          <a
            href={navLinks.waze}
            target="_blank"
            rel="noreferrer"
            className="bg-surface hover:bg-muted text-foreground border border-border rounded px-1.5 py-0.5 text-[11px] font-medium"
          >
            Waze
          </a>
          <a
            href={navLinks.googleDriving}
            target="_blank"
            rel="noreferrer"
            className="bg-surface hover:bg-muted text-foreground border border-border rounded px-1.5 py-0.5 text-[11px] font-medium"
          >
            Maps
          </a>
          <a
            href={navLinks.mapyCz}
            target="_blank"
            rel="noreferrer"
            className="bg-surface hover:bg-muted text-foreground border border-border rounded px-1.5 py-0.5 text-[11px] font-medium"
          >
            Mapy
          </a>
        </div>
      </div>

      {etaInfo?.has_conflict && (
        <div onClick={(e) => e.stopPropagation()}>
          <ConflictDecisionCard
            place={place}
            etaInfo={etaInfo}
            activeDay={activeDay}
            onForceKeep={onForceKeepPlace}
            onSkip={onSkipPlace}
            onPostpone={onPostponePlace}
            t={t}
          />
        </div>
      )}
    </div>
  );
};
