/**
 * Тесты Этапа 15 (Frontend):
 * 1) Интерактивное разрешение совпадений при импорте (`BookingConflictResolutionModal`:
 *    «Заменить старую запись новой», «Оставить выбранные», «Оставить все»).
 * 2) Модалка сдвига дат поездки (`TripDatesShiftModal` -> `PATCH /dates`) со сводкой возвращённых точек
 *    и удалением устаревшей брони.
 * 3) Ручное добавление планируемого переезда (`+ Добавить бронь / переезд вручную`, статус `draft`).
 */
import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { TripImportsAndMembersModal } from "../components/itinerary/TripImportsAndMembersModal";
import * as ticketsAndImportsApi from "../services/ticketsAndImportsApi";
import { BookingItem } from "../types/cityMode";
import { TripSettings } from "../types";

const BASE_TRIP: TripSettings = {
  id: 1,
  slug: "napoli-test",
  name: "Неаполь 2026",
  trip_mode: "city",
  map_provider: "google",
  base_city_name: "Napoli",
  base_lat: 40.8518,
  base_lng: 14.2681,
  timezone: "Europe/Rome",
  base_currency: "EUR",
  fx_rates: { EUR: 1 },
  start_date: "2026-12-12",
  end_date: "2026-12-16",
};

const EXISTING_TICKET: BookingItem = {
  id: 11,
  booking_type: "event_ticket",
  status: "confirmed",
  source: "manual",
  title: "Museo Cappella Sansevero",
  confirmation_code: "SAN-100",
  provider_name: "Museo",
  address: null,
  lat: 40.8492,
  lng: 14.2548,
  start_datetime: "2026-12-13T10:00",
  end_datetime: null,
  price_amount: 24,
  price_currency: "EUR",
  attachment_path: null,
  notes: null,
};

