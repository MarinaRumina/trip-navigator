/**
 * Компонентные и интеграционные тесты Этапа 12 во фронтенде:
 * 1. Компактная верстка всплывающей карточки пина на карте (`MapQuickAddPlaceCard`):
 *    - отсутствие пустого правого столбца `pe-10` у внешнего контейнера (отступ `pe-8` только у первой строки заголовка под кнопку `X`);
 *    - кнопки удаления (`Убрать из Д{N}`, `Удалить из поездки`) и кнопка `Детали` расположены в ОДНОЙ общей нижней строке;
 * 2. Перенос кнопки навигации к жилью в `HeaderBar.tsx` непосредственно перед кнопкой «Где машина?» (`header-parking-btn`)
 *    и отсутствие дублирующей кнопки отеля в `CityDayTopBar.tsx`;
 * 3. Поповер навигации к жилью (`Навигация к: {Название}`) с 3 прямыми кнопками выбора способа добраться
 *    (`Пешком` -> `travelmode=walking`, `Транспорт` -> `travelmode=transit`, `Машина / Такси` -> `travelmode=driving`)
 *    и умным приоритетом порядка жилья в день переезда (`< 11:30` сегодня -> первым утреннее жилье выезда; иначе -> первым новое жилье заселения);
 * 4. Профильные SVG-иконки `Plane` / `Car` в `CityDayTimelineTab` для якорных остановок авиарейсов и аренды авто.
 */
import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { HeaderBar } from "../components/HeaderBar";
import { CityDayTimelineTab } from "../components/itinerary/CityDayTimelineTab";
import { CityDayTopBar } from "../components/itinerary/CityDayTopBar";
import { resolveActiveStaysForDay } from "../components/itinerary/DayHotelQuickPopover";
import { MapQuickAddPlaceCard } from "../components/map/MapQuickAddPlaceCard";
import { TRANSLATIONS } from "../i18n/translations";
import { BookingItem, CityTripDaySummary } from "../types/cityMode";
import { ResolvedCityMapPin } from "../utils/cityLayerFilters";

