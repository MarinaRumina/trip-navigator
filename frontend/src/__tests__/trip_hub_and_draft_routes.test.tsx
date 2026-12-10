/**
 * @module __tests__/trip_hub_and_draft_routes.test
 * Тесты Этапа 6 фронтенда:
 * - Умный выбор стартовой поездки `resolveInitialTripEntry` (активная сегодня -> День K, будущая -> День 1, архив/0 -> Trip Hub);
 * - Починка архивной поездки `slovakia-2026` (`resolveDefaultDayForOpenedTrip` -> День 1, открытые дни в `MapToolbar` и скрытые по умолчанию live-GPS маркеры);
 * - Пошаговый Визард `CreateTripWizardModal` (Шаг 1 параметры -> Шаг 2 импорт Список Google / KML / Брони);
 * - UI черновых переходов `Draft Leg Mode`: бейдж черновых сегментов, кнопка «Рассчитать точный маршрут», перенос остановки в другой день и кнопка «Черновая автогруппировка по дням».
 */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { MapToolbar } from "../components/MapToolbar";
import { TripActionsMenu } from "../components/TripActionsMenu";
import { CreateTripWizardModal } from "../components/hub/CreateTripWizardModal";
import { TripHubView } from "../components/hub/TripHubView";
import { CityDayTimelineTab } from "../components/itinerary/CityDayTimelineTab";
import { OptionsPoolTab } from "../components/itinerary/OptionsPoolTab";
import { TRANSLATIONS } from "../i18n/translations";
import { TripSettings } from "../types";
import {
  isTripArchived,
  resolveDefaultDayForOpenedTrip,
  resolveInitialTripEntry,
} from "../utils/tripSelection";

vi.mock("react-leaflet", async () => {
  return {
    MapContainer: ({ children }: { children: React.ReactNode }) => (
      <div data-testid="mock-leaflet-map">{children}</div>
    ),
    TileLayer: () => null,
    useMap: () => ({ setView: vi.fn() }),
  };
});

vi.mock("../api", async () => {
  const actual = await vi.importActual<typeof import("../api")>("../api");
  return {
    ...actual,
    createNewTrip: vi.fn().mockResolvedValue({
      id: 2,
      name: "Неаполь 2027",
      slug: "neapol-2027",
      trip_mode: "city",
      map_provider: "google",
      base_city_name: "Неаполь",
      base_lat: 40.8518,
      base_lng: 14.2681,
      timezone: "Europe/Rome",
      base_currency: "EUR",
      start_date: "2027-04-10",
      end_date: "2027-04-14",
      fx_rates: { EUR: 1, USD: 1.08, ILS: 4 },
    }),
  };
});

vi.mock("../services/cityModeApi", async () => {
  const actual = await vi.importActual<
    typeof import("../services/cityModeApi")
  >("../services/cityModeApi");
  return {
    ...actual,
    fetchCityPresets: vi.fn().mockResolvedValue([
      {
        city: "Неаполь",
        country: "Италия",
        lat: 40.8518,
        lng: 14.2681,
        timezone: "Europe/Rome",
      },
    ]),
  };
});

const ARCHIVED_SLOVAKIA: TripSettings = {
  id: 1,
  name: "Словакия 2026",
  slug: "slovakia-2026",
  trip_mode: "roadtrip",
  map_provider: "leaflet",
  base_currency: "EUR",
  start_date: "2026-10-24",
  end_date: "2026-10-31",
  fx_rates: { EUR: 1, USD: 1.08, ILS: 4 },
};

