/**
 * Компонентные тесты Этапа 8 во фронтенде:
 * 1. Многострочное отображение длинного текста ошибки в `AiToastBanner` без `truncate` (`whitespace-pre-wrap break-words`),
 *    скролл `max-h-48 overflow-y-auto` и кнопка быстрого копирования текста ошибки;
 * 2. Перехват клика по нативному объекту Google Maps (`event.placeId` + вызов `event.stop()`) и рендер богатой карточки
 *    `MapQuickAddPlaceCard` с названием, адресом, рейтингом, статусом работы, часами сиесты и кнопками без двойных плюсов `+ +`;
 * 3. Быстрое добавление `В Д{N}` для пинов ВСЕХ категорий и слоев на карте + кнопка `Точка` в панели карты;
 * 4. Выключенный по умолчанию слой `Багаж` (`luggage: false`) и умная кнопка «Отель» по дате дня в `CityDayTopBar`
 *    (обычный день с прямой ссылкой навигации 1 клик + день смены двух апартаментов с утренним выездом и вечерним заселением).
 */
import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AiToastBanner } from "../components/AiToastBanner";
import { CityDayTopBar } from "../components/itinerary/CityDayTopBar";
import { DayHotelQuickPopover } from "../components/itinerary/DayHotelQuickPopover";
import { CityLayerChipsBar } from "../components/map/CityLayerChipsBar";
import { handleGoogleMapClickEvent } from "../components/map/GoogleMapAdapter";
import { MapQuickAddPlaceCard } from "../components/map/MapQuickAddPlaceCard";
import { BookingItem, CityTripDaySummary } from "../types/cityMode";
import {
  DEFAULT_ENABLED_CITY_LAYERS,
  ResolvedCityMapPin,
} from "../utils/cityLayerFilters";

