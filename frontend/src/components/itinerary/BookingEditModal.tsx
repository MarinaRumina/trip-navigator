/**
 * Модальное окно полного редактирования брони или входного билета (`BookingEditModal`).
 * Позволяет изменять тип, статус, маршрут (`origin/destination`), даты и время (`checkin_time`, `checkout_time`),
 * терминал, пункты проката авто, адрес, стоимость и заметки с синхронизацией в БД.
 */
import React, { useEffect, useRef, useState } from "react";
import { Loader2, Save, X } from "lucide-react";
import { BookingItem } from "../../types/cityMode";

export interface BookingEditModalProps {
  booking: BookingItem | null;
  isCreateOpen?: boolean;
  defaultDate?: string;
  initialFocusField?: "checkin_time" | null;
  isSaving?: boolean;
  onClose: () => void;
  onSave: (bookingId: number | null, payload: Record<string, unknown>) => Promise<void>;
}

/**
 * Рендерит форму создания или редактирования всех полей брони `BookingItem` (включая планируемые переезды без билета).
 */
export const BookingEditModal: React.FC<BookingEditModalProps> = ({
  booking,
  isCreateOpen = false,
  defaultDate = "",
  initialFocusField = null,
  isSaving = false,
  onClose,
  onSave,
}) => {
  const [bookingType, setBookingType] = useState<BookingItem["booking_type"]>("train");
  const [status, setStatus] = useState<BookingItem["status"]>("confirmed");
  const [title, setTitle] = useState("");
  const [providerName, setProviderName] = useState("");
  const [confirmationCode, setConfirmationCode] = useState("");
  const [originCity, setOriginCity] = useState("");
  const [originCode, setOriginCode] = useState("");
  const [destinationCity, setDestinationCity] = useState("");
  const [destinationCode, setDestinationCode] = useState("");
  const [terminal, setTerminal] = useState("");
  const [startDatetime, setStartDatetime] = useState("");
  const [endDatetime, setEndDatetime] = useState("");
  const [checkinTime, setCheckinTime] = useState("");
  const [checkoutTime, setCheckoutTime] = useState("");
  const [pickupLocation, setPickupLocation] = useState("");
  const [dropoffLocation, setDropoffLocation] = useState("");
  const [address, setAddress] = useState("");
  const [priceAmount, setPriceAmount] = useState("");
  const [priceCurrency, setPriceCurrency] = useState("EUR");
  const [notes, setNotes] = useState("");

  const checkinInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!booking && !isCreateOpen) return;
    if (!booking && isCreateOpen) {
      setBookingType("train");
      setStatus("draft");
      setTitle("");
      setProviderName("");
      setConfirmationCode("");
      setOriginCity("");
      setOriginCode("");
      setDestinationCity("");
      setDestinationCode("");
      setTerminal("");
      setStartDatetime(defaultDate ? `${defaultDate}T12:00` : "");
      setEndDatetime(defaultDate ? `${defaultDate}T14:00` : "");
      setCheckinTime("");
      setCheckoutTime("");
      setPickupLocation("");
      setDropoffLocation("");
      setAddress("");
      setPriceAmount("");
      setPriceCurrency("EUR");
      setNotes("");
      return;
    }
    if (!booking) return;
    setBookingType(booking.booking_type);
    setStatus(booking.status);
    setTitle(booking.title || "");
    setProviderName(booking.provider_name || "");
    setConfirmationCode(booking.confirmation_code || "");
    setOriginCity(booking.origin_city || "");
    setOriginCode(booking.origin_code || "");
    setDestinationCity(booking.destination_city || "");
    setDestinationCode(booking.destination_code || "");
    setTerminal(booking.terminal || "");
    setStartDatetime(booking.start_datetime || "");
    setEndDatetime(booking.end_datetime || "");
    setCheckinTime(booking.checkin_time || "");
    setCheckoutTime(booking.checkout_time || "");
    setPickupLocation(booking.pickup_location || "");
    setDropoffLocation(booking.dropoff_location || "");
    setAddress(booking.address || "");
    setPriceAmount(booking.price_amount != null ? String(booking.price_amount) : "");
    setPriceCurrency(booking.price_currency || "EUR");
    setNotes(booking.notes || "");

    if (initialFocusField === "checkin_time") {
      setTimeout(() => checkinInputRef.current?.focus(), 40);
    }
  }, [booking, isCreateOpen, defaultDate, initialFocusField]);

  if (!booking && !isCreateOpen) return null;

  const isTransit =
    bookingType === "flight" || bookingType === "train" || bookingType === "ferry";

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!title.trim() || !startDatetime.trim()) return;

    const payload: Record<string, unknown> = {
      booking_type: bookingType,
      status,
      title: title.trim(),
      provider_name: providerName.trim() || null,
      confirmation_code: confirmationCode.trim() || null,
      origin_city: originCity.trim() || null,
      origin_code: originCode.trim().toUpperCase() || null,
      destination_city: destinationCity.trim() || null,
      destination_code: destinationCode.trim().toUpperCase() || null,
      terminal: terminal.trim() || null,
      start_datetime: startDatetime.trim(),
      end_datetime: endDatetime.trim() || null,
      checkin_time: checkinTime.trim() || null,
      checkout_time: checkoutTime.trim() || null,
      pickup_location: pickupLocation.trim() || null,
      dropoff_location: dropoffLocation.trim() || null,
      address: address.trim() || null,
      price_amount: priceAmount.trim() ? Number(priceAmount) : null,
      price_currency: priceCurrency.trim().toUpperCase() || "EUR",
      notes: notes.trim() || null,
    };

    await onSave(booking ? booking.id : null, payload);
  };

  return (
    <div
      data-testid="booking-edit-modal"
      className="fixed inset-0 z-[1300] bg-background/80 backdrop-blur-sm flex items-center justify-center p-3"
    >
      <form
        onSubmit={(e) => void handleSubmit(e)}
        className="w-full max-w-lg max-h-[88vh] overflow-y-auto rounded-2xl bg-card border border-border shadow-2xl p-4 space-y-3 text-xs"
      >
        <div className="flex items-center justify-between border-b border-border pb-2">
          <h3 className="text-sm font-bold text-foreground">
            {booking ? "Редактировать бронь" : "Добавить бронь / переезд вручную"}
          </h3>
          <button
            type="button"
            aria-label="Закрыть редактирование брони"
            onClick={onClose}
            className="p-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-1">
            <span className="text-muted-foreground font-semibold block">Тип</span>
            <select
              value={bookingType}
              onChange={(e) =>
                setBookingType(e.target.value as BookingItem["booking_type"])
              }
              className="w-full bg-surface text-foreground border border-border rounded-lg px-2 py-1.5"
            >
              <option value="accommodation">Жилье</option>
              <option value="flight">Перелет</option>
              <option value="train">Поезд / Автобус</option>
              <option value="ferry">Паром</option>
              <option value="event_ticket">Входной билет</option>
              <option value="car_rental">Аренда авто</option>
              <option value="other">Другое</option>
            </select>
          </label>
          <label className="space-y-1">
            <span className="text-muted-foreground font-semibold block">Статус</span>
            <select
              data-testid="edit-booking-status-select"
              value={status}
              onChange={(e) =>
                setStatus(e.target.value as BookingItem["status"])
              }
              className="w-full bg-surface text-foreground border border-border rounded-lg px-2 py-1.5"
            >
              <option value="confirmed">Подтверждена</option>
              <option value="draft">Планируемый переезд без билета (черновик)</option>
              <option value="cancelled">Отменена</option>
            </select>
          </label>
        </div>

        <label className="space-y-1 block">
          <span className="text-muted-foreground font-semibold block">Название / номер рейса</span>
          <input
            type="text"
            required
            data-testid="edit-booking-title-input"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
          />
        </label>

        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-1">
            <span className="text-muted-foreground font-semibold block">Провайдер / перевозчик</span>
            <input
              type="text"
              value={providerName}
              onChange={(e) => setProviderName(e.target.value)}
              className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
            />
          </label>
          <label className="space-y-1">
            <span className="text-muted-foreground font-semibold block">Код брони (PNR)</span>
            <input
              type="text"
              data-testid="edit-booking-code-input"
              value={confirmationCode}
              onChange={(e) => setConfirmationCode(e.target.value)}
              className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
            />
          </label>
        </div>

        {isTransit && (
          <div className="grid grid-cols-2 gap-2 p-2.5 rounded-xl bg-surface border border-border">
            <label className="space-y-1">
              <span className="text-muted-foreground font-semibold block">Город отправления</span>
              <input
                type="text"
                value={originCity}
                onChange={(e) => setOriginCity(e.target.value)}
                className="w-full bg-card text-foreground border border-border rounded-lg px-2 py-1"
              />
            </label>
            <label className="space-y-1">
              <span className="text-muted-foreground font-semibold block">Код (IATA / ст.)</span>
              <input
                type="text"
                value={originCode}
                onChange={(e) => setOriginCode(e.target.value)}
                className="w-full bg-card text-foreground border border-border rounded-lg px-2 py-1"
              />
            </label>
            <label className="space-y-1">
              <span className="text-muted-foreground font-semibold block">Город прибытия</span>
              <input
                type="text"
                value={destinationCity}
                onChange={(e) => setDestinationCity(e.target.value)}
                className="w-full bg-card text-foreground border border-border rounded-lg px-2 py-1"
              />
            </label>
            <label className="space-y-1">
              <span className="text-muted-foreground font-semibold block">Код прибытия</span>
              <input
                type="text"
                value={destinationCode}
                onChange={(e) => setDestinationCode(e.target.value)}
                className="w-full bg-card text-foreground border border-border rounded-lg px-2 py-1"
              />
            </label>
            <label className="space-y-1 col-span-2">
              <span className="text-muted-foreground font-semibold block">Терминал</span>
              <input
                type="text"
                value={terminal}
                onChange={(e) => setTerminal(e.target.value)}
                className="w-full bg-card text-foreground border border-border rounded-lg px-2 py-1"
              />
            </label>
          </div>
        )}

        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-1">
            <span className="text-muted-foreground font-semibold block">Начало (YYYY-MM-DDTHH:MM)</span>
            <input
              type="text"
              required
              data-testid="edit-booking-start-input"
              value={startDatetime}
              onChange={(e) => setStartDatetime(e.target.value)}
              className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
            />
          </label>
          <label className="space-y-1">
            <span className="text-muted-foreground font-semibold block">Окончание (YYYY-MM-DDTHH:MM)</span>
            <input
              type="text"
              data-testid="edit-booking-end-input"
              value={endDatetime}
              onChange={(e) => setEndDatetime(e.target.value)}
              className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
            />
          </label>
        </div>

        {bookingType === "accommodation" && (
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="text-muted-foreground font-semibold block">Время чекина (HH:MM)</span>
              <input
                ref={checkinInputRef}
                type="text"
                data-testid="edit-booking-checkin-input"
                placeholder="15:00"
                value={checkinTime}
                onChange={(e) => setCheckinTime(e.target.value)}
                className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
              />
            </label>
            <label className="space-y-1">
              <span className="text-muted-foreground font-semibold block">Время чекаута (HH:MM)</span>
              <input
                type="text"
                data-testid="edit-booking-checkout-input"
                placeholder="10:00"
                value={checkoutTime}
                onChange={(e) => setCheckoutTime(e.target.value)}
                className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
              />
            </label>
          </div>
        )}

        {bookingType === "car_rental" && (
          <div className="grid grid-cols-2 gap-2">
            <label className="space-y-1">
              <span className="text-muted-foreground font-semibold block">Пункт получения</span>
              <input
                type="text"
                value={pickupLocation}
                onChange={(e) => setPickupLocation(e.target.value)}
                className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
              />
            </label>
            <label className="space-y-1">
              <span className="text-muted-foreground font-semibold block">Пункт возврата</span>
              <input
                type="text"
                value={dropoffLocation}
                onChange={(e) => setDropoffLocation(e.target.value)}
                className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
              />
            </label>
          </div>
        )}

        <label className="space-y-1 block">
          <span className="text-muted-foreground font-semibold block">Адрес / локация</span>
          <input
            type="text"
            value={address}
            onChange={(e) => setAddress(e.target.value)}
            className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
          />
        </label>

        <div className="grid grid-cols-2 gap-2">
          <label className="space-y-1">
            <span className="text-muted-foreground font-semibold block">Стоимость</span>
            <input
              type="number"
              step="0.01"
              min="0"
              value={priceAmount}
              onChange={(e) => setPriceAmount(e.target.value)}
              className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
            />
          </label>
          <label className="space-y-1">
            <span className="text-muted-foreground font-semibold block">Валюта</span>
            <input
              type="text"
              value={priceCurrency}
              onChange={(e) => setPriceCurrency(e.target.value)}
              className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5"
            />
          </label>
        </div>

        <label className="space-y-1 block">
          <span className="text-muted-foreground font-semibold block">Заметки / правила входа</span>
          <textarea
            rows={2}
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
            className="w-full bg-surface text-foreground border border-border rounded-lg p-2"
          />
        </label>

        <div className="flex items-center justify-end gap-2 pt-2 border-t border-border">
          <button
            type="button"
            disabled={isSaving}
            onClick={onClose}
            className="px-3 py-1.5 rounded-xl bg-surface hover:bg-muted text-foreground border border-border font-semibold"
          >
            Отмена
          </button>
          <button
            type="submit"
            data-testid="edit-booking-save-btn"
            disabled={isSaving}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-primary text-primary-foreground font-bold disabled:opacity-50"
          >
            {isSaving ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin" />
            ) : (
              <Save className="w-3.5 h-3.5" />
            )}
            <span>Сохранить</span>
          </button>
        </div>
      </form>
    </div>
  );
};