describe("Умный выбор стартовой поездки и Архив (tripSelection + TripHubView)", () => {
  it("открывает Trip Hub при наличии только архивных поездок или 0 поездок, ближайшую будущую на Дне 1 и текущую на сегодняшнем дне", () => {
    const today = "2026-12-10";

    // 1. 0 поездок -> Trip Hub
    expect(resolveInitialTripEntry([], today)).toEqual({
      mode: "trip_hub",
      tripSlug: null,
      initialDayNumber: 1,
    });

    // 2. Только архивная slovakia-2026 -> Trip Hub (НЕ открывает завершенную поездку насильно!)
    expect(resolveInitialTripEntry([ARCHIVED_SLOVAKIA], today)).toEqual({
      mode: "trip_hub",
      tripSlug: null,
      initialDayNumber: 1,
    });
    expect(isTripArchived(ARCHIVED_SLOVAKIA, today)).toBe(true);
    // При ручном открытии архивной поездки выбирается строго День 1
    expect(resolveDefaultDayForOpenedTrip(ARCHIVED_SLOVAKIA, today)).toBe(1);

    // 3. Есть две будущие поездки -> выбирается ближайшая будущая на Дне 1
    const futureFar: TripSettings = {
      ...ARCHIVED_SLOVAKIA,
      slug: "rome-may",
      start_date: "2027-05-10",
      end_date: "2027-05-15",
    };
    const futureNear: TripSettings = {
      ...ARCHIVED_SLOVAKIA,
      slug: "naples-apr",
      start_date: "2027-04-02",
      end_date: "2027-04-06",
    };
    expect(
      resolveInitialTripEntry([ARCHIVED_SLOVAKIA, futureFar, futureNear], today)
    ).toEqual({
      mode: "open_trip",
      tripSlug: "naples-apr",
      initialDayNumber: 1,
    });

    // 4. Есть активная поездка сегодня (старт 2026-12-08, сегодня 2026-12-10 -> День 3)
    const activeToday: TripSettings = {
      ...ARCHIVED_SLOVAKIA,
      slug: "vienna-now",
      start_date: "2026-12-08",
      end_date: "2026-12-12",
    };
    expect(
      resolveInitialTripEntry([ARCHIVED_SLOVAKIA, futureNear, activeToday], today)
    ).toEqual({
      mode: "open_trip",
      tripSlug: "vienna-now",
      initialDayNumber: 3,
    });
  });

  it("рендерит TripHubView с разделом Архив прошлых поездок и в MapToolbar скрывает live-GPS по умолчанию", () => {
    const onOpenTrip = vi.fn();
    const onOpenWizard = vi.fn();

    render(
      <TripHubView
        trips={[ARCHIVED_SLOVAKIA]}
        todayIso="2026-12-10"
        onOpenTrip={onOpenTrip}
        onOpenCreateWizard={onOpenWizard}
      />
    );

    expect(screen.getByTestId("hub-archive-section")).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("hub-trip-card-slovakia-2026"));
    expect(onOpenTrip).toHaveBeenCalledWith("slovakia-2026");

    // Проверяем MapToolbar для архивной поездки: День 1..8 видны открыто и тумблер GPS выключен по умолчанию
    const onToggleGps = vi.fn();
    render(
      <MapToolbar
        activeDay={1}
        nearMeMode={false}
        onSelectDay={vi.fn()}
        tripStartDate="2026-10-24"
        tripEndDate="2026-10-31"
        isArchivedTrip={true}
        showArchivedGpsMarkers={false}
        onToggleArchivedGpsMarkers={onToggleGps}
        enabledLayers={{}}
        onToggleLayer={vi.fn()}
        dimPrimaryRoute={false}
        onToggleDimPrimary={vi.fn()}
        t={TRANSLATIONS.ru}
      />
    );

    expect(screen.getByTestId("day-tab-btn-1")).toBeInTheDocument();
    const gpsBtn = screen.getByTestId("toggle-archived-gps-btn");
    expect(gpsBtn).toHaveAttribute("aria-pressed", "false");
    fireEvent.click(gpsBtn);
    expect(onToggleGps).toHaveBeenCalledTimes(1);
  });
});