describe("Этап 15: разрешение совпадений броней, сдвиг дат и ручной переезд", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(ticketsAndImportsApi, "fetchTripMembersList").mockResolvedValue([]);
  });

  it("открывает BookingConflictResolutionModal при resolution_required=true и вызывает resolveTripBookingImport", async () => {
    vi.spyOn(ticketsAndImportsApi, "importTripBookingDocument").mockResolvedValue({
      resolution_required: true,
      deduplicated: false,
      proposed_booking: {
        booking_type: "event_ticket",
        title: "Museo Cappella Sansevero",
        confirmation_code: "SAN-100",
        start_datetime: "2026-12-13T17:00",
      },
      existing_candidates: [EXISTING_TICKET],
      changed_fields_summary: ["Начало: 2026-12-13T10:00 -> 2026-12-13T17:00"],
      conflicts: [],
    });

    const resolveSpy = vi
      .spyOn(ticketsAndImportsApi, "resolveTripBookingImport")
      .mockResolvedValue({
        status: "resolved",
        booking: { ...EXISTING_TICKET, id: 12, start_datetime: "2026-12-13T17:00" },
        items: [{ ...EXISTING_TICKET, id: 12, start_datetime: "2026-12-13T17:00" }],
        conflicts: [],
      });

    render(
      <TripImportsAndMembersModal
        isOpen={true}
        tripSlug="napoli-test"
        trip={BASE_TRIP}
        mapProvider="google"
        bookings={[EXISTING_TICKET]}
        bookingConflicts={[]}
        onClose={vi.fn()}
        onChangeMapProvider={vi.fn().mockResolvedValue(undefined)}
        onDataSynced={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />
    );

    fireEvent.change(screen.getByTestId("voucher-raw-text-input"), {
      target: { value: "Sansevero SAN-100 17:00" },
    });
    fireEvent.click(screen.getByTestId("voucher-import-submit-btn"));

    await waitFor(() => {
      expect(
        screen.getByTestId("booking-conflict-resolution-modal")
      ).toBeTruthy();
    });
    expect(
      screen.getByTestId("booking-conflict-resolution-modal").textContent
    ).toContain("10:00 -> 2026-12-13T17:00");

    fireEvent.click(screen.getByTestId("conflict-replace-btn"));
    await waitFor(() => {
      expect(resolveSpy).toHaveBeenCalledWith(
        "napoli-test",
        expect.objectContaining({
          keep_existing_ids: [],
          remove_existing_ids: [11],
          include_new: true,
        })
      );
    });
  });

  it("сдвигает даты поездки через TripDatesShiftModal и показывает возвращенные точки и устаревшие брони", async () => {
    const shiftSpy = vi
      .spyOn(ticketsAndImportsApi, "shiftTripDates")
      .mockResolvedValue({
        start_date: "2026-12-13",
        end_date: "2026-12-17",
        days_count: 5,
        cancelled_dates: ["2026-12-12"],
        returned_to_pool_count: 2,
        returned_place_names: ["Кафе у вокзала", "Площадь Данте"],
        outdated_bookings: [
          {
            id: 99,
            booking_type: "flight",
            title: "Старый рейс 12.12",
            start_datetime: "2026-12-12T08:00",
            end_datetime: null,
          },
        ],
      });
    const deleteSpy = vi
      .spyOn(ticketsAndImportsApi, "deleteTripBooking")
      .mockResolvedValue({ status: "deleted", id: 99, conflicts: [] });

    render(
      <TripImportsAndMembersModal
        isOpen={true}
        tripSlug="napoli-test"
        trip={BASE_TRIP}
        mapProvider="google"
        bookings={[]}
        bookingConflicts={[]}
        onClose={vi.fn()}
        onChangeMapProvider={vi.fn().mockResolvedValue(undefined)}
        onDataSynced={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />
    );

    fireEvent.click(screen.getByTestId("open-trip-dates-shift-btn"));
    expect(screen.getByTestId("trip-dates-shift-modal")).toBeTruthy();

    fireEvent.change(screen.getByTestId("shift-start-date-input"), {
      target: { value: "2026-12-13" },
    });
    fireEvent.change(screen.getByTestId("shift-end-date-input"), {
      target: { value: "2026-12-17" },
    });
    fireEvent.click(screen.getByTestId("shift-dates-submit-btn"));

    await waitFor(() => {
      expect(shiftSpy).toHaveBeenCalledWith(
        "napoli-test",
        "2026-12-13",
        "2026-12-17"
      );
    });
    const summary = screen.getByTestId("shift-dates-result-summary");
    expect(summary.textContent).toContain("возвращено точек: 2");
    expect(summary.textContent).toContain("Старый рейс 12.12");

    fireEvent.click(screen.getByTestId("delete-outdated-booking-99"));
    await waitFor(() => {
      expect(deleteSpy).toHaveBeenCalledWith("napoli-test", 99);
    });
  });

  it("добавляет планируемый переезд вручную через + Добавить бронь / переезд вручную", async () => {
    const createSpy = vi
      .spyOn(ticketsAndImportsApi, "createTripBookingManual")
      .mockResolvedValue({
        booking: {
          ...EXISTING_TICKET,
          id: 50,
          booking_type: "train",
          status: "draft",
          title: "Поезд Рим -> Неаполь",
          start_datetime: "2026-12-12T14:30",
        },
        deduplicated: false,
        conflicts: [],
      });

    render(
      <TripImportsAndMembersModal
        isOpen={true}
        tripSlug="napoli-test"
        trip={BASE_TRIP}
        mapProvider="google"
        bookings={[]}
        bookingConflicts={[]}
        onClose={vi.fn()}
        onChangeMapProvider={vi.fn().mockResolvedValue(undefined)}
        onDataSynced={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />
    );

    fireEvent.click(screen.getByTestId("add-manual-booking-btn"));
    expect(screen.getByTestId("booking-edit-modal")).toBeTruthy();

    fireEvent.change(screen.getByTestId("edit-booking-title-input"), {
      target: { value: "Поезд Рим -> Неаполь" },
    });
    fireEvent.change(screen.getByTestId("edit-booking-start-input"), {
      target: { value: "2026-12-12T14:30" },
    });
    fireEvent.click(screen.getByTestId("edit-booking-save-btn"));

    await waitFor(() => {
      expect(createSpy).toHaveBeenCalledWith(
        "napoli-test",
        expect.objectContaining({
          booking_type: "train",
          status: "draft",
          title: "Поезд Рим -> Неаполь",
        })
      );
    });
  });
});