describe("Этап 12 — Компактная карточка пина, кнопка Жилья в HeaderBar с 3 видами транспорта и иконки авиа/авто", () => {
  it("рендерит карточку пина на карте на 100% ширины без пустого правого поля pe-10 и объединяет Удалить из поездки и Детали в одну строку", () => {
    const pin: ResolvedCityMapPin = {
      key: "stop-91",
      placeId: 91,
      bookingId: null,
      stopId: 301,
      title: "Museo Archeologico Nazionale",
      lat: 40.8534,
      lng: 14.2505,
      kind: "plan_stop",
      orderNumber: 2,
      primaryCategory: "sight",
      secondaryCategory: null,
    };

    render(
      <MapQuickAddPlaceCard
        selection={{ mode: "existing_pin", pin }}
        activeDayNumber={2}
        allDayNumbers={[1, 2, 3]}
        plannedDaysByPlaceId={{ "91": [2] }}
        onAddExistingPlaceToDay={vi.fn()}
        onRemovePlaceFromActiveDay={vi.fn()}
        onSoftDeleteExistingPlace={vi.fn()}
        onOpenExistingPlaceDetails={vi.fn()}
        onCreatePlaceFromMap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    const card = screen.getByTestId("map-option-quick-assign-card");
    expect(card.className).not.toContain("pe-10");

    // Удаление и «Детали» находятся в одном общем нижнем контейнере
    const bottomRow = screen.getByTestId("map-quick-card-delete-row");
    const removeFromDayBtn = screen.getByTestId("quick-card-remove-from-day-2");
    const deleteFromTripBtn = screen.getByTestId(
      "quick-card-delete-from-trip-btn"
    );
    const detailsBtn = screen.getByTestId("quick-assign-open-details-btn");

    expect(bottomRow).toContainElement(removeFromDayBtn);
    expect(bottomRow).toContainElement(deleteFromTripBtn);
    expect(bottomRow).toContainElement(detailsBtn);
  });

  it("размещает кнопку Жилья в HeaderBar непосредственно перед «Где машина?», открывает 3 способа навигации и убирает дубль из CityDayTopBar", () => {
    const activeDay: CityTripDaySummary = {
      id: 1,
      day_number: 1,
      trip_date: "2027-08-14",
      title: "День 1",
      day_start_time: null,
      start_booking_id: 21,
      end_booking_id: 21,
      is_accommodation_change_day: false,
      stops_count: 2,
    };
    const hotelBooking: BookingItem = {
      id: 21,
      booking_type: "accommodation",
      status: "confirmed",
      source: "gmail",
      title: "Palazzo Marina Suites",
      confirmation_code: "PM-882",
      provider_name: "Booking.com",
      address: "Via Marina 45",
      lat: 40.8442,
      lng: 14.2591,
      start_datetime: "2027-08-14T15:00",
      end_datetime: "2027-08-18T11:00",
      price_amount: 520,
      price_currency: "EUR",
      attachment_path: null,
      notes: null,
    };

    render(
      <>
        <HeaderBar
          trips={[]}
          activeTripSlug="city-trip"
          onSelectTrip={vi.fn()}
          onCreateTrip={vi.fn().mockResolvedValue(undefined)}
          onImportKml={vi.fn().mockResolvedValue(undefined)}
          hotelNavContext={{
            activeDay,
            bookings: [hotelBooking],
            places: [],
            onFocusHotelOnMapAndDetails: vi.fn(),
            onAddHotelToCurrentDay: vi.fn().mockResolvedValue(undefined),
          }}
          onSaveParking={vi.fn().mockResolvedValue(undefined)}
          parkingPlace={null}
          totalSpentEur={0}
          onOpenChat={vi.fn()}
          onOpenStats={vi.fn()}
          theme="light"
          onToggleTheme={vi.fn()}
          locale="ru"
          onChangeLocale={vi.fn()}
          t={TRANSLATIONS.ru}
        />
        <CityDayTopBar
          days={[activeDay]}
          activeDayNumber={1}
          onSelectDay={vi.fn()}
          weatherAndDaylight={null}
          bookings={[hotelBooking]}
          isWalkMode={false}
          onToggleWalkMode={vi.fn()}
          onOpenImportsAndMembers={vi.fn()}
        />
      </>
    );

    // В CityDayTopBar дублирующей кнопки отеля больше нет
    expect(screen.queryByTestId("day-active-hotel-btn")).toBeNull();

    // В HeaderBar кнопка жилья стоит непосредственно ПЕРЕД кнопкой «Где машина?» внутри header-tools-group
    const toolsGroup = screen.getByTestId("header-tools-group");
    const hotelBtn = screen.getByTestId("header-hotel-nav-btn");
    const parkingBtn = screen.getByTestId("header-parking-btn");
    const toolChildren = Array.from(toolsGroup.children);
    expect(toolChildren.indexOf(hotelBtn)).toBeGreaterThanOrEqual(0);
    expect(toolChildren.indexOf(hotelBtn)).toBe(
      toolChildren.indexOf(parkingBtn) - 1
    );

    fireEvent.click(hotelBtn);

    expect(
      screen.getByTestId("hotel-popover-navigation-title")
    ).toHaveTextContent("Навигация к: Palazzo Marina Suites");

    const walkLink = screen.getByTestId(
      "hotel-nav-mode-walking"
    ) as HTMLAnchorElement;
    const transitLink = screen.getByTestId(
      "hotel-nav-mode-transit"
    ) as HTMLAnchorElement;
    const driveLink = screen.getByTestId(
      "hotel-nav-mode-driving"
    ) as HTMLAnchorElement;

    expect(walkLink.href).toContain("40.8442%2C14.2591");
    expect(walkLink.href).toContain("travelmode=walking");
    expect(transitLink.href).toContain("travelmode=transit");
    expect(driveLink.href).toContain("travelmode=driving");
  });

  it("сортирует варианты жилья в день переезда по времени суток (< 11:30 сегодня -> утренний выезд первым; иначе -> новое заселение первым)", () => {
    const changeoverDay = {
      trip_date: "2026-12-16",
      start_booking_id: 101,
      end_booking_id: 102,
    };
    const bookings: BookingItem[] = [
      {
        id: 101,
        booking_type: "accommodation",
        status: "confirmed",
        source: "gmail",
        title: "Morning Checkout Apartment",
        confirmation_code: "MC-1",
        provider_name: null,
        address: "Centro 1",
        lat: 40.84,
        lng: 14.25,
        start_datetime: "2026-12-12T15:00",
        end_datetime: "2026-12-16T11:00",
        price_amount: null,
        price_currency: null,
        attachment_path: null,
        notes: null,
      },
      {
        id: 102,
        booking_type: "accommodation",
        status: "confirmed",
        source: "gmail",
        title: "Evening Checkin Residence",
        confirmation_code: "EC-2",
        provider_name: null,
        address: "Airport Way 8",
        lat: 40.87,
        lng: 14.28,
        start_datetime: "2026-12-16T15:00",
        end_datetime: "2026-12-17T10:00",
        price_amount: null,
        price_currency: null,
        attachment_path: null,
        notes: null,
      },
    ];

    // 1) Сегодня день переезда 2026-12-16 и сейчас 09:45 утра (< 11:30) -> первым идет утреннее жилье выезда
    const morningToday = resolveActiveStaysForDay(
      changeoverDay,
      bookings,
      [],
      new Date(2026, 11, 16, 9, 45)
    );
    expect(morningToday.map((s) => s.booking.title)).toEqual([
      "Morning Checkout Apartment",
      "Evening Checkin Residence",
    ]);
    expect(morningToday[0].roleLabel).toBe("Выезд до 11:00");
    expect(morningToday[1].roleLabel).toBe("Заселение после 15:00");

    // 2) Сегодня день переезда 2026-12-16 и сейчас 14:10 дня (>= 11:30) -> первым идет новое жилье заселения
    const afternoonToday = resolveActiveStaysForDay(
      changeoverDay,
      bookings,
      [],
      new Date(2026, 11, 16, 14, 10)
    );
    expect(afternoonToday.map((s) => s.booking.title)).toEqual([
      "Evening Checkin Residence",
      "Morning Checkout Apartment",
    ]);

    // 3) Предварительное планирование маршрута заранее (например, 2026-12-01 в 08:30 утра) -> первым идет новое жилье заселения!
    const advancePlanning = resolveActiveStaysForDay(
      changeoverDay,
      bookings,
      [],
      new Date(2026, 11, 1, 8, 30)
    );
    expect(advancePlanning.map((s) => s.booking.title)).toEqual([
      "Evening Checkin Residence",
      "Morning Checkout Apartment",
    ]);
  });

  it("отображает профильные SVG-иконки Plane и Car для остановок аэропорта и аренды авто в маршруте дня", () => {
    const { container } = render(
      <CityDayTimelineTab
        dayNumber={1}
        allDayNumbers={[1, 2]}
        dayStartTime={null}
        stops={[
          {
            id: 1,
            day_id: 1,
            place_id: 10,
            booking_id: 1,
            booking_type: "flight",
            title: "Аэропорт (Прилет W4 6924 14:35 • Терминал 1)",
            lat: 40.88,
            lng: 14.28,
            order_index: 0,
            stop_role: "anchor_start",
            planned_duration_min: null,
            fixed_time_slot: null,
            calculated_eta: null,
            calculated_etd: null,
            local_weather: null,
            validation_warnings: [],
            suggested_fixes: [],
          },
          {
            id: 2,
            day_id: 1,
            place_id: 11,
            booking_id: 2,
            booking_type: "car_rental",
            title: "Получение авто: Europcar (Terminal 1)",
            lat: 40.88,
            lng: 14.28,
            order_index: 1,
            stop_role: "visit",
            planned_duration_min: 25,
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
        onReorderStops={vi.fn()}
        onUpdateStopMeta={vi.fn()}
        onDeleteStop={vi.fn()}
        onSelectStopFromList={vi.fn()}
        onOpenPlaceDetail={vi.fn()}
        onChangeLegMode={vi.fn()}
        onUpdateLegViaPoints={vi.fn()}
        onOpenLiveNavigation={vi.fn()}
        onApplySuggestedFix={vi.fn()}
      />
    );

    expect(
      container.querySelector('[data-icon-type="flight"]')
    ).not.toBeNull();
    expect(
      container.querySelector('[data-icon-type="car_rental"]')
    ).not.toBeNull();
  });
});
