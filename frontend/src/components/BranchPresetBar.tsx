/**
 * Панель быстрых пресетов над группой альтернативных веток маршрута (`BranchPresetBar`).
 * Позволяет в 1 клик переключать всю цепочку точек ветки:
 * - `[Вариант 1]` (включает все точки `branch_option === 1`, выключает `branch_option === 2`)
 * - `[Вариант 2]` (включает все точки `branch_option === 2`, выключает `branch_option === 1`)
 * - `[Включить оба]` (включает обе ветки одновременно — полная свобода выбора!)
 */
import React from "react";
import { GitFork } from "lucide-react";
import { Place } from "../types";

export interface BranchPresetBarProps {
  branchGroup: string;
  groupPlaces: Place[];
  onApplyPreset: (
    branchGroup: string,
    mode: "option1" | "option2" | "both"
  ) => Promise<void>;
}

/**
 * Отображает компактную панель пресетов над развилкой маршрута (`ОПЦ 1` vs `ОПЦ 2`).
 *
 * @param props Свойства `BranchPresetBarProps`.
 * @returns JSX-элемент панели пресетов ветки.
 */
export const BranchPresetBar: React.FC<BranchPresetBarProps> = ({
  branchGroup,
  groupPlaces,
  onApplyPreset,
}) => {
  const opt1Places = groupPlaces.filter((p) => p.branch_option === 1);
  const opt2Places = groupPlaces.filter((p) => p.branch_option === 2);

  if (opt1Places.length === 0 || opt2Places.length === 0) {
    return null;
  }

  const isOpt1Active = opt1Places.some((p) => p.is_active_in_route);
  const isOpt2Active = opt2Places.some((p) => p.is_active_in_route);
  const isBothActive = isOpt1Active && isOpt2Active;

  return (
    <div className="bg-surface border border-border rounded-xl px-2.5 py-1.5 flex flex-wrap items-center justify-between gap-2 text-xs">
      <div className="inline-flex items-center gap-1.5 font-semibold text-primary">
        <GitFork className="w-3.5 h-3.5 shrink-0" />
        <span>Развилка маршрута ({opt1Places.length + opt2Places.length} т.):</span>
      </div>

      <div className="inline-flex flex-wrap items-center gap-1">
        <button
          type="button"
          onClick={() => onApplyPreset(branchGroup, "option1")}
          className={`px-2 py-0.5 rounded-lg border text-[11px] font-semibold transition-colors ${
            isOpt1Active && !isOpt2Active
              ? "bg-accent text-primary-foreground border-primary"
              : "bg-card hover:bg-muted text-foreground border-border"
          }`}
        >
          Вариант 1 ({opt1Places.length})
        </button>

        <button
          type="button"
          onClick={() => onApplyPreset(branchGroup, "option2")}
          className={`px-2 py-0.5 rounded-lg border text-[11px] font-semibold transition-colors ${
            isOpt2Active && !isOpt1Active
              ? "bg-accent text-primary-foreground border-primary"
              : "bg-card hover:bg-muted text-foreground border-border"
          }`}
        >
          Вариант 2 ({opt2Places.length})
        </button>

        <button
          type="button"
          onClick={() => onApplyPreset(branchGroup, "both")}
          className={`px-2 py-0.5 rounded-lg border text-[11px] font-semibold transition-colors ${
            isBothActive
              ? "bg-accent text-primary-foreground border-primary"
              : "bg-card hover:bg-muted text-primary border-border"
          }`}
        >
          Включить оба
        </button>
      </div>
    </div>
  );
};
