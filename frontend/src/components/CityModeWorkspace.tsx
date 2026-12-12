/**
 * Единое рабочее пространство городского режима TripPilot 2.0 (`CityModeWorkspace`).
 *
 * Архитектурные гарантии:
 * - Экземпляр карты `<MapViewport />` постоянно смонтирован в DOM и никогда не размонтируется
 *   при смене вкладок `Маршрут дня / Пул опций`, движении мобильной шторки `Bottom Sheet`,
 *   открытии карточки `PlaceDetailSheet` или переключении в полевой режим `Walk Mode` (`0` лишних `Map Load`);
 * - Split-View на десктопе (`lg:flex-row`, панель слева `lg:w-[420px]`) и 3-уровневый
 *   `Bottom Sheet` на смартфоне (`20%` обзор карты, `50%` карта + список, `90%` полный список).
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ListOrdered, Sparkles } from "lucide-react";
import {
  addStopToCityDay,
  calculateExactCityDayRoute,
  createCityPlace,
  deleteCityDayStop,
  duplicateCityDayStop,
  fetchCityDayContext,
  fetchCityTripDays,
  fetchDeletedCityPlaces,
  fetchGoogleNativePoiDetails,
  fetchLegLiveNavigationLink,
  fetchOsmPoiFallbackDetails,
  fetchPlacesAutocomplete,
  fetchPublicClientConfig,
  forceEnrichCityPlace,
  moveCityStopToDay,
  patchCityDayMeta,
  patchCityDayStop,
  patchCityPlace,
  patchCityRouteLeg,
  patchTripSettingsV2,
  reorderCityDayStops,
  runDraftAutoGroupingByDays,
} from "../services/cityModeApi";
import {
  clearCityDayStopsApi,
  createIntercityTransfer,
  dismissDayScheduleWarning,
  fetchTripBookings,
  fetchTripLogisticsReconciliation,
  skipDayCheckinBeforeSlot,
  syncPreArrivalLogistics,
  TripLogisticsReconciliation,
} from "../services/ticketsAndImportsApi";
import { Place, SupportedLocale, TripSettings, UserAccount } from "../types";
import {
  AutocompleteSuggestion,
  BookingConflictItem,
  BookingItem,
  CityDayStop,
  CityLegViaPoint,
  CityMapLayerId,
  CitySuggestedFix,
  CityTransportMode,
  CityTripDaySummary,
  DayContextResponse,
  MapProviderId,
  PlaceCategoryCode,
  PublicClientConfig,
} from "../types/cityMode";
import { extractApiErrorMessage } from "../utils/apiError";
import { fetchNativePoiViaBrowserGoogleSdk } from "../utils/browserGooglePoiResolver";
import {
  DEFAULT_ENABLED_CITY_LAYERS,
  ResolvedCityMapPin,
  resolveVisibleCityMapPins,
} from "../utils/cityLayerFilters";
import { CityDayTimelineTab } from "./itinerary/CityDayTimelineTab";
import { CityDayTopBar } from "./itinerary/CityDayTopBar";
import {
  HeaderHotelQuickContext,
  ResolvedDayStayOption,
} from "./itinerary/DayHotelQuickPopover";
import { OptionsPoolTab } from "./itinerary/OptionsPoolTab";
import { LogisticsReconciliationCard } from "./itinerary/LogisticsReconciliationCard";
import { TripImportsAndMembersModal } from "./itinerary/TripImportsAndMembersModal";
import { CityCameraFocusRequest } from "./map/LeafletCityMapAdapter";
import { MapQuickSelectionState } from "./map/MapQuickAddPlaceCard";
import { MapViewport } from "./map/MapViewport";
import { PlaceDetailSheet } from "./place/PlaceDetailSheet";
import { NearbyFreeHourModal } from "./walkmode/NearbyFreeHourModal";
import { WalkModeHUD } from "./walkmode/WalkModeHUD";

export type MobileSheetSnapLevel = 20 | 50 | 90;

export interface CityModeWorkspaceProps {
  trip: TripSettings;
  userAccount?: UserAccount | null;
  activeUserName?: string;
  initialDayNumber?: number;
  openImportsSignal?: number;
  places: Place[];
  locale: SupportedLocale;
  onRefreshPlacesAndTrips: () => Promise<void>;
  onPlaceUpdatedInList: (updated: Place) => void;
  onOpenTripSettingsModal?: () => void;
  onHeaderHotelContextChange?: (ctx: HeaderHotelQuickContext | null) => void;
  onActiveDayChange?: (dayNumber: number) => void;
  onNotify: (msg: string) => void;
}

const SNAP_HEIGHT_CLASS: Record<MobileSheetSnapLevel, string> = {
  20: "h-[20vh]",
  50: "h-[50vh]",
  90: "h-[88vh]",
};

/**
 * Рендерит адаптивное рабочее пространство для поездок с `trip_mode === 'city'`.
 */
