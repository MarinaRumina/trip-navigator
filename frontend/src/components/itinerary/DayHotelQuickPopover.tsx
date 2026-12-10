/**
 * Умная кнопка-поповер активного жилья на дату выбранного Дня N (`DayHotelQuickPopover`).
 *
 * Логика определения активного отеля строго по дате `trip_date` из подтвержденных броней `accommodation`:
 * - Обычный день проживания (`checkIn <= D < checkOut` без утреннего переезда): единый активный отель;
 * - День переезда между двумя объектами жилья (`morningStay.id !== eveningStay.id`): показывает оба варианта
 *   («Утро / Выезд: {Отель 1}» и «Вечер / Заселение: {Отель 2}»);
 * - Последний день выезда (`checkOut === D`, нового заселения нет): утренний отель выезда.
 *
 * Позиционирование (защита от обрезки у левого/правого края экрана):
 * - Рендерится через `createPortal(..., document.body)` с `position: fixed` и высоким `z-index` поверх панелей карты;
 * - Горизонтальная координата `left` вычисляется по `getBoundingClientRect()` кнопки-триггера с учетом LTR/RTL
 *   и жестко зажимается внутри вьюпорта: `Math.max(12, Math.min(desiredLeft, viewportWidth - popoverWidth - 12))`.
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
  ChevronDown,
  MapPin,
  Navigation,
  Plus,
  X,
} from "lucide-react";
import { Place } from "../../types";
import { BookingItem, CityTripDaySummary } from "../../types/cityMode";
import { extractPlaceCategories } from "../../utils/cityLayerFilters";

export interface ResolvedDayStayOption {
  role: "single" | "morning_checkout" | "evening_checkin";
  roleLabel: string;
  booking: BookingItem;
  matchedPlace: Place | null;
}

const VIEWPORT_PADDING_PX = 12;
const TARGET_POPOVER_WIDTH_PX = 320;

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

/** Определяет активное жилье (один или два отеля в день смены жилья) строго по календарной дате дня `dayDate`. */
export function resolveActiveStaysForDay(
  day: Pick<
    CityTripDaySummary,
    "trip_date" | "start_booking_id" | "end_booking_id"
  > | null,
  bookings: BookingItem[],
  places: Place[]
): ResolvedDayStayOption[] {
  if (!day?.trip_date) return [];
  const dStr = day.trip_date.slice(0, 10);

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
  if (!morningStay && day.start_booking_id) {
    const byId = confirmedStays.find((b) => b.id === day.start_booking_id);
    if (byId) morningStay = byId;
  }
  if (!eveningStay && day.end_booking_id) {
    const byId = confirmedStays.find((b) => b.id === day.end_booking_id);
    if (byId) eveningStay = byId;
  }

  if (morningStay && eveningStay && morningStay.id !== eveningStay.id) {
    return [
      {
        role: "morning_checkout",
        roleLabel: "Утро / Выезд",
        booking: morningStay,
        matchedPlace: findMatchingPlace(morningStay),
      },
      {
        role: "evening_checkin",
        roleLabel: "Вечер / Заселение",
        booking: eveningStay,
        matchedPlace: findMatchingPlace(eveningStay),
      },
    ];
  }

  const single = eveningStay || morningStay;
  if (!single) return [];

  const cout = (single.end_datetime || "").slice(0, 10);
  const isCheckoutOnly = !eveningStay && Boolean(morningStay) && cout === dStr;

  return [
    {
      role: isCheckoutOnly ? "morning_checkout" : "single",
      roleLabel: isCheckoutOnly ? "Утро / Выезд" : "Жилье на эту дату",
      booking: single,
      matchedPlace: findMatchingPlace(single),
    },
  ];
}

/** Строит прямую ссылку навигации Google Maps от текущего GPS телефона к отелю. */
export function buildHotelDirectNavigationUrl(
  stay: ResolvedDayStayOption
): string {
  const lat = stay.matchedPlace?.lat ?? stay.booking.lat;
  const lng = stay.matchedPlace?.lng ?? stay.booking.lng;
  const dest =
    lat !== null && lng !== null
      ? `${lat},${lng}`
      : stay.booking.address || stay.booking.title;
  return `https://www.google.com/maps/dir/?api=1&destination=${encodeURIComponent(
    dest
  )}&travelmode=walking`;
}

function shortenHotelName(raw: string, maxLen = 22): string {
  const clean = (raw || "").trim();
  if (clean.length <= maxLen) return clean;
  return `${clean.slice(0, maxLen - 1).trim()}…`;
}

export interface DayHotelQuickPopoverProps {
  activeDay: CityTripDaySummary | null;
  bookings: BookingItem[];
  places: Place[];
  onFocusHotelOnMapAndDetails: (stay: ResolvedDayStayOption) => void;
  onAddHotelToCurrentDay: (stay: ResolvedDayStayOption) => Promise<void>;
}

/**
 * Рендерит кнопку активного отеля дня и фиксированный поповер в `document.body` с защитой от обрезки краями экрана.
 */
