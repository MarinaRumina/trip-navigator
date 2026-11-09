/**
 * Выпадающий мини-календарь поездки (`TripCalendarPopover`) для полосы дней `MapToolbar`.
 * Отображает сетку дней недели (Пн–Вс) текущего месяца поездки, ярко подсвечивает
 * все календарные даты маршрута с подписями `Д1`..`ДN` и выделяет активный день акцентной рамкой.
 * Поддерживает поездки любой продолжительности (включая 20+ дней и переход между месяцами).
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  Calendar,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
} from "lucide-react";

export interface TripCalendarPopoverProps {
  /** Массив всех номеров дней поездки (например `[1, 2, ..., 20]`). */
  days: number[];
  /** Текущий активный день маршрута (`null`, если выбран режим «Все дни» или «Рядом со мной»). */
  activeDay: number | null;
  /** Признак активного режима «Рядом со мной». */
  nearMeMode: boolean;
  /** Дата начала поездки в формате `YYYY-MM-DD`. */
  tripStartDate?: string;
  /** Переопределение сегодняшней даты в формате `YYYY-MM-DD` (для синхронизации и тестирования). */
  todayIso?: string;
  /** Колбэк выбора дня маршрута. */
  onSelectDay: (day: number | null, nearMe?: boolean) => void;
}

const WEEKDAY_LABELS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

const MONTH_NAMES_RU = [
  "Январь",
  "Февраль",
  "Март",
  "Апрель",
  "Май",
  "Июнь",
  "Июль",
  "Август",
  "Сентябрь",
  "Октябрь",
  "Ноябрь",
  "Декабрь",
];

/**
 * Вычисляет ISO-дату `YYYY-MM-DD` для заданного дня поездки относительно `tripStartDate`.
 *
 * @param tripStartDate Дата старта поездки `YYYY-MM-DD`.
 * @param dayNumber Номер дня (1..N).
 * @returns Строка `YYYY-MM-DD` или `null`, если дата старта не задана.
 */
function resolveDayIso(
  tripStartDate: string | undefined,
  dayNumber: number
): string | null {
  if (!tripStartDate || !/^\d{4}-\d{2}-\d{2}$/.test(tripStartDate)) {
    return null;
  }
  const [y, m, d] = tripStartDate.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + (dayNumber - 1)));
  return dt.toISOString().slice(0, 10);
}

/**
 * Отображает компактную кнопку `[Календарь ▾]` с SVG-иконкой и выпадающей сеткой месяца.
 *
 * @param props Свойства `TripCalendarPopoverProps`.
 * @returns JSX-элемент кнопки и выпадающего календаря поездки.
 */
