/**
 * Компонентные и интеграционные тесты Этапа 9 во фронтенде:
 * 1. Зажим позиции поповера `DayHotelQuickPopover` внутри `window.innerWidth` через `createPortal(..., document.body)`
 *    без обрезки у левого края (`left >= 12px`) и правого края (включая RTL-режим иврита);
 * 2. Каскад разрешения клика по нативному POI на карте: при `HTTP 502 / 403` серверного ключа срабатывает
 *    браузерный SDK / OSM-фоллбэк, карточка заполняется данными объекта, а красный баннер серверной ошибки НЕ показывается;
 * 3. Двухшаговый UX `ScheduleImportPanel` (`Preview -> Apply`) с показом приоритетов купленных билетов,
 *    а также рендер пометки о переносе по брони в `CityDayTimelineTab` с кнопками `[Скрыть пометку]` и `[Добавить повторное посещение в День N]`.
 */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CityDayTimelineTab } from "../components/itinerary/CityDayTimelineTab";
import {
  DayHotelQuickPopover,
  computeClampedPopoverPosition,
} from "../components/itinerary/DayHotelQuickPopover";
import { ScheduleImportPanel } from "../components/itinerary/ScheduleImportPanel";
import { MapQuickAddPlaceCard } from "../components/map/MapQuickAddPlaceCard";
import * as importsApi from "../services/ticketsAndImportsApi";
import { BookingItem, CityTripDaySummary } from "../types/cityMode";

afterEach(() => {
  vi.restoreAllMocks();
});

