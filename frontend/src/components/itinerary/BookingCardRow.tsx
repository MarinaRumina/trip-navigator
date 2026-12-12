/**
 * Двухстрочная карточка активной брони/билета (`BookingCardRow`) без обрезки текста (`truncate` запрещен):
 * - Строка 1: профильная SVG-иконка, полное название (`font-semibold break-words`), для транспорта
 *   наглядно отображается маршрут (`origin -> destination` с `ArrowRight`), справа — кнопки `Pencil` и `Trash2`;
 * - Строка 2: структурированные детали по типу брони (время вылета/прилета, терминал, PNR,
 *   даты проживания + время чекина/чекаута или кнопка `+ Добавить время чекина/чекаута`, время билета и цена).
 */
import React, { useState } from "react";
import {
  ArrowRight,
  BedDouble,
  Car,
  Pencil,
  Plane,
  Plus,
  Ship,
  Ticket,
  TrainFront,
  Trash2,
} from "lucide-react";
import { BookingItem } from "../../types/cityMode";

export interface BookingCardRowProps {
  booking: BookingItem;
  disabled?: boolean;
  onEdit: (booking: BookingItem, focusField?: "checkin_time") => void;
  onDelete: (bookingId: number) => Promise<void>;
}

/** Форматирует `YYYY-MM-DD` в `DD.MM.YYYY`. */
function formatRuDate(isoStr: string | null | undefined): string {
  if (!isoStr || isoStr.length < 10) return "";
  const [y, m, d] = isoStr.slice(0, 10).split("-");
  if (!y || !m || !d) return isoStr.slice(0, 10);
  return `${d}.${m}.${y}`;
}

/** Извлекает `HH:MM` из ISO-даты, если время задано и не является заглушкой `00:00`. */
function extractTimePart(isoStr: string | null | undefined): string | null {
  if (!isoStr || !isoStr.includes("T")) return null;
  const hhmm = isoStr.split("T")[1]?.slice(0, 5) || "";
  if (!/^\d{2}:\d{2}$/.test(hhmm) || hhmm === "00:00") return null;
  return hhmm;
}

/** Формирует пару `(откуда, куда)` для рейса/поезда/парома. */
function buildRouteEndpoints(b: BookingItem): { from: string; to: string } | null {
  const fromParts: string[] = [];
  if (b.origin_city) {
    fromParts.push(b.origin_code ? `${b.origin_city} (${b.origin_code})` : b.origin_city);
  } else if (b.origin_code) {
    fromParts.push(b.origin_code);
  }

  const toParts: string[] = [];
  if (b.destination_city) {
    toParts.push(
      b.destination_code ? `${b.destination_city} (${b.destination_code})` : b.destination_city
    );
  } else if (b.destination_code) {
    toParts.push(b.destination_code);
  }

  if (fromParts.length > 0 && toParts.length > 0) {
    return { from: fromParts[0], to: toParts[0] };
  }
  return null;
}

/** Возвращает профильную SVG-иконку по типу брони. */
function renderBookingTypeIcon(bookingType: BookingItem["booking_type"]) {
  switch (bookingType) {
    case "flight":
      return (
        <Plane
          data-icon-type="flight"
          className="w-3.5 h-3.5 text-primary shrink-0 mt-0.5"
        />
      );
    case "train":
      return (
        <TrainFront
          data-icon-type="train"
          className="w-3.5 h-3.5 text-primary shrink-0 mt-0.5"
        />
      );
    case "ferry":
      return (
        <Ship
          data-icon-type="ferry"
          className="w-3.5 h-3.5 text-primary shrink-0 mt-0.5"
        />
      );
    case "accommodation":
      return (
        <BedDouble
          data-icon-type="accommodation"
          className="w-3.5 h-3.5 text-primary shrink-0 mt-0.5"
        />
      );
    case "car_rental":
      return (
        <Car
          data-icon-type="car_rental"
          className="w-3.5 h-3.5 text-primary shrink-0 mt-0.5"
        />
      );
    case "event_ticket":
    case "other":
    default:
      return (
        <Ticket
          data-icon-type="ticket"
          className="w-3.5 h-3.5 text-primary shrink-0 mt-0.5"
        />
      );
  }
}

/**
 * Рендерит двухстрочную карточку активной брони или билета с кнопками редактирования и удаления.
 */
