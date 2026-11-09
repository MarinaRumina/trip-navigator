/**
 * Неблокирующая фоновая плашка прогресса `AiEnrichProgressModal` в углу экрана
 * для наглядного отображения пошагового импорта KML и пакетной ИИ-проверки типов мест,
 * билетов на 1 человека и рейтингов Google Maps без блокировки работы с картой и списком.
 */
import React from "react";
import { Loader2, Sparkles, X } from "lucide-react";

export interface AiEnrichProgressState {
  isOpen: boolean;
  stepTitle: string;
  stepDetail: string;
  percent: number;
  isFinished?: boolean;
}

export interface AiEnrichProgressModalProps {
  progress: AiEnrichProgressState | null;
  onClose: () => void;
}

/**
 * Отображает компактную неблокирующую плашку прогресс-бара в углу экрана
 * при импорте KML и пакетном ИИ-обогащении точек маршрута.
 *
 * @param props Свойства `AiEnrichProgressModalProps`.
 * @returns JSX-элемент плашки прогресса или `null`.
 */
export const AiEnrichProgressModal: React.FC<AiEnrichProgressModalProps> = ({
  progress,
  onClose,
}) => {
  if (!progress || !progress.isOpen) return null;

  const safePercent = Math.min(100, Math.max(5, Math.round(progress.percent)));

  return (
    <div
      role="status"
      aria-live="polite"
      aria-label="Прогресс обработки маршрута и ИИ-обогащения"
      className="fixed top-14 end-4 z-[1100] w-80 max-w-[calc(100vw-2rem)] pointer-events-auto"
    >
      <div className="w-full rounded-2xl bg-card border-2 border-primary shadow-xl p-3 space-y-2 text-start">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-1.5 font-bold text-xs text-foreground">
            {progress.isFinished ? (
              <Sparkles className="w-3.5 h-3.5 text-green-500 shrink-0" />
            ) : (
              <Loader2 className="w-3.5 h-3.5 text-primary animate-spin shrink-0" />
            )}
            <span className="truncate">{progress.stepTitle}</span>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
            <span className="font-bold text-xs text-primary">{safePercent}%</span>
            <button
              type="button"
              onClick={onClose}
              aria-label="Скрыть окно прогресса"
              className="p-0.5 rounded-lg hover:bg-muted text-muted-foreground hover:text-foreground"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        </div>

        <p className="text-[11px] text-muted-foreground leading-snug">
          {progress.stepDetail}
        </p>

        <div className="w-full h-2 bg-surface border border-border rounded-full overflow-hidden">
          <div
            className="h-full bg-accent transition-all duration-300 rounded-full"
            style={{ width: `${safePercent}%` }}
          />
        </div>
      </div>
    </div>
  );
};
