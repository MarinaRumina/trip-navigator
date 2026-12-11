/**
 * Блок предупреждений валидатора и точечных решений конфликта (`CityConflictActions`).
 * Отображается непосредственно под проблемной остановкой таймлайна:
 * - Выходной день / сиеста / опоздание к `last_entry` / дождь на outdoor / «Уже посещено в День X»;
 * - Кнопки применения `suggested_fixes` в 1 клик (`switch_leg_mode`, `swap_stops`, `replace_with_option`).
 */
import React from "react";
import {
  AlertCircle,
  ArrowUpDown,
  CarTaxiFront,
  RefreshCw,
  Replace,
} from "lucide-react";
import {
  CitySuggestedFix,
  CityValidationWarning,
} from "../../types/cityMode";

export interface CityConflictActionsProps {
  stopId: number;
  warnings: CityValidationWarning[];
  suggestedFixes: CitySuggestedFix[];
  onApplySuggestedFix: (fix: CitySuggestedFix) => Promise<void>;
}

/**
 * Рендерит предупреждения валидатора и кнопки быстрых решений для проблемной точки.
 */
export const CityConflictActions: React.FC<CityConflictActionsProps> = ({
  stopId,
  warnings,
  suggestedFixes,
  onApplySuggestedFix,
}) => {
  if (warnings.length === 0) {
    return null;
  }

  return (
    <div
      data-testid={`stop-${stopId}-conflict-box`}
      className="w-full mt-2 pt-2 border-t border-border space-y-2 text-xs"
    >
      <div className="space-y-1">
        {warnings.map((w, idx) => {
          const isCrossDay = w.code === "already_visited_other_day";
          return (
            <div
              key={`${w.code}-${idx}`}
              data-testid={`stop-${stopId}-warning-${w.code}`}
              className={`flex items-start gap-1.5 font-semibold ${
                isCrossDay ? "text-amber-500" : "text-red-500"
              }`}
            >
              {isCrossDay ? (
                <RefreshCw className="w-3.5 h-3.5 shrink-0 mt-0.5" />
              ) : (
                <AlertCircle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
              )}
              <span>{w.message}</span>
            </div>
          );
        })}
      </div>

      {suggestedFixes.length > 0 && (
        <div
          data-testid={`stop-${stopId}-suggested-fixes`}
          className="flex flex-wrap items-center gap-1.5"
        >
          {suggestedFixes.map((fix, idx) => {
            const Icon =
              fix.fix_type === "switch_leg_mode"
                ? CarTaxiFront
                : fix.fix_type === "swap_stops"
                  ? ArrowUpDown
                  : Replace;
            return (
              <button
                key={`${fix.fix_type}-${idx}`}
                type="button"
                data-testid={`stop-${stopId}-fix-${fix.fix_type}-${idx}`}
                onClick={() => onApplySuggestedFix(fix)}
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-surface hover:bg-muted text-primary border border-border font-semibold transition-colors text-start"
              >
                <Icon className="w-3.5 h-3.5 shrink-0" />
                <span>{fix.label}</span>
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
};
