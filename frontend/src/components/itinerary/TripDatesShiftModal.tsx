/**
 * Модальное окно сдвига дат поездки (`TripDatesShiftModal`) без потери точек в «Пуле опций».
 * Позволяет изменить `start_date..end_date` через `PATCH /api/trips/{slug}/dates`,
 * показывает список точек отмененных дней, возвращенных в «Пул опций»,
 * и предлагает удалить неактуальные брони отмененных дат в 1 клик.
 */
import React, { useEffect, useState } from "react";
import { CalendarRange, CheckCircle2, Loader2, Trash2, X } from "lucide-react";
import { deleteTripBooking, shiftTripDates } from "../../services/ticketsAndImportsApi";

export interface TripDatesShiftModalProps {
  isOpen: boolean;
  tripSlug: string;
  currentStartDate: string;
  currentEndDate: string;
  onClose: () => void;
  onDatesShifted: () => Promise<void>;
  onNotify: (msg: string) => void;
}

/**
 * Рендерит форму изменения дат поездки и сводку последствий сдвига.
 */
export const TripDatesShiftModal: React.FC<TripDatesShiftModalProps> = ({
  isOpen,
  tripSlug,
  currentStartDate,
  currentEndDate,
  onClose,
  onDatesShifted,
  onNotify,
}) => {
  const [startDate, setStartDate] = useState(currentStartDate);
  const [endDate, setEndDate] = useState(currentEndDate);
  const [busy, setBusy] = useState(false);
  const [resultSummary, setResultSummary] = useState<{
    returnedCount: number;
    returnedNames: string[];
    outdatedBookings: Array<{
      id: number;
      booking_type: string;
      title: string;
      start_datetime: string;
    }>;
  } | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    setStartDate(currentStartDate);
    setEndDate(currentEndDate);
    setResultSummary(null);
  }, [isOpen, currentStartDate, currentEndDate]);

  if (!isOpen) return null;

  const handleApplyShift = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!startDate || !endDate) return;
    setBusy(true);
    try {
      const res = await shiftTripDates(tripSlug, startDate, endDate);
      setResultSummary({
        returnedCount: res.returned_to_pool_count,
        returnedNames: res.returned_place_names,
        outdatedBookings: res.outdated_bookings,
      });
      onNotify(
        `Даты поездки обновлены: ${res.start_date} – ${res.end_date}. Точек возвращено в пул опций: ${res.returned_to_pool_count}`
      );
      await onDatesShifted();
    } catch (err) {
      onNotify(`Не удалось изменить даты: ${String(err)}`);
    } finally {
      setBusy(false);
    }
  };

  const handleDeleteOutdatedBooking = async (bookingId: number) => {
    setBusy(true);
    try {
      await deleteTripBooking(tripSlug, bookingId);
      setResultSummary((prev) =>
        prev
          ? {
              ...prev,
              outdatedBookings: prev.outdatedBookings.filter(
                (b) => b.id !== bookingId
              ),
            }
          : null
      );
      onNotify("Устаревшая бронь отмененного дня удалена");
      await onDatesShifted();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div
      data-testid="trip-dates-shift-modal"
      className="fixed inset-0 z-[1350] bg-background/80 backdrop-blur-sm flex items-center justify-center p-3"
    >
      <div className="w-full max-w-md rounded-2xl bg-card border border-border shadow-2xl p-4 space-y-3 text-xs">
        <div className="flex items-center justify-between border-b border-border pb-2">
          <div className="inline-flex items-center gap-1.5 text-sm font-bold text-foreground">
            <CalendarRange className="w-4 h-4 text-primary" />
            <span>Даты поездки</span>
          </div>
          <button
            type="button"
            aria-label="Закрыть окно дат поездки"
            disabled={busy}
            onClick={onClose}
            className="p-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <p className="text-[11px] text-muted-foreground leading-snug">
          Дни маршрута привязаны к календарным датам: при сдвиге старта или окончания поездки планы сохранятся на своих датах, а точки отмененных дней вернутся в «Пул опций».
        </p>

        <form onSubmit={(e) => void handleApplyShift(e)} className="space-y-3">
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="font-semibold text-muted-foreground block">Начало поездки</span>
              <input
                type="date"
                required
                data-testid="shift-start-date-input"
                value={startDate}
                onChange={(e) => setStartDate(e.target.value)}
                className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
              />
            </label>
            <label className="space-y-1">
              <span className="font-semibold text-muted-foreground block">Окончание</span>
              <input
                type="date"
                required
                data-testid="shift-end-date-input"
                value={endDate}
                onChange={(e) => setEndDate(e.target.value)}
                className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
              />
            </label>
          </div>

          <div className="flex items-center justify-end gap-2">
            <button
              type="button"
              disabled={busy}
              onClick={onClose}
              className="px-3 py-1.5 rounded-xl bg-surface hover:bg-muted text-foreground border border-border font-semibold"
            >
              Закрыть
            </button>
            <button
              type="submit"
              data-testid="shift-dates-submit-btn"
              disabled={busy}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-primary text-primary-foreground font-bold disabled:opacity-50"
            >
              {busy && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              <span>Применить даты</span>
            </button>
          </div>
        </form>

        {resultSummary && (
          <div
            data-testid="shift-dates-result-summary"
            className="p-2.5 rounded-xl bg-surface border border-border space-y-2"
          >
            <div className="inline-flex items-center gap-1.5 text-green-500 font-semibold">
              <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
              <span>
                В «Пул опций» возвращено точек: {resultSummary.returnedCount}
              </span>
            </div>
            {resultSummary.returnedNames.length > 0 && (
              <div className="text-[11px] text-muted-foreground break-words">
                {resultSummary.returnedNames.join(", ")}
              </div>
            )}

            {resultSummary.outdatedBookings.length > 0 && (
              <div className="pt-1.5 border-t border-border space-y-1.5">
                <div className="text-[11px] font-semibold text-foreground">
                  Устаревшие брони на отмененные даты:
                </div>
                {resultSummary.outdatedBookings.map((ob) => (
                  <div
                    key={ob.id}
                    className="flex items-center justify-between gap-2 px-2 py-1 rounded-lg bg-card border border-border"
                  >
                    <span className="text-foreground break-words">
                      {ob.title} ({ob.start_datetime.slice(0, 10)})
                    </span>
                    <button
                      type="button"
                      disabled={busy}
                      data-testid={`delete-outdated-booking-${ob.id}`}
                      onClick={() => void handleDeleteOutdatedBooking(ob.id)}
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-red-500 text-primary-foreground text-[10px] font-bold shrink-0"
                    >
                      <Trash2 className="w-3 h-3" />
                      <span>Удалить</span>
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
