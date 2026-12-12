/**
 * Модальный диалог интерактивного разрешения совпадений при импорте ваучера/билета (`BookingConflictResolutionModal`).
 * Позволяет сравнить существующие записи и новую распознанную бронь, отметить чекбоксами нужные варианты
 * и выбрать: «Заменить старую запись новой», «Оставить выбранные» или «Оставить все».
 */
import React, { useEffect, useState } from "react";
import { AlertTriangle, ArrowRight, Ban, CheckSquare, Loader2, Replace, X } from "lucide-react";
import { BookingItem } from "../../types/cityMode";

export interface BookingConflictResolutionModalProps {
  isOpen: boolean;
  existingCandidates: BookingItem[];
  proposedBooking: Record<string, unknown> | null;
  changedFieldsSummary: string[];
  isResolving?: boolean;
  onClose: () => void;
  onResolve: (params: {
    keepExistingIds: number[];
    removeExistingIds: number[];
    cancelExistingIds?: number[];
    includeNew: boolean;
  }) => Promise<void>;
}

/**
 * Рендерит сравнение старых и новой записи с чекбоксами и 3 кнопками разрешения конфликта.
 */
export const BookingConflictResolutionModal: React.FC<
  BookingConflictResolutionModalProps
> = ({
  isOpen,
  existingCandidates,
  proposedBooking,
  changedFieldsSummary,
  isResolving = false,
  onClose,
  onResolve,
}) => {
  const [selectedExistingIds, setSelectedExistingIds] = useState<number[]>([]);
  const [includeNew, setIncludeNew] = useState(true);

  useEffect(() => {
    if (!isOpen) return;
    setSelectedExistingIds(existingCandidates.map((c) => c.id));
    setIncludeNew(true);
  }, [isOpen, existingCandidates]);

  if (!isOpen || !proposedBooking) return null;

  const allExistingIds = existingCandidates.map((c) => c.id);
  const selectedCount = selectedExistingIds.length + (includeNew ? 1 : 0);

  const toggleExisting = (id: number) => {
    setSelectedExistingIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const propTitle = String(proposedBooking.title || "Новая запись");
  const propStart = String(proposedBooking.start_datetime || "");
  const propEnd = String(proposedBooking.end_datetime || "");
  const propCode = String(proposedBooking.confirmation_code || "");
  const propOrig = String(proposedBooking.origin_code || "");
  const propDest = String(proposedBooking.destination_code || "");

  return (
    <div
      data-testid="booking-conflict-resolution-modal"
      className="fixed inset-0 z-[1350] bg-background/80 backdrop-blur-sm flex items-center justify-center p-3"
    >
      <div className="w-full max-w-lg max-h-[90vh] overflow-y-auto rounded-2xl bg-card border border-border shadow-2xl p-4 space-y-3 text-xs">
        <div className="flex items-center justify-between border-b border-border pb-2">
          <div className="inline-flex items-center gap-1.5 text-sm font-bold text-foreground">
            <AlertTriangle className="w-4 h-4 text-amber-500 shrink-0" />
            <span>Найдено совпадение с существующей бронью</span>
          </div>
          <button
            type="button"
            aria-label="Закрыть окно выбора броней"
            disabled={isResolving}
            onClick={onClose}
            className="p-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {changedFieldsSummary.length > 0 && (
          <div className="p-2.5 rounded-xl bg-amber-500/10 border border-amber-500/40 space-y-1">
            <div className="font-semibold text-amber-600 dark:text-amber-400">
              Обнаружены изменения:
            </div>
            {changedFieldsSummary.map((line, i) => (
              <div key={i} className="text-[11px] text-foreground break-words">
                • {line}
              </div>
            ))}
          </div>
        )}

        <div className="space-y-2">
          <div className="text-[11px] font-semibold text-muted-foreground">
            Существующие записи в поездке:
          </div>
          {existingCandidates.map((cand) => {
            const checked = selectedExistingIds.includes(cand.id);
            return (
              <label
                key={cand.id}
                data-testid={`conflict-existing-card-${cand.id}`}
                className={`flex items-start gap-2.5 p-2.5 rounded-xl border cursor-pointer ${
                  checked
                    ? "bg-surface border-primary/50"
                    : "bg-card border-border opacity-75"
                }`}
              >
                <input
                  type="checkbox"
                  checked={checked}
                  disabled={isResolving}
                  onChange={() => toggleExisting(cand.id)}
                  className="mt-0.5"
                />
                <div className="min-w-0 flex-1 space-y-0.5">
                  <div className="font-semibold text-foreground break-words">
                    {cand.title}
                    {cand.origin_code && cand.destination_code && (
                      <span className="inline-flex items-center gap-1 ms-1.5 text-muted-foreground">
                        ({cand.origin_code}
                        <ArrowRight className="w-3 h-3 inline" />
                        {cand.destination_code})
                      </span>
                    )}
                  </div>
                  <div className="text-[11px] text-muted-foreground">
                    {cand.start_datetime}
                    {cand.end_datetime ? ` — ${cand.end_datetime}` : ""}
                    {cand.confirmation_code ? ` • Код ${cand.confirmation_code}` : ""}
                  </div>
                </div>
              </label>
            );
          })}

          <div className="text-[11px] font-semibold text-muted-foreground pt-1">
            Новая распознанная запись:
          </div>
          <label
            data-testid="conflict-proposed-card"
            className={`flex items-start gap-2.5 p-2.5 rounded-xl border cursor-pointer ${
              includeNew
                ? "bg-primary/5 border-primary"
                : "bg-card border-border opacity-75"
            }`}
          >
            <input
              type="checkbox"
              checked={includeNew}
              disabled={isResolving}
              onChange={(e) => setIncludeNew(e.target.checked)}
              className="mt-0.5"
            />
            <div className="min-w-0 flex-1 space-y-0.5">
              <div className="font-semibold text-foreground break-words">
                {propTitle}
                {propOrig && propDest && (
                  <span className="inline-flex items-center gap-1 ms-1.5 text-primary">
                    ({propOrig}
                    <ArrowRight className="w-3 h-3 inline" />
                    {propDest})
                  </span>
                )}
              </div>
              <div className="text-[11px] text-muted-foreground">
                {propStart}
                {propEnd ? ` — ${propEnd}` : ""}
                {propCode ? ` • Код ${propCode}` : ""}
              </div>
            </div>
          </label>
        </div>

        <div className="flex flex-wrap items-center justify-end gap-2 pt-2 border-t border-border">
          <button
            type="button"
            data-testid="conflict-cancel-old-keep-new-btn"
            disabled={isResolving}
            onClick={() =>
              void onResolve({
                keepExistingIds: [],
                removeExistingIds: [],
                cancelExistingIds: allExistingIds,
                includeNew: true,
              })
            }
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-amber-500/15 hover:bg-amber-500/25 text-amber-600 dark:text-amber-400 border border-amber-500/40 font-semibold disabled:opacity-50"
          >
            <Ban className="w-3.5 h-3.5" />
            <span>Оставить новый, старый отметить как отмененный</span>
          </button>

          <button
            type="button"
            data-testid="conflict-replace-btn"
            disabled={isResolving}
            onClick={() =>
              void onResolve({
                keepExistingIds: [],
                removeExistingIds: allExistingIds,
                includeNew: true,
              })
            }
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-primary text-primary-foreground font-bold disabled:opacity-50"
          >
            {isResolving ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Replace className="w-3.5 h-3.5" />
            )}
            <span>Заменить старую запись новой</span>
          </button>

          <button
            type="button"
            data-testid="conflict-keep-selected-btn"
            disabled={isResolving || selectedCount === 0}
            onClick={() =>
              void onResolve({
                keepExistingIds: selectedExistingIds,
                removeExistingIds: allExistingIds.filter(
                  (id) => !selectedExistingIds.includes(id)
                ),
                includeNew,
              })
            }
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-accent text-accent-foreground font-semibold disabled:opacity-50"
          >
            <CheckSquare className="w-3.5 h-3.5" />
            <span>Оставить выбранные ({selectedCount})</span>
          </button>

          <button
            type="button"
            data-testid="conflict-keep-all-btn"
            disabled={isResolving}
            onClick={() =>
              void onResolve({
                keepExistingIds: allExistingIds,
                removeExistingIds: [],
                includeNew: true,
              })
            }
            className="px-3 py-1.5 rounded-xl bg-surface hover:bg-muted text-foreground border border-border font-semibold disabled:opacity-50"
          >
            Оставить все
          </button>
        </div>
      </div>
    </div>
  );
};