export const BookingCardRow: React.FC<BookingCardRowProps> = ({
  booking,
  disabled = false,
  onEdit,
  onDelete,
}) => {
  const [confirmDelete, setConfirmDelete] = useState(false);

  const isTransit =
    booking.booking_type === "flight" ||
    booking.booking_type === "train" ||
    booking.booking_type === "ferry";
  const routeEndpoints = isTransit ? buildRouteEndpoints(booking) : null;

  const startDateLabel = formatRuDate(booking.start_datetime);
  const endDateLabel = formatRuDate(booking.end_datetime);
  const startTime = extractTimePart(booking.start_datetime);
  const endTime = extractTimePart(booking.end_datetime);
  const checkinTime = booking.checkin_time || (booking.booking_type === "accommodation" ? startTime : null);
  const checkoutTime = booking.checkout_time || (booking.booking_type === "accommodation" ? endTime : null);

  const isCancelled = booking.status === "cancelled";

  return (
    <div
      data-testid={`booking-row-${booking.id}`}
      className={`px-2.5 py-2 rounded-lg border space-y-1 ${
        isCancelled
          ? "bg-surface/60 border-border/60 opacity-65"
          : "bg-card border-border"
      }`}
    >
      {/* Строка 1: иконка + полное название без обрезки (+ маршрут для транспорта) + кнопки */}
      <div className="flex items-start justify-between gap-2">
        <div className="flex items-start gap-1.5 min-w-0 flex-1">
          {renderBookingTypeIcon(booking.booking_type)}
          <div className="font-semibold text-foreground break-words leading-snug">
            <span className={isCancelled ? "line-through text-muted-foreground" : ""}>
              {booking.title}
            </span>
            {isCancelled && (
              <span
                data-testid={`booking-cancelled-badge-${booking.id}`}
                className="ms-1.5 inline-flex items-center px-1.5 py-0.5 rounded bg-muted text-muted-foreground text-[10px] font-semibold no-underline"
              >
                Отменено
              </span>
            )}
            {routeEndpoints && (
              <span className="inline-flex items-center gap-1 ms-1.5 text-primary font-medium">
                <span>· {routeEndpoints.from}</span>
                <ArrowRight className="w-3 h-3 shrink-0 inline" />
                <span>{routeEndpoints.to}</span>
              </span>
            )}
          </div>
        </div>

        <div className="shrink-0 flex items-center gap-1">
          {confirmDelete ? (
            <>
              <button
                type="button"
                data-testid={`booking-confirm-delete-${booking.id}`}
                disabled={disabled}
                onClick={() => void onDelete(booking.id)}
                className="px-1.5 py-0.5 rounded bg-red-500 text-primary-foreground text-[10px] font-bold disabled:opacity-50"
              >
                Удалить?
              </button>
              <button
                type="button"
                disabled={disabled}
                onClick={() => setConfirmDelete(false)}
                className="px-1.5 py-0.5 rounded bg-surface border border-border text-muted-foreground text-[10px] font-semibold"
              >
                Нет
              </button>
            </>
          ) : (
            <>
              <button
                type="button"
                aria-label={`Редактировать бронь ${booking.title}`}
                data-testid={`booking-edit-btn-${booking.id}`}
                disabled={disabled}
                onClick={() => onEdit(booking)}
                className="p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted disabled:opacity-50"
              >
                <Pencil className="w-3.5 h-3.5" />
              </button>
              <button
                type="button"
                aria-label={`Удалить бронь ${booking.title}`}
                data-testid={`booking-delete-btn-${booking.id}`}
                disabled={disabled}
                onClick={() => setConfirmDelete(true)}
                className="p-1 rounded-md text-muted-foreground hover:text-red-500 hover:bg-muted disabled:opacity-50"
              >
                <Trash2 className="w-3.5 h-3.5" />
              </button>
            </>
          )}
        </div>
      </div>

      {/* Строка 2: структурированные детали по типу брони */}
      <div className="ps-5 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-muted-foreground leading-snug">
        {isTransit && (
          <>
            <span>
              {startDateLabel}
              {(startTime || endTime) && (
                <span className="inline-flex items-center gap-1 ms-1 text-foreground font-medium">
                  • {startTime || "--:--"}
                  {endTime && (
                    <>
                      <ArrowRight className="w-3 h-3 shrink-0 inline" />
                      {endTime}
                    </>
                  )}
                </span>
              )}
            </span>
            {booking.terminal && <span>• Терминал {booking.terminal}</span>}
            {booking.confirmation_code && (
              <span>• PNR {booking.confirmation_code}</span>
            )}
          </>
        )}

        {booking.booking_type === "accommodation" && (
          <>
            <span className="text-foreground font-medium">
              {startDateLabel}
              {endDateLabel ? ` – ${endDateLabel}` : ""}
            </span>
            {checkinTime || checkoutTime ? (
              <span>
                • Заезд: {checkinTime || "—"} • Выезд: {checkoutTime || "—"}
              </span>
            ) : (
              <button
                type="button"
                data-testid={`booking-add-checkin-btn-${booking.id}`}
                disabled={disabled}
                onClick={() => onEdit(booking, "checkin_time")}
                className="inline-flex items-center gap-1 text-primary hover:underline font-medium"
              >
                <Plus className="w-3 h-3 shrink-0" />
                <span>Добавить время чекина/чекаута</span>
              </button>
            )}
            {booking.confirmation_code && (
              <span>• Код {booking.confirmation_code}</span>
            )}
          </>
        )}

        {booking.booking_type === "car_rental" && (
          <>
            <span className="text-foreground font-medium">
              {startDateLabel}
              {startTime ? ` ${startTime}` : ""}
              {endDateLabel ? ` – ${endDateLabel}${endTime ? ` ${endTime}` : ""}` : ""}
            </span>
            {(booking.pickup_location || booking.dropoff_location) && (
              <span>
                • {booking.pickup_location || "Получение"}
                {booking.dropoff_location ? ` / ${booking.dropoff_location}` : ""}
              </span>
            )}
            {booking.confirmation_code && (
              <span>• Код {booking.confirmation_code}</span>
            )}
          </>
        )}

        {(booking.booking_type === "event_ticket" || booking.booking_type === "other") && (
          <>
            <span className="text-foreground font-medium">
              {startDateLabel}
              {startTime ? ` • ${startTime}` : ""}
            </span>
            {booking.confirmation_code && (
              <span>• Заказ {booking.confirmation_code}</span>
            )}
            {booking.quantity && booking.quantity > 1 && (
              <span>• {booking.quantity} шт.</span>
            )}
            {booking.price_amount != null && (
              <span>
                • {booking.price_amount} {booking.price_currency || "EUR"}
              </span>
            )}
          </>
        )}
      </div>
    </div>
  );
};
