/**
 * @module __tests__/city_layers_and_zoom.test
 * Модульные и компонентные тесты фикса зума карты (`useMapZoomLock`) и мультикатегорийных
 * контекстных слоев Дня N (`resolveVisibleCityMapPins`, `CityLayerChipsBar`, `buildCityPinHtml`).
 */
import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { buildCityPinHtml } from "../components/map/CategoryIconBadge";
import { CityLayerChipsBar } from "../components/map/CityLayerChipsBar";
import {
  CameraControlDriver,
  applyStableFocusCameraRule,
  shouldTriggerExplicitFitBounds,
} from "../hooks/useMapZoomLock";
import { Place } from "../types";
import { DayContextResponse } from "../types/cityMode";
import {
  DEFAULT_ENABLED_CITY_LAYERS,
  resolveVisibleCityMapPins,
} from "../utils/cityLayerFilters";
import {
  PLACE_DETAIL_SHEET_MAX_WIDTH_PX,
  computeVisibleMapCameraShiftPx,
  offsetLatLngByPixels,
} from "../utils/visibleMapCenter";

function makeMockPlace(overrides: Partial<Place> & { id: number; name: string }): Place {
  return {
    slug: `place-${overrides.id}`,
    lat: 40.85,
    lng: 14.26,
    day_number: null,
    sort_order: 1,
    layer_category: "attraction",
    status: "planned",
    visit_status: "unvisited",
    is_active_in_route: false,
    is_unplanned: false,
    skip_reason: null,
    postponed_from_day: null,
    postponed_to_day: null,
    open_time: "09:00",
    close_time: "19:00",
    requires_daylight: false,
    planned_duration_min: 60,
    external_links: [],
    arrived_at: null,
    departed_at: null,
    actual_duration_min: null,
    rating: 4.8,
    user_review: null,
    photos: [],
    force_keep_despite_conflict: false,
    created_by: "Марина",
    updated_by: "Марина",
    updated_at: "2026-04-28T09:00:00Z",
    ...overrides,
  };
}

describe("Фикс зума карты (useMapZoomLock)", () => {
  it("НЕ вызывает fitBounds и НЕ сбрасывает зум 17 -> 15 при клике на пин или карточку", () => {
    const driver: CameraControlDriver = {
      getZoom: vi.fn(() => 17),
      panTo: vi.fn(),
      panAndZoomTo: vi.fn(),
      fitBounds: vi.fn(),
    };

    // 1. Клик по маркеру на карте (source = 'pin'): 0 вызовов fitBounds / panAndZoomTo / panTo
    applyStableFocusCameraRule(driver, 40.8518, 14.2681, "pin");
    expect(driver.fitBounds).not.toHaveBeenCalled();
    expect(driver.panAndZoomTo).not.toHaveBeenCalled();
    expect(driver.panTo).not.toHaveBeenCalled();

    // 2. Клик по карточке в списке при крупном уличном зуме 17 (source = 'list'): только panTo, зум 17 сохранен!
    applyStableFocusCameraRule(driver, 40.852, 14.269, "list");
    expect(driver.fitBounds).not.toHaveBeenCalled();
    expect(driver.panAndZoomTo).not.toHaveBeenCalled();
    expect(driver.panTo).toHaveBeenCalledWith(40.852, 14.269);

    // 3. Клик по карточке в списке при мелком обзорном зуме 11 (< 14): мягкое приближение до 15
    driver.getZoom = vi.fn(() => 11);
    applyStableFocusCameraRule(driver, 40.852, 14.269, "list");
    expect(driver.fitBounds).not.toHaveBeenCalled();
    expect(driver.panAndZoomTo).toHaveBeenCalledWith(40.852, 14.269, 15);
  });

  it("разрешает fitBounds строго при смене дня или явном нажатии кнопки Весь день", () => {
    const prevState = { dayKey: "naples-2026-day-1", fitTrigger: 0 };

    // Обычный ре-рендер при выборе точки / обновлении списка в том же дне -> fitBounds ЗАПРЕЩЕН
    expect(
      shouldTriggerExplicitFitBounds(prevState, "naples-2026-day-1", 0, 5)
    ).toBe(false);

    // Переключение на День 2 -> fitBounds РАЗРЕШЕН
    expect(
      shouldTriggerExplicitFitBounds(prevState, "naples-2026-day-2", 0, 5)
    ).toBe(true);

    // Нажатие кнопки «Показать весь день» (fitTrigger: 0 -> 1) -> fitBounds РАЗРЕШЕН
    expect(
      shouldTriggerExplicitFitBounds(prevState, "naples-2026-day-1", 1, 5)
    ).toBe(true);
  });

  it("центрирует выбранную точку относительно видимого поля карты при открытой правой панели описания (PlaceDetailSheet)", () => {
    // 1. Панель закрыта -> сдвиг 0 px
    expect(
      computeVisibleMapCameraShiftPx({
        isDetailSheetOpen: false,
        mapContainerWidthPx: 1020,
        viewportWidthPx: 1440,
        isRtl: false,
      })
    ).toBe(0);

    // 2. Панель открыта на десктопе в LTR (ширина карты 1020px, правая панель max-w-lg = 512px):
    // видимая область карты = 508px слева, центр видимой области смещен на -256px от центра контейнера,
    // значит камеру нужно сместить на +256px вправо (на восток), чтобы пин оказался точно в центре открытого окна карты!
    const shiftLtr = computeVisibleMapCameraShiftPx({
      isDetailSheetOpen: true,
      mapContainerWidthPx: 1020,
      viewportWidthPx: 1440,
      isRtl: false,
    });
    expect(shiftLtr).toBe(PLACE_DETAIL_SHEET_MAX_WIDTH_PX / 2); // +256 px

    const [latAdjLtr, lngAdjLtr] = offsetLatLngByPixels(
      40.84485,
      14.25051,
      shiftLtr,
      0,
      15
    );
    expect(latAdjLtr).toBeCloseTo(40.84485, 5);
    expect(lngAdjLtr).toBeGreaterThan(14.25051); // центр камеры сдвинут восточнее, пин виден левее правой панели!

    // 3. В RTL (иврит) панель end-0 перекрывает карту слева -> камера сдвигается на -256px (на запад)
    const shiftRtl = computeVisibleMapCameraShiftPx({
      isDetailSheetOpen: true,
      mapContainerWidthPx: 1020,
      viewportWidthPx: 1440,
      isRtl: true,
    });
    expect(shiftRtl).toBe(-256);
    const [, lngAdjRtl] = offsetLatLngByPixels(
      40.84485,
      14.25051,
      shiftRtl,
      0,
      15
    );
    expect(lngAdjRtl).toBeLessThan(14.25051);

    // 4. На узком мобильном экране (390px), где карточка занимает всю ширину, сдвиг отключается (0 px)
    expect(
      computeVisibleMapCameraShiftPx({
        isDetailSheetOpen: true,
        mapContainerWidthPx: 390,
        viewportWidthPx: 390,
        isRtl: false,
      })
    ).toBe(0);
  });
});