describe("Этап 8 — Многострочные тосты, богатая карточка POI и умная кнопка Отель", () => {
  it("рендерит длинный многострочный текст ошибки в AiToastBanner без truncate и поддерживает копирование", () => {
    const writeTextMock = vi.fn().mockResolvedValue(undefined);
    Object.assign(navigator, {
      clipboard: { writeText: writeTextMock },
    });

    const longError =
      "Ошибка разбора ваучера: Не удалось распознать подтвержденную бронь или входной билет в документе.\n" +
      "Строка 2: Проверьте, что PDF содержит читаемые данные заказа, дату визита DD/MM/YYYY и слот времени.";

    render(
      <AiToastBanner
        toasts={[]}
        onOpenToastTarget={vi.fn()}
        onDismissToast={vi.fn()}
        actionToasts={[
          {
            id: "err-1",
            message: longError,
            createdAtMs: Date.now(),
            tone: "error",
          },
        ]}
        onDismissActionToast={vi.fn()}
      />
    );

    const msgBox = screen.getByTestId("action-toast-message");
    expect(msgBox).toHaveTextContent("Строка 2: Проверьте, что PDF содержит");
    expect(msgBox.className).toContain("whitespace-pre-wrap");
    expect(msgBox.className).toContain("break-words");
    expect(msgBox.className).toContain("max-h-48");
    expect(msgBox.className).not.toContain("truncate");
    expect(msgBox.className).not.toContain("whitespace-nowrap");

    const copyBtn = screen.getByTestId("copy-toast-btn-err-1");
    fireEvent.click(copyBtn);
    expect(writeTextMock).toHaveBeenCalledWith(longError);
  });

  it("перехватывает клик по нативному event.placeId (event.stop) и рендерит богатую карточку POI с рейтингом, часами сиесты и без + +", () => {
    const stopSpy = vi.fn();
    const onNativePoiSpy = vi.fn();
    const onPinDropSpy = vi.fn();

    handleGoogleMapClickEvent(
      {
        placeId: "ChIJ_NATIVE_CAFE_777",
        latLng: { lat: () => 40.8512, lng: () => 14.2584 },
        stop: stopSpy,
      },
      {
        isPinPlacementMode: false,
        onMapPinDrop: onPinDropSpy,
        onSelectNativePoi: onNativePoiSpy,
      }
    );

    expect(stopSpy).toHaveBeenCalledTimes(1);
    expect(onNativePoiSpy).toHaveBeenCalledWith(
      "ChIJ_NATIVE_CAFE_777",
      40.8512,
      14.2584
    );
    expect(onPinDropSpy).not.toHaveBeenCalled();

    const onCreateFromMap = vi.fn().mockResolvedValue(undefined);
    render(
      <MapQuickAddPlaceCard
        selection={{
          mode: "native_poi",
          googlePlaceId: "ChIJ_NATIVE_CAFE_777",
          lat: 40.8512,
          lng: 14.2584,
          isLoading: false,
          details: {
            google_place_id: "ChIJ_NATIVE_CAFE_777",
            name: "Gran Caffe Storico",
            address: "Piazza Centrale 1",
            lat: 40.8512,
            lng: 14.2584,
            official_website: "https://grancaffe.example",
            google_maps_url: "https://maps.google.com/?cid=777",
            rating: 4.8,
            user_rating_count: 1520,
            open_now: true,
            editorial_summary: "Историческая кофейня с собственной выпечкой.",
            logistics: {
              weekly_hours: {
                mon: [
                  { open_time: "08:00", close_time: "13:30" },
                  { open_time: "16:30", close_time: "21:00" },
                ],
              },
              closed_weekdays: [],
            },
            types: ["cafe"],
            suggested_category: "food_snack",
            existing_place_id: null,
          },
        }}
        activeDayNumber={2}
        activeDayDate="2026-12-14" // Понедельник
        allDayNumbers={[1, 2, 3]}
        onAddExistingPlaceToDay={vi.fn()}
        onOpenExistingPlaceDetails={vi.fn()}
        onCreatePlaceFromMap={onCreateFromMap}
        onClose={vi.fn()}
      />
    );

    expect(screen.getByTestId("native-poi-resolved-title")).toHaveTextContent(
      "Gran Caffe Storico"
    );
    expect(screen.getByTestId("native-poi-address")).toHaveTextContent(
      "Piazza Centrale 1"
    );
    expect(screen.getByTestId("native-poi-rating")).toHaveTextContent("4.8");
    expect(screen.getByTestId("native-poi-rating")).toHaveTextContent("(1520)");
    expect(screen.getByTestId("native-poi-open-status")).toHaveTextContent(
      "Открыто сейчас"
    );
    // Оба окна сиесты отображаются на выбранный день поездки!
    expect(screen.getByTestId("native-poi-day-hours")).toHaveTextContent(
      "08:00–13:30, 16:30–21:00"
    );
    expect(screen.getByTestId("native-poi-summary")).toHaveTextContent(
      "Историческая кофейня"
    );
    expect(
      (
        screen.getByTestId(
          "map-quick-place-category-select"
        ) as HTMLSelectElement
      ).value
    ).toBe("food_snack");

    const addDayBtn = screen.getByTestId("map-quick-add-to-day-2");
    const addOptBtn = screen.getByTestId("map-quick-add-to-options-btn");
    // Никакого дублирования символа '+' рядом с SVG-иконкой Plus!
    expect(addDayBtn.textContent).toBe("В Д2");
    expect(addOptBtn.textContent).toBe("В опции");
    expect(addDayBtn.textContent).not.toContain("+");
    expect(addOptBtn.textContent).not.toContain("+");

    fireEvent.click(addDayBtn);
    expect(onCreateFromMap).toHaveBeenCalledWith(
      expect.objectContaining({
        name: "Gran Caffe Storico",
        category: "food_snack",
        googlePlaceId: "ChIJ_NATIVE_CAFE_777",
        source: "google_poi",
        targetDayNumber: 2,
      })
    );
  });

  it("показывает кнопки В Д{N} без двойных плюсов для наших пинов ЛЮБЫХ категорий и кнопку Точка в панели слоев", () => {
    const onAddExisting = vi.fn().mockResolvedValue(undefined);
    const onTogglePinMode = vi.fn();

    const pinVariants: ResolvedCityMapPin[] = [
      {
        key: "stop-1",
        placeId: 501,
        bookingId: null,
        stopId: 11,
        title: "Harbor Apartment",
        lat: 40.84,
        lng: 14.25,
        kind: "plan_stop",
        orderNumber: 1,
        primaryCategory: "accommodation",
        secondaryCategory: null,
      },
      {
        key: "cat-food",
        placeId: 502,
        bookingId: null,
        stopId: null,
        title: "Osteria del Mare",
        lat: 40.845,
        lng: 14.255,
        kind: "category",
        primaryCategory: "food_meal",
        secondaryCategory: null,
      },
      {
        key: "cat-transport",
        placeId: 503,
        bookingId: null,
        stopId: null,
        title: "Central Funicular Station",
        lat: 40.848,
        lng: 14.258,
        kind: "muted",
        primaryCategory: "transport",
        secondaryCategory: null,
      },
    ];

    const { rerender } = render(
      <>
        <CityLayerChipsBar
          enabledLayers={DEFAULT_ENABLED_CITY_LAYERS}
          onToggleLayer={vi.fn()}
          mapProvider="google"
          hasGoogleMapsKey={true}
          onChangeMapProvider={vi.fn()}
          onFitEntireDay={vi.fn()}
          isMapPinPlacementMode={false}
          onToggleMapPinMode={onTogglePinMode}
        />
        <MapQuickAddPlaceCard
          selection={{ mode: "existing_pin", pin: pinVariants[0] }}
          activeDayNumber={1}
          allDayNumbers={[1, 2, 3]}
          plannedDaysByPlaceId={{ "501": [1] }}
          onAddExistingPlaceToDay={onAddExisting}
          onOpenExistingPlaceDetails={vi.fn()}
          onCreatePlaceFromMap={vi.fn()}
          onClose={vi.fn()}
        />
      </>
    );

    const addPointBtn = screen.getByTestId("city-map-add-point-btn");
    expect(addPointBtn).toHaveTextContent("Точка");
    fireEvent.click(addPointBtn);
    expect(onTogglePinMode).toHaveBeenCalledTimes(1);

    for (const pin of pinVariants) {
      rerender(
        <MapQuickAddPlaceCard
          selection={{ mode: "existing_pin", pin }}
          activeDayNumber={1}
          allDayNumbers={[1, 2, 3]}
          plannedDaysByPlaceId={{ "501": [1] }}
          onAddExistingPlaceToDay={onAddExisting}
          onOpenExistingPlaceDetails={vi.fn()}
          onCreatePlaceFromMap={vi.fn()}
          onClose={vi.fn()}
        />
      );
      const d1Btn = screen.getByTestId("quick-assign-pin-day-1");
      expect(d1Btn.textContent).toBe("В Д1");
      expect(d1Btn.textContent).not.toContain("+");
      expect(screen.getByTestId("quick-assign-pin-day-2")).toBeInTheDocument();
      expect(screen.getByTestId("quick-assign-pin-day-3")).toBeInTheDocument();
    }

    fireEvent.click(screen.getByTestId("quick-assign-pin-day-3"));
    expect(onAddExisting).toHaveBeenCalledWith(503, 3);
  });

  it("держит слой Багаж выключенным по умолчанию и отображает активный Отель по дате дня (включая день смены жилья)", () => {
    expect(DEFAULT_ENABLED_CITY_LAYERS.luggage).toBe(false);

    const days: CityTripDaySummary[] = [
      {
        id: 1,
        day_number: 1,
        trip_date: "2026-12-13",
        title: null,
        day_start_time: null,
        start_booking_id: 10,
        end_booking_id: 10,
        is_accommodation_change_day: false,
        stops_count: 2,
      },
      {
        id: 2,
        day_number: 2,
        trip_date: "2026-12-16",
        title: null,
        day_start_time: null,
        start_booking_id: 10,
        end_booking_id: 11,
        is_accommodation_change_day: true,
        stops_count: 1,
      },
    ];

    const bookings: BookingItem[] = [
      {
        id: 10,
        booking_type: "accommodation",
        status: "confirmed",
        source: "gmail",
        title: "Old Town Loft",
        confirmation_code: "BK-10",
        provider_name: null,
        address: "Via Toledo 10",
        lat: 40.8405,
        lng: 14.2546,
        start_datetime: "2026-12-12T15:00",
        end_datetime: "2026-12-16T10:30",
        price_amount: null,
        price_currency: null,
        attachment_path: null,
        notes: null,
      },
      {
        id: 11,
        booking_type: "accommodation",
        status: "confirmed",
        source: "gmail",
        title: "Airport Comfort Suite",
        confirmation_code: "BK-11",
        provider_name: null,
        address: "Airport Road 8",
        lat: 40.876,
        lng: 14.283,
        start_datetime: "2026-12-16T14:00",
        end_datetime: "2026-12-17T06:00",
        price_amount: null,
        price_currency: null,
        attachment_path: null,
        notes: null,
      },
    ];

    // 1. Обычный день 1 (2026-12-13): в CityDayTopBar больше нет дубля отеля и багажа, кнопка навигации к жилью работает через DayHotelQuickPopover (в HeaderBar)
    const { rerender } = render(
      <>
        <CityDayTopBar
          days={days}
          activeDayNumber={1}
          onSelectDay={vi.fn()}
          weatherAndDaylight={null}
          bookings={bookings}
          isWalkMode={false}
          onToggleWalkMode={vi.fn()}
          onOpenImportsAndMembers={vi.fn()}
        />
        <DayHotelQuickPopover
          activeDay={days[0]}
          bookings={bookings}
          places={[]}
          onFocusHotelOnMapAndDetails={vi.fn()}
          onAddHotelToCurrentDay={vi.fn().mockResolvedValue(undefined)}
        />
      </>
    );

    expect(screen.queryByTestId("accommodation-change-luggage-btn")).toBeNull();
    expect(screen.queryByTestId("day-active-hotel-btn")).toBeNull();
    fireEvent.click(screen.getByTestId("header-hotel-nav-btn"));
    expect(
      screen.getByTestId("hotel-popover-navigation-title")
    ).toHaveTextContent("Навигация к: Old Town Loft");
    const navLink = screen.getByTestId(
      "hotel-nav-mode-walking"
    ) as HTMLAnchorElement;
    expect(navLink.href).toContain("40.8405%2C14.2546");
    expect(navLink.href).toContain("travelmode=walking");

    // 2. День смены жилья (2026-12-16): поповер показывает оба отеля
    rerender(
      <DayHotelQuickPopover
        activeDay={days[1]}
        bookings={bookings}
        places={[]}
        onFocusHotelOnMapAndDetails={vi.fn()}
        onAddHotelToCurrentDay={vi.fn().mockResolvedValue(undefined)}
      />
    );

    fireEvent.click(screen.getByTestId("header-hotel-nav-btn"));
    expect(
      screen.getByTestId("day-hotel-card-morning_checkout")
    ).toHaveTextContent("Old Town Loft");
    expect(
      screen.getByTestId("day-hotel-card-evening_checkin")
    ).toHaveTextContent("Airport Comfort Suite");
  });
});