describe("Этап 9 — Портальный поповер Отель без обрезки, OSM-фоллбэк POI и импорт расписания Preview -> Apply", () => {
  it("зажимает координату left поповера DayHotelQuickPopover строго внутри window.innerWidth (>= 12px) в LTR и RTL и рендерит через portal в document.body", () => {
    // 1. Чистая математика зажима у левого края, правого края и узкого мобильного экрана
    const clampedLeftEdge = computeClampedPopoverPosition({
      triggerRect: { top: 10, bottom: 42, left: 2, right: 90 },
      viewportWidth: 1280,
      isRtl: false,
      preferredWidth: 320,
    });
    expect(clampedLeftEdge.left).toBe(12);
    expect(clampedLeftEdge.width).toBe(320);

    // В RTL при кнопке у левого края (right = 90) раньше end-0 давал left = 90 - 320 = -230px (обрезка слева!).
    // Теперь координата зажата строго до +12px:
    const clampedRtlNearLeft = computeClampedPopoverPosition({
      triggerRect: { top: 10, bottom: 42, left: 8, right: 90 },
      viewportWidth: 1280,
      isRtl: true,
      preferredWidth: 320,
    });
    expect(clampedRtlNearLeft.left).toBe(12);

    // На узком смартфоне (340px) ширина адаптируется под (340 - 24 = 316px) и не выходит за правую границу
    const clampedNarrowMobile = computeClampedPopoverPosition({
      triggerRect: { top: 10, bottom: 42, left: 220, right: 332 },
      viewportWidth: 340,
      isRtl: false,
      preferredWidth: 320,
    });
    expect(clampedNarrowMobile.width).toBe(316);
    expect(clampedNarrowMobile.left).toBe(12);
    expect(clampedNarrowMobile.left + clampedNarrowMobile.width).toBeLessThanOrEqual(
      340 - 12
    );

    // 2. Проверка реального DOM-портала с fixed-позиционированием без обрезки родительским overflow-hidden
    Object.defineProperty(window, "innerWidth", {
      configurable: true,
      writable: true,
      value: 1024,
    });

    const activeDay: CityTripDaySummary = {
      id: 1,
      day_number: 1,
      trip_date: "2027-06-15",
      title: "День 1",
      day_start_time: null,
      start_booking_id: 10,
      end_booking_id: 10,
      is_accommodation_change_day: false,
      stops_count: 0,
    };
    const hotelBooking: BookingItem = {
      id: 10,
      booking_type: "accommodation",
      status: "confirmed",
      source: "gmail",
      title: "Grand Harbor Residence",
      confirmation_code: "STAY-771",
      provider_name: "Booking.com",
      address: "Harbor Ave 12",
      lat: 41.15,
      lng: -8.61,
      start_datetime: "2027-06-14T15:00",
      end_datetime: "2027-06-18T11:00",
      price_amount: 400,
      price_currency: "EUR",
      attachment_path: null,
      notes: null,
    };

    const { container } = render(
      <div style={{ overflow: "hidden", width: "120px" }}>
        <DayHotelQuickPopover
          activeDay={activeDay}
          bookings={[hotelBooking]}
          places={[]}
          onFocusHotelOnMapAndDetails={vi.fn()}
          onAddHotelToCurrentDay={vi.fn().mockResolvedValue(undefined)}
        />
      </div>
    );

    const triggerBtn = screen.getByTestId("day-active-hotel-btn");
    fireEvent.click(triggerBtn);

    const popover = screen.getByTestId("day-active-hotel-popover");
    // Поповер смонтирован в document.body через Portal, а не внутри узкого overflow-hidden контейнера!
    expect(container.contains(popover)).toBe(false);
    expect(document.body.contains(popover)).toBe(true);
    expect(popover.style.position).toBe("fixed");
    const leftPx = parseInt(popover.style.left, 10);
    expect(leftPx).toBeGreaterThanOrEqual(12);
  });

  it("отображает карточку POI с данными из OSM / браузерного SDK без красного баннера ошибки при отказе серверного ключа", () => {
    render(
      <MapQuickAddPlaceCard
        selection={{
          mode: "native_poi",
          googlePlaceId: "ChIJ_RESTRICTED_403",
          lat: 48.2045,
          lng: 16.3688,
          isLoading: false,
          details: {
            google_place_id: "ChIJ_RESTRICTED_403",
            name: "Cafe Central Historic",
            address: "Herrengasse 14",
            lat: 48.2045,
            lng: 16.3688,
            official_website: "https://cafecentral.example",
            types: ["amenity:cafe"],
            suggested_category: "food_snack",
            data_source: "openstreetmap",
            existing_place_id: null,
          },
          // Даже если остаточная строка ошибки передана — при наличии details баннер ошибки НЕ рендерится!
          errorMessage: "HTTP 403 Forbidden on server key",
        }}
        activeDayNumber={1}
        activeDayDate="2027-05-10"
        allDayNumbers={[1, 2]}
        onAddExistingPlaceToDay={vi.fn()}
        onOpenExistingPlaceDetails={vi.fn()}
        onCreatePlaceFromMap={vi.fn().mockResolvedValue(undefined)}
        onClose={vi.fn()}
      />
    );

    expect(screen.getByTestId("native-poi-resolved-title")).toHaveTextContent(
      "Cafe Central Historic"
    );
    expect(screen.getByTestId("native-poi-osm-source-badge")).toHaveTextContent(
      "OpenStreetMap"
    );
    expect(screen.queryByTestId("native-poi-error-banner")).toBeNull();
  });

  it("выполняет двухшаговый поток Разобрать расписание -> Применить к маршруту и отображает пометку о приоритете купленного билета в Дне N", async () => {
    const previewSpy = vi
      .spyOn(importsApi, "previewTripScheduleImport")
      .mockResolvedValue({
        source_label: "google_docs",
        total_items_count: 2,
        matched_existing_count: 1,
        new_places_to_create_count: 1,
        optional_pool_count: 0,
        booking_overrides_count: 1,
        booking_overrides: [
          {
            id: "sched-ovr-1",
            kind: "day_conflict",
            place_id: 42,
            place_name: "Cappella Antica",
            doc_day_number: 1,
            locked_day_number: 3,
            locked_date: "2027-09-12",
            locked_slot_time: "17:30",
            message:
              "По загруженному расписанию здесь планировалось: «Cappella Antica», но по подтвержденной брони/билету визит закреплен за Днем 3 (2027-09-12 в 17:30)",
          },
        ],
        days_preview: [
          {
            day_number: 1,
            trip_date: "2027-09-10",
            items_count: 1,
            existing_matched_count: 0,
            new_places_count: 1,
            items: [
              {
                order: 0,
                name: "Центральный гастрорынок",
                display_title: "Центральный гастрорынок",
                local_name: "Mercat Central",
                matched_place_id: null,
                is_new_place: true,
                doc_day_number: 1,
                target_day_number: 1,
                requested_time: "13:00",
                fixed_time_slot: "13:00",
                is_locked_by_booking: false,
                override_kind: null,
                override_message: null,
                is_optional: false,
                category: "food_meal",
                notes: null,
              },
            ],
            notices: [],
          },
        ],
        items: [
          {
            order: 0,
            name: "Центральный гастрорынок",
            display_title: "Центральный гастрорынок",
            local_name: "Mercat Central",
            matched_place_id: null,
            is_new_place: true,
            doc_day_number: 1,
            target_day_number: 1,
            requested_time: "13:00",
            fixed_time_slot: "13:00",
            is_locked_by_booking: false,
            override_kind: null,
            override_message: null,
            is_optional: false,
            category: "food_meal",
            notes: null,
          },
        ],
      });

    const applySpy = vi
      .spyOn(importsApi, "applyTripScheduleImport")
      .mockResolvedValue({
        apply_mode: "append",
        assigned_stops_count: 2,
        created_places_count: 1,
        matched_places_count: 1,
        days_updated: [1, 3],
        booking_overrides_applied: 1,
        context: null,
      });

    const onAppliedSpy = vi.fn().mockResolvedValue(undefined);

    render(
      <ScheduleImportPanel
        tripSlug="demo-trip"
        activeDayNumber={1}
        onScheduleApplied={onAppliedSpy}
      />
    );

    const gdocInput = screen.getByTestId("schedule-gdoc-url-input");
    fireEvent.change(gdocInput, {
      target: {
        value:
          "https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUvWxYz123456/edit",
      },
    });

    fireEvent.click(screen.getByTestId("schedule-preview-btn"));

    await waitFor(() => {
      expect(screen.getByTestId("schedule-preview-summary")).toBeInTheDocument();
    });
    expect(previewSpy).toHaveBeenCalledTimes(1);
    expect(
      screen.getByTestId("schedule-preview-booking-overrides")
    ).toHaveTextContent("визит закреплен за Днем 3");

    fireEvent.click(screen.getByTestId("schedule-apply-btn"));

    await waitFor(() => {
      expect(applySpy).toHaveBeenCalledTimes(1);
      expect(onAppliedSpy).toHaveBeenCalledTimes(1);
    });

    // Проверяем рендер информационной пометки во вкладке «Маршрут дня» и кнопки Скрыть / Повторное посещение
    const dismissSpy = vi.fn().mockResolvedValue(undefined);
    const repeatSpy = vi.fn().mockResolvedValue(undefined);

    render(
      <CityDayTimelineTab
        dayNumber={1}
        allDayNumbers={[1, 2, 3]}
        dayStartTime={null}
        scheduleWarnings={[
          {
            id: "sched-ovr-1",
            kind: "day_conflict",
            place_id: 42,
            place_name: "Cappella Antica",
            doc_day_number: 1,
            locked_day_number: 3,
            locked_date: "2027-09-12",
            locked_slot_time: "17:30",
            message:
              "По загруженному расписанию здесь планировалось: «Cappella Antica», но по подтвержденной брони/билету визит закреплен за Днем 3 (2027-09-12 в 17:30)",
          },
        ]}
        stops={[]}
        legs={[]}
        placesById={{}}
        availableViaCandidates={[]}
        selectedPlaceId={null}
        onChangeDayStartTime={vi.fn()}
        onSelectStopFromList={vi.fn()}
        onOpenPlaceDetail={vi.fn()}
        onReorderStops={vi.fn()}
        onUpdateStopMeta={vi.fn()}
        onDeleteStop={vi.fn()}
        onChangeLegMode={vi.fn()}
        onUpdateLegViaPoints={vi.fn()}
        onOpenLiveNavigation={vi.fn()}
        onApplySuggestedFix={vi.fn()}
        onDismissScheduleWarning={dismissSpy}
        onAddRepeatVisitFromScheduleWarning={repeatSpy}
      />
    );

    expect(
      screen.getByTestId("day-schedule-warning-sched-ovr-1")
    ).toHaveTextContent("визит закреплен за Днем 3");

    fireEvent.click(
      screen.getByTestId("repeat-visit-schedule-warning-sched-ovr-1")
    );
    await waitFor(() => {
      expect(repeatSpy).toHaveBeenCalledTimes(1);
    });

    fireEvent.click(screen.getByTestId("dismiss-schedule-warning-sched-ovr-1"));
    await waitFor(() => {
      expect(dismissSpy).toHaveBeenCalledWith("sched-ovr-1");
    });
  });

  it("поддерживает кнопки Сбросить импорт расписания в ScheduleImportPanel и Очистить день в CityDayTimelineTab", async () => {
    const resetSpy = vi
      .spyOn(importsApi, "resetTripScheduleImportApi")
      .mockResolvedValue({
        removed_stops_count: 14,
        removed_places_count: 8,
        context: null,
      });
    const onAppliedSpy = vi.fn().mockResolvedValue(undefined);

    render(
      <ScheduleImportPanel
        tripSlug="demo-trip"
        activeDayNumber={1}
        onScheduleApplied={onAppliedSpy}
      />
    );

    fireEvent.click(screen.getByTestId("schedule-reset-open-btn"));
    expect(
      screen.getByTestId("schedule-reset-confirm-box")
    ).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("schedule-reset-confirm-btn"));
    await waitFor(() => {
      expect(resetSpy).toHaveBeenCalledWith("demo-trip", {
        delete_imported_places: true,
        keep_purchased_tickets: true,
        active_day_number: 1,
      });
      expect(onAppliedSpy).toHaveBeenCalledTimes(1);
    });

    const clearDaySpy = vi.fn().mockResolvedValue(undefined);
    render(
      <CityDayTimelineTab
        dayNumber={1}
        allDayNumbers={[1, 2]}
        dayStartTime={null}
        stops={[
          {
            id: 501,
            day_id: 1,
            place_id: 10,
            booking_id: null,
            title: "Площадь Плебишито",
            lat: 40.8358,
            lng: 14.2486,
            order_index: 0,
            stop_role: "visit",
            planned_duration_min: null,
            fixed_time_slot: null,
            calculated_eta: null,
            calculated_etd: null,
            local_weather: null,
            validation_warnings: [],
            suggested_fixes: [],
          },
        ]}
        legs={[]}
        placesById={{}}
        availableViaCandidates={[]}
        selectedPlaceId={null}
        onChangeDayStartTime={vi.fn()}
        onSelectStopFromList={vi.fn()}
        onOpenPlaceDetail={vi.fn()}
        onReorderStops={vi.fn()}
        onUpdateStopMeta={vi.fn()}
        onDeleteStop={vi.fn()}
        onChangeLegMode={vi.fn()}
        onUpdateLegViaPoints={vi.fn()}
        onOpenLiveNavigation={vi.fn()}
        onApplySuggestedFix={vi.fn()}
        onClearDayStops={clearDaySpy}
      />
    );

    fireEvent.click(screen.getByTestId("clear-day-stops-btn"));
    expect(
      screen.getByTestId("clear-day-stops-confirm-box")
    ).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("clear-day-keep-tickets-btn"));
    await waitFor(() => {
      expect(clearDaySpy).toHaveBeenCalledWith(true);
    });
  });
});
