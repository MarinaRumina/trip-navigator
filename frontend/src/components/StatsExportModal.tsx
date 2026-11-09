/**
 * Модальное окно статистики и экспорта отчета по поездке `StatsExportModal`.
 * Формирует сводку по всей поездке или по конкретному выбранному дню (`dayFilter`):
 * посещенные и незапланированные места, пропущенные локации с причинами,
 * плановое vs фактическое время осмотра, мультивалютные расходы в EUR
 * и скачивание в форматах Markdown (`.md`) и JSON (`.json`).
 */
import React, { useEffect, useMemo, useState } from "react";
import { BarChart3, Download, FileJson, FileText, X } from "lucide-react";
import { fetchTripStatsReport } from "../api";
import { TripStatsReport } from "../types";

export interface StatsExportModalProps {
  isOpen: boolean;
  onClose: () => void;
  tripSlug: string;
  dayFilter?: number | null;
}

/**
 * Отображает сводный отчет поездки (или выбранного дня) и кнопки экспорта в Markdown и JSON.
 *
 * @param props Свойства `StatsExportModalProps`.
 * @returns JSX-элемент модального окна отчета или `null`, если оно закрыто.
 */
export const StatsExportModal: React.FC<StatsExportModalProps> = ({
  isOpen,
  onClose,
  tripSlug,
  dayFilter = null,
}) => {
  const [report, setReport] = useState<TripStatsReport | null>(null);
  const [selectedDay, setSelectedDay] = useState<number | null>(dayFilter);

  useEffect(() => {
    setSelectedDay(dayFilter ?? null);
  }, [dayFilter, isOpen]);

  useEffect(() => {
    if (!isOpen) return;
    fetchTripStatsReport(tripSlug)
      .then(setReport)
      .catch(() => setReport(null));
  }, [isOpen, tripSlug]);

  const effectiveView = useMemo(() => {
    if (!report) return null;
    if (selectedDay === null) {
      return {
        visitedCount: report.visited_count,
        skippedCount: report.skipped_count,
        unplannedCount: report.unplanned_count,
        plannedTotalMin: report.planned_total_min,
        actualTotalMin: report.actual_total_min,
        totalSpentBase: report.total_spent_base,
        days: report.days,
        skippedPlaces: report.skipped_places,
      };
    }
    const dayEntry = report.days.find((d) => d.day_number === selectedDay);
    const daySkipped = report.skipped_places.filter(
      (sp) => sp.day_number === selectedDay
    );
    return {
      visitedCount: dayEntry?.visited_count ?? 0,
      skippedCount: dayEntry?.skipped_count ?? daySkipped.length,
      unplannedCount: report.unplanned_count,
      plannedTotalMin: dayEntry?.planned_duration_min ?? 0,
      actualTotalMin: dayEntry?.actual_duration_min ?? 0,
      totalSpentBase: dayEntry?.expenses_base_eur ?? 0,
      days: dayEntry ? [dayEntry] : [],
      skippedPlaces: daySkipped,
    };
  }, [report, selectedDay]);

  if (!isOpen) return null;

  const downloadFile = (content: string, filename: string, mime: string) => {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Отчет по поездке"
      data-testid="stats-export-modal"
      className="fixed inset-0 z-[1100] flex items-center justify-center bg-background/80 backdrop-blur-sm p-3"
    >
      <div className="w-full max-w-3xl bg-card text-foreground border border-border rounded-2xl shadow-xl flex flex-col max-h-[90vh] overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 bg-surface border-b border-border">
          <h3 className="font-bold text-base text-foreground flex items-center gap-2">
            <BarChart3 className="w-4 h-4 text-primary shrink-0" />
            <span>
              {selectedDay === null
                ? `Итоговый и дневной отчет: ${report?.trip_name || tripSlug}`
                : `Отчет за День ${selectedDay}: ${report?.trip_name || tripSlug}`}
            </span>
          </h3>

          <div className="flex items-center gap-2">
            <select
              aria-label="Фильтр дня отчета"
              data-testid="stats-day-filter-select"
              value={selectedDay === null ? "all" : String(selectedDay)}
              onChange={(e) =>
                setSelectedDay(
                  e.target.value === "all" ? null : Number(e.target.value)
                )
              }
              className="bg-card text-foreground border border-border rounded-lg px-2 py-1 text-xs font-semibold"
            >
              <option value="all">Вся поездка</option>
              {[1, 2, 3, 4, 5, 6, 7, 8].map((d) => (
                <option key={d} value={String(d)}>
                  День {d}
                </option>
              ))}
            </select>

            <button
              type="button"
              onClick={onClose}
              aria-label="Закрыть отчет"
              className="p-1.5 rounded-lg bg-card hover:bg-muted border border-border"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        <div className="p-4 overflow-y-auto flex-1 space-y-4 text-xs">
          {report && effectiveView ? (
            <>
              {/* Карточки ключевых метрик */}
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2.5">
                <div className="bg-surface border border-border rounded-xl p-3">
                  <div className="text-muted-foreground">Посещено мест</div>
                  <div className="text-lg font-bold text-green-500 mt-0.5">
                    {effectiveView.visitedCount}
                  </div>
                  <div className="text-[11px] text-muted-foreground">
                    Unplanned: {effectiveView.unplannedCount}
                  </div>
                </div>

                <div className="bg-surface border border-border rounded-xl p-3">
                  <div className="text-muted-foreground">Пропущено (Skipped)</div>
                  <div className="text-lg font-bold text-amber-500 mt-0.5">
                    {effectiveView.skippedCount}
                  </div>
                </div>

                <div className="bg-surface border border-border rounded-xl p-3">
                  <div className="text-muted-foreground">Тайминг (План / Факт)</div>
                  <div className="text-sm font-bold text-foreground mt-1">
                    {effectiveView.plannedTotalMin} / {effectiveView.actualTotalMin} мин
                  </div>
                </div>

                <div className="bg-surface border border-border rounded-xl p-3">
                  <div className="text-muted-foreground">Итоговый расход</div>
                  <div className="text-lg font-bold text-primary mt-0.5">
                    {effectiveView.totalSpentBase.toFixed(2)} {report.base_currency}
                  </div>
                </div>
              </div>

              {/* Таблица по дням */}
              <div className="overflow-x-auto border border-border rounded-xl">
                <table className="w-full text-start border-collapse">
                  <thead className="bg-surface border-b border-border">
                    <tr>
                      <th className="p-2 text-start">День</th>
                      <th className="p-2 text-start">Посещено / План</th>
                      <th className="p-2 text-start">Пропущено</th>
                      <th className="p-2 text-start">План / Факт (мин)</th>
                      <th className="p-2 text-end">Расходы (€)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {effectiveView.days.map((d) => (
                      <tr key={d.day_number} className="border-b border-border">
                        <td className="p-2 font-semibold">День {d.day_number}</td>
                        <td className="p-2">
                          {d.visited_count} / {d.planned_count}
                        </td>
                        <td className="p-2">{d.skipped_count}</td>
                        <td className="p-2">
                          {d.planned_duration_min} / {d.actual_duration_min}
                        </td>
                        <td className="p-2 text-end font-semibold">
                          {d.expenses_base_eur.toFixed(2)} €
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              {/* Пропущенные места с причинами */}
              {effectiveView.skippedPlaces.length > 0 && (
                <div className="bg-surface border border-border rounded-xl p-3 space-y-1">
                  <div className="font-bold text-foreground">
                    Пропущенные точки и причины:
                  </div>
                  {effectiveView.skippedPlaces.map((sp) => (
                    <div key={sp.id} className="text-muted-foreground">
                      • <strong className="text-foreground">{sp.name}</strong>{" "}
                      (День {sp.day_number}): {sp.skip_reason || "Без причины"}
                    </div>
                  ))}
                </div>
              )}

              {/* Кнопки экспорта в MD и JSON */}
              <div className="flex flex-wrap items-center justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() =>
                    downloadFile(
                      report.markdown_report,
                      `${tripSlug}${selectedDay ? `-day-${selectedDay}` : ""}-report.md`,
                      "text/markdown;charset=utf-8"
                    )
                  }
                  className="flex items-center gap-1.5 bg-surface hover:bg-muted text-foreground border border-border rounded-xl px-3 py-2 font-semibold"
                >
                  <FileText className="w-4 h-4 text-primary" />
                  <span>Экспорт в Markdown (.md)</span>
                </button>

                <button
                  type="button"
                  onClick={() =>
                    downloadFile(
                      JSON.stringify(report, null, 2),
                      `${tripSlug}${selectedDay ? `-day-${selectedDay}` : ""}-report.json`,
                      "application/json;charset=utf-8"
                    )
                  }
                  className="flex items-center gap-1.5 bg-accent text-primary-foreground rounded-xl px-3 py-2 font-semibold"
                >
                  <FileJson className="w-4 h-4" />
                  <Download className="w-3.5 h-3.5" />
                  <span>Экспорт в JSON (.json)</span>
                </button>
              </div>
            </>
          ) : (
            <div className="py-8 text-center text-muted-foreground">
              Загрузка отчета...
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
