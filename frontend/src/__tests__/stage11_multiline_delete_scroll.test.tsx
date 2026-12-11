/**
 * @module __tests__/stage11_multiline_delete_scroll.test
 * Тесты Этапа 11:
 * 1. Многострочные читаемые названия точек БЕЗ `truncate` в `CityDayTimelineTab` и `OptionsPoolTab`,
 *    отдельная строка времени/слота со строгим `whitespace-nowrap shrink-0` и панель действий в отдельной строке ниже заголовка;
 * 2. Удаление точки из текущего дня (`Убрать из Д{N}`) и мягкое удаление из поездки (`Удалить из поездки`)
 *    прямо из мини-карточки пина на карте (`MapQuickAddPlaceCard`, крестик закрытия `top-2 end-2` вдали от нижних кнопок удаления)
 *    и из нижнего футера `PlaceDetailSheet` (кнопка удаления гарантированно НЕ находится в `<header>` рядом с крестиком `X`);
 * 3. Синхронизация выделения в `CityModeWorkspace`: клик по пину на карте при открытой вкладке `Маршрут`
 *    НЕ переключает вкладку на `Пул опций`, но карточка точки в `OptionsPoolTab` (даже если включен фильтр «Скрыть уже в плане»)
 *    получает активную подсветку `ring-2 ring-primary bg-primary/5` и вызывает `scrollIntoView`.
 */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CityModeWorkspace } from "../components/CityModeWorkspace";
import { CityDayTimelineTab } from "../components/itinerary/CityDayTimelineTab";
import { OptionsPoolTab } from "../components/itinerary/OptionsPoolTab";
import { MapQuickAddPlaceCard } from "../components/map/MapQuickAddPlaceCard";
import { PlaceDetailSheet } from "../components/place/PlaceDetailSheet";
import { Place, TripSettings } from "../types";
import { CityDayStop } from "../types/cityMode";
import { ResolvedCityMapPin } from "../utils/cityLayerFilters";

// Легкий мок MapViewport для интеграционной проверки клика по пину карты внутри CityModeWorkspace без загрузки Google Maps / Leaflet DOM
vi.mock("../components/map/MapViewport", () => ({
  MapViewport: (props: {
    pins: ResolvedCityMapPin[];
    onSelectPin: (pin: ResolvedCityMapPin) => void;
  }) => (
    <div data-testid="mock-city-map-viewport">
      {props.pins.map((p) => (
        <button
          key={p.key}
          type="button"
          data-testid={`mock-map-pin-${p.placeId}`}
          onClick={() => props.onSelectPin(p)}
        >
          {p.title}
        </button>
      ))}
    </div>
  ),
}));

vi.mock("../services/ticketsAndImportsApi", async () => {
  const actual = await vi.importActual<
    typeof import("../services/ticketsAndImportsApi")
  >("../services/ticketsAndImportsApi");
  return {
    ...actual,
    fetchPlaceTickets: vi.fn().mockResolvedValue([]),
    fetchTripBookings: vi.fn().mockResolvedValue({ items: [], conflicts: [] }),
  };
});

