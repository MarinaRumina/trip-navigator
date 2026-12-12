/**
 * Вкладка «Маршрут дня» городского планировщика (`CityDayTimelineTab`).
 *
 * Реализует цепочку карточек `Stop -> RouteLeg -> Stop` с поддержкой:
 * - Drag-and-Drop перестановки остановок (`PUT /stops/reorder`) + кнопок вверх/вниз для мобильных;
 * - Редактирования времени старта дня (`day_start_time`), длительности визита и `fixed_time_slot`;
 * - Локального бейджа погоды для выездных локаций (`local_weather` > 10 км или перепад высоты > 300 м);
 * - Удаления точки обратно в пул опций (`DELETE /stops/{stop_id}`);
 * - Рендера переходов `RouteLegCard` и блока разрешения конфликтов `CityConflictActions`.
 */
import React, { useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  BedDouble,
  Car,
  CheckCircle2,
  Clock,
  CloudRain,
  Copy,
  GripVertical,
  Info,
  Loader2,
  Lock,
  MapPin,
  Plane,
  Plus,
  Route,
  Ship,
  TrainFront,
  Trash2,
  X,
} from "lucide-react";
import { Place } from "../../types";
import {
  CityDayStop,
  CityDayTransportBounds,
  CityLegViaPoint,
  CityRouteLeg,
  CitySuggestedFix,
  CityTransportMode,
  DayScheduleOverrideNotice,
} from "../../types/cityMode";
import { CityConflictActions } from "./CityConflictActions";
import { RouteLegCard } from "./RouteLegCard";

export interface CityDayTimelineTabProps {
  dayNumber: number;
  allDayNumbers?: number[];
  dayStartTime: string | null;
  transportBounds?: CityDayTransportBounds | null;
  scheduleWarnings?: DayScheduleOverrideNotice[];
  stops: CityDayStop[];
  legs: CityRouteLeg[];
  draftLegsCount?: number;
  isCalculatingExactRoute?: boolean;
  placesById: Record<number, Place>;
  availableViaCandidates: Place[];
  selectedPlaceId: number | null;
  isActiveTab?: boolean;
  onChangeDayStartTime: (nextTime: string | null) => Promise<void>;
  onCalculateExactDayRoute?: () => Promise<void>;
  onCalculateExactLeg?: (legId: number) => Promise<void>;
  onMoveStopToDay?: (stopId: number, targetDayNumber: number) => Promise<void>;
  onDuplicateStop?: (stopId: number, position: "after" | "end") => Promise<void>;
  onSelectStopFromList: (stop: CityDayStop) => void;
  onOpenPlaceDetail: (placeId: number) => void;
  onReorderStops: (orderedStopIds: number[]) => Promise<void>;
  onUpdateStopMeta: (
    stopId: number,
    payload: {
      planned_duration_min?: number | null;
      fixed_time_slot?: string | null;
      visit_status?: "unvisited" | "visited" | "skipped";
    }
  ) => Promise<void>;
  onDeleteStop: (stopId: number) => Promise<void>;
  onChangeLegMode: (legId: number, mode: CityTransportMode) => Promise<void>;
  onUpdateLegViaPoints: (
    legId: number,
    viaPoints: CityLegViaPoint[]
  ) => Promise<void>;
  onOpenLiveNavigation: (legId: number) => Promise<void>;
  onApplySuggestedFix: (fix: CitySuggestedFix) => Promise<void>;
  onDismissScheduleWarning?: (warningId: string) => Promise<void>;
  onAddRepeatVisitFromScheduleWarning?: (
    notice: DayScheduleOverrideNotice
  ) => Promise<void>;
  onClearDayStops?: (keepPurchasedTickets: boolean) => Promise<void>;
}

/**
 * Рендерит интерактивный каскадный таймлайн выбранного городского дня.
 */
