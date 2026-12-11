/**
 * Умная кнопка-поповер навигации к активному жилью (`DayHotelQuickPopover`).
 *
 * Размещается в верхней шапке приложения (`HeaderBar`) непосредственно перед кнопкой «Где машина?».
 *
 * Логика определения релевантного жилья на активный день поездки:
 * - Обычный день проживания (`checkIn <= D < checkOut` без утреннего переезда): единое активное жилье;
 * - Последний день выезда (`checkOut === D`, нового заселения нет): утреннее жилье выезда;
 * - День смены жилья (`morningStay.id !== eveningStay.id`): показывает оба варианта и располагает ПЕРВЫМ
 *   (и раскрытым/выделенным по умолчанию) наиболее вероятный вариант:
 *   * если дата дня переезда совпадает с сегодняшней локальной датой И текущее время `< 11:30` утра
 *     (до выезда / возврата за чемоданами) -> первым идет утреннее жилье («Выезд до HH:MM»), вторым — новое («Заселение после HH:MM»);
 *   * во всех остальных случаях (после `11:30`, вечером или при предварительном планировании маршрута в другую дату) ->
 *     первым идет новое жилье («Заселение после HH:MM»), вторым — утреннее («Выезд до HH:MM»).
 *
 * Выбор способа добраться в 1 клик (от текущего GPS телефона через Google Maps):
 * - `Пешком` (`Footprints`, `travelmode=walking`),
 * - `Транспорт` (`TrainFront`, `travelmode=transit`),
 * - `Машина / Такси` (`CarTaxiFront`, `travelmode=driving`),
 * плюс компактные вторичные ссылки `Показать на карте` и `+ В маршрут дня`.
 *
 * Позиционирование (защита от обрезки у левого/правого края экрана):
 * - Рендерится через `createPortal(..., document.body)` с `position: fixed` и высоким `z-index` поверх панелей карты;
 * - Горизонтальная координата `left` жестко зажимается внутри вьюпорта (`12px` от краев в LTR и RTL).
 */
