/**
 * Тесты Этапа 14 (Frontend):
 * 1) Дефолтная высота мобильной нижней панели маршрута `20%` (`h-[20vh]`) в `CityModeWorkspace`.
 * 2) Двухстрочные карточки активных броней без `truncate` (рейс с маршрутом `TLV -> NAP`, жилье с чекином/чекаутом, билет),
 *    полное редактирование (`PATCH`) и удаление (`DELETE`).
 * 3) Вставка скриншота через `paste`-событие в форме ваучера и в `ScheduleImportPanel`.
 */
import React from "react";
import { describe, it, expect, vi, beforeEach } from "vitest";
import { render, screen, fireEvent, waitFor } from "@testing-library/react";
import { CityModeWorkspace } from "../components/CityModeWorkspace";
import { TripImportsAndMembersModal } from "../components/itinerary/TripImportsAndMembersModal";
import { ScheduleImportPanel } from "../components/itinerary/ScheduleImportPanel";
import { AuthGateOverlay } from "../components/auth/AuthGateOverlay";
import * as cityModeApi from "../services/cityModeApi";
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
  end_date: "2026-12-14",
};

const SAMPLE_BOOKINGS: BookingItem[] = [
  {
    id: 1,
    booking_type: "flight",
    status: "confirmed",
    source: "manual",
    title: "W4 6924",
    origin_city: "Tel Aviv",
    origin_code: "TLV",
    destination_city: "Napoli",
    destination_code: "NAP",
    terminal: "T3",
    confirmation_code: "PNR123",
    provider_name: "Wizz Air",
    address: "Naples Airport",
    lat: 40.886,
    lng: 14.2908,
    start_datetime: "2026-12-12T13:15",
    end_datetime: "2026-12-12T14:35",
    price_amount: null,
    price_currency: "EUR",
    attachment_path: null,
    notes: null,
  },
  {
    id: 2,
    booking_type: "accommodation",
    status: "confirmed",
    source: "manual",
    title: "Длинное название исторических апартаментов в центре Неаполя без обрезки",
    confirmation_code: "HTL555",
    provider_name: "Booking.com",
    address: "Via Toledo 10",
    lat: 40.84,
    lng: 14.249,
    start_datetime: "2026-12-12T00:00",
    end_datetime: "2026-12-14T00:00",
    checkin_time: null,
    checkout_time: null,
    price_amount: 320,
    price_currency: "EUR",
    attachment_path: null,
    notes: null,
  },
  {
    id: 3,
    booking_type: "event_ticket",
    status: "confirmed",
    source: "manual",
    title: "Museo Cappella Sansevero",
    confirmation_code: "ORD99",
    provider_name: "Museo",
    address: "Via Francesco de Sanctis 19",
    lat: 40.8492,
    lng: 14.2548,
    start_datetime: "2026-12-13T10:00",
    end_datetime: null,
    quantity: 2,
    price_amount: 24,
    price_currency: "EUR",
    attachment_path: null,
    notes: null,
  },
];