describe("Визард создания поездки и UI чернового/точного маршрута", () => {
  it("проходит Шаг 1 -> Шаг 2 (Импорт KML/KMZ, Список Google, Брони) в CreateTripWizardModal", async () => {
    const onReady = vi.fn().mockResolvedValue(undefined);
    render(
      <CreateTripWizardModal
        isOpen={true}
        activeUserName="Марина"
        onClose={vi.fn()}
        onTripCreatedAndReady={onReady}
        onNotify={vi.fn()}
      />
    );

    const presetBtn = await screen.findByTestId("wizard-city-preset-Неаполь");
    fireEvent.click(presetBtn);
    fireEvent.click(screen.getByTestId("wizard-submit-step1-btn"));

    await waitFor(() => {
      expect(screen.getByTestId("wizard-import-tab-kml")).toBeInTheDocument();
    });
    fireEvent.click(screen.getByTestId("wizard-import-tab-kml"));
    expect(screen.getByTestId("wizard-kml-file-input")).toBeInTheDocument();

    fireEvent.click(screen.getByTestId("wizard-finish-open-trip-btn"));
    await waitFor(() => expect(onReady).toHaveBeenCalledTimes(1));
  });

  it("отображает кнопку Рассчитать точный маршрут с бейджем черновых переходов, перенос в другой день и автогруппировку", () => {
    const onCalcExactDay = vi.fn().mockResolvedValue(undefined);
    const onCalcExactLeg = vi.fn().mockResolvedValue(undefined);
    const onMoveDay = vi.fn().mockResolvedValue(undefined);

    render(
      <CityDayTimelineTab
        dayNumber={1}
        allDayNumbers={[1, 2, 3]}
        dayStartTime="09:00"
        draftLegsCount={1}
        stops={[
          {
            id: 10,
            day_id: 1,
            place_id: 101,
            booking_id: null,
            title: "Капелла Сансеверо",
            lat: 40.8492,
            lng: 14.2548,
            order_index: 0,
            stop_role: "visit",
            planned_duration_min: 60,
            fixed_time_slot: null,
            calculated_eta: "09:00",
            calculated_etd: "10:00",
            local_weather: null,
            validation_warnings: [],
            suggested_fixes: [],
          },
          {
            id: 11,
            day_id: 1,
            place_id: 102,
            booking_id: null,
            title: "Собор Дуомо",
            lat: 40.8525,
            lng: 14.2595,
            order_index: 1,
            stop_role: "visit",
            planned_duration_min: 60,
            fixed_time_slot: null,
            calculated_eta: "10:12",
            calculated_etd: "11:12",
            local_weather: null,
            validation_warnings: [],
            suggested_fixes: [],
          },
        ]}
        legs={[
          {
            id: 501,
            day_id: 1,
            from_stop_id: 10,
            to_stop_id: 11,
            transport_mode: "walk",
            duration_min: 12,
            distance_m: 780,
            elevation_gain_m: 10,
            encoded_polyline: null,
            estimation_source: "draft_haversine",
            leg_warnings: [],
            via_points: [],
          },
        ]}
        placesById={{}}
        availableViaCandidates={[]}
        selectedPlaceId={null}
        onChangeDayStartTime={vi.fn()}
        onCalculateExactDayRoute={onCalcExactDay}
        onCalculateExactLeg={onCalcExactLeg}
        onMoveStopToDay={onMoveDay}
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
    );

    expect(screen.getByTestId("draft-legs-count-badge")).toHaveTextContent("1");
    expect(screen.getByTestId("leg-501-draft-badge")).toHaveTextContent(
      "Черновик"
    );

    fireEvent.click(screen.getByTestId("calculate-exact-day-route-btn"));
    expect(onCalcExactDay).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId("leg-501-calc-exact-btn"));
    expect(onCalcExactLeg).toHaveBeenCalledWith(501);

    fireEvent.change(screen.getByTestId("move-stop-day-select-10"), {
      target: { value: "2" },
    });
    expect(onMoveDay).toHaveBeenCalledWith(10, 2);

    // Проверяем кнопку Черновая автогруппировка во вкладке OptionsPoolTab
    const onAutoGroup = vi.fn().mockResolvedValue(undefined);
    render(
      <OptionsPoolTab
        dayNumber={1}
        allDayNumbers={[1, 2, 3]}
        activeOptions={[
          {
            id: 300,
            slug: "castel",
            name: "Кастель-дель-Ово",
            lat: 40.828,
            lng: 14.247,
            day_number: 0,
            sort_order: 1,
            layer_category: "attraction",
            status: "planned",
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
            rating: null,
            user_review: null,
            photos: [],
            force_keep_despite_conflict: false,
            created_by: "Марина",
            updated_by: "Марина",
            updated_at: "2026-12-10T00:00:00Z",
          },
        ]}
        allPlaces={[]}
        plannedPlaceIds={new Set()}
        isMapPinPlacementMode={false}
        onToggleMapPinPlacementMode={vi.fn()}
        onSearchAutocomplete={vi.fn()}
        onCreatePlaceFromSuggestion={vi.fn()}
        onAddPlaceToDay={vi.fn()}
        onRunAutoGroupDraft={onAutoGroup}
        onSelectOptionPlace={vi.fn()}
      />
    );

    fireEvent.click(screen.getByTestId("run-draft-auto-group-btn"));
    expect(onAutoGroup).toHaveBeenCalledTimes(1);
  });

  it("в режиме city открывает из меню шапки универсальную модалку Импорт мест и броней вместо старого KML", () => {
    const onOpenCityImports = vi.fn();
    const onTriggerKml = vi.fn();

    const cityTrip: TripSettings = {
      ...ARCHIVED_SLOVAKIA,
      slug: "neapol-12-2026",
      name: "Неаполь 12-2026",
      trip_mode: "city",
    };

    render(
      <TripActionsMenu
        trips={[cityTrip]}
        activeTripSlug="neapol-12-2026"
        onSelectTrip={vi.fn()}
        onOpenNewTrip={vi.fn()}
        onOpenCityImportsModal={onOpenCityImports}
        onTriggerKmlUpload={onTriggerKml}
        onOpenStats={vi.fn()}
        t={TRANSLATIONS.ru}
      />
    );

    fireEvent.click(screen.getByTestId("trip-actions-menu-btn"));
    expect(screen.queryByTestId("trip-menu-import-kml")).toBeNull();
    const cityImpBtn = screen.getByTestId("trip-menu-open-city-imports");
    expect(cityImpBtn).toHaveTextContent("Импорт мест и броней");
    fireEvent.click(cityImpBtn);
    expect(onOpenCityImports).toHaveBeenCalledTimes(1);
    expect(onTriggerKml).not.toHaveBeenCalled();
  });
});
