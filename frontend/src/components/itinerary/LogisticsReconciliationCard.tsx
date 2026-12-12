/**
 * Интерактивная карточка аудита логистики и изменений плана поездки (`LogisticsReconciliationCard`).
 * Отображает 3 универсальных (Geography-Agnostic) блока:
 * 1) `Pre-Arrival Reconciliation`: пропущенные дни/слоты до фактического прилета + кнопка синхронизации;
 * 2) `Intercity Gap Detector`: обнаруженный межгородской разрыв (> 40 км) с выбором способа и времени переезда;
 * 3) `Slot Feasibility Analyzer`: расклад успеваемости к жестким слотам (`eta_with_hotel` vs `eta_direct`)
 *    с быстрой кнопкой «Пропустить заезд в отель перед слотом».
 */
import React, { useState } from "react";
import { AlertTriangle, ArrowRight, Clock, Loader2, PlaneLanding, TrainFront } from "lucide-react";
import { TripLogisticsReconciliation } from "../../services/ticketsAndImportsApi";

export interface LogisticsReconciliationCardProps {
  reconciliation: TripLogisticsReconciliation | null;
  activeDayNumber?: number;
  disabled?: boolean;
  onSyncPreArrival: () => Promise<void>;
  onCreateIntercityTransfer: (params: {
    dayNumber: number;
    transferKind: "high_speed_train" | "train" | "bus" | "car";
    departureTime: string | null;
  }) => Promise<void>;
  onSkipCheckinBeforeSlot: (dayNumber: number) => Promise<void>;
  onOpenBookingsModal?: () => void;
}

/**
 * Рендерит умные карточки сверки логистики дня и всей поездки.
 */
export const LogisticsReconciliationCard: React.FC<
  LogisticsReconciliationCardProps