export const CityModeWorkspace: React.FC<CityModeWorkspaceProps> = ({
  trip,
  userAccount,
  activeUserName,
  initialDayNumber = 1,
  openImportsSignal = 0,
  places,
  locale,
  onRefreshPlacesAndTrips,
  onPlaceUpdatedInList,
  onOpenTripSettingsModal,
  onHeaderHotelContextChange,
  onActiveDayChange,
  onNotify,
}) => {
  const [publicConfig, setPublicConfig] = useState<PublicClientConfig | null>(
    null
  );
  const [days, setDays] = useState<CityTripDaySummary[]>([]);
  const [activeDayNumber, setActiveDayNumber] =
    useState<number>(initialDayNumber);
  const [dayContext, setDayContext] = useState<DayContextResponse | null>(null);
  const [bookings, setBookings] = useState<BookingItem[]>([]);
  const [bookingConflicts, setBookingConflicts] = useState<
    BookingConflictItem[]
  >([]);
  const [logisticsReconciliation, setLogisticsReconciliation] =
    useState<TripLogisticsReconciliation | null>(null);

  const [enabledLayers, setEnabledLayers] = useState<
    Record<CityMapLayerId, boolean>
  >(DEFAULT_ENABLED_CITY_LAYERS);
  const [mapProvider, setMapProvider] = useState<MapProviderId>(
    trip.map_provider || "google"
  );
  const [activePlannerTab, setActivePlannerTab] = useState<"timeline" | "pool">(
    "timeline"
  );
  const [mobileSnap, setMobileSnap] = useState<MobileSheetSnapLevel>(20);
  const [isWalkMode, setIsWalkMode] = useState(false);

  const [selectedPlaceId, setSelectedPlaceId] = useState<number | null>(null);
  const [detailPlaceId, setDetailPlaceId] = useState<number | null>(null);
  const [quickMapSelection, setQuickMapSelection] =
    useState<MapQuickSelectionState | null>(null);
  const [isCalculatingExact, setIsCalculatingExact] = useState(false);
  const [isAutoGrouping, setIsAutoGrouping] = useState(false);
  const [isMapPinPlacementMode, setIsMapPinPlacementMode] = useState(false);
  const [isImportsModalOpen, setIsImportsModalOpen] = useState(false);
  const [isNearbyModalOpen, setIsNearbyModalOpen] = useState(false);
  const [deletedPlaces, setDeletedPlaces] = useState<Place[]>([]);

  const [fitDayTrigger, setFitDayTrigger] = useState(0);
  const [focusRequest, setFocusRequest] =
    useState<CityCameraFocusRequest | null>(null);
  const focusSeqRef = useRef(0);

  useEffect(() => {
    setMapProvider(trip.map_provider || "google");
    setActiveDayNumber(initialDayNumber);
    setQuickMapSelection(null);
  }, [trip.slug, trip.map_provider, initialDayNumber]);

  useEffect(() => {
    if (openImportsSignal > 0) {
      setIsImportsModalOpen(true);
    }
  }, [openImportsSignal]);

  useEffect(() => {
    onActiveDayChange?.(activeDayNumber);
  }, [activeDayNumber, onActiveDayChange]);

  useEffect(() => {
    fetchPublicClientConfig()
      .then(setPublicConfig)
      .catch(() => setPublicConfig(null));
  }, []);

  const loadDaysAndBookings = useCallback(async () => {
    try {
      const [daysList, bookingsRes, reconRes] = await Promise.all([
        fetchCityTripDays(trip.slug),
        fetchTripBookings(trip.slug).catch(() => ({ items: [], conflicts: [] })),
        fetchTripLogisticsReconciliation(trip.slug).catch(() => null),
      ]);
      setDays(daysList);
      setBookings(bookingsRes.items || []);
      setBookingConflicts(bookingsRes.conflicts || []);
      setLogisticsReconciliation(reconRes);
      if (
        daysList.length > 0 &&
        !daysList.some((d) => d.day_number === activeDayNumber)
      ) {
        setActiveDayNumber(daysList[0].day_number);
      }
    } catch {
      /* офлайн-режим */
    }
  }, [trip.slug, activeDayNumber]);

  const loadDayContext = useCallback(async () => {
    try {
      const ctx = await fetchCityDayContext(trip.slug, activeDayNumber);
      setDayContext(ctx);
      // Слой «Багаж» по умолчанию всегда выключен (false) — пользователь включает его вручную при необходимости
    } catch {
      /* офлайн-режим */
    }
  }, [trip.slug, activeDayNumber]);

  const loadDeletedPlaces = useCallback(async () => {
    try {
      const removed = await fetchDeletedCityPlaces(trip.slug);
      setDeletedPlaces(removed);
    } catch {
      /* офлайн-режим */
    }
  }, [trip.slug]);

  useEffect(() => {
    void loadDaysAndBookings();
  }, [loadDaysAndBookings]);

  useEffect(() => {
    void loadDayContext();
  }, [loadDayContext]);

  useEffect(() => {
    void loadDeletedPlaces();
  }, [loadDeletedPlaces]);

  const placesById = useMemo(() => {
    const map: Record<number, Place> = {};
    places.forEach((p) => {
      map[p.id] = p;
    });
    (dayContext?.active_options || []).forEach((p) => {
      if (!map[p.id]) map[p.id] = p;
    });
    (dayContext?.muted_places || []).forEach((m) => {
      if (!map[m.place.id]) map[m.place.id] = m.place;
    });
    return map;
  }, [places, dayContext]);

  const bookingsById = useMemo(() => {
    const map: Record<number, BookingItem> = {};
    bookings.forEach((b) => {
      map[b.id] = b;
    });
    return map;
  }, [bookings]);

  const visiblePins = useMemo(
    () =>
      resolveVisibleCityMapPins(
        dayContext,
        enabledLayers,
        placesById,
        bookingsById
      ),
    [dayContext, enabledLayers, placesById, bookingsById]
  );

  const plannedPlaceIds = useMemo(() => {
    const ids = new Set<number>();
    (dayContext?.stops || []).forEach((s) => {
      if (s.place_id) ids.add(s.place_id);
    });
    return ids;
  }, [dayContext]);

  const defaultCenter: [number, number] = useMemo(() => {
    if (dayContext?.weather_and_daylight) {
      return [
        dayContext.weather_and_daylight.base_lat,
        dayContext.weather_and_daylight.base_lng,
      ];
    }
    if (trip.base_lat && trip.base_lng) {
      return [trip.base_lat, trip.base_lng];
    }
    const firstStop = dayContext?.stops[0];
    if (firstStop) return [firstStop.lat, firstStop.lng];
    const firstPlace = places[0];
    if (firstPlace) return [firstPlace.lat, firstPlace.lng];
    return [48.2082, 16.3738];
  }, [dayContext, trip.base_lat, trip.base_lng, places]);

  const triggerFocus = (lat: number, lng: number, source: "pin" | "list") => {
    focusSeqRef.current += 1;
    setFocusRequest({ lat, lng, source, seq: focusSeqRef.current });
  };

  // Клик по ЛЮБОМУ нашему маркеру на карте (любого слоя и категории):
  // - если правая панель с описанием закрыта: НЕ меняет зум и положение камеры, открывает плашку + В Д1..ДK и Детали;
  // - если правая панель с описанием уже открыта: переключает описание на этот пин и центрирует его в видимом поле карты!
  const handleSelectPinOnMap = (pin: ResolvedCityMapPin) => {
    if (pin.placeId) {
      setSelectedPlaceId(pin.placeId);
      setQuickMapSelection({ mode: "existing_pin", pin });
      if (detailPlaceId !== null) {
        setDetailPlaceId(pin.placeId);
        triggerFocus(pin.lat, pin.lng, "list");
        return;
      }
    }
    triggerFocus(pin.lat, pin.lng, "pin");
  };

  // Клик по нативному объекту POI на подложке Google Maps (event.placeId):
  // 1) серверный Quota Guard + 30-дневный кэш (IPv4);
  // 2) при 403 / 502 / 503 серверного ключа — браузерный SDK (google.maps.places.Place / PlacesService) без красного баннера;
  // 3) при отказе браузерного SDK — бесплатный резервный фоллбэк OpenStreetMap (Overpass 30 м + Nominatim с кэшем в SQLite);
  // 4) красный баннер ошибки выводится ТОЛЬКО если все 3 источника не смогли вернуть данные объекта.
  const handleSelectNativePoiOnMap = async (
    googlePlaceId: string,
    lat: number,
    lng: number
  ) => {
    setIsMapPinPlacementMode(false);
    setQuickMapSelection({
      mode: "native_poi",
      googlePlaceId,
      lat,
      lng,
      isLoading: true,
      details: null,
      errorMessage: null,
    });

    const attachExistingId = (cand: typeof quickMapSelection extends never ? never : NonNullable<Extract<MapQuickSelectionState, { mode: "native_poi" }>["details"]>) => {
      if (cand.existing_place_id) return cand;
      const existingMatch = Object.values(placesById).find(
        (p) =>
          (googlePlaceId && p.google_place_id === googlePlaceId) ||
          (cand.lat !== null &&
            cand.lng !== null &&
            Math.abs(p.lat - cand.lat) < 0.00025 &&
            Math.abs(p.lng - cand.lng) < 0.00025 &&
            p.name.trim().toLowerCase() === cand.name.trim().toLowerCase())
      );
      return existingMatch
        ? { ...cand, existing_place_id: existingMatch.id }
        : cand;
    };

    try {
      const details = await fetchGoogleNativePoiDetails(
        trip.slug,
        googlePlaceId,
        { lat, lng },
        locale
      );
      const resolved = attachExistingId(details);
      setQuickMapSelection((prev) =>
        prev && prev.mode === "native_poi" && prev.googlePlaceId === googlePlaceId
          ? { ...prev, isLoading: false, details: resolved, errorMessage: null }
          : prev
      );
      if (resolved.existing_place_id) {
        setSelectedPlaceId(resolved.existing_place_id);
      }
      return;
    } catch (serverErr) {
      // Шаг 2: Браузерный Google Maps Places SDK (ключ карты авторизован для localhost / домена)
      const browserDetails = await fetchNativePoiViaBrowserGoogleSdk(
        googlePlaceId,
        { lat, lng }
      );
      if (browserDetails && browserDetails.name) {
        const mergedBrowserDetails = attachExistingId(browserDetails);
        setQuickMapSelection((prev) =>
          prev &&
          prev.mode === "native_poi" &&
          prev.googlePlaceId === googlePlaceId
            ? {
                ...prev,
                isLoading: false,
                details: mergedBrowserDetails,
                errorMessage: null,
              }
            : prev
        );
        if (mergedBrowserDetails.existing_place_id) {
          setSelectedPlaceId(mergedBrowserDetails.existing_place_id);
        }
        return;
      }

      // Шаг 3: Бесплатный резервный фоллбэк OpenStreetMap в радиусе 30 м (с кэшем в SQLite)
      try {
        const osmDetails = await fetchOsmPoiFallbackDetails(
          trip.slug,
          { lat, lng },
          googlePlaceId,
          locale
        );
        if (osmDetails && osmDetails.name) {
          const mergedOsmDetails = attachExistingId(osmDetails);
          setQuickMapSelection((prev) =>
            prev &&
            prev.mode === "native_poi" &&
            prev.googlePlaceId === googlePlaceId
              ? {
                  ...prev,
                  isLoading: false,
                  details: mergedOsmDetails,
                  errorMessage: null,
                }
              : prev
          );
          if (mergedOsmDetails.existing_place_id) {
            setSelectedPlaceId(mergedOsmDetails.existing_place_id);
          }
          return;
        }
      } catch {
        /* OSM также не нашел именованный объект в 30 м — переходим к честной ошибке */
      }

      const reason = extractApiErrorMessage(serverErr);
      setQuickMapSelection((prev) =>
        prev && prev.mode === "native_poi" && prev.googlePlaceId === googlePlaceId
          ? {
              ...prev,
              isLoading: false,
              details: null,
              errorMessage: `Не удалось получить сведения об объекте Google Maps: ${reason}`,
            }
          : prev
      );
    }
  };

  const allDayNumbers = useMemo(
    () => (days.length > 0 ? days.map((d) => d.day_number) : [1]),
    [days]
  );

  const draftLegsCount = useMemo(() => {
    if (typeof dayContext?.draft_legs_count === "number") {
      return dayContext.draft_legs_count;
    }
    return (dayContext?.legs || []).filter(
      (l) =>
        l.estimation_source === "draft_haversine" ||
        l.estimation_source === "haversine_fallback"
    ).length;
  }, [dayContext]);

  const handleCalculateExactRoute = async (legId?: number) => {
    setIsCalculatingExact(true);
    try {
      const next = await calculateExactCityDayRoute(
        trip.slug,
        activeDayNumber,
        legId
      );
      setDayContext(next);
      onNotify(
        legId
          ? "Переход уточнен через Google Routes API"
          : `Точный маршрут Дня ${activeDayNumber} рассчитан`
      );
    } catch (e) {
      onNotify(`Не удалось рассчитать точный маршрут: ${(e as Error).message}`);
    } finally {
      setIsCalculatingExact(false);
    }
  };

  const handleAddOptionToTargetDay = async (
    placeId: number,
    targetDay: number = activeDayNumber
  ) => {
    try {
      const res = await addStopToCityDay(trip.slug, targetDay, {
        place_id: placeId,
      });
      setQuickMapSelection(null);
      if (targetDay === activeDayNumber) {
        setDayContext(res);
      } else {
        await loadDayContext();
      }
      await loadDaysAndBookings();
      onNotify(`Место добавлено в День ${targetDay} (черновой режим • 0 API)`);
    } catch (e) {
      onNotify(`Не удалось добавить в день: ${(e as Error).message}`);
    }
  };

  const handleRunAutoGroup = async () => {
    setIsAutoGrouping(true);
    try {
      const res = await runDraftAutoGroupingByDays(trip.slug, activeDayNumber);
      if (res.context) setDayContext(res.context);
      await loadDaysAndBookings();
      onNotify(
        res.assigned_count > 0
          ? `Черновая автогруппировка: распределено ${res.assigned_count} точек по дням (0 запросов API)`
          : "Все доступные достопримечательности уже распределены по дням"
      );
      if (res.assigned_count > 0) {
        setActivePlannerTab("timeline");
      }
    } catch (e) {
      onNotify(`Ошибка автогруппировки: ${(e as Error).message}`);
    } finally {
      setIsAutoGrouping(false);
    }
  };

  const handleRemovePlaceFromActiveDay = async (
    placeId: number,
    explicitStopId?: number | null
  ) => {
    const dayStops = dayContext?.stops || [];
    const targetStop =
      (explicitStopId
        ? dayStops.find((s) => s.id === explicitStopId)
        : null) ||
      dayStops.find(
        (s) =>
          s.place_id === placeId &&
          s.stop_role !== "anchor_start" &&
          s.stop_role !== "anchor_end"
      ) ||
      dayStops.find((s) => s.place_id === placeId);

    if (!targetStop) {
      onNotify(`Эта точка не стоит в маршруте Дня ${activeDayNumber}`);
      return;
    }

    try {
      const next = await deleteCityDayStop(
        trip.slug,
        activeDayNumber,
        targetStop.id
      );
      setDayContext(next);
      setQuickMapSelection(null);
      await loadDaysAndBookings();
      onNotify(`Точка убрана из маршрута Дня ${activeDayNumber}`);
    } catch (e) {
      onNotify(
        `Не удалось убрать точку из дня: ${extractApiErrorMessage(e)}`
      );
    }
  };

  const handleSoftDeletePlaceById = async (placeId: number) => {
    const pl = placesById[placeId];
    if (pl) {
      await handleSoftDeletePlace(pl);
      return;
    }
    try {
      await patchCityPlace(trip.slug, placeId, { is_deleted: true });
      if (selectedPlaceId === placeId) setSelectedPlaceId(null);
      if (detailPlaceId === placeId) setDetailPlaceId(null);
      setQuickMapSelection(null);
      await onRefreshPlacesAndTrips();
      await loadDayContext();
      await loadDaysAndBookings();
      await loadDeletedPlaces();
      onNotify("Место удалено из поездки");
    } catch (e) {
      onNotify(`Не удалось удалить место: ${extractApiErrorMessage(e)}`);
    }
  };

  const handleSoftDeletePlace = async (targetPlace: Place) => {
    try {
      await patchCityPlace(trip.slug, targetPlace.id, { is_deleted: true });
      if (selectedPlaceId === targetPlace.id) setSelectedPlaceId(null);
      if (detailPlaceId === targetPlace.id) setDetailPlaceId(null);
      setQuickMapSelection(null);
      await onRefreshPlacesAndTrips();
      await loadDayContext();
      await loadDaysAndBookings();
      await loadDeletedPlaces();
      onNotify(
        `«${targetPlace.name}» удалено из опций (повторный импорт списка его не вернет)`
      );
    } catch (e) {
      onNotify(`Не удалось удалить место: ${extractApiErrorMessage(e)}`);
    }
  };

  const handleRestoreDeletedPlace = async (targetPlace: Place) => {
    try {
      const restored = await patchCityPlace(trip.slug, targetPlace.id, {
        is_deleted: false,
      });
      onPlaceUpdatedInList(restored);
      await onRefreshPlacesAndTrips();
      await loadDayContext();
      await loadDeletedPlaces();
      onNotify(`«${targetPlace.name}» восстановлено в Пул опций`);
    } catch (e) {
      onNotify(`Не удалось восстановить место: ${extractApiErrorMessage(e)}`);
    }
  };

  const handleDuplicateStop = async (
    stopId: number,
    position: "after" | "end" = "after"
  ) => {
    try {
      const next = await duplicateCityDayStop(
        trip.slug,
        activeDayNumber,
        stopId,
        position
      );
      setDayContext(next);
      await loadDaysAndBookings();
      onNotify(
        position === "end"
          ? "Копия точки добавлена в конец маршрута дня (0 API)"
          : "Копия точки добавлена сразу ниже (0 API)"
      );
    } catch (e) {
      onNotify(`Не удалось дублировать точку: ${extractApiErrorMessage(e)}`);
    }
  };

  const openDetailAndCenterOnVisibleMap = (placeId: number) => {
    setDetailPlaceId(placeId);
    setSelectedPlaceId(placeId);
    const pl = placesById[placeId];
    if (pl) {
      triggerFocus(pl.lat, pl.lng, "list");
    }
  };

  // Клик по карточке в списке: мягкий panTo относительно видимого поля карты (зум до 15 только если был мелким < 14)
  const handleSelectStopFromList = (stop: CityDayStop) => {
    if (stop.place_id) {
      setSelectedPlaceId(stop.place_id);
      setDetailPlaceId(stop.place_id);
    }
    triggerFocus(stop.lat, stop.lng, "list");
  };

  const handleChangeProvider = async (nextProvider: MapProviderId) => {
    setMapProvider(nextProvider);
    try {
      await patchTripSettingsV2(trip.slug, { map_provider: nextProvider });
    } catch {
      /* игнорируем при офлайне */
    }
  };

  const handleOpenLiveNavigation = async (legId: number) => {
    const requestAndOpen = async (coords?: { lat: number; lng: number }) => {
      try {
        const res = await fetchLegLiveNavigationLink(trip.slug, legId, coords);
        window.open(res.navigation_url, "_blank", "noopener,noreferrer");
      } catch (e) {
        onNotify(`Не удалось построить ссылку навигации: ${(e as Error).message}`);
      }
    };

    if (typeof navigator !== "undefined" && navigator.geolocation) {
      navigator.geolocation.getCurrentPosition(
        (pos) =>
          void requestAndOpen({
            lat: pos.coords.latitude,
            lng: pos.coords.longitude,
          }),
        () => void requestAndOpen(),
        { timeout: 3000, maximumAge: 60000 }
      );
    } else {
      await requestAndOpen();
    }
  };

  const handleApplySuggestedFix = async (fix: CitySuggestedFix) => {
    try {
      if (fix.fix_type === "switch_leg_mode" && fix.leg_id && fix.to_mode) {
        const nextCtx = await patchCityRouteLeg(trip.slug, fix.leg_id, {
          transport_mode: fix.to_mode,
        });
        setDayContext(nextCtx);
        onNotify(`Переход переключен на ${fix.to_mode}`);
        return;
      }
      if (
        fix.fix_type === "swap_stops" &&
        fix.stop_id &&
        fix.swap_with_stop_id &&
        dayContext
      ) {
        const ids = dayContext.stops.map((s) => s.id);
        const idxA = ids.indexOf(fix.stop_id);
        const idxB = ids.indexOf(fix.swap_with_stop_id);
        if (idxA >= 0 && idxB >= 0) {
          ids[idxA] = fix.swap_with_stop_id;
          ids[idxB] = fix.stop_id;
          const nextCtx = await reorderCityDayStops(
            trip.slug,
            activeDayNumber,
            ids
          );
          setDayContext(nextCtx);
          onNotify("Точки поменяны местами");
        }
        return;
      }
      if (
        fix.fix_type === "replace_with_option" &&
        fix.stop_id &&
        fix.replacement_place_id &&
        dayContext
      ) {
        const targetStop = dayContext.stops.find((s) => s.id === fix.stop_id);
        const targetIdx = targetStop?.order_index;
        await deleteCityDayStop(trip.slug, activeDayNumber, fix.stop_id);
        const nextCtx = await addStopToCityDay(trip.slug, activeDayNumber, {
          place_id: fix.replacement_place_id,
          order_index: targetIdx,
          planned_duration_min: fix.planned_duration_min || 60,
        });
        setDayContext(nextCtx);
        onNotify(`Заменено на «${fix.replacement_name || "новую точку"}»`);
      }
    } catch (e) {
      onNotify(`Не удалось применить решение: ${(e as Error).message}`);
    }
  };

  // Клик в режиме «+ Точка» или правый клик (contextmenu) на карте: открывает карточку и фоном подтягивает данные ближайшего объекта из OSM (30 м)
  const handleMapPinDrop = (lat: number, lng: number) => {
    setIsMapPinPlacementMode(false);
    setQuickMapSelection({
      mode: "custom_coords",
      lat,
      lng,
    });
    void fetchOsmPoiFallbackDetails(trip.slug, { lat, lng }, null, locale)
      .then((osm) => {
        if (!osm?.name) return;
        setQuickMapSelection((prev) =>
          prev &&
          prev.mode === "custom_coords" &&
          prev.lat === lat &&
          prev.lng === lng
            ? {
                mode: "custom_coords",
                lat,
                lng,
                osmSuggestedDetails: osm,
              }
            : prev
        );
      })
      .catch(() => {
        /* если в 30 м нет объекта OSM — оставляем пустое поле ввода названия */
      });
  };

  const handleCreatePlaceFromMapCard = async (params: {
    name: string;
    lat: number;
    lng: number;
    category: PlaceCategoryCode;
    googlePlaceId?: string | null;
    address?: string | null;
    officialWebsite?: string | null;
    googleMapsUrl?: string | null;
    rating?: number | null;
    logistics?: Record<string, unknown> | null;
    requestAiEnrich?: boolean;
    source: "google_poi" | "map_pin";
    targetDayNumber: number | null;
  }) => {
    try {
      const created = await createCityPlace(trip.slug, {
        name: params.name,
        lat: params.lat,
        lng: params.lng,
        google_place_id: params.googlePlaceId || undefined,
        address: params.address || undefined,
        official_website: params.officialWebsite || undefined,
        google_maps_url: params.googleMapsUrl || undefined,
        rating: params.rating ?? undefined,
        logistics: params.logistics || undefined,
        source: params.source,
        categories: [params.category],
        primary_category: params.category,
      });
      setQuickMapSelection(null);
      setSelectedPlaceId(created.id);

      if (params.requestAiEnrich) {
        onNotify(`«${created.name}» сохранено — запрашиваем часы работы и справку у ИИ...`);
        try {
          const enriched = await forceEnrichCityPlace(trip.slug, created.id, {
            enrich_logistics: true,
            enrich_practical_tips: true,
            enrich_story: false,
          });
          onPlaceUpdatedInList(enriched);
          await onRefreshPlacesAndTrips();
          await loadDayContext();
          setDetailPlaceId(enriched.id);
          triggerFocus(enriched.lat, enriched.lng, "list");
          onNotify(`Справка и расписание для «${enriched.name}» обновлены ИИ`);
          return;
        } catch (aiErr) {
          await onRefreshPlacesAndTrips();
          await loadDayContext();
          setDetailPlaceId(created.id);
          triggerFocus(created.lat, created.lng, "list");
          onNotify(
            `Точка сохранена, но ИИ-справку получить не удалось: ${extractApiErrorMessage(
              aiErr
            )}`
          );
          return;
        }
      }

      if (params.targetDayNumber !== null) {
        const nextCtx = await addStopToCityDay(
          trip.slug,
          params.targetDayNumber,
          { place_id: created.id }
        );
        if (params.targetDayNumber === activeDayNumber) {
          setDayContext(nextCtx);
          setActivePlannerTab("timeline");
        }
        await onRefreshPlacesAndTrips();
        await loadDaysAndBookings();
        if (params.targetDayNumber !== activeDayNumber) {
          await loadDayContext();
        }
        onNotify(
          `«${created.name}» добавлено в День ${params.targetDayNumber} (черновой режим • 0 Routes API)`
        );
      } else {
        await onRefreshPlacesAndTrips();
        await loadDayContext();
        onNotify(`«${created.name}» сохранено в пул опций`);
      }
    } catch (e) {
      onNotify(`Не удалось сохранить точку с карты: ${extractApiErrorMessage(e)}`);
    }
  };

  const handleFocusHotelOnMapAndDetails = (stay: ResolvedDayStayOption) => {
    setEnabledLayers((prev) => ({ ...prev, plan: true }));
    const lat = stay.matchedPlace?.lat ?? stay.booking.lat;
    const lng = stay.matchedPlace?.lng ?? stay.booking.lng;
    if (lat !== null && lng !== null) {
      triggerFocus(lat, lng, "list");
    }
    if (stay.matchedPlace) {
      setSelectedPlaceId(stay.matchedPlace.id);
      setDetailPlaceId(stay.matchedPlace.id);
    } else {
      setIsImportsModalOpen(true);
    }
  };

  const handleAddHotelToCurrentDay = async (stay: ResolvedDayStayOption) => {
    try {
      if (stay.matchedPlace) {
        await handleAddOptionToTargetDay(stay.matchedPlace.id, activeDayNumber);
        setActivePlannerTab("timeline");
        return;
      }
      const nextCtx = await addStopToCityDay(trip.slug, activeDayNumber, {
        booking_id: stay.booking.id,
      });
      setDayContext(nextCtx);
      setActivePlannerTab("timeline");
      await loadDaysAndBookings();
      onNotify(`Отель «${stay.booking.title}» добавлен в День ${activeDayNumber}`);
    } catch (e) {
      onNotify(`Не удалось добавить отель в маршрут дня: ${extractApiErrorMessage(e)}`);
    }
  };

  const handleCreateFromSuggestion = async (
    sug: AutocompleteSuggestion,
    addToCurrentDay: boolean
  ) => {
    try {
      const created = await createCityPlace(trip.slug, {
        name: sug.main_text || sug.full_text,
        lat: defaultCenter[0],
        lng: defaultCenter[1],
        google_place_id: sug.google_place_id,
        address: sug.secondary_text || sug.full_text,
        source: "autocomplete",
        categories: ["sight"],
        primary_category: "sight",
      });
      if (addToCurrentDay) {
        const nextCtx = await addStopToCityDay(trip.slug, activeDayNumber, {
          place_id: created.id,
        });
        setDayContext(nextCtx);
        setActivePlannerTab("timeline");
      }
      await onRefreshPlacesAndTrips();
      await loadDayContext();
      onNotify(`Добавлено: «${created.name}»`);
    } catch (e) {
      onNotify(`Не удалось добавить место: ${(e as Error).message}`);
    }
  };

  const activeDaySummaryForHeader = useMemo(
    () => days.find((d) => d.day_number === activeDayNumber) || null,
    [days, activeDayNumber]
  );

  const focusHotelHandlerRef = useRef(handleFocusHotelOnMapAndDetails);
  focusHotelHandlerRef.current = handleFocusHotelOnMapAndDetails;
  const addHotelHandlerRef = useRef(handleAddHotelToCurrentDay);
  addHotelHandlerRef.current = handleAddHotelToCurrentDay;

  useEffect(() => {
    if (!onHeaderHotelContextChange) return;
    onHeaderHotelContextChange({
      activeDay: activeDaySummaryForHeader,
      bookings,
      places: Object.values(placesById),
      onFocusHotelOnMapAndDetails: (st) => focusHotelHandlerRef.current(st),
      onAddHotelToCurrentDay: async (st) => {
        await addHotelHandlerRef.current(st);
      },
    });
  }, [
    onHeaderHotelContextChange,
    activeDaySummaryForHeader,
    bookings,
    placesById,
  ]);

  useEffect(() => {
    return () => {
      onHeaderHotelContextChange?.(null);
    };
  }, [onHeaderHotelContextChange]);

  const detailPlace = detailPlaceId ? placesById[detailPlaceId] || null : null;

  return (
    <div
      data-testid="city-mode-workspace"
      className="flex-1 flex flex-col w-full h-full overflow-hidden bg-background"
    >
      {/* Верхняя панель дня: дни, активный Отель дня, погода, закат, импорт, Walk Mode */}
      <CityDayTopBar
        days={days}
        activeDayNumber={activeDayNumber}
        onSelectDay={(d) => {
          setActiveDayNumber(d);
          setSelectedPlaceId(null);
          setQuickMapSelection(null);
        }}
        weatherAndDaylight={dayContext?.weather_and_daylight || null}
        bookings={bookings}
        places={Object.values(placesById)}
        onFocusHotelOnMapAndDetails={handleFocusHotelOnMapAndDetails}
        onAddHotelToCurrentDay={handleAddHotelToCurrentDay}
        isWalkMode={isWalkMode}
        onToggleWalkMode={setIsWalkMode}
        onOpenImportsAndMembers={() => setIsImportsModalOpen(true)}
      />

      {/* Рабочая область: слева панель на десктопе / снизу 3-snap шторка на мобильном + постоянно смонтированная карта */}
      <div className="flex-1 relative flex flex-col lg:flex-row overflow-hidden">
        {!isWalkMode && (
          <aside
            data-testid="city-planner-sheet"
            className={`order-2 lg:order-1 w-full lg:w-[420px] lg:h-full ${SNAP_HEIGHT_CLASS[mobileSnap]} shrink-0 bg-card border-t lg:border-t-0 lg:border-e border-border flex flex-col z-[500] transition-all`}
          >
            {/* Мобильный переключатель 3 уровней Bottom Sheet (20% / 50% / 90%) */}
            <div className="lg:hidden flex items-center justify-center gap-1.5 py-1.5 border-b border-border bg-surface text-[11px]">
              {([20, 50, 90] as MobileSheetSnapLevel[]).map((lvl) => (
                <button
                  key={lvl}
                  type="button"
                  data-testid={`sheet-snap-${lvl}`}
                  onClick={() => setMobileSnap(lvl)}
                  className={`px-2.5 py-0.5 rounded-full font-semibold ${
                    mobileSnap === lvl
                      ? "bg-accent text-accent-foreground"
                      : "bg-card text-muted-foreground border border-border"
                  }`}
                >
                  {lvl}%
                </button>
              ))}
            </div>

            {/* Переключатель вкладок «Маршрут дня» / «Пул опций» */}
            <div className="grid grid-cols-2 gap-1 p-2 border-b border-border bg-surface text-xs font-bold">
              <button
                type="button"
                data-testid="tab-btn-timeline"
                onClick={() => setActivePlannerTab("timeline")}
                className={`inline-flex items-center justify-center gap-1.5 py-1.5 rounded-xl transition-colors ${
                  activePlannerTab === "timeline"
                    ? "bg-card text-foreground shadow-sm border border-border"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                <ListOrdered className="w-3.5 h-3.5 text-primary" />
                <span>Маршрут ({dayContext?.stops.length || 0})</span>
              </button>
              <button
                type="button"
                data-testid="tab-btn-options-pool"
                onClick={() => setActivePlannerTab("pool")}
                className={`inline-flex items-center justify-center gap-1.5 py-1.5 rounded-xl transition-colors ${
                  activePlannerTab === "pool"
                    ? "bg-card text-foreground shadow-sm border border-border"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                <Sparkles className="w-3.5 h-3.5 text-primary" />
                <span>
                  Пул опций ({dayContext?.active_options?.length || 0})
                </span>
              </button>
            </div>

            <div className="flex-1 overflow-y-auto">
              {/* Обе вкладки постоянно смонтированы в DOM (переключение через hidden), чтобы подсветка и позиция прокрутки мгновенно выставлялись при клике на карту без смены активной вкладки! */}
              <div
                data-testid="planner-pane-timeline"
                className={activePlannerTab === "timeline" ? "block" : "hidden"}
              >
                <div className="px-3 pt-2">
                  <LogisticsReconciliationCard
                    reconciliation={logisticsReconciliation}
                    activeDayNumber={activeDayNumber}
                    onSyncPreArrival={async () => {
                      const res = await syncPreArrivalLogistics(trip.slug, true);
                      setLogisticsReconciliation(res.reconciliation);
                      onNotify(
                        `План синхронизирован с прилетом: обновлено дней ${res.updated_days}, возвращено в пул ${res.returned_stops}`
                      );
                      await loadDaysAndBookings();
                      await loadDayContext();
                    }}
                    onCreateIntercityTransfer={async (params) => {
                      const res = await createIntercityTransfer(trip.slug, {
                        day_number: params.dayNumber,
                        transfer_kind: params.transferKind,
                        departure_time: params.departureTime,
                        status: "draft",
                      });
                      setLogisticsReconciliation(res.reconciliation);
                      onNotify(`Переезд «${res.booking.title}» добавлен в цепочку дня`);
                      await loadDaysAndBookings();
                      await loadDayContext();
                    }}
                    onSkipCheckinBeforeSlot={async (dNum) => {
                      const res = await skipDayCheckinBeforeSlot(trip.slug, dNum);
                      setLogisticsReconciliation(res.reconciliation);
                      onNotify("Заезд в отель перед слотом пропущен");
                      await loadDayContext();
                    }}
                    onOpenBookingsModal={() => setIsImportsModalOpen(true)}
                  />
                </div>
                <CityDayTimelineTab
                  dayNumber={activeDayNumber}
                  allDayNumbers={allDayNumbers}
                  dayStartTime={dayContext?.day.day_start_time ?? null}
                  transportBounds={dayContext?.day.transport_bounds ?? null}
                  scheduleWarnings={dayContext?.day.schedule_warnings || []}
                  stops={dayContext?.stops || []}
                  legs={dayContext?.legs || []}
                  draftLegsCount={draftLegsCount}
                  isCalculatingExactRoute={isCalculatingExact}
                  placesById={placesById}
                  availableViaCandidates={Object.values(placesById)}
                  selectedPlaceId={selectedPlaceId}
                  isActiveTab={activePlannerTab === "timeline"}
                  onChangeDayStartTime={async (t) => {
                    const next = await patchCityDayMeta(
                      trip.slug,
                      activeDayNumber,
                      { day_start_time: t }
                    );
                    setDayContext(next);
                  }}
                  onCalculateExactDayRoute={() => handleCalculateExactRoute()}
                  onCalculateExactLeg={(legId) =>
                    handleCalculateExactRoute(legId)
                  }
                  onMoveStopToDay={async (stopId, targetDay) => {
                    const next = await moveCityStopToDay(
                      trip.slug,
                      activeDayNumber,
                      stopId,
                      targetDay
                    );
                    setDayContext(next);
                    await loadDaysAndBookings();
                    onNotify(`Точка перенесена в День ${targetDay} (0 API)`);
                  }}
                  onDuplicateStop={handleDuplicateStop}
                  onSelectStopFromList={handleSelectStopFromList}
                  onOpenPlaceDetail={(pid) => openDetailAndCenterOnVisibleMap(pid)}
                  onReorderStops={async (ids) => {
                    const next = await reorderCityDayStops(
                      trip.slug,
                      activeDayNumber,
                      ids
                    );
                    setDayContext(next);
                  }}
                  onUpdateStopMeta={async (stopId, payload) => {
                    const next = await patchCityDayStop(
                      trip.slug,
                      activeDayNumber,
                      stopId,
                      payload
                    );
                    setDayContext(next);
                    await onRefreshPlacesAndTrips();
                  }}
                  onDeleteStop={async (stopId) => {
                    const next = await deleteCityDayStop(
                      trip.slug,
                      activeDayNumber,
                      stopId
                    );
                    setDayContext(next);
                    await loadDaysAndBookings();
                  }}
                  onChangeLegMode={async (legId, mode: CityTransportMode) => {
                    const next = await patchCityRouteLeg(trip.slug, legId, {
                      transport_mode: mode,
                    });
                    setDayContext(next);
                  }}
                  onUpdateLegViaPoints={async (
                    legId,
                    viaPoints: CityLegViaPoint[]
                  ) => {
                    const next = await patchCityRouteLeg(trip.slug, legId, {
                      via_points: viaPoints,
                    });
                    setDayContext(next);
                  }}
                  onOpenLiveNavigation={handleOpenLiveNavigation}
                  onApplySuggestedFix={handleApplySuggestedFix}
                  onDismissScheduleWarning={async (warningId) => {
                    try {
                      const next = await dismissDayScheduleWarning(
                        trip.slug,
                        activeDayNumber,
                        warningId
                      );
                      setDayContext(next);
                      await loadDaysAndBookings();
                    } catch (e) {
                      onNotify(
                        `Не удалось скрыть пометку: ${extractApiErrorMessage(e)}`
                      );
                    }
                  }}
                  onAddRepeatVisitFromScheduleWarning={async (notice) => {
                    if (!notice.place_id) return;
                    try {
                      await addStopToCityDay(trip.slug, activeDayNumber, {
                        place_id: notice.place_id,
                      });
                      const next = await dismissDayScheduleWarning(
                        trip.slug,
                        activeDayNumber,
                        notice.id
                      );
                      setDayContext(next);
                      await loadDaysAndBookings();
                      onNotify(
                        `Повторное посещение «${notice.place_name}» добавлено в День ${activeDayNumber}`
                      );
                    } catch (e) {
                      onNotify(
                        `Не удалось добавить повторное посещение: ${extractApiErrorMessage(
                          e
                        )}`
                      );
                    }
                  }}
                  onClearDayStops={async (keepPurchasedTickets) => {
                    try {
                      const res = await clearCityDayStopsApi(
                        trip.slug,
                        activeDayNumber,
                        keepPurchasedTickets
                      );
                      setDayContext(res.context);
                      await loadDaysAndBookings();
                      onNotify(
                        `Маршрут Дня ${activeDayNumber} очищен: убрано остановок ${res.removed_stops_count} (места сохранены в Пуле опций)`
                      );
                    } catch (e) {
                      onNotify(
                        `Не удалось очистить маршрут дня: ${extractApiErrorMessage(
                          e
                        )}`
                      );
                    }
                  }}
                />
              </div>

              <div
                data-testid="planner-pane-pool"
                className={activePlannerTab === "pool" ? "block" : "hidden"}
              >
                <OptionsPoolTab
                  dayNumber={activeDayNumber}
                  allDayNumbers={allDayNumbers}
                  activeOptions={dayContext?.active_options || []}
                  allPlaces={places}
                  plannedPlaceIds={plannedPlaceIds}
                  plannedDaysByPlaceId={
                    dayContext?.planned_days_by_place_id || {}
                  }
                  selectedPlaceId={selectedPlaceId}
                  isActiveTab={activePlannerTab === "pool"}
                  isMapPinPlacementMode={isMapPinPlacementMode}
                  isAutoGrouping={isAutoGrouping}
                  onToggleMapPinPlacementMode={() =>
                    setIsMapPinPlacementMode((v) => !v)
                  }
                  onSearchAutocomplete={(q, token) =>
                    fetchPlacesAutocomplete(trip.slug, q, token, locale)
                  }
                  onCreatePlaceFromSuggestion={handleCreateFromSuggestion}
                  onAddPlaceToDay={handleAddOptionToTargetDay}
                  onRunAutoGroupDraft={handleRunAutoGroup}
                  onSelectOptionPlace={(pl) => {
                    setSelectedPlaceId(pl.id);
                    setDetailPlaceId(pl.id);
                    triggerFocus(pl.lat, pl.lng, "list");
                  }}
                  deletedPlaces={deletedPlaces}
                  onSoftDeletePlace={handleSoftDeletePlace}
                  onRestoreDeletedPlace={handleRestoreDeletedPlace}
                />
              </div>
            </div>
          </aside>
        )}

        {/* Постоянно смонтированный контейнер карты (никогда не размонтируется!) */}
        <div className="order-1 lg:order-2 flex-1 relative min-h-[220px]">
          <MapViewport
            dayKey={`${trip.slug}-day-${activeDayNumber}`}
            activeDayNumber={activeDayNumber}
            activeDayDate={dayContext?.day.trip_date || null}
            defaultCenter={defaultCenter}
            preferredProvider={mapProvider}
            publicConfig={publicConfig}
            enabledLayers={enabledLayers}
            onToggleLayer={(layerId) =>
              setEnabledLayers((prev) => ({
                ...prev,
                [layerId]: !prev[layerId],
              }))
            }
            onChangeProvider={handleChangeProvider}
            pins={visiblePins}
            legs={dayContext?.legs || []}
            selectedPlaceId={selectedPlaceId}
            focusRequest={focusRequest}
            fitDayTrigger={fitDayTrigger}
            onFitEntireDay={() => setFitDayTrigger((c) => c + 1)}
            isMapPinPlacementMode={isMapPinPlacementMode}
            onToggleMapPinMode={() => {
              setQuickMapSelection(null);
              setIsMapPinPlacementMode((v) => !v);
            }}
            onCancelMapPinMode={() => setIsMapPinPlacementMode(false)}
            onSelectPin={handleSelectPinOnMap}
            onMapPinDrop={handleMapPinDrop}
            onSelectNativePoi={(gpid, lat, lng) =>
              void handleSelectNativePoiOnMap(gpid, lat, lng)
            }
            quickMapSelection={quickMapSelection}
            plannedDaysByPlaceId={dayContext?.planned_days_by_place_id || {}}
            allDayNumbers={allDayNumbers}
            onQuickAddOptionToDay={handleAddOptionToTargetDay}
            onQuickRemovePlaceFromActiveDay={handleRemovePlaceFromActiveDay}
            onQuickSoftDeletePlace={handleSoftDeletePlaceById}
            onCreatePlaceFromMap={handleCreatePlaceFromMapCard}
            onOpenOptionDetails={(pid) => {
              setQuickMapSelection(null);
              openDetailAndCenterOnVisibleMap(pid);
            }}
            onDismissQuickOption={() => setQuickMapSelection(null)}
            isDetailSheetOpen={Boolean(detailPlace)}
            isWalkMode={isWalkMode}
            locale={locale}
          />

          {isWalkMode && (
            <WalkModeHUD
              tripSlug={trip.slug}
              stops={dayContext?.stops || []}
              legs={dayContext?.legs || []}
              placesById={placesById}
              weatherAndDaylight={dayContext?.weather_and_daylight || null}
              onOpenLiveLegNavigation={handleOpenLiveNavigation}
              onMarkStopVisited={async (stopId) => {
                const next = await patchCityDayStop(
                  trip.slug,
                  activeDayNumber,
                  stopId,
                  { visit_status: "visited" }
                );
                setDayContext(next);
                await onRefreshPlacesAndTrips();
                onNotify("Точка отмечена как посещенная");
              }}
              onOpenPlaceDetail={(pid) => openDetailAndCenterOnVisibleMap(pid)}
              onOpenNearbyRadar={() => setIsNearbyModalOpen(true)}
            />
          )}
        </div>
      </div>

      {/* Оверлей карточки места (открывается поверх без размонтирования карты) */}
      <PlaceDetailSheet
        tripSlug={trip.slug}
        place={detailPlace}
        baseCurrency={trip.base_currency}
        activeDayNumber={activeDayNumber}
        scheduledDays={
          detailPlace
            ? dayContext?.planned_days_by_place_id?.[String(detailPlace.id)] || []
            : []
        }
        onClose={() => setDetailPlaceId(null)}
        onPlaceUpdated={(updated) => {
          onPlaceUpdatedInList(updated);
          void loadDayContext();
        }}
        onRemoveFromActiveDay={(pl) => handleRemovePlaceFromActiveDay(pl.id)}
        onSoftDeletePlace={handleSoftDeletePlace}
        onTimelineRefreshNeeded={async () => {
          await onRefreshPlacesAndTrips();
          await loadDayContext();
        }}
        onNotify={onNotify}
      />

      {/* Радар «Свободный час / Что открыто рядом сейчас» */}
      <NearbyFreeHourModal
        isOpen={isNearbyModalOpen}
        tripSlug={trip.slug}
        fallbackCoords={{ lat: defaultCenter[0], lng: defaultCenter[1] }}
        onClose={() => setIsNearbyModalOpen(false)}
        onInsertAsNextStep={async (placeId) => {
          const nextUnvisitedIdx = (dayContext?.stops || []).findIndex((st) => {
            if (st.stop_role === "anchor_start") return false;
            const pl = st.place_id ? placesById[st.place_id] : undefined;
            return pl?.visit_status !== "visited";
          });
          const insertIdx =
            nextUnvisitedIdx >= 0
              ? nextUnvisitedIdx
              : (dayContext?.stops.length || 0);
          const next = await addStopToCityDay(trip.slug, activeDayNumber, {
            place_id: placeId,
            order_index: insertIdx,
          });
          setDayContext(next);
          onNotify("Локация вставлена следующим шагом маршрута");
        }}
      />

      {/* Модалка импорта списков Google Maps, броней и участников */}
      <TripImportsAndMembersModal
        isOpen={isImportsModalOpen}
        tripSlug={trip.slug}
        activeDayNumber={activeDayNumber}
        trip={trip}
        userAccount={userAccount}
        activeUserName={activeUserName}
        hasGoogleListPlaces={places.some((p) => p.source === "google_list")}
        initialSavedListUrl={trip.google_saved_list_url}
        mapProvider={mapProvider}
        bookings={bookings}
        bookingConflicts={bookingConflicts}
        onClose={() => setIsImportsModalOpen(false)}
        onChangeMapProvider={handleChangeProvider}
        onOpenTripSettingsModal={onOpenTripSettingsModal}
        onDataSynced={async () => {
          await onRefreshPlacesAndTrips();
          await loadDaysAndBookings();
          await loadDayContext();
          await loadDeletedPlaces();
        }}
        onNotify={onNotify}
      />
    </div>
  );
};