vi.mock("../services/cityModeApi", async () => {
  const actual = await vi.importActual<
    typeof import("../services/cityModeApi")
  >("../services/cityModeApi");
  return {
    ...actual,
    fetchPublicClientConfig: vi.fn().mockResolvedValue({
      google_maps_frontend_api_key: "",
      google_maps_map_id: "",
      google_oauth_client_id: "",
    }),
    fetchDeletedCityPlaces: vi.fn().mockResolvedValue([]),
    fetchCityTripDays: vi.fn().mockResolvedValue([
      {
        id: 1,
        day_number: 1,
        trip_date: "2027-06-10",
        title: "День 1",
        day_start_time: null,
        start_booking_id: null,
        end_booking_id: null,
        is_accommodation_change_day: false,
        stops_count: 1,
      },
    ]),
    fetchCityDayContext: vi.fn().mockResolvedValue({
      day: {
        id: 1,
        day_number: 1,
        trip_date: "2027-06-10",
        title: "День 1",
        day_start_time: null,
        start_booking_id: null,
        end_booking_id: null,
        is_accommodation_change_day: false,
        suggest_luggage_layer: false,
      },
      weather_and_daylight: {
        date: "2027-06-10",
        base_city_name: "MetroCity",
        base_lat: 40.85,
        base_lng: 14.25,
        sunrise_time: "06:10",
        sunset_time: "20:30",
        dusk_time: "21:00",
        hourly_strip: [],
        has_daytime_rain_risk: false,
      },
      stops: [
        {
          id: 501,
          day_id: 1,
          place_id: 77,
          booking_id: null,
          title: "Monumental Complex of Saint Anne of the Lombards",
          lat: 40.8445,
          lng: 14.2518,
          order_index: 0,
          stop_role: "visit",
          planned_duration_min: 45,
          fixed_time_slot: "17:30",
          calculated_eta: "17:30",
          calculated_etd: "18:15",
          local_weather: null,
          validation_warnings: [],
          suggested_fixes: [],
        },
      ],
      legs: [],
      active_options: [
        {
          id: 77,
          slug: "saint-anne",
          name: "Monumental Complex of Saint Anne of the Lombards",
          lat: 40.8445,
          lng: 14.2518,
          day_number: 0,
          sort_order: 1,
          layer_category: "attraction",
          categories: [{ category: "sight", is_primary: true }],
          status: "planned",
          visit_status: "unvisited",
          is_active_in_route: false,
          is_unplanned: false,
          skip_reason: null,
          postponed_from_day: null,
          postponed_to_day: null,
          open_time: null,
          close_time: null,
          requires_daylight: false,
          planned_duration_min: 45,
          external_links: [],
          arrived_at: null,
          departed_at: null,
          actual_duration_min: null,
          rating: 4.8,
          user_review: null,
          photos: [],
          force_keep_despite_conflict: false,
          created_by: "Tester",
          updated_by: "Tester",
          updated_at: "2027-06-01T10:00:00Z",
        },
        {
          id: 88,
          slug: "hidden-garden",
          name: "Royal Botanical Terrace & Cloister Garden",
          lat: 40.861,
          lng: 14.263,
          day_number: 0,
          sort_order: 2,
          layer_category: "attraction",
          categories: [{ category: "viewpoint", is_primary: true }],
          status: "planned",
          visit_status: "unvisited",
          is_active_in_route: false,
          is_unplanned: false,
          skip_reason: null,
          postponed_from_day: null,
          postponed_to_day: null,
          open_time: null,
          close_time: null,
          requires_daylight: false,
          planned_duration_min: 60,
          external_links: [],
          arrived_at: null,
          departed_at: null,
          actual_duration_min: null,
          rating: 4.7,
          user_review: null,
          photos: [],
          force_keep_despite_conflict: false,
          created_by: "Tester",
          updated_by: "Tester",
          updated_at: "2027-06-01T10:00:00Z",
        },
      ],
      muted_places: [],
      category_layers: {},
      planned_days_by_place_id: { "77": [1] },
    }),
  };
});

function makePlace(id: number, name: string, category = "sight"): Place {
  return {
    id,
    slug: `p-${id}`,
    name,
    lat: 40.845,
    lng: 14.252,
    day_number: 0,
    sort_order: id,
    layer_category: "attraction",
    categories: [{ category, is_primary: true }],
    status: "planned",
    visit_status: "unvisited",
    is_active_in_route: false,
    is_unplanned: false,
    skip_reason: null,
    postponed_from_day: null,
    postponed_to_day: null,
    open_time: null,
    close_time: null,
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
    created_by: "Tester",
    updated_by: "Tester",
    updated_at: "2027-06-01T10:00:00Z",
  };
}