> = ({
  reconciliation,
  activeDayNumber,
  disabled = false,
  onSyncPreArrival,
  onCreateIntercityTransfer,
  onSkipCheckinBeforeSlot,
  onOpenBookingsModal,
}) => {
  const [transferKind, setTransferKind] = useState<
    "high_speed_train" | "train" | "bus" | "car"
  >("high_speed_train");
  const [timingMode, setTimingMode] = useState<"auto" | "custom">("auto");
  const [customDepTime, setCustomDepTime] = useState("14:30");
  const [busyTag, setBusyTag] = useState<string | null>(null);

  if (!reconciliation) return null;

  const { pre_arrival, intercity_gaps, slot_feasibility } = reconciliation;
  const visibleGaps =
    activeDayNumber !== undefined
      ? intercity_gaps.filter((g) => g.day_number === activeDayNumber)
      : intercity_gaps;
  const visibleSlots =
    activeDayNumber !== undefined
      ? slot_feasibility.filter((s) => s.day_number === activeDayNumber)
      : slot_feasibility;

  if (!pre_arrival.has_issues && visibleGaps.length === 0 && visibleSlots.length === 0) {
    return null;
  }

  const isLocked = disabled || busyTag !== null;

  return (
    <div data-testid="logistics-reconciliation-cards" className="space-y-2 text-xs">
      {/* 1. Pre-Arrival Reconciliation */}
      {pre_arrival.has_issues && (
        <div
          data-testid="pre-arrival-reconciliation-card"
          className="p-2.5 rounded-xl bg-amber-500/10 border border-amber-500/40 space-y-1.5"
        >
          <div className="flex items-start gap-2 text-amber-600 dark:text-amber-400 font-semibold">
            <PlaneLanding className="w-4 h-4 shrink-0 mt-0.5" />
            <span>
              Фактический прилет: {pre_arrival.actual_arrival_date}
              {pre_arrival.actual_arrival_time ? ` в ${pre_arrival.actual_arrival_time}` : ""}
              {pre_arrival.skipped_days.length > 0 &&
                ` • пропущено дней до прилета: ${pre_arrival.skipped_days.length}`}
              {pre_arrival.impossible_bookings.length > 0 &&
                ` • броней до прилета: ${pre_arrival.impossible_bookings.length}`}
            </span>
          </div>
          <button
            type="button"
            data-testid="sync-pre-arrival-btn"
            disabled={isLocked}
            onClick={async () => {
              setBusyTag("pre-arrival");
              try {
                await onSyncPreArrival();
              } finally {
                setBusyTag(null);
              }
            }}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-primary text-primary-foreground font-semibold disabled:opacity-50"
          >
            {busyTag === "pre-arrival" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
            <span>Синхронизировать план с новым временем прилета</span>
          </button>
        </div>
      )}

      {/* 2. Intercity Gap Detector */}
      {visibleGaps.map((gap) => (
        <div
          key={`gap-${gap.day_number}`}
          data-testid={`intercity-gap-card-${gap.day_number}`}
          className="p-2.5 rounded-xl bg-surface border border-primary/40 space-y-2"
        >
          <div className="flex items-start gap-2 font-semibold text-foreground">
            <TrainFront className="w-4 h-4 text-primary shrink-0 mt-0.5" />
            <span>
              Обнаружен переезд между городами: {gap.from_label}{" "}
              <ArrowRight className="w-3 h-3 inline mx-0.5" /> {gap.to_label} (~{gap.distance_km} км)
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <select
              data-testid={`intercity-mode-select-${gap.day_number}`}
              value={transferKind}
              disabled={isLocked}
              onChange={(e) =>
                setTransferKind(
                  e.target.value as "high_speed_train" | "train" | "bus" | "car"
                )
              }
              className="bg-card text-foreground border border-border rounded-lg px-2 py-1"
            >
              <option value="high_speed_train">Скоростной поезд</option>
              <option value="train">Поезд / Электричка</option>
              <option value="bus">Автобус</option>
              <option value="car">Авто / Такси</option>
            </select>
            <select
              value={timingMode}
              disabled={isLocked}
              onChange={(e) => setTimingMode(e.target.value as "auto" | "custom")}
              className="bg-card text-foreground border border-border rounded-lg px-2 py-1"
            >
              <option value="auto">
                Сразу после прибытия (~{gap.suggested_departure_time})
              </option>
              <option value="custom">Указать точное время</option>
            </select>
            {timingMode === "custom" && (
              <input
                type="time"
                value={customDepTime}
                disabled={isLocked}
                onChange={(e) => setCustomDepTime(e.target.value)}
                className="bg-card text-foreground border border-border rounded-lg px-2 py-1"
              />
            )}
            <button
              type="button"
              data-testid={`intercity-create-btn-${gap.day_number}`}
              disabled={isLocked}
              onClick={async () => {
                setBusyTag(`gap-${gap.day_number}`);
                try {
                  await onCreateIntercityTransfer({
                    dayNumber: gap.day_number,
                    transferKind,
                    departureTime:
                      timingMode === "custom"
                        ? customDepTime
                        : gap.suggested_departure_time,
                  });
                } finally {
                  setBusyTag(null);
                }
              }}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-accent text-accent-foreground font-semibold disabled:opacity-50"
            >
              {busyTag === `gap-${gap.day_number}` && (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              )}
              <span>Добавить переезд</span>
            </button>
          </div>
        </div>
      ))}

      {/* 3. Slot Feasibility Analyzer */}
      {visibleSlots.map((sf) => (
        <div
          key={`sf-${sf.stop_id}`}
          data-testid={`slot-feasibility-card-${sf.stop_id}`}
          className="p-2.5 rounded-xl bg-red-500/10 border border-red-500/40 space-y-1.5"
        >
          <div className="flex items-start gap-2 text-red-600 dark:text-red-400 font-semibold">
            <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
            <span>
              Риск опоздать к слоту «{sf.place_name}» ({sf.slot_time}): с заездом в отель ETA ~{sf.eta_with_hotel}
              {sf.delay_with_hotel_min > 0 ? ` (опоздание ~${sf.delay_with_hotel_min} мин)` : ""}.
              {sf.can_make_direct
                ? ` Если ехать сразу с вокзала без отеля — ETA ~${sf.eta_direct} (успеваете!).`
                : ` Без отеля ETA ~${sf.eta_direct}.`}
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {sf.has_hotel_checkin && (
              <button
                type="button"
                data-testid={`skip-checkin-btn-${sf.day_number}`}
                disabled={isLocked}
                onClick={async () => {
                  setBusyTag(`skip-${sf.day_number}`);
                  try {
                    await onSkipCheckinBeforeSlot(sf.day_number);
                  } finally {
                    setBusyTag(null);
                  }
                }}
                className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-primary text-primary-foreground font-semibold disabled:opacity-50"
              >
                <Clock className="w-3.5 h-3.5" />
                <span>Пропустить заезд в отель перед слотом</span>
              </button>
            )}
            {onOpenBookingsModal && (
              <button
                type="button"
                disabled={isLocked}
                onClick={onOpenBookingsModal}
                className="px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-foreground border border-border font-semibold"
              >
                Изменить время брони
              </button>
            )}
          </div>
        </div>
      ))}
    </div>
  );
};