export const CityDayTimelineTab: React.FC<CityDayTimelineTabProps> = ({
  dayNumber,
  allDayNumbers = [1],
  dayStartTime,
  transportBounds,
  scheduleWarnings = [],
  stops,
  legs,
  draftLegsCount = 0,
  isCalculatingExactRoute = false,
  placesById,
  availableViaCandidates,
  selectedPlaceId,
  isActiveTab = true,
  onChangeDayStartTime,
  onCalculateExactDayRoute,
  onCalculateExactLeg,
  onMoveStopToDay,
  onDuplicateStop,
  onSelectStopFromList,
  onOpenPlaceDetail,
  onReorderStops,
  onUpdateStopMeta,
  onDeleteStop,
  onChangeLegMode,
  onUpdateLegViaPoints,
  onOpenLiveNavigation,
  onApplySuggestedFix,
  onDismissScheduleWarning,
  onAddRepeatVisitFromScheduleWarning,
  onClearDayStops,
}) => {
  const [draggedStopId, setDraggedStopId] = useState<number | null>(null);
  const [editingSlotStopId, setEditingSlotStopId] = useState<number | null>(null);
  const [slotDraft, setSlotDraft] = useState<string>("");
  const [busyWarningId, setBusyWarningId] = useState<string | null>(null);
  const [confirmClearDayOpen, setConfirmClearDayOpen] = useState(false);
  const [isClearingDay, setIsClearingDay] = useState(false);
  const stopCardRefs = useRef<Record<number, HTMLDivElement | null>>({});

  // Плавная автопрокрутка к карточке выбранной остановки в текущем дне
  useEffect(() => {
    if (!selectedPlaceId || !isActiveTab) return;
    const matchedStop = stops.find((s) => s.place_id === selectedPlaceId);
    if (!matchedStop) return;
    const el = stopCardRefs.current[matchedStop.id];
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [selectedPlaceId, isActiveTab, stops]);

  const legsByFromStopId = new Map<number, CityRouteLeg>();
  legs.forEach((leg) => {
    legsByFromStopId.set(leg.from_stop_id, leg);
  });

  const handleMoveIndex = async (fromIdx: number, toIdx: number) => {
    if (toIdx < 0 || toIdx >= stops.length || fromIdx === toIdx) return;
    const next = [...stops];
    const [moved] = next.splice(fromIdx, 1);
    next.splice(toIdx, 0, moved);
    await onReorderStops(next.map((s) => s.id));
  };

  const handleDropOnStop = async (targetStopId: number) => {
    if (!draggedStopId || draggedStopId === targetStopId) {
      setDraggedStopId(null);
      return;
    }
    const fromIdx = stops.findIndex((s) => s.id === draggedStopId);
    const toIdx = stops.findIndex((s) => s.id === targetStopId);
    setDraggedStopId(null);
    if (fromIdx >= 0 && toIdx >= 0) {
      await handleMoveIndex(fromIdx, toIdx);
    }
  };

  return (
    <div data-testid="city-day-timeline-tab" className="p-3 space-y-2.5">
      {/* Панель управления днем: строго первая строка (старт дня + «Очистить день» на одном уровне) и при необходимости кнопка точного маршрута */}
      <div className="px-3 py-2 rounded-xl bg-surface border border-border text-xs space-y-2">
        <div
          data-testid="day-header-first-row"
          className="flex items-center justify-between gap-2 flex-nowrap"
        >
          <div className="inline-flex items-center gap-1.5 min-w-0">
            <Clock className="w-3.5 h-3.5 text-primary shrink-0" />
            <span className="font-semibold text-foreground shrink-0">
              Д{dayNumber}:
            </span>
            {dayStartTime ? (
              <>
                <input
                  type="time"
                  aria-label="Время старта дня"
                  value={dayStartTime}
                  onChange={(e) =>
                    void onChangeDayStartTime(e.target.value || null)
                  }
                  className="bg-card text-foreground border border-border rounded-lg px-2 py-1 text-xs font-semibold"
                />
                <button
                  type="button"
                  data-testid="clear-day-start-time-btn"
                  title="Переключить на свободный график без фиксированного старта"
                  onClick={() => void onChangeDayStartTime(null)}
                  className="inline-flex items-center gap-0.5 px-1.5 py-1 rounded-lg bg-card hover:bg-muted text-muted-foreground hover:text-foreground border border-border text-[11px] shrink-0"
                >
                  <X className="w-3 h-3" />
                  <span>Свободно</span>
                </button>
              </>
            ) : (
              <>
                <span
                  data-testid="flexible-day-schedule-badge"
                  className="px-2 py-0.5 rounded-lg bg-card border border-border text-foreground font-semibold truncate"
                >
                  Свободный график
                </span>
                <button
                  type="button"
                  data-testid="set-day-start-time-btn"
                  onClick={() =>
                    void onChangeDayStartTime(
                      transportBounds?.earliest_start_time || "09:30"
                    )
                  }
                  className="px-2 py-0.5 rounded-lg bg-card hover:bg-muted text-primary border border-border text-[11px] font-semibold whitespace-nowrap shrink-0"
                >
                  + Время старта
                </button>
              </>
            )}
          </div>

          {onClearDayStops && stops.length > 0 && (
            <button
              type="button"
              disabled={isClearingDay}
              data-testid="clear-day-stops-btn"
              title="Очистить маршрут этого дня (места останутся в Пуле опций)"
              onClick={() => setConfirmClearDayOpen((v) => !v)}
              className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-card hover:bg-muted text-muted-foreground hover:text-red-500 border border-border font-semibold transition-colors disabled:opacity-50 whitespace-nowrap shrink-0 ms-auto"
            >
              <Trash2 className="w-3.5 h-3.5 shrink-0" />
              <span>Очистить день</span>
            </button>
          )}
        </div>

        {onCalculateExactDayRoute && legs.length > 0 && (
          <div className="flex items-center justify-end">
            <button
              type="button"
              disabled={isCalculatingExactRoute}
              data-testid="calculate-exact-day-route-btn"
              onClick={onCalculateExactDayRoute}
              className={`w-full inline-flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-xl font-bold border transition-colors ${
                draftLegsCount > 0
                  ? "bg-accent text-accent-foreground border-border shadow-sm"
                  : "bg-card hover:bg-muted text-foreground border-border"
              }`}
            >
              {isCalculatingExactRoute ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
              ) : (
                <Route className="w-3.5 h-3.5 shrink-0" />
              )}
              <span>Рассчитать точный маршрут</span>
              {draftLegsCount > 0 && (
                <span
                  data-testid="draft-legs-count-badge"
                  className="px-1.5 py-0.5 rounded-full bg-card text-foreground text-[10px]"
                >
                  {draftLegsCount}
                </span>
              )}
            </button>
          </div>
        )}
      </div>

      {confirmClearDayOpen && onClearDayStops && (
        <div
          data-testid="clear-day-stops-confirm-box"
          className="p-2.5 rounded-xl bg-surface border border-amber-500/50 text-xs space-y-2"
        >
          <p className="text-foreground leading-snug">
            Очистить маршрут Дня {dayNumber}? Сами места не удалятся и останутся
            на карте в «Пуле опций».
          </p>
          <div className="flex flex-wrap items-center justify-end gap-1.5">
            <button
              type="button"
              disabled={isClearingDay}
              onClick={() => setConfirmClearDayOpen(false)}
              className="px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-foreground border border-border font-semibold text-[11px]"
            >
              Отмена
            </button>
            <button
              type="button"
              disabled={isClearingDay}
              data-testid="clear-day-keep-tickets-btn"
              onClick={async () => {
                setIsClearingDay(true);
                try {
                  await onClearDayStops(true);
                  setConfirmClearDayOpen(false);
                } finally {
                  setIsClearingDay(false);
                }
              }}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-primary text-primary-foreground font-bold text-[11px] disabled:opacity-50"
            >
              {isClearingDay && <Loader2 className="w-3 h-3 animate-spin" />}
              <span>Очистить (оставить билеты)</span>
            </button>
            <button
              type="button"
              disabled={isClearingDay}
              data-testid="clear-day-all-btn"
              onClick={async () => {
                setIsClearingDay(true);
                try {
                  await onClearDayStops(false);
                  setConfirmClearDayOpen(false);
                } finally {
                  setIsClearingDay(false);
                }
              }}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-red-500 border border-border font-semibold text-[11px] disabled:opacity-50"
            >
              <span>Очистить всё</span>
            </button>
          </div>
        </div>
      )}

      {/* Ограничение первого дня по рейсу/поезду прилета */}
      {transportBounds?.earliest_start_label && (
        <div
          data-testid="day-arrival-bound-banner"
          className="px-3 py-2 rounded-xl bg-surface border border-border text-xs text-foreground flex items-center gap-2"
        >
          <Plane className="w-3.5 h-3.5 text-primary shrink-0" />
          <span>{transportBounds.earliest_start_label}</span>
        </div>
      )}

      {/* Информационные пометки о приоритете подтвержденных броней и купленных билетов над загруженным расписанием */}
      {scheduleWarnings.length > 0 && (
        <div
          data-testid="day-schedule-warnings-list"
          className="space-y-2"
        >
          {scheduleWarnings.map((notice) => {
            const isNoticeBusy = busyWarningId === notice.id;
            return (
              <div
                key={notice.id}
                data-testid={`day-schedule-warning-${notice.id}`}
                className="p-3 rounded-2xl bg-amber-500/10 border border-amber-500/40 text-xs space-y-2"
              >
                <div className="flex items-start gap-2 text-foreground">
                  <Lock className="w-3.5 h-3.5 text-amber-500 shrink-0 mt-0.5" />
                  <span className="leading-snug break-words font-medium">
                    {notice.message}
                  </span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {onDismissScheduleWarning && (
                    <button
                      type="button"
                      disabled={isNoticeBusy}
                      data-testid={`dismiss-schedule-warning-${notice.id}`}
                      onClick={async () => {
                        setBusyWarningId(notice.id);
                        try {
                          await onDismissScheduleWarning(notice.id);
                        } finally {
                          setBusyWarningId(null);
                        }
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-muted-foreground hover:text-foreground border border-border font-semibold text-[11px] disabled:opacity-50"
                    >
                      <X className="w-3 h-3" />
                      <span>Скрыть пометку</span>
                    </button>
                  )}

                  {notice.kind === "day_conflict" &&
                    notice.place_id !== null &&
                    onAddRepeatVisitFromScheduleWarning && (
                      <button
                        type="button"
                        disabled={isNoticeBusy}
                        data-testid={`repeat-visit-schedule-warning-${notice.id}`}
                        onClick={async () => {
                          setBusyWarningId(notice.id);
                          try {
                            await onAddRepeatVisitFromScheduleWarning(notice);
                          } finally {
                            setBusyWarningId(null);
                          }
                        }}
                        className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-primary border border-border font-bold text-[11px] disabled:opacity-50"
                      >
                        <Plus className="w-3 h-3" />
                        <span>Добавить повторное посещение в День {dayNumber}</span>
                      </button>
                    )}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {stops.length === 0 ? (
        <div
          data-testid="city-empty-timeline"
          className="p-6 rounded-2xl bg-surface border border-border text-center space-y-1.5"
        >
          <MapPin className="w-6 h-6 text-muted-foreground mx-auto" />
          <p className="text-sm font-semibold text-foreground">
            В плане Дня {dayNumber} пока нет остановок
          </p>
          <p className="text-xs text-muted-foreground">
            Перейдите во вкладку «Пул опций», чтобы добавить места или найти локацию через поиск.
          </p>
        </div>
      ) : (
        stops.map((stop, idx) => {
          const place = stop.place_id ? placesById[stop.place_id] : undefined;
          const isVisited = place?.visit_status === "visited";
          const isAnchor =
            stop.stop_role === "anchor_start" || stop.stop_role === "anchor_end";
          const isSelected =
            stop.place_id !== null && stop.place_id === selectedPlaceId;
          const outgoingLeg = legsByFromStopId.get(stop.id);

          return (
            <React.Fragment key={stop.id}>
              <div
                ref={(node) => {
                  stopCardRefs.current[stop.id] = node;
                }}
                data-testid={`city-stop-card-${stop.id}`}
                draggable={!isAnchor}
                onDragStart={() => setDraggedStopId(stop.id)}
                onDragOver={(e) => e.preventDefault()}
                onDrop={() => handleDropOnStop(stop.id)}
                className={`p-3 rounded-2xl border transition-colors space-y-2 ${
                  isSelected
                    ? "border-primary ring-2 ring-primary bg-primary/5"
                    : stop.validation_warnings.length > 0
                      ? "bg-card border-red-500/60"
                      : "bg-card border-border"
                }`}
              >
                {/* Строка 1: ТОЛЬКО заголовок точки на всю ширину (без truncate и без кнопок справа!) */}
                <div
                  data-testid={`city-stop-header-row-${stop.id}`}
                  className="w-full flex items-start gap-2"
                >
                  {stop.booking_type === "car_rental" ? (
                    <Car
                      data-icon-type="car_rental"
                      className="w-4 h-4 mt-0.5 text-primary shrink-0"
                    />
                  ) : stop.stop_role === "checkin_hotel" ? (
                    <BedDouble
                      data-icon-type="accommodation"
                      className="w-4 h-4 mt-0.5 text-primary shrink-0"
                    />
                  ) : !isAnchor ? (
                    <span
                      title="Перетащите для изменения порядка"
                      className="mt-0.5 text-muted-foreground cursor-grab shrink-0"
                    >
                      <GripVertical className="w-4 h-4" />
                    </span>
                  ) : stop.booking_type === "flight" ? (
                    <Plane
                      data-icon-type="flight"
                      className="w-4 h-4 mt-0.5 text-primary shrink-0"
                    />
                  ) : stop.booking_type === "train" ? (
                    <TrainFront
                      data-icon-type="train"
                      className="w-4 h-4 mt-0.5 text-primary shrink-0"
                    />
                  ) : stop.booking_type === "ferry" ? (
                    <Ship
                      data-icon-type="ferry"
                      className="w-4 h-4 mt-0.5 text-primary shrink-0"
                    />
                  ) : (
                    <BedDouble
                      data-icon-type="accommodation"
                      className="w-4 h-4 mt-0.5 text-primary shrink-0"
                    />
                  )}

                  <span className="inline-flex items-center justify-center w-5 h-5 rounded-full bg-accent text-accent-foreground text-[11px] font-bold shrink-0 mt-0.5">
                    {idx + 1}
                  </span>

                  <button
                    type="button"
                    data-testid={`city-stop-select-${stop.id}`}
                    onClick={() => {
                      onSelectStopFromList(stop);
                      if (stop.place_id) {
                        onOpenPlaceDetail(stop.place_id);
                      }
                    }}
                    className="flex-1 min-w-0 text-sm font-semibold leading-snug break-words text-foreground hover:text-primary text-start"
                  >
                    {stop.title}
                  </button>
                </div>

                {/* Строка 2: Бейджи времени, выбора длительности визита и фиксированного слота (строго whitespace-nowrap shrink-0) */}
                {(Boolean(
                  stop.calculated_eta &&
                    (stop.fixed_time_slot ||
                      (stop.planned_duration_min !== null &&
                        stop.planned_duration_min > 0) ||
                      (stop.calculated_etd &&
                        stop.calculated_etd !== stop.calculated_eta))
                ) ||
                  Boolean(!stop.calculated_eta && stop.flexible_window_hint) ||
                  Boolean(stop.fixed_time_slot) ||
                  isVisited ||
                  !isAnchor ||
                  Boolean(stop.local_weather)) && (
                  <div
                    data-testid={`city-stop-time-row-${stop.id}`}
                    className="flex flex-wrap items-center gap-2 text-xs"
                  >
                    {stop.calculated_eta &&
                      (stop.fixed_time_slot ||
                        (stop.planned_duration_min !== null &&
                          stop.planned_duration_min > 0) ||
                        (stop.calculated_etd &&
                          stop.calculated_etd !== stop.calculated_eta)) && (
                        <span
                          data-testid={`stop-visit-time-${stop.id}`}
                          className="inline-flex items-center px-2 py-0.5 rounded-md bg-surface border border-border font-semibold text-foreground text-[11px] whitespace-nowrap shrink-0"
                        >
                          {stop.calculated_eta}
                          {stop.calculated_etd &&
                          stop.calculated_etd !== stop.calculated_eta
                            ? ` – ${stop.calculated_etd}`
                            : ""}
                        </span>
                      )}

                    {!stop.calculated_eta && stop.flexible_window_hint && (
                      <span
                        data-testid={`stop-flexible-window-${stop.id}`}
                        className="inline-flex items-center px-2 py-0.5 rounded-md bg-surface border border-border text-foreground text-[11px] font-medium whitespace-nowrap shrink-0"
                      >
                        {stop.flexible_window_hint}
                      </span>
                    )}

                    {stop.fixed_time_slot && (
                      <span
                        data-testid={`stop-fixed-slot-badge-${stop.id}`}
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-surface border border-border text-primary text-[11px] font-semibold whitespace-nowrap shrink-0"
                      >
                        <Lock className="w-3 h-3 shrink-0" />
                        <span>Слот {stop.fixed_time_slot}</span>
                      </span>
                    )}

                    {!isAnchor && (
                      <label className="inline-flex items-center gap-1 text-muted-foreground whitespace-nowrap shrink-0">
                        <span>Визит:</span>
                        <select
                          aria-label={`Длительность ${stop.title}`}
                          value={stop.planned_duration_min ?? ""}
                          onChange={(e) => {
                            const raw = e.target.value;
                            void onUpdateStopMeta(stop.id, {
                              planned_duration_min:
                                raw === "" ? null : Number(raw),
                            });
                          }}
                          className="bg-surface text-foreground border border-border rounded-lg px-1.5 py-0.5 font-semibold whitespace-nowrap shrink-0"
                        >
                          <option value="">Без часов</option>
                          {[15, 30, 45, 60, 90, 120, 150, 180, 240].map((m) => (
                            <option key={m} value={m}>
                              {m} мин
                            </option>
                          ))}
                        </select>
                      </label>
                    )}

                    {!isAnchor &&
                      (editingSlotStopId === stop.id ? (
                        <span className="inline-flex items-center gap-1 whitespace-nowrap shrink-0">
                          <input
                            type="time"
                            value={slotDraft}
                            onChange={(e) => setSlotDraft(e.target.value)}
                            className="bg-surface text-foreground border border-border rounded-lg px-1.5 py-0.5 text-xs"
                          />
                          <button
                            type="button"
                            onClick={async () => {
                              await onUpdateStopMeta(stop.id, {
                                fixed_time_slot: slotDraft || null,
                              });
                              setEditingSlotStopId(null);
                            }}
                            className="px-1.5 py-0.5 rounded bg-accent text-accent-foreground font-semibold whitespace-nowrap shrink-0"
                          >
                            OK
                          </button>
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-2 whitespace-nowrap shrink-0">
                          <button
                            type="button"
                            onClick={() => {
                              setSlotDraft(
                                stop.fixed_time_slot ||
                                  stop.calculated_eta ||
                                  "10:00"
                              );
                              setEditingSlotStopId(stop.id);
                            }}
                            className="text-[11px] text-primary hover:underline font-medium whitespace-nowrap shrink-0"
                          >
                            {stop.fixed_time_slot
                              ? "Изменить слот"
                              : "+ Фикс. слот"}
                          </button>
                          {stop.fixed_time_slot && (
                            <button
                              type="button"
                              onClick={() =>
                                void onUpdateStopMeta(stop.id, {
                                  fixed_time_slot: null,
                                })
                              }
                              className="text-[11px] text-muted-foreground hover:text-foreground font-medium whitespace-nowrap shrink-0"
                            >
                              Убрать слот
                            </button>
                          )}
                        </span>
                      ))}

                    {isVisited && (
                      <span className="inline-flex items-center gap-0.5 text-[11px] text-green-500 font-semibold whitespace-nowrap shrink-0">
                        <CheckCircle2 className="w-3 h-3 shrink-0" />
                        <span>Посещено</span>
                      </span>
                    )}

                    {stop.local_weather && (
                      <span
                        data-testid={`stop-${stop.id}-local-weather`}
                        className="inline-flex items-center gap-1 px-2 py-0.5 rounded-lg bg-surface border border-border text-[11px] font-semibold text-foreground whitespace-nowrap shrink-0"
                        title={`Выездная погода (${stop.local_weather.distance_from_base_km ?? 0} км от базы)`}
                      >
                        <CloudRain className="w-3 h-3 text-primary shrink-0" />
                        <span>
                          {Math.round(stop.local_weather.temp_c)}°C •{" "}
                          {stop.local_weather.condition_label}
                        </span>
                      </span>
                    )}
                  </div>
                )}

                {/* Строка 3: Панель действий под заголовком (В день..., копировать ниже, вверх, вниз, убрать из дня) */}
                <div
                  data-testid={`city-stop-actions-row-${stop.id}`}
                  className="flex flex-wrap items-center justify-between gap-1.5 pt-1 border-t border-border/60"
                >
                  <div className="flex items-center gap-1.5">
                    {!isAnchor &&
                      (onMoveStopToDay || onDuplicateStop) &&
                      (allDayNumbers.length > 1 || Boolean(onDuplicateStop)) && (
                        <select
                          aria-label="Перенести или скопировать остановку"
                          data-testid={`move-stop-day-select-${stop.id}`}
                          value=""
                          onChange={(e) => {
                            const rawVal = e.target.value;
                            if (rawVal === "__copy_end__" && onDuplicateStop) {
                              void onDuplicateStop(stop.id, "end");
                              return;
                            }
                            const targetDay = Number(rawVal);
                            if (
                              targetDay &&
                              targetDay !== dayNumber &&
                              onMoveStopToDay
                            ) {
                              void onMoveStopToDay(stop.id, targetDay);
                            }
                          }}
                          className="bg-surface text-foreground border border-border rounded-lg px-2 py-1 text-[11px] font-semibold whitespace-nowrap shrink-0"
                        >
                          <option value="">В день...</option>
                          {onDuplicateStop && (
                            <option value="__copy_end__">
                              + Копия в конец этого дня
                            </option>
                          )}
                          {allDayNumbers
                            .filter((d) => d !== dayNumber)
                            .map((d) => (
                              <option key={d} value={d}>
                                В День {d}
                              </option>
                            ))}
                        </select>
                      )}
                    {onDuplicateStop && (
                      <button
                        type="button"
                        data-testid={`city-stop-duplicate-${stop.id}`}
                        title="Добавить копию точки ниже"
                        aria-label="Дублировать точку"
                        onClick={() => void onDuplicateStop(stop.id, "after")}
                        className="p-1.5 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-primary border border-border/60"
                      >
                        <Copy className="w-3.5 h-3.5" />
                      </button>
                    )}
                  </div>

                  <div className="flex items-center gap-1 ms-auto">
                    {!isAnchor && (
                      <>
                        <button
                          type="button"
                          aria-label="Поднять выше"
                          disabled={idx === 0}
                          onClick={() => handleMoveIndex(idx, idx - 1)}
                          className="p-1.5 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground border border-border/60 disabled:opacity-40"
                        >
                          <ArrowUp className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          aria-label="Опустить ниже"
                          disabled={idx === stops.length - 1}
                          onClick={() => handleMoveIndex(idx, idx + 1)}
                          className="p-1.5 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground border border-border/60 disabled:opacity-40"
                        >
                          <ArrowDown className="w-3.5 h-3.5" />
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      data-testid={`city-stop-remove-${stop.id}`}
                      title="Убрать из плана дня в пул опций"
                      onClick={() => onDeleteStop(stop.id)}
                      className="p-1.5 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-red-500 border border-border/60"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </div>
                </div>

                {/* Спокойная информационная подсказка выхода перед фиксированным слотом / рейсом на ВСЮ ширину карточки (w-full) */}
                {stop.deadline_hint && (
                  <div
                    data-testid={`stop-deadline-hint-${stop.id}`}
                    className="w-full flex items-start gap-1.5 px-2.5 py-1.5 rounded-xl bg-surface border border-border text-[11px] font-medium text-foreground"
                  >
                    <Info className="w-3.5 h-3.5 text-primary shrink-0 mt-0.5" />
                    <span className="leading-snug break-words">
                      {stop.deadline_hint}
                    </span>
                  </div>
                )}

                {/* Блок предупреждений валидатора и suggested_fixes в 1 клик */}
                <CityConflictActions
                  stopId={stop.id}
                  warnings={stop.validation_warnings || []}
                  suggestedFixes={stop.suggested_fixes || []}
                  onApplySuggestedFix={onApplySuggestedFix}
                />
              </div>

              {/* Попарный переход к следующей остановке */}
              {outgoingLeg && (
                <RouteLegCard
                  leg={outgoingLeg}
                  availableViaCandidates={availableViaCandidates}
                  onChangeMode={onChangeLegMode}
                  onUpdateViaPoints={onUpdateLegViaPoints}
                  onOpenLiveNavigation={onOpenLiveNavigation}
                  onCalculateExactLeg={onCalculateExactLeg}
                  onOpenViaPlaceDetails={onOpenPlaceDetail}
                />
              )}
            </React.Fragment>
          );
        })
      )}

      {/* Жесткий дедлайн выезда в аэропорт / на вокзал в день обратного рейса */}
      {transportBounds?.departure_deadline_label && (
        <div
          data-testid="day-departure-deadline-banner"
          className="px-3 py-2 rounded-xl bg-amber-500/15 border border-amber-500/40 text-xs font-semibold text-foreground flex items-center gap-2"
        >
          <Plane className="w-3.5 h-3.5 text-amber-500 shrink-0" />
          <span>{transportBounds.departure_deadline_label}</span>
        </div>
      )}
    </div>
  );
};