import React, {
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { createPortal } from "react-dom";
import {
  BedDouble,
  CarTaxiFront,
  Footprints,
  MapPin,
  Plus,
  TrainFront,
  X,
} from "lucide-react";
import { Place, SupportedLocale } from "../../types";
import { BookingItem, CityTripDaySummary } from "../../types/cityMode";
import { extractPlaceCategories } from "../../utils/cityLayerFilters";

export type HotelDirectTravelMode = "walking" | "transit" | "driving";

export interface ResolvedDayStayOption {
  role: "single" | "morning_checkout" | "evening_checkin";
  roleLabel: string;
  booking: BookingItem;
  matchedPlace: Place | null;
}

export interface HeaderHotelQuickContext {
  activeDay: CityTripDaySummary | null;
  bookings: BookingItem[];
  places: Place[];
  onFocusHotelOnMapAndDetails: (stay: ResolvedDayStayOption) => void;
  onAddHotelToCurrentDay: (stay: ResolvedDayStayOption) => Promise<void>;
}

const VIEWPORT_PADDING_PX = 12;
const TARGET_POPOVER_WIDTH_PX = 352;
const CHANGEOVER_MORNING_CUTOFF_MINUTES = 11 * 60 + 30; // 11:30 локального времени

/**
 * Вычисляет безопасные координаты `{ top, left, width }` для `position: fixed` поповера,
 * гарантируя отсутствие обрезки как у левой, так и у правой границы окна (включая RTL-режим иврита).
 */
export function computeClampedPopoverPosition(params: {
  triggerRect: Pick<DOMRect, "top" | "bottom" | "left" | "right">;
  viewportWidth: number;
  viewportHeight?: number;
  isRtl?: boolean;
  preferredWidth?: number;
}): { top: number; left: number; width: number } {
  const {
    triggerRect,
    viewportWidth,
    isRtl = false,
    preferredWidth = TARGET_POPOVER_WIDTH_PX,
  } = params;
  const safeViewportW = Math.max(200, viewportWidth || 360);
  const maxAllowedWidth = Math.max(
    180,
    safeViewportW - VIEWPORT_PADDING_PX * 2
  );
  const popoverWidth = Math.min(preferredWidth, maxAllowedWidth);

  const desiredLeft = isRtl
    ? triggerRect.right - popoverWidth
    : triggerRect.left;

  const clampedLeft = Math.max(
    VIEWPORT_PADDING_PX,
    Math.min(desiredLeft, safeViewportW - popoverWidth - VIEWPORT_PADDING_PX)
  );
  const top = Math.max(VIEWPORT_PADDING_PX, Math.round(triggerRect.bottom + 6));

  return {
    top,
    left: Math.round(clampedLeft),
    width: Math.round(popoverWidth),
  };
}

function formatLocalIsoDate(dt: Date): string {
  const y = dt.getFullYear();
  const m = String(dt.getMonth() + 1).padStart(2, "0");
  const d = String(dt.getDate()).padStart(2, "0");
  return `${y}-${m}-${d}`;
}

function extractTimeHhmm(isoDatetime?: string | null): string | null {
  const raw = (isoDatetime || "").trim();
  if (!raw.includes("T")) return null;
  const hhmm = raw.split("T")[1]?.slice(0, 5) || "";
  if (!/^\d{2}:\d{2}$/.test(hhmm) || hhmm === "00:00" || hhmm === "23:59") {
    return null;
  }
  return hhmm;
}

/**
 * Определяет активное жилье (один или два варианта в день смены жилья с приоритетной сортировкой по времени суток)
 * по календарной дате активного дня `day.trip_date` (с безопасным фоллбэком на текущую дату или первую подтвержденную бронь).
 */
export function resolveActiveStaysForDay(
  day: Pick<
    CityTripDaySummary,
    "trip_date" | "start_booking_id" | "end_booking_id"
  > | null,
  bookings: BookingItem[],
  places: Place[],
  now: Date = new Date()
): ResolvedDayStayOption[] {
  const confirmedStays = bookings.filter(
    (b) => b.booking_type === "accommodation" && b.status === "confirmed"
  );
  if (confirmedStays.length === 0) return [];

  const findMatchingPlace = (bk: BookingItem): Place | null => {
    const bkTitleLow = bk.title.trim().toLowerCase();
    for (const pl of places) {
      const cats = extractPlaceCategories(pl);
      const isAcc =
        cats.includes("accommodation") || pl.layer_category === "hotel";
      const plNameLow = pl.name.trim().toLowerCase();
      if (
        isAcc &&
        (bkTitleLow.includes(plNameLow) || plNameLow.includes(bkTitleLow))
      ) {
        return pl;
      }
      if (
        isAcc &&
        bk.lat !== null &&
        bk.lng !== null &&
        Math.abs(pl.lat - bk.lat) < 0.0012 &&
        Math.abs(pl.lng - bk.lng) < 0.0012
      ) {
        return pl;
      }
    }
    return (
      places.find((pl) => {
        const plNameLow = pl.name.trim().toLowerCase();
        return (
          plNameLow.length >= 5 &&
          (bkTitleLow.includes(plNameLow) || plNameLow.includes(bkTitleLow))
        );
      }) || null
    );
  };

  const localTodayStr = formatLocalIsoDate(now);
  const dStr = day?.trip_date ? day.trip_date.slice(0, 10) : localTodayStr;

  let morningStay: BookingItem | null = null;
  let eveningStay: BookingItem | null = null;

  for (const bk of confirmedStays) {
    const cin = (bk.start_datetime || "").slice(0, 10);
    const cout = (bk.end_datetime || "").slice(0, 10) || cin;
    if (cin < dStr && dStr <= cout) {
      morningStay = bk;
    }
    if (cin <= dStr && (cout > dStr || cout === cin)) {
      eveningStay = bk;
    }
  }

  // Дополнительный фоллбэк по start_booking_id / end_booking_id дня, если они указывают на accommodation
  if (!morningStay && day?.start_booking_id) {
    const byId = confirmedStays.find((b) => b.id === day.start_booking_id);
    if (byId) morningStay = byId;
  }
  if (!eveningStay && day?.end_booking_id) {
    const byId = confirmedStays.find((b) => b.id === day.end_booking_id);
    if (byId) eveningStay = byId;
  }

  // Если дни еще загружаются (day === null), но подтвержденные брони жилья в поездке уже есть — отдаем первое жилье
  if (!morningStay && !eveningStay && !day) {
    const fallbackBk = confirmedStays[0];
    const cinTime = extractTimeHhmm(fallbackBk.start_datetime);
    return [
      {
        role: "single",
        roleLabel: cinTime ? `Заселение после ${cinTime}` : "Подтвержденное жилье",
        booking: fallbackBk,
        matchedPlace: findMatchingPlace(fallbackBk),
      },
    ];
  }

  if (morningStay && eveningStay && morningStay.id !== eveningStay.id) {
    const coutTime = extractTimeHhmm(morningStay.end_datetime);
    const cinTime = extractTimeHhmm(eveningStay.start_datetime);

    const morningOpt: ResolvedDayStayOption = {
      role: "morning_checkout",
      roleLabel: coutTime ? `Выезд до ${coutTime}` : "Утро / Выезд",
      booking: morningStay,
      matchedPlace: findMatchingPlace(morningStay),
    };
    const eveningOpt: ResolvedDayStayOption = {
      role: "evening_checkin",
      roleLabel: cinTime ? `Заселение после ${cinTime}` : "Вечер / Заселение",
      booking: eveningStay,
      matchedPlace: findMatchingPlace(eveningStay),
    };

    const currentLocalMinutes = now.getHours() * 60 + now.getMinutes();
    const isMorningOfChangeoverToday =
      dStr === localTodayStr &&
      currentLocalMinutes < CHANGEOVER_MORNING_CUTOFF_MINUTES;

    return isMorningOfChangeoverToday
      ? [morningOpt, eveningOpt]
      : [eveningOpt, morningOpt];
  }

  const single = eveningStay || morningStay;
  if (!single) return [];

  const cout = (single.end_datetime || "").slice(0, 10);
  const isCheckoutOnly = !eveningStay && Boolean(morningStay) && cout === dStr;
  const coutTime = extractTimeHhmm(single.end_datetime);
  const cinTime = extractTimeHhmm(single.start_datetime);

  return [
    {
      role: isCheckoutOnly ? "morning_checkout" : "single",
      roleLabel: isCheckoutOnly
        ? coutTime
          ? `Выезд до ${coutTime}`
          : "Утро / Выезд"
        : cinTime
        ? `Заселение после ${cinTime}`
        : "Жилье на эту дату",
      booking: single,
      matchedPlace: findMatchingPlace(single),
    },
  ];
}

/** Строит прямую ссылку навигации Google Maps от текущего GPS телефона к жилью выбранным способом передвижения. */
export function buildHotelDirectNavigationUrl(
  stay: ResolvedDayStayOption,
  travelMode: HotelDirectTravelMode = "walking"
): string {
  const lat = stay.matchedPlace?.lat ?? stay.booking.lat;
  const lng = stay.matchedPlace?.lng ?? stay.booking.lng;
  const dest =
    lat !== null && lng !== null
      ? `${lat},${lng}`
      : stay.booking.address || stay.booking.title;
  return `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(
    dest
  )}&travelmode=${travelMode}`;
}

export interface DayHotelQuickPopoverProps {
  activeDay: CityTripDaySummary | null;
  bookings: BookingItem[];
  places: Place[];
  locale?: SupportedLocale;
  onFocusHotelOnMapAndDetails: (stay: ResolvedDayStayOption) => void;
  onAddHotelToCurrentDay: (stay: ResolvedDayStayOption) => Promise<void>;
}

/**
 * Рендерит компактную кнопку `BedDouble` для `HeaderBar` и фиксированный поповер в `document.body`
 * с мгновенным выбором способа навигации (`Пешком`, `Транспорт`, `Машина / Такси`).
 */
export const DayHotelQuickPopover: React.FC<DayHotelQuickPopoverProps> = ({
  activeDay,
  bookings,
  places,
  locale = "ru",
  onFocusHotelOnMapAndDetails,
  onAddHotelToCurrentDay,
}) => {
  const [open, setOpen] = useState(false);
  const [selectedStayIndex, setSelectedStayIndex] = useState<number>(0);
  const triggerBtnRef = useRef<HTMLButtonElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const [coords, setCoords] = useState<{
    top: number;
    left: number;
    width: number;
  }>({
    top: 56,
    left: VIEWPORT_PADDING_PX,
    width: TARGET_POPOVER_WIDTH_PX,
  });

  const stays = useMemo(
    () => resolveActiveStaysForDay(activeDay, bookings, places),
    [activeDay, bookings, places]
  );

  useEffect(() => {
    setSelectedStayIndex(0);
  }, [activeDay?.trip_date, stays.length]);

  const recalculatePosition = useCallback(() => {
    if (typeof window === "undefined" || !triggerBtnRef.current) return;
    const rect = triggerBtnRef.current.getBoundingClientRect();
    const dirAttr =
      triggerBtnRef.current.closest("[dir]")?.getAttribute("dir") ||
      document.documentElement.getAttribute("dir") ||
      "ltr";
    const isRtl = dirAttr.toLowerCase() === "rtl";
    setCoords(
      computeClampedPopoverPosition({
        triggerRect: rect,
        viewportWidth: window.innerWidth,
        viewportHeight: window.innerHeight,
        isRtl,
        preferredWidth: TARGET_POPOVER_WIDTH_PX,
      })
    );
  }, []);

  useLayoutEffect(() => {
    if (!open) return;
    recalculatePosition();
  }, [open, recalculatePosition, stays.length, selectedStayIndex]);

  useEffect(() => {
    if (!open || typeof window === "undefined") return;
    const handleViewportChange = () => recalculatePosition();
    const handlePointerDown = (ev: MouseEvent) => {
      const target = ev.target as Node | null;
      if (!target) return;
      if (
        triggerBtnRef.current?.contains(target) ||
        popoverRef.current?.contains(target)
      ) {
        return;
      }
      setOpen(false);
    };
    const handleKeyDown = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setOpen(false);
    };

    window.addEventListener("resize", handleViewportChange);
    window.addEventListener("scroll", handleViewportChange, true);
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("resize", handleViewportChange);
      window.removeEventListener("scroll", handleViewportChange, true);
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [open, recalculatePosition]);

  if (stays.length === 0) return null;

  const isChangeover = stays.length > 1;
  const activeStay = stays[Math.min(selectedStayIndex, stays.length - 1)];

  const popoverNode =
    open && typeof document !== "undefined"
      ? createPortal(
          <div
            ref={popoverRef}
            data-testid="day-active-hotel-popover"
            style={{
              position: "fixed",
              top: `${coords.top}px`,
              left: `${coords.left}px`,
              width: `${coords.width}px`,
            }}
            className="max-w-[calc(100vw-24px)] max-h-[calc(100vh-76px)] overflow-y-auto z-[1300] rounded-2xl bg-card border border-border shadow-2xl p-3 space-y-2.5 text-xs"
          >
            {/* Заголовок активного выбранного жилья */}
            <div className="flex items-start justify-between gap-2 border-b border-border pb-2">
              <div className="min-w-0 flex-1 space-y-0.5">
                <div className="inline-flex items-center gap-1.5 text-[11px] font-bold text-primary">
                  <BedDouble className="w-3.5 h-3.5 shrink-0" />
                  <span>{activeStay.roleLabel}</span>
                </div>
                <div
                  data-testid="hotel-popover-navigation-title"
                  className="font-bold text-sm text-foreground leading-snug break-words"
                >
                  Навигация к: {activeStay.booking.title}
                </div>
              </div>
              <button
                type="button"
                aria-label="Закрыть поповер отеля"
                onClick={() => setOpen(false)}
                className="p-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground shrink-0"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>

            {/* Переключатель вариантов жилья в день переезда (первым расположен наиболее вероятный вариант!) */}
            {isChangeover && (
              <div
                data-testid="hotel-changeover-options-list"
                className="space-y-1.5"
              >
                {stays.map((st, idx) => {
                  const isExpanded = idx === selectedStayIndex;
                  return (
                    <button
                      key={`${st.role}-${st.booking.id}`}
                      type="button"
                      data-testid={`day-hotel-card-${st.role}`}
                      aria-pressed={isExpanded}
                      onClick={() => setSelectedStayIndex(idx)}
                      className={`w-full text-start p-2 rounded-xl border transition-colors ${
                        isExpanded
                          ? "bg-primary/10 border-primary text-foreground"
                          : "bg-surface hover:bg-muted border-border text-foreground"
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-[10px] font-bold uppercase tracking-wide text-primary">
                          {st.roleLabel}
                        </span>
                        {idx === 0 && (
                          <span
                            data-testid="hotel-primary-recommended-badge"
                            className="px-1.5 py-0.5 rounded bg-primary text-primary-foreground text-[10px] font-bold whitespace-nowrap shrink-0"
                          >
                            Актуально
                          </span>
                        )}
                      </div>
                      <div className="font-semibold text-xs leading-snug break-words mt-0.5">
                        {st.booking.title}
                      </div>
                    </button>
                  );
                })}
              </div>
            )}

            {/* Детали выбранного жилья + 3 кнопки способа передвижения + вторичные ссылки */}
            <div
              data-testid={
                !isChangeover ? `day-hotel-card-${activeStay.role}` : "hotel-active-stay-details"
              }
              className="p-2.5 rounded-xl bg-surface border border-border space-y-2.5"
            >
              <div className="space-y-0.5">
                {(activeStay.booking.address ||
                  activeStay.matchedPlace?.address) && (
                  <div
                    data-testid="hotel-popover-address"
                    className="text-[11px] font-medium text-foreground break-words"
                  >
                    {activeStay.booking.address ||
                      activeStay.matchedPlace?.address}
                  </div>
                )}
                <div className="text-[11px] text-muted-foreground break-words">
                  Заезд:{" "}
                  {activeStay.booking.start_datetime
                    ?.slice(0, 16)
                    .replace("T", " ")}
                  {activeStay.booking.end_datetime
                    ? ` • Выезд: ${activeStay.booking.end_datetime
                        .slice(0, 16)
                        .replace("T", " ")}`
                    : ""}
                  {activeStay.booking.confirmation_code
                    ? ` • Код: ${activeStay.booking.confirmation_code}`
                    : ""}
                </div>
              </div>

              {/* 3 прямые кнопки способа добраться от текущего GPS в Google Maps */}
              <div
                data-testid="hotel-transport-modes-grid"
                className="grid grid-cols-3 gap-1.5"
              >
                <a
                  href={buildHotelDirectNavigationUrl(activeStay, "walking")}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid="hotel-nav-mode-walking"
                  onClick={() => setOpen(false)}
                  className="flex flex-col items-center justify-center gap-1 px-2 py-2 rounded-xl bg-primary text-primary-foreground font-bold text-[11px] text-center hover:opacity-90 transition-opacity"
                >
                  <Footprints className="w-4 h-4 shrink-0" />
                  <span>Пешком</span>
                </a>

                <a
                  href={buildHotelDirectNavigationUrl(activeStay, "transit")}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid="hotel-nav-mode-transit"
                  onClick={() => setOpen(false)}
                  className="flex flex-col items-center justify-center gap-1 px-2 py-2 rounded-xl bg-card hover:bg-muted text-foreground border border-border font-bold text-[11px] text-center transition-colors"
                >
                  <TrainFront className="w-4 h-4 text-primary shrink-0" />
                  <span>Транспорт</span>
                </a>

                <a
                  href={buildHotelDirectNavigationUrl(activeStay, "driving")}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid="hotel-nav-mode-driving"
                  onClick={() => setOpen(false)}
                  className="flex flex-col items-center justify-center gap-1 px-2 py-2 rounded-xl bg-card hover:bg-muted text-foreground border border-border font-bold text-[11px] text-center transition-colors"
                >
                  <CarTaxiFront className="w-4 h-4 text-primary shrink-0" />
                  <span>Машина / Такси</span>
                </a>
              </div>

              {/* Компактные вторичные ссылки */}
              <div className="flex flex-wrap items-center justify-between gap-2 pt-1.5 border-t border-border">
                <button
                  type="button"
                  data-testid={`hotel-focus-map-action-${activeStay.role}`}
                  onClick={() => {
                    setOpen(false);
                    onFocusHotelOnMapAndDetails(activeStay);
                  }}
                  className="inline-flex items-center gap-1 text-[11px] font-semibold text-primary hover:underline"
                >
                  <MapPin className="w-3 h-3 shrink-0" />
                  <span>Показать на карте</span>
                </button>

                <button
                  type="button"
                  data-testid={`hotel-add-to-day-action-${activeStay.role}`}
                  onClick={() => {
                    setOpen(false);
                    void onAddHotelToCurrentDay(activeStay);
                  }}
                  className="inline-flex items-center gap-1 text-[11px] font-semibold text-primary hover:underline ms-auto"
                >
                  <Plus className="w-3 h-3 shrink-0" />
                  <span>+ В маршрут дня</span>
                </button>
              </div>
            </div>
          </div>,
          document.body
        )
      : null;

  return (
    <>
      <button
        ref={triggerBtnRef}
        type="button"
        data-testid="header-hotel-nav-btn"
        aria-expanded={open}
        aria-label={
          isChangeover
            ? "Навигация к жилью (день смены жилья)"
            : `Навигация к жилью: ${activeStay.booking.title}`
        }
        title={
          isChangeover
            ? `Смена жилья: ${stays.map((s) => s.booking.title).join(" / ")}`
            : `Навигация к: ${activeStay.booking.title}`
        }
        onClick={() => {
          setSelectedStayIndex(0);
          setOpen((v) => !v);
        }}
        className={`inline-flex items-center gap-1 border rounded-lg px-2.5 py-1.5 text-xs font-semibold shrink-0 transition-colors ${
          open
            ? "bg-accent text-accent-foreground border-primary"
            : "bg-surface hover:bg-muted text-foreground border-border"
        }`}
      >
        <BedDouble className="w-3.5 h-3.5 text-primary shrink-0" />
        <span className="hidden xl:inline">
          {locale === "he" ? "מלון" : "Жилье"}
        </span>
        {isChangeover && (
          <span
            aria-hidden="true"
            className="w-1.5 h-1.5 rounded-full bg-amber-500 shrink-0"
          />
        )}
      </button>

      {popoverNode}
    </>
  );
};