describe("Контекстные слои Дня N и мультикатегорийность", () => {
  const gambrinus = makeMockPlace({
    id: 101,
    name: "Gran Caffe Gambrinus",
    categories: [
      { category: "food_snack", is_primary: true },
      { category: "sight", is_primary: false },
    ],
  });

  const closedMuseum = makeMockPlace({
    id: 102,
    name: "Museo Archeologico",
    categories: [{ category: "sight", is_primary: true }],
  });

  const mockContext: DayContextResponse = {
    day: {
      id: 1,
      day_number: 1,
      trip_date: "2026-04-28",
      title: "Неаполь центр",
      day_start_time: "09:00",
      start_booking_id: null,
      end_booking_id: null,
      is_accommodation_change_day: false,
    },
    weather_and_daylight: {
      date: "2026-04-28",
      base_lat: 40.8518,
      base_lng: 14.2681,
      sunrise_time: "06:05",
      sunset_time: "19:54",
      dusk_time: "20:23",
      hourly_strip: [],
      has_daytime_rain_risk: false,
    },
    stops: [],
    legs: [],
    active_options: [gambrinus],
    muted_places: [
      {
        place: closedMuseum,
        reason_code: "closed_on_day",
        badge: "Закрыто во вт",
      },
    ],
    category_layers: {
      food_snack: [gambrinus],
    },
  };

  it("удерживает мультикатегорийную точку видимой, пока включен хотя бы один её слой, и рендерит вторичный индикатор", () => {
    const placesById = { 101: gambrinus, 102: closedMuseum };

    // Выключаем слой active_options, но включаем слой food_snack -> Gambrinus остается на карте!
    const layers = {
      ...DEFAULT_ENABLED_CITY_LAYERS,
      active_options: false,
      food_snack: true,
    };
    const pins = resolveVisibleCityMapPins(mockContext, layers, placesById);
    expect(pins).toHaveLength(1);
    expect(pins[0].placeId).toBe(101);
    expect(pins[0].primaryCategory).toBe("food_snack");
    expect(pins[0].secondaryCategory).toBe("sight");

    const html = buildCityPinHtml(pins[0], false);
    expect(html).toContain('data-testid="pin-secondary-cat"');

    // Включаем серый слой muted -> появляется закрытый музей с бейджем причины
    const withMuted = resolveVisibleCityMapPins(
      mockContext,
      { ...layers, muted: true },
      placesById
    );
    expect(withMuted.some((p) => p.placeId === 102 && p.mutedBadge === "Закрыто во вт")).toBe(
      true
    );
  });

  it("переключает чипсы слоев и вызывает кнопку Весь день в CityLayerChipsBar", () => {
    const onToggle = vi.fn();
    const onFitDay = vi.fn();
    const onChangeProvider = vi.fn();

    render(
      <CityLayerChipsBar
        enabledLayers={DEFAULT_ENABLED_CITY_LAYERS}
        onToggleLayer={onToggle}
        mapProvider="leaflet"
        hasGoogleMapsKey={false}
        onChangeMapProvider={onChangeProvider}
        onFitEntireDay={onFitDay}
      />
    );

    fireEvent.click(screen.getByTestId("city-layer-chip-food_snack"));
    expect(onToggle).toHaveBeenCalledWith("food_snack");

    fireEvent.click(screen.getByTestId("city-fit-day-btn"));
    expect(onFitDay).toHaveBeenCalledTimes(1);
  });
});