export const TripCalendarPopover: React.FC<TripCalendarPopoverProps> = ({
  days,
  activeDay,
  nearMeMode,
  tripStartDate,
  todayIso,
  onSelectDay,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [isOpen, setIsOpen] = useState(false);

  const effectiveTodayIso = useMemo(
    () => todayIso || new Date().toISOString().slice(0, 10),
    [todayIso]
  );

  const dateToDayMap = useMemo(() => {
    const map = new Map<string, number>();
    for (const day of days) {
      const iso = resolveDayIso(tripStartDate, day);
      if (iso) {
        map.set(iso, day);
      }
    }
    return map;
  }, [days, tripStartDate]);

  const initialYearMonth = useMemo(() => {
    const targetDay = activeDay ?? days[0] ?? 1;
    const iso =
      resolveDayIso(tripStartDate, targetDay) ||
      resolveDayIso(tripStartDate, 1) ||
      effectiveTodayIso;
    if (iso && /^\d{4}-\d{2}-\d{2}$/.test(iso)) {
      const [y, m] = iso.split("-").map(Number);
      return { year: y, month: m - 1 };
    }
    const now = new Date();
    return { year: now.getUTCFullYear(), month: now.getUTCMonth() };
  }, [activeDay, days, tripStartDate, effectiveTodayIso]);

  const [viewYear, setViewYear] = useState(initialYearMonth.year);
  const [viewMonth, setViewMonth] = useState(initialYearMonth.month);

  useEffect(() => {
    if (isOpen) {
      setViewYear(initialYearMonth.year);
      setViewMonth(initialYearMonth.month);
    }
  }, [isOpen, initialYearMonth.year, initialYearMonth.month]);

  useEffect(() => {
    if (!isOpen) return;
    const handleOutside = (e: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(e.target as Node)
      ) {
        setIsOpen(false);
      }
    };
    window.addEventListener("mousedown", handleOutside);
    return () => window.removeEventListener("mousedown", handleOutside);
  }, [isOpen]);

  const calendarCells = useMemo(() => {
    const firstDayUtc = new Date(Date.UTC(viewYear, viewMonth, 1));
    // В JS getUTCDay(): 0 = Вс, 1 = Пн ... 6 = Сб. Приводим к Пн = 0 .. Вс = 6.
    const startWeekdayOffset = (firstDayUtc.getUTCDay() + 6) % 7;
    const daysInMonth = new Date(
      Date.UTC(viewYear, viewMonth + 1, 0)
    ).getUTCDate();

    const cells: Array<{
      key: string;
      dayOfMonth: number | null;
      dateIso: string | null;
      tripDayNumber: number | null;
    }> = [];

    for (let i = 0; i < startWeekdayOffset; i += 1) {
      cells.push({
        key: `empty-${i}`,
        dayOfMonth: null,
        dateIso: null,
        tripDayNumber: null,
      });
    }

    for (let d = 1; d <= daysInMonth; d += 1) {
      const mm = String(viewMonth + 1).padStart(2, "0");
      const dd = String(d).padStart(2, "0");
      const iso = `${viewYear}-${mm}-${dd}`;
      const tripDayNumber = dateToDayMap.get(iso) ?? null;
      cells.push({
        key: iso,
        dayOfMonth: d,
        dateIso: iso,
        tripDayNumber,
      });
    }
    return cells;
  }, [viewYear, viewMonth, dateToDayMap]);

  const shiftMonth = (delta: number) => {
    const dt = new Date(Date.UTC(viewYear, viewMonth + delta, 1));
    setViewYear(dt.getUTCFullYear());
    setViewMonth(dt.getUTCMonth());
  };

  return (
    <div ref={containerRef} className="relative shrink-0">
      <button
        type="button"
        data-testid="trip-calendar-dropdown-btn"
        aria-expanded={isOpen}
        aria-label="Календарь поездки"
        title="Открыть календарь дат поездки"
        onClick={() => setIsOpen((prev) => !prev)}
        className={`inline-flex items-center justify-center gap-1 px-2 py-1 rounded-lg text-xs font-semibold border transition-colors ${
          isOpen
            ? "bg-primary text-primary-foreground border-primary shadow-sm"
            : "bg-surface hover:bg-muted text-foreground border-border"
        }`}
      >
        <Calendar
          data-testid="trip-calendar-icon"
          className={`w-3.5 h-3.5 shrink-0 transition-colors ${
            isOpen
              ? "text-primary-foreground stroke-current"
              : "text-primary"
          }`}
        />
        <ChevronDown
          data-testid="trip-calendar-chevron"
          className={`w-3 h-3 shrink-0 transition-colors ${
            isOpen
              ? "text-primary-foreground stroke-current"
              : "text-muted-foreground"
          }`}
        />
      </button>

      {isOpen && (
        <div
          role="dialog"
          aria-label="Календарь дат поездки"
          data-testid="trip-calendar-popover"
          className="absolute start-0 top-full mt-1.5 z-[900] w-72 bg-card text-foreground border border-border rounded-2xl shadow-2xl p-3 text-xs space-y-2.5"
        >
          <div className="flex items-center justify-between gap-2 pb-1 border-b border-border">
            <button
              type="button"
              data-testid="calendar-prev-month-btn"
              aria-label="Предыдущий месяц"
              onClick={() => shiftMonth(-1)}
              className="p-1 rounded-lg bg-surface hover:bg-muted text-foreground border border-border"
            >
              <ChevronLeft className="w-3.5 h-3.5" />
            </button>
            <span
              data-testid="calendar-month-title"
              className="font-bold text-foreground"
            >
              {MONTH_NAMES_RU[viewMonth]} {viewYear}
            </span>
            <button
              type="button"
              data-testid="calendar-next-month-btn"
              aria-label="Следующий месяц"
              onClick={() => shiftMonth(1)}
              className="p-1 rounded-lg bg-surface hover:bg-muted text-foreground border border-border"
            >
              <ChevronRight className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="grid grid-cols-7 gap-1 text-center text-[10px] font-bold text-muted-foreground">
            {WEEKDAY_LABELS_RU.map((wd) => (
              <div key={wd} className="py-0.5">
                {wd}
              </div>
            ))}
          </div>

          <div
            data-testid="calendar-days-grid"
            className="grid grid-cols-7 gap-1"
          >
            {calendarCells.map((cell) => {
              if (cell.dayOfMonth === null) {
                return <div key={cell.key} className="h-9" />;
              }
              const isTripDay = cell.tripDayNumber !== null;
              const isToday = cell.dateIso === effectiveTodayIso;
              const isSelected =
                isTripDay &&
                !nearMeMode &&
                activeDay === cell.tripDayNumber;

              if (!isTripDay) {
                return (
                  <div
                    key={cell.key}
                    data-testid={isToday ? "calendar-today-cell" : undefined}
                    data-date-iso={cell.dateIso ?? ""}
                    data-today={isToday ? "true" : undefined}
                    title={isToday ? `Сегодня (${cell.dateIso})` : cell.dateIso ?? ""}
                    className={`h-9 rounded-lg flex flex-col items-center justify-center leading-tight select-none relative ${
                      isToday
                        ? "bg-surface text-foreground border border-primary ring-2 ring-primary font-extrabold shadow-sm"
                        : "text-muted-foreground opacity-45"
                    }`}
                  >
                    <span className="text-[11px]">{cell.dayOfMonth}</span>
                    {isToday && (
                      <span
                        data-testid="calendar-today-badge"
                        className="text-[8px] font-extrabold text-primary leading-none"
                      >
                        Сегодня
                      </span>
                    )}
                  </div>
                );
              }

              return (
                <button
                  key={cell.key}
                  type="button"
                  data-testid={`calendar-day-cell-${cell.tripDayNumber}`}
                  data-date-iso={cell.dateIso ?? ""}
                  data-today={isToday ? "true" : undefined}
                  onClick={() => {
                    onSelectDay(cell.tripDayNumber, false);
                    setIsOpen(false);
                  }}
                  title={
                    isToday
                      ? `Сегодня • День ${cell.tripDayNumber} (${cell.dateIso})`
                      : `День ${cell.tripDayNumber} (${cell.dateIso})`
                  }
                  className={`h-9 rounded-lg flex flex-col items-center justify-center leading-tight border transition-all relative ${
                    isSelected
                      ? "bg-accent text-primary-foreground border-primary ring-2 ring-primary font-extrabold shadow-sm"
                      : isToday
                      ? "bg-surface hover:bg-muted text-primary border-primary ring-2 ring-primary font-extrabold shadow-sm"
                      : "bg-surface hover:bg-muted text-primary border-primary font-bold"
                  }`}
                >
                  {isToday && (
                    <span
                      data-testid="calendar-today-badge"
                      aria-label="Сегодня"
                      className={`absolute top-0.5 end-0.5 w-1.5 h-1.5 rounded-full ${
                        isSelected ? "bg-card" : "bg-primary"
                      }`}
                    />
                  )}
                  <span className="text-[11px]">{cell.dayOfMonth}</span>
                  <span
                    className={`text-[9px] font-extrabold ${
                      isSelected
                        ? "text-primary-foreground"
                        : "text-primary"
                    }`}
                  >
                    Д{cell.tripDayNumber}
                  </span>
                </button>
              );
            })}
          </div>

          {dateToDayMap.size === 0 && (
            <div className="space-y-1.5 pt-1 border-t border-border">
              <div className="font-bold text-foreground">
                Выберите день поездки
              </div>
              <div className="grid grid-cols-4 gap-1.5">
                {days.map((day) => {
                  const isSelected = activeDay === day && !nearMeMode;
                  return (
                    <button
                      key={day}
                      type="button"
                      data-testid={`calendar-day-cell-${day}`}
                      onClick={() => {
                        onSelectDay(day, false);
                        setIsOpen(false);
                      }}
                      className={`py-1.5 px-2 rounded-lg font-bold border text-center ${
                        isSelected
                          ? "bg-accent text-primary-foreground border-primary ring-2 ring-primary"
                          : "bg-surface hover:bg-muted text-primary border-border"
                      }`}
                    >
                      Д{day}
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