export const DayHotelQuickPopover: React.FC<DayHotelQuickPopoverProps> = ({
  activeDay,
  bookings,
  places,
  onFocusHotelOnMapAndDetails,
  onAddHotelToCurrentDay,
}) => {
  const [open, setOpen] = useState(false);
  const triggerGroupRef = useRef<HTMLDivElement | null>(null);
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

  const recalculatePosition = useCallback(() => {
    if (typeof window === "undefined" || !triggerGroupRef.current) return;
    const rect = triggerGroupRef.current.getBoundingClientRect();
    const dirAttr =
      triggerGroupRef.current.closest("[dir]")?.getAttribute("dir") ||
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
  }, [open, recalculatePosition, stays.length]);

  useEffect(() => {
    if (!open || typeof window === "undefined") return;
    const handleViewportChange = () => recalculatePosition();
    const handlePointerDown = (ev: MouseEvent) => {
      const target = ev.target as Node | null;
      if (!target) return;
      if (
        triggerGroupRef.current?.contains(target) ||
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
  const primaryStay = stays[stays.length - 1];
  const buttonTitle = isChangeover
    ? `Отели (переезд)`
    : shortenHotelName(
        primaryStay.matchedPlace?.name || primaryStay.booking.title
      );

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
            <div className="flex items-center justify-between gap-2 border-b border-border pb-1.5">
              <span className="font-bold text-foreground inline-flex items-center gap-1.5">
                <BedDouble className="w-3.5 h-3.5 text-primary" />
                <span>
                  {isChangeover
                    ? "Смена жилья в этот день"
                    : "Активный отель дня"}
                </span>
              </span>
              <button
                type="button"
                aria-label="Закрыть поповер отеля"
                onClick={() => setOpen(false)}
                className="p-0.5 rounded-md text-muted-foreground hover:text-foreground"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>

            <div className="space-y-2.5">
              {stays.map((st) => {
                const navUrl = buildHotelDirectNavigationUrl(st);
                const cinDate = st.booking.start_datetime
                  ?.slice(0, 16)
                  .replace("T", " ");
                const coutDate = st.booking.end_datetime
                  ?.slice(0, 16)
                  .replace("T", " ");
                return (
                  <div
                    key={`${st.role}-${st.booking.id}`}
                    data-testid={`day-hotel-card-${st.role}`}
                    className="p-2.5 rounded-xl bg-surface border border-border space-y-2"
                  >
                    <div className="space-y-0.5">
                      <div className="text-[10px] font-bold uppercase tracking-wide text-primary">
                        {st.roleLabel}
                      </div>
                      <div className="font-bold text-foreground break-words">
                        {st.booking.title}
                      </div>
                      {(st.booking.address || st.matchedPlace?.address) && (
                        <div className="text-[11px] text-muted-foreground break-words">
                          {st.booking.address || st.matchedPlace?.address}
                        </div>
                      )}
                      <div className="text-[11px] text-muted-foreground">
                        Заезд: {cinDate}
                        {coutDate ? ` • Выезд: ${coutDate}` : ""}
                        {st.booking.confirmation_code
                          ? ` • Код: ${st.booking.confirmation_code}`
                          : ""}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-1.5">
                      <a
                        href={navUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        data-testid={`hotel-nav-action-${st.role}`}
                        onClick={() => setOpen(false)}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-primary text-primary-foreground font-bold text-[11px]"
                      >
                        <Navigation className="w-3 h-3" />
                        <span>Навигация в отель</span>
                      </a>

                      <button
                        type="button"
                        data-testid={`hotel-focus-map-action-${st.role}`}
                        onClick={() => {
                          setOpen(false);
                          onFocusHotelOnMapAndDetails(st);
                        }}
                        className="inline-flex items-center gap-1 px-2 py-1.5 rounded-lg bg-card hover:bg-muted text-foreground border border-border font-semibold text-[11px]"
                      >
                        <MapPin className="w-3 h-3 text-primary" />
                        <span>На карте</span>
                      </button>

                      <button
                        type="button"
                        data-testid={`hotel-add-to-day-action-${st.role}`}
                        onClick={() => {
                          setOpen(false);
                          void onAddHotelToCurrentDay(st);
                        }}
                        className="inline-flex items-center gap-1 px-2 py-1.5 rounded-lg bg-card hover:bg-muted text-primary border border-border font-semibold text-[11px]"
                      >
                        <Plus className="w-3 h-3" />
                        <span>В маршрут дня</span>
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>,
          document.body
        )
      : null;

  return (
    <div className="relative shrink-0">
      <div
        ref={triggerGroupRef}
        className="inline-flex items-center rounded-xl bg-card border border-border shadow-sm overflow-hidden"
      >
        <button
          type="button"
          data-testid="day-active-hotel-btn"
          aria-expanded={open}
          onClick={() => setOpen((v) => !v)}
          title={
            isChangeover
              ? "День смены жилья: утренний выезд и вечернее заселение"
              : `Активный отель дня: ${primaryStay.booking.title}`
          }
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 text-xs font-semibold text-foreground hover:bg-surface transition-colors"
        >
          <BedDouble className="w-3.5 h-3.5 text-primary shrink-0" />
          <span className="max-w-[150px] truncate">{buttonTitle}</span>
          {isChangeover && (
            <span
              aria-hidden="true"
              className="w-1.5 h-1.5 rounded-full bg-amber-500 shrink-0"
            />
          )}
          <ChevronDown className="w-3 h-3 text-muted-foreground shrink-0" />
        </button>

        {!isChangeover && (
          <a
            href={buildHotelDirectNavigationUrl(primaryStay)}
            target="_blank"
            rel="noopener noreferrer"
            data-testid="day-hotel-quick-nav-link"
            title={`Навигация в отель: ${primaryStay.booking.title}`}
            className="px-2 py-1.5 border-s border-border bg-surface hover:bg-muted text-primary flex items-center justify-center"
          >
            <Navigation className="w-3.5 h-3.5" />
          </a>
        )}
      </div>

      {popoverNode}
    </div>
  );
};
