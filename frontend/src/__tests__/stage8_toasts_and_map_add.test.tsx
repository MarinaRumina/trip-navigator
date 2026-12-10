/**
 * Компонентные тесты Этапа 8 во фронтенде:
 * 1. Многострочное отображение длинного текста ошибки в `AiToastBanner` без `truncate` (`whitespace-pre-wrap break-words`),
 *    скролл `max-h-48 overflow-y-auto` и кнопка быстрого копирования текста ошибки;
 * 2. Перехват клика по нативному объекту Google Maps (`event.placeId` + вызов `event.stop()`) и рендер карточки
 *    добавления с кнопками `+ В Д{текущий}`, выбором другого дня `+ Д1..ДК` и `+ В опции` с категорией;
 * 3. Быстрое добавление `+ В Д{N}` для пинов ВСЕХ категорий и слоев на карте (включая жилье `accommodation`,
 *    еду `food_meal`, транспорт `transport` и уже запланированные точки `plan_stop`), а также кнопка `+ Точка` в панели карты.
 */
import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AiToastBanner } from "../components/AiToastBanner";
import { CityLayerChipsBar } from "../components/map/CityLayerChipsBar";
import { handleGoogleMapClickEvent } from "../components/map/GoogleMapAdapter";
import { MapQuickAddPlaceCard } from "../components/map/MapQuickAddPlaceCard";
import { DEFAULT_ENABLED_CITY_LAYERS, ResolvedCityMapPin } from "../utils/cityLayerFilters";

describe("Этап 8 — Многострочные тосты и добавление любых мест прямо с карты", () => {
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

  it("перехватывает клик по нативному event.placeId на карте Google Maps (вызывает event.stop) и рендерит карточку + В ДN / + В опции", () => {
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
            official_website: null,
            types: ["cafe"],
            suggested_category: "food_snack",
            existing_place_id: null,
          },
        }}
        activeDayNumber={2}
        allDayNumbers={[1, 2, 3]}
        onAddExistingPlaceToDay={vi.fn()}
        onOpenExistingPlaceDetails={vi.fn()}
        onCreatePlaceFromMap={onCreateFromMap}
        onClose={vi.fn()}
      />
    );

    expect(
      (screen.getByTestId("map-quick-place-name-input") as HTMLInputElement)
        .value
    ).toBe("Gran Caffe Storico");
    expect(
      (
        screen.getByTestId(
          "map-quick-place-category-select"
        ) as HTMLSelectElement
      ).value
    ).toBe("food_snack");

    // 1. Кнопка «+ В Д2» сразу добавляет в активный день
    fireEvent.click(screen.getByTestId("map-quick-add-to-day-2"));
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

  it("показывает кнопки + В Д{N} для наших пинов ЛЮБЫХ категорий (жилье, еда, транспорт, точки плана) и кнопку + Точка в панели слоев", () => {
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
      expect(screen.getByTestId("quick-assign-pin-day-1")).toHaveTextContent(
        "+ В Д1"
      );
      expect(screen.getByTestId("quick-assign-pin-day-2")).toBeInTheDocument();
      expect(screen.getByTestId("quick-assign-pin-day-3")).toBeInTheDocument();
    }

    fireEvent.click(screen.getByTestId("quick-assign-pin-day-3"));
    expect(onAddExisting).toHaveBeenCalledWith(503, 3);
  });
});