describe("Этап 11 — Многострочные заголовки без truncate, удаление с карты/футера и синхронный автоскролл опций", () => {
  it("рендерит многострочные названия без truncate и бейджи времени/слота с whitespace-nowrap в CityDayTimelineTab и OptionsPoolTab", () => {
    const longName =
      "Monumental Complex of Saint Anne of the Lombards & Renaissance Sacristy";
    const pl = makePlace(50, longName);
    const stop: CityDayStop = {
      id: 301,
      day_id: 1,
      place_id: 50,
      booking_id: null,
      title: longName,
      lat: 40.845,
      lng: 14.252,
      order_index: 0,
      stop_role: "visit",
      planned_duration_min: 45,
      fixed_time_slot: "17:30",
      calculated_eta: "17:30",
      calculated_etd: "18:15",
      local_weather: null,
      validation_warnings: [],
      suggested_fixes: [],
    };

    render(
      <>
        <CityDayTimelineTab
          dayNumber={1}
          allDayNumbers={[1, 2]}
          dayStartTime="09:30"
          stops={[stop]}
          legs={[]}
          placesById={{ 50: pl }}
          availableViaCandidates={[]}
          selectedPlaceId={50}
          onChangeDayStartTime={vi.fn()}
          onMoveStopToDay={vi.fn()}
          onDuplicateStop={vi.fn()}
          onSelectStopFromList={vi.fn()}
          onOpenPlaceDetail={vi.fn()}
          onReorderStops={vi.fn()}
          onUpdateStopMeta={vi.fn()}
          onDeleteStop={vi.fn()}
          onChangeLegMode={vi.fn()}
          onUpdateLegViaPoints={vi.fn()}
          onOpenLiveNavigation={vi.fn()}
          onApplySuggestedFix={vi.fn()}
        />
        <OptionsPoolTab
          dayNumber={1}
          allDayNumbers={[1, 2]}
          activeOptions={[pl]}
          allPlaces={[pl]}
          plannedPlaceIds={new Set([50])}
          plannedDaysByPlaceId={{ "50": [1] }}
          selectedPlaceId={50}
          isMapPinPlacementMode={false}
          onToggleMapPinPlacementMode={vi.fn()}
          onSearchAutocomplete={vi.fn()}
          onCreatePlaceFromSuggestion={vi.fn()}
          onAddPlaceToDay={vi.fn()}
          onSelectOptionPlace={vi.fn()}
        />
      </>
    );

    const stopTitleBtn = screen.getByTestId("city-stop-select-301");
    expect(stopTitleBtn).not.toHaveClass("truncate");
    expect(stopTitleBtn).toHaveClass("break-words");

    // В первой строке заголовка НЕТ селекта «В день...» и кнопки удаления — они перенесены в нижнюю панель действий
    const headerRow = screen.getByTestId("city-stop-header-row-301");
    const actionsRow = screen.getByTestId("city-stop-actions-row-301");
    expect(headerRow).not.toContainElement(
      screen.getByTestId("move-stop-day-select-301")
    );
    expect(actionsRow).toContainElement(
      screen.getByTestId("move-stop-day-select-301")
    );

    // Бейджи времени и слота защищены от разрыва на две строки (whitespace-nowrap shrink-0)
    expect(screen.getByTestId("stop-visit-time-301")).toHaveClass(
      "whitespace-nowrap",
      "shrink-0"
    );
    expect(screen.getByTestId("stop-fixed-slot-badge-301")).toHaveClass(
      "whitespace-nowrap",
      "shrink-0"
    );

    // В OptionsPoolTab заголовок также многострочный без truncate
    const optTitle = screen.getByTestId("option-title-50");
    expect(optTitle).not.toHaveClass("truncate");
    expect(optTitle).toHaveClass("break-words");
  });

  it("позволяет убрать точку из текущего дня и удалить из поездки прямо из мини-карточки карты и из нижнего футера PlaceDetailSheet (не в header)", async () => {
    const pl = makePlace(77, "Scheduled Chapel");
    const pin: ResolvedCityMapPin = {
      key: "stop-501",
      placeId: 77,
      bookingId: null,
      stopId: 501,
      title: pl.name,
      lat: pl.lat,
      lng: pl.lng,
      kind: "plan_stop",
      orderNumber: 2,
      primaryCategory: "sight",
      secondaryCategory: null,
      place: pl,
    };

    const onRemoveFromActiveDayCard = vi.fn().mockResolvedValue(undefined);
    const onSoftDeleteFromCard = vi.fn().mockResolvedValue(undefined);

    render(
      <MapQuickAddPlaceCard
        selection={{ mode: "existing_pin", pin }}
        activeDayNumber={1}
        allDayNumbers={[1, 2]}
        plannedDaysByPlaceId={{ "77": [1] }}
        onAddExistingPlaceToDay={vi.fn()}
        onRemovePlaceFromActiveDay={onRemoveFromActiveDayCard}
        onSoftDeleteExistingPlace={onSoftDeleteFromCard}
        onOpenExistingPlaceDetails={vi.fn()}
        onCreatePlaceFromMap={vi.fn()}
        onClose={vi.fn()}
      />
    );

    // Крестик закрытия находится строго в правом верхнем углу (top-2.5 end-2.5), отдельно от нижнего ряда удаления
    const closeCardBtn = screen.getByTestId("close-map-quick-card-btn");
    const cardDeleteRow = screen.getByTestId("map-quick-card-delete-row");
    expect(closeCardBtn).toHaveClass("top-2.5", "end-2.5");
    expect(cardDeleteRow).not.toContainElement(closeCardBtn);

    fireEvent.click(screen.getByTestId("quick-card-remove-from-day-1"));
    await waitFor(() =>
      expect(onRemoveFromActiveDayCard).toHaveBeenCalledWith(77, 501)
    );

    // Мягкое удаление запланированной точки с карты запрашивает подтверждение
    fireEvent.click(screen.getByTestId("quick-card-delete-from-trip-btn"));
    expect(
      screen.getByTestId("quick-card-confirm-delete-trip")
    ).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("quick-card-confirm-delete-trip-yes"));
    await waitFor(() => expect(onSoftDeleteFromCard).toHaveBeenCalledWith(77));

    // Проверяем PlaceDetailSheet: кнопка удаления находится СТРОГО в нижнем <footer>, а НЕ в <header> рядом с кнопкой закрытия X!
    const onRemoveDayDetail = vi.fn().mockResolvedValue(undefined);
    const onSoftDeleteDetail = vi.fn().mockResolvedValue(undefined);
    const onCloseDetail = vi.fn();

    render(
      <PlaceDetailSheet
        tripSlug="test-trip"
        place={pl}
        activeDayNumber={1}
        scheduledDays={[1]}
        onClose={onCloseDetail}
        onPlaceUpdated={vi.fn()}
        onRemoveFromActiveDay={onRemoveDayDetail}
        onSoftDeletePlace={onSoftDeleteDetail}
        onTimelineRefreshNeeded={vi.fn().mockResolvedValue(undefined)}
        onNotify={vi.fn()}
      />
    );

    const detailHeader = screen.getByTestId("place-detail-header");
    const detailFooter = screen.getByTestId("place-detail-delete-footer");
    const detailDeleteBtn = screen.getByTestId("detail-soft-delete-place-btn");

    expect(detailHeader).toContainElement(
      screen.getByTestId("close-place-detail-btn")
    );
    expect(detailHeader).not.toContainElement(detailDeleteBtn);
    expect(detailFooter).toContainElement(detailDeleteBtn);

    fireEvent.click(screen.getByTestId("detail-remove-from-day-1-btn"));
    await waitFor(() => expect(onRemoveDayDetail).toHaveBeenCalledWith(pl));

    fireEvent.click(detailDeleteBtn);
    fireEvent.click(screen.getByTestId("detail-confirm-delete-yes-btn"));
    await waitFor(() => expect(onSoftDeleteDetail).toHaveBeenCalledWith(pl));
  });

  it("при клике по пину на карте НЕ переключает активную вкладку Маршрут, но подсвечивает карточку в OptionsPoolTab и вызывает scrollIntoView", async () => {
    const scrollSpy = vi.fn();
    const origScroll = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = scrollSpy;

    try {
      const trip: TripSettings = {
        id: 1,
        name: "MetroCity 2027",
        slug: "metrocity-2027",
        trip_mode: "city",
        map_provider: "leaflet",
        base_currency: "EUR",
        start_date: "2027-06-10",
        end_date: "2027-06-11",
        fx_rates: { EUR: 1, USD: 1.08, ILS: 4 },
      };
      const p77 = makePlace(
        77,
        "Monumental Complex of Saint Anne of the Lombards",
        "sight"
      );
      const p88 = makePlace(
        88,
        "Royal Botanical Terrace & Cloister Garden",
        "viewpoint"
      );

      render(
        <CityModeWorkspace
          trip={trip}
          places={[p77, p88]}
          locale="ru"
          onRefreshPlacesAndTrips={vi.fn().mockResolvedValue(undefined)}
          onPlaceUpdatedInList={vi.fn()}
          onNotify={vi.fn()}
        />
      );

      const mapPin88 = await screen.findByTestId("mock-map-pin-88");
      // Включим фильтр «Скрыть уже в плане» в OptionsPoolTab, чтобы убедиться, что выбранная точка p77 все равно не скроется при клике
      fireEvent.click(screen.getByTestId("toggle-hide-planned-options-btn"));

      // Убеждаемся, что открыта вкладка «Маршрут» (timeline видна, pool скрыта классом hidden, но смонтирована в DOM)
      expect(screen.getByTestId("planner-pane-timeline")).toHaveClass("block");
      expect(screen.getByTestId("planner-pane-pool")).toHaveClass("hidden");

      scrollSpy.mockClear();

      // Кликаем по пину #88 на карте при открытой вкладке «Маршрут»
      fireEvent.click(mapPin88);

      // 1. Активная вкладка НЕ переключилась — «Маршрут» остался открытым!
      expect(screen.getByTestId("planner-pane-timeline")).toHaveClass("block");
      expect(screen.getByTestId("planner-pane-pool")).toHaveClass("hidden");

      // 2. Карточка точки #88 в «Пуле опций» получила акцентную подсветку и вызвала scrollIntoView!
      const optionCard88 = screen.getByTestId("option-card-88");
      expect(optionCard88).toHaveClass("ring-2", "ring-primary", "bg-primary/5");
      expect(scrollSpy).toHaveBeenCalled();

      // Кликаем по уже запланированному пину #77 (при активном фильтре «Скрыть уже в плане») -> карточка гарантированно показана и подсвечена!
      fireEvent.click(screen.getByTestId("mock-map-pin-77"));
      const optionCard77 = screen.getByTestId("option-card-77");
      expect(optionCard77).toHaveClass("ring-2", "ring-primary", "bg-primary/5");
      expect(screen.getByTestId("city-stop-card-501")).toHaveClass(
        "ring-2",
        "ring-primary",
        "bg-primary/5"
      );
    } finally {
      Element.prototype.scrollIntoView = origScroll;
    }
  });
});
