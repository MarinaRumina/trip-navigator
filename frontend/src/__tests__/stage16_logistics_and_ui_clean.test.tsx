/**
 * Тесты Этапа 16 (Frontend):
 * 1) Соблюдение правила No Redundant Prefix Characters With Icons (отсутствие `+ +` рядом с иконками).
 * 2) Статус `cancelled` («Отменено») в `BookingCardRow` и кнопка «Оставить новый, старый отметить как отмененный»
 *    в `BookingConflictResolutionModal`.
 * 3) Единая строка кнопок `Выбрать файл` + `Вставить скриншот` в `ScreenshotAttachmentBar`.
 * 4) Карточки сверки логистики `LogisticsReconciliationCard` (`Pre-Arrival`, `Intercity Gap`, `Slot Feasibility`).
 */
import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { BookingCardRow } from "../components/itinerary/BookingCardRow";
import { BookingConflictResolutionModal } from "../components/itinerary/BookingConflictResolutionModal";
import { LogisticsReconciliationCard } from "../components/itinerary/LogisticsReconciliationCard";
import { TripImportsAndMembersModal } from "../components/itinerary/TripImportsAndMembersModal";
import * as ticketsAndImportsApi from "../services/ticketsAndImportsApi";
import { BookingItem } from "../types/cityMode";
import { TripSettings } from "../types";

const BASE_TRIP: TripSettings = {
  id: 1,
  slug: "florence-test",
  name: "Флоренция",
  trip_mode: "city",
  map_provider: "google",
  base_city_name: "Firenze",
  base_lat: 43.7696,
  base_lng: 11.2558,
  timezone: "Europe/Rome",
  base_currency: "EUR",
  fx_rates: { EUR: 1 },
  start_date: "2027-05-01",
  end_date: "2027-05-03",
};

const CANCELLED_FLIGHT: BookingItem = {
  id: 21,
  booking_type: "flight",
  status: "cancelled",
  source: "manual",
  title: "OLD AZ 101",
  confirmation_code: "OLD123",
  provider_name: "ITA",
  address: null,
  lat: null,
  lng: null,
  start_datetime: "2027-05-01T09:00",
  end_datetime: "2027-05-01T11:30",
  price_amount: null,
  price_currency: "EUR",
  attachment_path: null,
  notes: null,
};

describe("Этап 16: универсальная сверка логистики, статус Отменено и чистый UI без двойных +", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(ticketsAndImportsApi, "fetchTripMembersList").mockResolvedValue([]);
  });

  it("отображает отмененную бронь с бейджем Отменено и не содержит двойных символов + рядом с иконками", () => {
    render(
      <BookingCardRow
        booking={CANCELLED_FLIGHT}
        onEdit={vi.fn()}
        onDelete={vi.fn().mockResolvedValue(undefined)}
      />
    );
    expect(screen.getByTestId("booking-cancelled-badge-21").textContent).toBe(
      "Отменено"
    );

    render(
      <TripImportsAndMembersModal
        isOpen={true}
        tripSlug="florence-test"
        trip={BASE_TRIP}
        mapProvider="google"
        bookings={[CANCELLED_FLIGHT]}
        bookingConflicts={[]}
        onClose={vi.fn()}
        onChangeMapProvider={vi.fn().mockResolvedValue(undefined)}
        onDataSynced={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />
    );

    const addManualBtn = screen.getByTestId("add-manual-booking-btn");
    expect(addManualBtn.textContent).toBe("Добавить бронь / переезд вручную");
    expect(addManualBtn.textContent?.startsWith("+")).toBe(false);
    expect(screen.getByTestId("voucher-pick-file-btn").textContent).toBe(
      "Выбрать файл"
    );
    expect(screen.getByTestId("voucher-paste-screenshot-btn").textContent).toBe(
      "Вставить скриншот"
    );
  });

  it("поддерживает кнопку «Оставить новый, старый отметить как отмененный» в BookingConflictResolutionModal", async () => {
    const onResolve = vi.fn().mockResolvedValue(undefined);
    render(
      <BookingConflictResolutionModal
        isOpen={true}
        existingCandidates={[{ ...CANCELLED_FLIGHT, status: "confirmed" }]}
        proposedBooking={{
          booking_type: "flight",
          title: "LH 254",
          start_datetime: "2027-05-02T11:00",
        }}
        changedFieldsSummary={["Дата: 2027-05-01 -> 2027-05-02"]}
        onClose={vi.fn()}
        onResolve={onResolve}
      />
    );

    fireEvent.click(screen.getByTestId("conflict-cancel-old-keep-new-btn"));
    await waitFor(() => {
      expect(onResolve).toHaveBeenCalledWith({
        keepExistingIds: [],
        removeExistingIds: [],
        cancelExistingIds: [21],
        includeNew: true,
      });
    });
  });

  it("рендерит Pre-Arrival, Intercity Gap Detector и Slot Feasibility в LogisticsReconciliationCard", async () => {
    const onSyncPreArrival = vi.fn().mockResolvedValue(undefined);
    const onCreateIntercityTransfer = vi.fn().mockResolvedValue(undefined);
    const onSkipCheckin = vi.fn().mockResolvedValue(undefined);

    render(
      <LogisticsReconciliationCard
        activeDayNumber={2}
        reconciliation={{
          pre_arrival: {
            has_issues: true,
            actual_arrival_date: "2027-05-02",
            actual_arrival_time: "13:00",
            arrival_booking_title: "LH 254",
            skipped_days: [{ day_number: 1, trip_date: "2027-05-01", walk_stops_count: 2 }],
            impossible_stops: [],
            impossible_bookings: [],
          },
          intercity_gaps: [
            {
              day_number: 2,
              trip_date: "2027-05-02",
              arrival_booking_id: 1,
              from_label: "Milano",
              to_label: "Firenze",
              distance_km: 250,
              arrival_time: "13:00",
              suggested_departure_time: "13:50",
              estimated_ride_min: 175,
              estimated_total_min: 225,
            },
          ],
          slot_feasibility: [
            {
              day_number: 2,
              trip_date: "2027-05-02",
              stop_id: 77,
              place_name: "Uffizi Gallery",
              slot_time: "17:00",
              eta_with_hotel: "17:30",
              eta_direct: "16:50",
              delay_with_hotel_min: 30,
              can_make_direct: true,
              has_hotel_checkin: true,
            },
          ],
        }}
        onSyncPreArrival={onSyncPreArrival}
        onCreateIntercityTransfer={onCreateIntercityTransfer}
        onSkipCheckinBeforeSlot={onSkipCheckin}
      />
    );

    fireEvent.click(screen.getByTestId("sync-pre-arrival-btn"));
    await waitFor(() => expect(onSyncPreArrival).toHaveBeenCalledTimes(1));

    fireEvent.click(screen.getByTestId("intercity-create-btn-2"));
    await waitFor(() =>
      expect(onCreateIntercityTransfer).toHaveBeenCalledWith({
        dayNumber: 2,
        transferKind: "high_speed_train",
        departureTime: "13:50",
      })
    );

    fireEvent.click(screen.getByTestId("skip-checkin-btn-2"));
    await waitFor(() => expect(onSkipCheckin).toHaveBeenCalledWith(2));
  });
});
