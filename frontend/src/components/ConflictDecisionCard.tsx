/**
 * Подкомпонент карточки разрешения конфликта с закатом или закрытием `ConflictDecisionCard`.
 * Предлагает 3 действия: 1) «Всё равно едем» (Force Keep), 2) «Пропускаем» (Skip с причиной),
 * 3) «Переносим» (Postpone на рекомендованный день с минимальным крюком).
 */
import React, { useState } from "react";
import { AlertTriangle } from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import { Place, RouteStopETA } from "../types";

const DEFAULT_SKIP_REASON = "Не успеваем до закрытия / темноты";

export interface ConflictDecisionCardProps {
  place: Place;
  etaInfo: RouteStopETA;
  activeDay: number;
  onForceKeep: (place: Place) => Promise<void>;
  onSkip: (place: Place, reason: string) => Promise<void>;
  onPostpone: (place: Place, targetDay: number) => Promise<void>;
  t: TranslationDictionary;
}

/**
 * Отображает блок предупреждения о конфликте тайминга и кнопки быстрого принятия решения.
 *
 * @param props Свойства `ConflictDecisionCardProps`.
 * @returns JSX-элемент карточки конфликта.
 */
export const ConflictDecisionCard: React.FC<ConflictDecisionCardProps> = ({
  place,
  etaInfo,
  activeDay,
  onForceKeep,
  onSkip,
  onPostpone,
  t,
}) => {
  const [reason, setReason] = useState("");
  const targetDay =
    etaInfo.recommended_postpone_day || (activeDay < 8 ? activeDay + 1 : 1);

  return (
    <div
      role="alert"
      className="mt-2 bg-surface border border-border rounded-lg p-2 text-xs flex flex-col gap-2"
    >
      <div className="flex items-center gap-1.5 text-amber-500 font-semibold">
        <AlertTriangle className="w-4 h-4 shrink-0" />
        <span>{etaInfo.conflict_reason}</span>
      </div>

      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={() => onForceKeep(place)}
          className="bg-card hover:bg-muted text-foreground border border-border rounded px-2 py-1 font-medium"
        >
          1. {t.forceKeep}
        </button>

        <button
          type="button"
          onClick={() => onSkip(place, reason.trim() || DEFAULT_SKIP_REASON)}
          className="bg-card hover:bg-muted text-red-500 border border-border rounded px-2 py-1 font-medium"
        >
          2. {t.skipPlace}
        </button>

        <button
          type="button"
          onClick={() => onPostpone(place, targetDay)}
          className="bg-card hover:bg-muted text-primary border border-border rounded px-2 py-1 font-semibold"
        >
          3. {t.postponePlace} → День {targetDay}
        </button>
      </div>

      <input
        type="text"
        value={reason}
        onChange={(e) => setReason(e.target.value)}
        placeholder="Причина пропуска (Не успели до закрытия / Устали / Погода...)"
        className="bg-card text-foreground border border-border rounded px-2 py-1 text-xs"
      />
    </div>
  );
};
