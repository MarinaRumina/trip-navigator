/**
 * Плавающее модальное окно прогресс-бара `AiEnrichProgressModal` для наглядного отображения
 * пошагового импорта KML и пакетной ИИ-проверки типов мест, билетов на 1 человека и рейтингов Google Maps.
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
 * Отображает модальное окно прогресс-бара при импорте KML и пакетном ИИ-обогащении точек маршрута.
 *
 * @param props Свойства `AiEnrichProgressModalProps`.
 * @returns JSX-элемент модального окна или `null`.
 */
export const AiEnrichProgressModal: React.FC<AiEnrichProgressModalProps> = ({
  progress,
  onClose,
}) => {
  if (!progress || !progress.isOpen) return null;

  const safePercent = Math.min(100, Math.max(5, Math.round(progress.percent)));

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Прогресс обработки маршрута и ИИ-обогащения"
      className="fixed inset-0 z-[1100] flex items-center justify-center bg-background/70 backdrop-blur-sm p-4"
    >
      <div className="w-full max-w-md rounded-2xl bg-card border border-border shadow-xl p-4 space-y-3 text-start">
        <div className="flex items-center justify-between gap-2">
          <div className="flex items-center gap-2 font-bold text-sm text-foreground">
            {progress.isFinished ? (
              <Sparkles className="w-4 h-4 text-green-500 shrink-0" />
            ) : (
              <Loader2 className="w-4 h-4 text-primary animate-spin shrink-0" />
            )}
            <span>{progress.stepTitle}</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            aria-label="Скрыть окно прогресса"
            className="p-1 rounded-lg hover:bg-muted text-muted-foreground hover:text-foreground"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <p className="text-xs text-muted-foreground">{progress.stepDetail}</p>

        <div className="w-full h-2.5 bg-surface border border-border rounded-full overflow-hidden">
          <div
            className="h-full bg-accent transition-all duration-300 rounded-full"
            style={{ width: `${safePercent}%` }}
          />
        </div>

        <div className="flex items-center justify-between text-[11px] text-muted-foreground">
          <span>
            {progress.isFinished
              ? "Все данные сохранены в базу поездки"
              : "Идет пакетная проверка через Gemini + Google Search..."}
          </span>
          <span className="font-semibold text-foreground">{safePercent}%</span>
        </div>
      </div>
    </div>
  );
};