describe("Этап 14: мобильная панель 20%, двухстрочные брони и вставка скриншотов", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("CityModeWorkspace открывает мобильную нижнюю панель по умолчанию на 20% (h-[20vh])", async () => {
    vi.spyOn(cityModeApi, "fetchCityTripDays").mockResolvedValue([
      {
        id: 1,
        day_number: 1,
        trip_date: "2026-12-12",
        title: "День 1",
        day_start_time: null,
        start_booking_id: null,
        end_booking_id: null,
        is_accommodation_change_day: false,
        stops_count: 0,
      },
    ]);
    vi.spyOn(cityModeApi, "fetchCityDayContext").mockResolvedValue({
      day: {
        id: 1,
        day_number: 1,
        trip_date: "2026-12-12",
        title: "День 1",
        day_start_time: null,
        start_booking_id: null,
        end_booking_id: null,
        is_accommodation_change_day: false,
      },
      weather_and_daylight: {
        date: "2026-12-12",
        base_lat: 40.8518,
        base_lng: 14.2681,
        sunrise_time: "07:15",
        sunset_time: "16:35",
        dusk_time: "17:05",
        hourly_strip: [],
        has_daytime_rain_risk: false,
      },
      stops: [],
      legs: [],
      active_options: [],
      muted_places: [],
      category_layers: {},
    });
    vi.spyOn(ticketsAndImportsApi, "fetchTripBookings").mockResolvedValue({
      items: [],
      conflicts: [],
    });

    const { container } = render(
      <CityModeWorkspace
        trip={BASE_TRIP}
        places={[]}
        locale="ru"
        activeUserName="Марина"
        onRefreshPlacesAndTrips={vi.fn().mockResolvedValue(undefined)}
        onPlaceUpdatedInList={vi.fn()}
        onNotify={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(container.querySelector(".h-\\[20vh\\]")).toBeTruthy();
    });
    expect(container.querySelector(".h-\\[50vh\\]")).toBeNull();
  });

  it("рендерит двухстрочные брони без truncate, редактирует и удаляет бронь", async () => {
    vi.spyOn(ticketsAndImportsApi, "fetchTripMembersList").mockResolvedValue([]);
    const patchSpy = vi
      .spyOn(ticketsAndImportsApi, "patchTripBooking")
      .mockResolvedValue({
        booking: {
          ...SAMPLE_BOOKINGS[1],
          checkin_time: "15:00",
          checkout_time: "10:00",
        },
        conflicts: [],
      });
    const deleteSpy = vi
      .spyOn(ticketsAndImportsApi, "deleteTripBooking")
      .mockResolvedValue({ status: "deleted", id: 1, conflicts: [] });

    const onDataSynced = vi.fn().mockResolvedValue(undefined);

    render(
      <TripImportsAndMembersModal
        isOpen={true}
        tripSlug="napoli-test"
        trip={BASE_TRIP}
        mapProvider="google"
        bookings={SAMPLE_BOOKINGS}
        bookingConflicts={[]}
        onClose={vi.fn()}
        onChangeMapProvider={vi.fn().mockResolvedValue(undefined)}
        onDataSynced={onDataSynced}
        onNotify={vi.fn()}
      />
    );

    // Рейс: маршрут TLV -> NAP и время 13:15 -> 14:35
    const flightRow = screen.getByTestId("booking-row-1");
    expect(flightRow.textContent).toContain("W4 6924");
    expect(flightRow.textContent).toContain("Tel Aviv (TLV)");
    expect(flightRow.textContent).toContain("Napoli (NAP)");
    expect(flightRow.textContent).toContain("13:15");
    expect(flightRow.textContent).toContain("14:35");
    expect(flightRow.textContent).toContain("PNR123");
    expect(flightRow.querySelector(".truncate")).toBeNull();

    // Жилье: полное название без truncate и кнопка "+ Добавить время чекина/чекаута"
    const hotelRow = screen.getByTestId("booking-row-2");
    expect(hotelRow.textContent).toContain(
      "Длинное название исторических апартаментов в центре Неаполя без обрезки"
    );
    expect(hotelRow.querySelector(".truncate")).toBeNull();

    // Клик на "+ Добавить время чекина/чекаута" открывает форму редактирования
    fireEvent.click(screen.getByTestId("booking-add-checkin-btn-2"));
    expect(screen.getByTestId("booking-edit-modal")).toBeTruthy();

    fireEvent.change(screen.getByTestId("edit-booking-checkin-input"), {
      target: { value: "15:00" },
    });
    fireEvent.change(screen.getByTestId("edit-booking-checkout-input"), {
      target: { value: "10:00" },
    });
    fireEvent.click(screen.getByTestId("edit-booking-save-btn"));

    await waitFor(() => {
      expect(patchSpy).toHaveBeenCalledWith(
        "napoli-test",
        2,
        expect.objectContaining({
          checkin_time: "15:00",
          checkout_time: "10:00",
        })
      );
    });

    // Удаление брони с инлайн-подтверждением
    fireEvent.click(screen.getByTestId("booking-delete-btn-1"));
    fireEvent.click(screen.getByTestId("booking-confirm-delete-1"));
    await waitFor(() => {
      expect(deleteSpy).toHaveBeenCalledWith("napoli-test", 1);
    });
  });

  it("поддерживает вставку скриншота через paste в форме ваучера и в ScheduleImportPanel", async () => {
    vi.spyOn(ticketsAndImportsApi, "fetchTripMembersList").mockResolvedValue([]);
    const importVoucherSpy = vi
      .spyOn(ticketsAndImportsApi, "importTripBookingDocument")
      .mockResolvedValue({
        booking: SAMPLE_BOOKINGS[2],
        deduplicated: false,
        ticket_ingested: true,
        ticket_id: 10,
        conflicts: [],
      });
    const previewScheduleSpy = vi
      .spyOn(ticketsAndImportsApi, "previewTripScheduleImport")
      .mockResolvedValue({
        source_label: "image:pasted.png",
        total_items_count: 1,
        matched_existing_count: 0,
        new_places_to_create_count: 1,
        optional_pool_count: 0,
        booking_overrides_count: 0,
        booking_overrides: [],
        days_preview: [],
        items: [],
      });

    const screenshotFile = new File(["fake-png"], "voucher_snap.png", {
      type: "image/png",
    });
    const clipboardDataMock = {
      items: [
        {
          kind: "file",
          type: "image/png",
          getAsFile: () => screenshotFile,
        },
      ],
      files: [screenshotFile],
    };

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

    // 1. Вставка скриншота в форму ваучера
    const voucherDropzone = screen.getByTestId("voucher-import-dropzone");
    fireEvent.paste(voucherDropzone, { clipboardData: clipboardDataMock });

    await waitFor(() => {
      expect(screen.getByTestId("voucher-preview-chip")).toBeTruthy();
    });
    expect(screen.getByTestId("voucher-preview-chip").textContent).toContain(
      "voucher_snap.png"
    );

    fireEvent.click(screen.getByTestId("voucher-import-submit-btn"));
    await waitFor(() => {
      expect(importVoucherSpy).toHaveBeenCalledWith(
        "napoli-test",
        expect.objectContaining({
          file: expect.any(File),
        })
      );
    });

    // 2. Вставка скриншота в ScheduleImportPanel
    const schedulePanel = screen.getByTestId("schedule-import-panel");
    fireEvent.paste(schedulePanel, { clipboardData: clipboardDataMock });

    await waitFor(() => {
      expect(screen.getByTestId("schedule-preview-chip")).toBeTruthy();
    });

    fireEvent.click(screen.getByTestId("schedule-preview-btn"));
    await waitFor(() => {
      expect(previewScheduleSpy).toHaveBeenCalledWith(
        "napoli-test",
        expect.objectContaining({
          file: expect.any(File),
        })
      );
    });
  });

  it("обновляет список броней сразу после импорта ваучера и вызывает onRefreshSession в AuthGateOverlay", async () => {
    vi.spyOn(ticketsAndImportsApi, "fetchTripMembersList").mockResolvedValue([]);
    vi.spyOn(ticketsAndImportsApi, "importTripBookingDocument").mockResolvedValue({
      booking: SAMPLE_BOOKINGS[0],
      deduplicated: false,
      dates_extended: true,
      ticket_ingested: false,
      conflicts: [],
    });

    const onRefreshSession = vi.fn().mockResolvedValue(undefined);
    render(
      <AuthGateOverlay
        isCheckingSession={false}
        onGoogleSignIn={vi.fn()}
        onRefreshSession={onRefreshSession}
      />
    );
    fireEvent(window, new Event("focus"));
    expect(onRefreshSession).toHaveBeenCalledTimes(1);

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

    const textarea = screen.getByTestId("voucher-raw-text-input");
    fireEvent.change(textarea, { target: { value: "Flight W4 6924 TLV -> NAP" } });
    fireEvent.click(screen.getByTestId("voucher-import-submit-btn"));

    await waitFor(() => {
      expect(screen.getByTestId("booking-row-1")).toBeTruthy();
    });
    expect(screen.getByTestId("imports-inline-feedback-block").textContent).toContain(
      "даты поездки автоматически расширены"
    );
  });
});
