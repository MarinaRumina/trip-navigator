/**
 * Интерактивная карта маршрута `MapView` на базе `react-leaflet` + OpenStreetMap.
 * Поддерживает:
 * - Авто-зум (`fitBounds`) ТОЛЬКО при переключении вкладки дня (`День 1`..`День 8`) через `MapViewportController`.
 * - Двустороннюю подсветку пинов и карточек списка (`focusedPlaceId`) и плавный наезд (`flyTo`, zoom >= 16).
 * - Отрисовку и интерактивный выбор отдельных сегментов маршрута (`A -> B`) с подсветкой обеих точек без синей рамки фокуса.
 * - Обратный геокодинг координат клика через Nominatim (`/reverse`) с категорией объекта без залипания текста поиска.
 * - Снятие выделения с маршрута при клике в произвольную точку карты и плавное приближение к месту клика.
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import {
  CircleMarker,
  MapContainer,
  Marker,
  Polyline,
  Popup,
  TileLayer,
  Tooltip,
} from "react-leaflet";
import { BookOpen, Car, Footprints, Layers, MapPin, Route, X } from "lucide-react";
import { reverseGeocodePoint } from "../api";
import { TranslationDictionary } from "../i18n/translations";
import {
  ConsensusLocation,
  LayerCategory,
  Place,
  PlaceLayer,
  RouteSegmentGroup,
  RouteStopETA,
  TransportMode,
} from "../types";
import { calculateDistanceMeters } from "../utils/navigationLinks";
import { MapFloatingControls } from "./MapFloatingControls";
import { MapPreviewOverlay, PreviewPinState } from "./MapPreviewOverlay";
import { MapToolbar, PitStopCandidate } from "./MapToolbar";
import { MapViewportController } from "./MapViewportController";
import {
  DEFAULT_PLACE_LAYERS,
  PlaceRatingPriceBadges,
  getLayerColorHex,
} from "./PlaceLayerSelector";

export interface MapViewProps {
  tripSlug?: string;
  tripStartDate?: string;
  tripEndDate?: string;
  isArchivedTrip?: boolean;
  showArchivedGpsMarkers?: boolean;
  onToggleArchivedGpsMarkers?: () => void;
  places: Place[];
  layers?: PlaceLayer[];
  onCreateCustomLayer?: (payload: {
    title_ru: string;
    default_duration_min: number;
    default_transport_mode: TransportMode;
  }) => Promise<PlaceLayer | void>;
  activeDay: number | null;
  nearMeMode: boolean;
  onSelectDay: (day: number | null, nearMe?: boolean) => void;
  wcCoffeeCorridorMode?: boolean;
  onToggleWcCoffeeCorridor?: () => void;
  routeGeometry: [number, number][];
  routeStops?: RouteStopETA[];
  focusedPlaceId?: number | null;
  selectedLegStopId?: number | null;
  onFocusPlace?: (place: Place) => void;
  onSelectLeg?: (stopPlaceId: number | null) => void;
  onClearSelection?: () => void;
  routeGroups?: RouteSegmentGroup[];
  selectedPlaceIds?: number[];
  selectedGroupId?: number | null;
  isMultiSelectMode?: boolean;
  onSelectGroup?: (groupId: number | null) => void;
  onSelectPlaceMulti?: (
    place: Place,
    modifiers: { ctrlKey: boolean; metaKey: boolean; shiftKey: boolean }
  ) => void;
  onLongPressPlace?: (place: Place) => void;
  onInsertShapingWaypoint?: (
    lat: number,
    lng: number,
    prevPlaceId: number | null,
    nextPlaceId: number | null,
    customName?: string
  ) => Promise<void>;
  onMovePlace?: (place: Place, lat: number, lng: number) => Promise<void>;
  consensus: ConsensusLocation | null;
  onManualFixGps: (lat: number, lng: number) => Promise<void>;
  onAddUnplannedPlace: (
    name: string,
    lat: number,
    lng: number,
    navigateImmediately: boolean,
    targetDay?: number,
    targetSortOrder?: number,
    layerCategory?: LayerCategory
  ) => Promise<void>;
  onOpenPlaceModal: (place: Place) => void;
  previewPlaceId?: number | null;
  onTryInRoute: (placeId: number | null) => void;
  t: TranslationDictionary;
}

/**
 * Отображает интерактивную карту маршрута с сегментами дорог, пинами и превью-маркером.
 *
 * @param props Свойства `MapViewProps`.
 * @returns JSX-элемент блока карты.
 */
export const MapView: React.FC<MapViewProps> = ({
  tripSlug = "slovakia-2026",
  tripStartDate,
  tripEndDate,
  isArchivedTrip = false,
  showArchivedGpsMarkers = false,
  onToggleArchivedGpsMarkers,
  places,
  layers = DEFAULT_PLACE_LAYERS,
  onCreateCustomLayer,
  activeDay,
  nearMeMode,
  onSelectDay,
  wcCoffeeCorridorMode: externalWcCoffeeMode,
  onToggleWcCoffeeCorridor: externalToggleWcCoffee,
  routeGeometry,
  routeStops = [],
  focusedPlaceId = null,
  selectedLegStopId = null,
  onFocusPlace,
  onSelectLeg,
  onClearSelection,
  routeGroups = [],
  selectedPlaceIds = [],
  selectedGroupId = null,
  isMultiSelectMode = false,
  onSelectGroup,
  onSelectPlaceMulti,
  onLongPressPlace,
  onInsertShapingWaypoint,
  onMovePlace,
  consensus,
  onManualFixGps,
  onAddUnplannedPlace,
  onOpenPlaceModal,
  previewPlaceId = null,
  onTryInRoute,
  t,
}) => {
  const [enabledLayers, setEnabledLayers] = useState<Record<string, boolean>>({
    attraction: true,
    viewpoint: true,
    parking: true,
    waypoint: true,
    snack: true,
    meal: true,
    hotel: true,
    entertainment: true,
    shopping: true,
    logistics: true,
    main: true,
    optional: true,
    food: true,
  });
  const [dimPrimaryRoute, setDimPrimaryRoute] = useState(false);
  const [internalWcCoffeeMode, setInternalWcCoffeeMode] = useState(false);
  const wcCoffeeCorridorMode =
    externalWcCoffeeMode !== undefined
      ? externalWcCoffeeMode
      : internalWcCoffeeMode;
  const handleToggleWcCoffee = () => {
    if (externalToggleWcCoffee) {
      externalToggleWcCoffee();
    } else {
      setInternalWcCoffeeMode((v) => !v);
    }
  };
  const [fixingGpsMode, setFixingGpsMode] = useState(false);
  const [locateUserTrigger, setLocateUserTrigger] = useState(0);
  const [searchQuery, setSearchQuery] = useState("");
  const [previewPin, setPreviewPin] = useState<PreviewPinState | null>(null);
  const isDraggingMarkerRef = useRef(false);
  const leafletMapRef = useRef<L.Map | null>(null);

  const shapingNodeIcon = useMemo(
    () =>
      L.divIcon({
        className: "shaping-point-icon",
        html: `<div style="width:18px;height:18px;border-radius:9999px;background:#f59e0b;border:3px solid #ffffff;box-shadow:0 2px 6px rgba(0,0,0,0.45);cursor:grab;" title="Потяните на нужную дорогу"></div>`,
        iconSize: [18, 18],
        iconAnchor: [9, 9],
      }),
    []
  );

  // Автоматическая очистка previewPin при переключении табов дней
  useEffect(() => {
    setPreviewPin(null);
  }, [activeDay, nearMeMode]);

  // Закрытие previewPin по нажатию клавиши Escape
  useEffect(() => {
    if (!previewPin) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setPreviewPin(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [previewPin]);

  const toggleLayer = (cat: LayerCategory) => {
    if (cat === "main" || cat === "attraction") return;
    setEnabledLayers((prev) => ({
      ...prev,
      [cat]: prev[cat] === false ? true : false,
    }));
  };

  const handleMapClick = async (lat: number, lng: number) => {
    if (fixingGpsMode) {
      await onManualFixGps(lat, lng);
      setFixingGpsMode(false);
      return;
    }

    // Сохраняем контекст выбранного сегмента A -> B ТОЛЬКО если он был выделен в момент клика
    const activeLegPrevId =
      selectedLegStopId !== null
        ? routeStops.find((s) => s.place_id === selectedLegStopId)?.prev_place_id ??
          null
        : null;
    const activeLegNextId = selectedLegStopId !== null ? selectedLegStopId : null;

    // Немедленно снимаем выделение со старой точки маршрута и участка дороги
    onClearSelection?.();
    onSelectLeg?.(null);

    const roundedLat = Number(lat.toFixed(5));
    const roundedLng = Number(lng.toFixed(5));
    const fallbackName = `Точка на карте (${lat.toFixed(3)}, ${lng.toFixed(
      3
    )})`;

    // Никогда не берем старый текст из строки поиска при клике по карте!
    setPreviewPin({
      lat: roundedLat,
      lng: roundedLng,
      name: fallbackName,
      placeTypeLabel: "Определяем место...",
      resolvingName: true,
      insertAfterPlaceId: activeLegPrevId,
      nextPlaceId: activeLegNextId,
    });

    try {
      const geo = await reverseGeocodePoint(tripSlug, roundedLat, roundedLng);
      const resolvedTitle = geo?.formatted_title || geo?.name || fallbackName;
      const resolvedType = geo?.place_type_label || "Локация";
      setPreviewPin((prev) =>
        prev && prev.lat === roundedLat && prev.lng === roundedLng
          ? {
              ...prev,
              name: resolvedTitle,
              placeTypeLabel: resolvedType,
              resolvingName: false,
              suggestedLayerCategory:
                geo?.suggested_layer_category || "attraction",
              rating: geo?.rating ?? null,
              reviewsCount: geo?.reviews_count ?? null,
              priceLevel: geo?.price_level ?? null,
            }
          : prev
      );
    } catch {
      setPreviewPin((prev) =>
        prev && prev.lat === roundedLat && prev.lng === roundedLng
          ? { ...prev, placeTypeLabel: "Координаты", resolvingName: false }
          : prev
      );
    }
  };

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) return;
    const matched = places.find((p) =>
      p.name.toLowerCase().includes(searchQuery.trim().toLowerCase())
    );
    if (matched) {
      setPreviewPin(null);
      onFocusPlace?.(matched);
      onOpenPlaceModal(matched);
      return;
    }
    onClearSelection?.();
    setPreviewPin({
      lat: consensus?.lat || 48.95,
      lng: consensus?.lng || 19.55,
      name: searchQuery.trim(),
      placeTypeLabel: "Поиск",
    });
  };

  const focusedPlace = useMemo(
    () => places.find((p) => p.id === focusedPlaceId) || null,
    [places, focusedPlaceId]
  );

  // Поиск проверенных кафе, заправок и салашей с туалетом и кофе в радиусе 5 км от текущей точки / активного маршрута
  const pitStopCandidates = useMemo<PitStopCandidate[]>(() => {
    const anchors: Array<[number, number]> = [];
    if (focusedPlace) {
      anchors.push([focusedPlace.lat, focusedPlace.lng]);
    }
    if (consensus) {
      anchors.push([consensus.lat, consensus.lng]);
    }
    const dayActive = places.filter(
      (p) =>
        (activeDay === null || p.day_number === activeDay) &&
        p.is_active_in_route &&
        p.status !== "skipped"
    );
    dayActive.forEach((p) => anchors.push([p.lat, p.lng]));
    if (anchors.length === 0) {
      places
        .filter((p) => p.is_active_in_route)
        .forEach((p) => anchors.push([p.lat, p.lng]));
    }

    const found: PitStopCandidate[] = [];
    for (const p of places) {
      if (p.status === "skipped") continue;
      const isSanitaryStop =
        (Boolean(p.has_wc) && Boolean(p.has_coffee)) ||
        ["snack", "meal", "food"].includes(p.layer_category);
      if (!isSanitaryStop) continue;

      let minMeters = Infinity;
      for (const [alat, alng] of anchors) {
        const d = calculateDistanceMeters(alat, alng, p.lat, p.lng);
        if (d < minMeters) minMeters = d;
      }
      if (minMeters <= 5000) {
        found.push({
          place: p,
          distanceKm: Number((minMeters / 1000).toFixed(2)),
        });
      }
    }
    found.sort((a, b) => a.distanceKm - b.distanceKm);
    return found.slice(0, 10);
  }, [places, focusedPlace, consensus, activeDay]);

  const pitStopIdsSet = useMemo(
    () => new Set<number>(pitStopCandidates.map((c) => c.place.id)),
    [pitStopCandidates]
  );

  const filteredPlaces = useMemo(
    () =>
      places.filter((p) => {
        if (wcCoffeeCorridorMode && pitStopIdsSet.has(p.id)) {
          return true;
        }
        if (enabledLayers[p.layer_category] === false) return false;
        if (nearMeMode && consensus) {
          return (
            calculateDistanceMeters(
              consensus.lat,
              consensus.lng,
              p.lat,
              p.lng
            ) <= 25000
          );
        }
        if (activeDay !== null) {
          return p.day_number === activeDay;
        }
        return true;
      }),
    [
      places,
      wcCoffeeCorridorMode,
      pitStopIdsSet,
      enabledLayers,
      nearMeMode,
      consensus,
      activeDay,
    ]
  );

  const dayBoundsPlaces = useMemo(
    () =>
      activeDay !== null
        ? filteredPlaces.filter((p) => p.day_number === activeDay)
        : filteredPlaces,
    [filteredPlaces, activeDay]
  );

  const selectedLegStop = useMemo(
    () => routeStops.find((s) => s.place_id === selectedLegStopId) || null,
    [routeStops, selectedLegStopId]
  );

  const dayGroups = useMemo(
    () =>
      activeDay !== null
        ? routeGroups.filter((g) => g.day_number === activeDay)
        : [],
    [routeGroups, activeDay]
  );

  const selectedGroupObj = useMemo(
    () => dayGroups.find((g) => g.id === selectedGroupId) || null,
    [dayGroups, selectedGroupId]
  );

  // Набор ID точек, входящих в выделенную группу или мульти-выбор (>= 2 точек)
  const highlightedRangePlaceIds = useMemo(() => {
    const targetIds = selectedGroupObj
      ? selectedGroupObj.place_ids
      : selectedPlaceIds.length >= 2
      ? selectedPlaceIds
      : [];
    if (targetIds.length < 2) {
      return new Set<number>(targetIds);
    }
    const targetSet = new Set<number>(targetIds);
    const orderedDayStops = routeStops.map((s) => s.place_id);
    let minIdx = Infinity;
    let maxIdx = -1;
    orderedDayStops.forEach((pid, idx) => {
      if (targetSet.has(pid)) {
        if (idx < minIdx) minIdx = idx;
        if (idx > maxIdx) maxIdx = idx;
      }
    });
    const res = new Set<number>(targetIds);
    if (minIdx !== Infinity && maxIdx >= minIdx) {
      for (let i = minIdx; i <= maxIdx; i++) {
        res.add(orderedDayStops[i]);
      }
    }
    return res;
  }, [selectedGroupObj, selectedPlaceIds, routeStops]);

  const legEndpointIds = useMemo(() => {
    const ids = new Set<number>();
    if (selectedLegStop) {
      ids.add(selectedLegStop.place_id);
      if (selectedLegStop.prev_place_id) ids.add(selectedLegStop.prev_place_id);
    }
    return ids;
  }, [selectedLegStop]);

  const legsWithCoords = useMemo(
    () =>
      routeStops.filter((s) => s.leg_coords && s.leg_coords.length >= 2),
    [routeStops]
  );

  // Определяем, в какие группы входит текущий выбранный сегмент дороги (A -> B)
  const selectedLegGroups = useMemo(() => {
    if (!selectedLegStop) return [];
    return dayGroups.filter((grp) => {
      if (grp.place_ids.length < 2) return false;
      const grpSet = new Set(grp.place_ids);
      const orderedIds = routeStops.map((s) => s.place_id);
      let minIdx = Infinity;
      let maxIdx = -1;
      orderedIds.forEach((pid, idx) => {
        if (grpSet.has(pid)) {
          if (idx < minIdx) minIdx = idx;
          if (idx > maxIdx) maxIdx = idx;
        }
      });
      const stopIdx = orderedIds.indexOf(selectedLegStop.place_id);
      const prevIdx = selectedLegStop.prev_place_id
        ? orderedIds.indexOf(selectedLegStop.prev_place_id)
        : -1;
      if (
        minIdx !== Infinity &&
        stopIdx > minIdx &&
        stopIdx <= maxIdx &&
        prevIdx >= minIdx
      ) {
        return true;
      }
      return (
        grpSet.has(selectedLegStop.place_id) &&
        Boolean(
          selectedLegStop.prev_place_id &&
            grpSet.has(selectedLegStop.prev_place_id)
        )
      );
    });
  }, [selectedLegStop, dayGroups, routeStops]);

  const selectedGroupCoords = useMemo(() => {
    if (highlightedRangePlaceIds.size < 2) return null;
    const coords: [number, number][] = [];
    legsWithCoords.forEach((stop) => {
      if (
        stop.prev_place_id &&
        highlightedRangePlaceIds.has(stop.prev_place_id) &&
        highlightedRangePlaceIds.has(stop.place_id) &&
        stop.leg_coords
      ) {
        coords.push(...stop.leg_coords);
      }
    });
    if (coords.length < 2) {
      dayBoundsPlaces
        .filter((p) => highlightedRangePlaceIds.has(p.id))
        .forEach((p) => coords.push([p.lat, p.lng]));
    }
    return coords.length >= 2 ? coords : null;
  }, [highlightedRangePlaceIds, legsWithCoords, dayBoundsPlaces]);

  const selectedLegMidpoint = useMemo<[number, number] | null>(() => {
    if (
      !selectedLegStop ||
      !selectedLegStop.leg_coords ||
      selectedLegStop.leg_coords.length < 2
    ) {
      return null;
    }
    const midIdx = Math.floor(selectedLegStop.leg_coords.length / 2);
    return selectedLegStop.leg_coords[midIdx];
  }, [selectedLegStop]);

  const selectedLegPrevPlace = useMemo(
    () =>
      selectedLegStop?.prev_place_id
        ? places.find((p) => p.id === selectedLegStop.prev_place_id) || null
        : null,
    [places, selectedLegStop]
  );

  // Сквозная порядковая нумерация (1, 2, 3...) для активных точек маршрута дня на карте
  const stopOrderMap = useMemo(() => {
    const map = new Map<number, number>();
    if (activeDay === null && !nearMeMode) return map;
    const orderedActive = places
      .filter(
        (p) =>
          (activeDay === null ||
            p.day_number === activeDay ||
            p.id === previewPlaceId) &&
          p.status !== "skipped" &&
          (p.is_active_in_route || p.id === previewPlaceId)
      )
      .sort((a, b) => a.sort_order - b.sort_order || a.id - b.id);
    orderedActive.forEach((p, idx) => {
      map.set(p.id, idx + 1);
    });
    return map;
  }, [places, activeDay, nearMeMode, previewPlaceId]);

  return (
    <section className="flex-1 flex flex-col bg-background overflow-hidden relative">
      <MapToolbar
        activeDay={activeDay}
        nearMeMode={nearMeMode}
        tripStartDate={tripStartDate}
        tripEndDate={tripEndDate}
        isArchivedTrip={isArchivedTrip}
        showArchivedGpsMarkers={showArchivedGpsMarkers}
        onToggleArchivedGpsMarkers={onToggleArchivedGpsMarkers}
        places={places}
        onSelectDay={(day, nearMe) => {
          setPreviewPin(null);
          onSelectDay(day, nearMe);
        }}
        wcCoffeeCorridorMode={wcCoffeeCorridorMode}
        onToggleWcCoffeeCorridor={handleToggleWcCoffee}
        pitStopCandidates={pitStopCandidates}
        onSelectPitStop={(pl) => {
          setPreviewPin(null);
          onFocusPlace?.(pl);
        }}
        layers={layers}
        enabledLayers={enabledLayers}
        onToggleLayer={toggleLayer}
        dimPrimaryRoute={dimPrimaryRoute}
        onToggleDimPrimary={() => setDimPrimaryRoute((v) => !v)}
        t={t}
      />

      <div className="flex-1 min-h-[340px] relative">
        <MapFloatingControls
          searchQuery={searchQuery}
          onChangeSearchQuery={setSearchQuery}
          onSearchSubmit={handleSearchSubmit}
          places={places}
          onSelectSearchPlace={(matched) => {
            setPreviewPin(null);
            onFocusPlace?.(matched);
            onOpenPlaceModal(matched);
          }}
          fixingGpsMode={fixingGpsMode}
          onToggleFixingGps={() => setFixingGpsMode((v) => !v)}
          onCenterUserLocation={() => setLocateUserTrigger((n) => n + 1)}
          onZoomIn={() => {
            leafletMapRef.current?.zoomIn?.();
          }}
          onZoomOut={() => {
            leafletMapRef.current?.zoomOut?.();
          }}
          t={t}
        />

        {previewPin && (
          <MapPreviewOverlay
            tripSlug={tripSlug}
            previewPin={previewPin}
            activeDay={activeDay}
            nearMeMode={nearMeMode}
            layers={layers}
            onCreateCustomLayer={onCreateCustomLayer}
            onClosePin={() => setPreviewPin(null)}
            onConfirmAddPlace={onAddUnplannedPlace}
            onAddShapingWaypoint={
              onInsertShapingWaypoint
                ? async (name, lat, lng) => {
                    const prevId =
                      selectedLegStop?.prev_place_id ??
                      previewPin.insertAfterPlaceId ??
                      null;
                    const nextId =
                      selectedLegStop?.place_id ??
                      previewPin.nextPlaceId ??
                      null;
                    await onInsertShapingWaypoint(
                      lat,
                      lng,
                      prevId,
                      nextId,
                      name
                    );
                  }
                : undefined
            }
            t={t}
          />
        )}

        {selectedLegStop && !previewPin && (
          <div
            role="region"
            aria-label="Выбранный участок дороги"
            className="absolute top-3 inset-x-0 mx-auto z-[400] max-w-xl w-[calc(100%-1.5rem)] bg-card/95 backdrop-blur-md border border-primary rounded-2xl shadow-lg px-3 py-2 text-xs flex flex-wrap items-center justify-between gap-2"
          >
            <div className="flex flex-wrap items-center gap-1.5 min-w-0">
              {selectedLegStop.transport_mode === "walking" ? (
                <Footprints className="w-3.5 h-3.5 text-green-500 shrink-0" />
              ) : (
                <Car className="w-3.5 h-3.5 text-primary shrink-0" />
              )}
              <span className="font-bold text-foreground truncate">
                {selectedLegPrevPlace ? `${selectedLegPrevPlace.name} → ` : ""}
                {selectedLegStop.name}
              </span>
              <span className="text-muted-foreground font-semibold shrink-0">
                +{selectedLegStop.drive_from_prev_min} мин (
                {selectedLegStop.distance_from_prev_km} км)
              </span>
            </div>

            <div className="flex flex-wrap items-center gap-1.5 shrink-0">
              <span className="text-[11px] text-muted-foreground hidden sm:inline">
                Потяните оранжевый узелок на нужную дорогу
              </span>
              {selectedLegGroups.map((grp) => (
                <button
                  key={grp.id}
                  type="button"
                  onClick={() => {
                    onSelectLeg?.(null);
                    onSelectGroup?.(grp.id);
                  }}
                  title={`Выделить на карте весь участок группы «${grp.title}»`}
                  className="inline-flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2 py-1 font-semibold"
                >
                  <span
                    className="w-2 h-2 rounded-full shrink-0"
                    style={{ backgroundColor: grp.color }}
                  />
                  <Layers className="w-3 h-3 text-primary shrink-0" />
                  <span>Вся группа</span>
                </button>
              ))}
              <button
                type="button"
                aria-label="Снять выделение сегмента"
                onClick={() => onSelectLeg?.(null)}
                className="bg-surface hover:bg-muted text-muted-foreground hover:text-foreground border border-border rounded-lg p-1"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          </div>
        )}

        <div
          data-testid="leaflet-map-wrapper"
          className="w-full h-full relative z-0 isolate"
        >
          <MapContainer
            center={[48.95, 19.55]}
            zoom={8}
            zoomControl={false}
            className="w-full h-full"
          >
            <TileLayer
              attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
              url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
            />
            <MapViewportController
              tripSlug={tripSlug}
              activeDay={activeDay}
              nearMeMode={nearMeMode}
              dayPlaces={dayBoundsPlaces}
              focusedPlaceId={focusedPlaceId}
              focusedCoords={
                focusedPlace ? [focusedPlace.lat, focusedPlace.lng] : null
              }
              previewCoords={
                previewPin ? [previewPin.lat, previewPin.lng] : null
              }
              selectedLegStopId={selectedLegStopId}
              selectedLegCoords={selectedLegStop?.leg_coords || null}
              selectedGroupId={selectedGroupId}
              selectedGroupCoords={selectedGroupCoords}
              locateUserTrigger={locateUserTrigger}
              userCoords={
                consensus ? [consensus.lat, consensus.lng] : [48.95, 19.55]
              }
              onMapReady={(m) => {
                leafletMapRef.current = m;
              }}
              onMapClick={handleMapClick}
            />

          {legsWithCoords.length > 0
            ? legsWithCoords.map((stop) => {
                const isSelected = selectedLegStopId === stop.place_id;
                const isGroupHighlighted =
                  Boolean(stop.prev_place_id) &&
                  highlightedRangePlaceIds.has(stop.prev_place_id!) &&
                  highlightedRangePlaceIds.has(stop.place_id);
                const isWalkingLeg = stop.transport_mode === "walking";
                const activeColor = isSelected
                  ? "#f59e0b"
                  : isGroupHighlighted
                  ? selectedGroupObj?.color || "#f59e0b"
                  : isWalkingLeg
                  ? "#10b981"
                  : "#2563eb";
                const handleLegClick = (e: L.LeafletMouseEvent) => {
                  e.originalEvent?.stopPropagation?.();
                  if (L?.DomEvent?.stopPropagation) {
                    L.DomEvent.stopPropagation(e);
                  }
                  setPreviewPin(null);
                  onSelectGroup?.(null);
                  onSelectLeg?.(isSelected ? null : stop.place_id);
                };
                return (
                  <React.Fragment key={`leg-wrap-${stop.place_id}`}>
                    {/* Нижний широкий прозрачный слой-ловушка кликов (weight: 22, opacity: 0, interactive: true) */}
                    <Polyline
                      key={`leg-hit-${stop.place_id}`}
                      positions={stop.leg_coords!}
                      eventHandlers={{
                        click: handleLegClick,
                      }}
                      pathOptions={{
                        color: activeColor,
                        weight: 22,
                        opacity: 0,
                        interactive: true,
                      }}
                    />
                    {/* Верхний видимый слой сегмента дороги */}
                    <Polyline
                      key={`leg-${stop.place_id}`}
                      positions={stop.leg_coords!}
                      eventHandlers={{
                        click: handleLegClick,
                      }}
                      pathOptions={{
                        color: activeColor,
                        weight: isSelected || isGroupHighlighted ? 7 : 4,
                        opacity:
                          isSelected || isGroupHighlighted
                            ? 1.0
                            : dimPrimaryRoute
                            ? 0.4
                            : 0.85,
                        dashArray: isWalkingLeg ? "6, 8" : undefined,
                      }}
                    >
                      <Tooltip sticky>
                        <span className="inline-flex items-center gap-1">
                          {isWalkingLeg ? (
                            <Footprints className="w-3.5 h-3.5 text-green-500 shrink-0" />
                          ) : (
                            <Car className="w-3.5 h-3.5 text-primary shrink-0" />
                          )}
                          <span>
                            {isWalkingLeg ? "Пешком " : ""}+
                            {stop.drive_from_prev_min} мин (
                            {stop.distance_from_prev_km} км)
                            {stop.slope_warning
                              ? ` • ${stop.slope_warning}`
                              : ""}{" "}
                            — {stop.name}
                          </span>
                        </span>
                      </Tooltip>
                    </Polyline>
                  </React.Fragment>
                );
              })
            : routeGeometry.length > 1 && (
                <Polyline
                  positions={routeGeometry}
                  pathOptions={{
                    color: "#2563eb",
                    weight: 4,
                    opacity: dimPrimaryRoute ? 0.4 : 0.85,
                  }}
                />
              )}

          {/* Перетаскиваемый маркер-узелок (Shaping Point) на середине выбранного сегмента дороги */}
          {selectedLegStop && selectedLegMidpoint && onInsertShapingWaypoint && (
            <Marker
              position={selectedLegMidpoint}
              draggable={true}
              icon={shapingNodeIcon}
              eventHandlers={{
                click: (e) => {
                  e.originalEvent?.stopPropagation?.();
                },
                dragend: (e) => {
                  const marker = e.target as L.Marker;
                  const pos = marker.getLatLng();
                  if (pos) {
                    void onInsertShapingWaypoint(
                      Number(pos.lat.toFixed(5)),
                      Number(pos.lng.toFixed(5)),
                      selectedLegStop.prev_place_id ?? null,
                      selectedLegStop.place_id
                    );
                  }
                },
              }}
            >
              <Tooltip direction="top">
                <span className="inline-flex items-center gap-1 text-xs font-semibold">
                  <Route className="w-3.5 h-3.5 text-amber-500 shrink-0" />
                  <span>
                    Перетяните узелок на нужную дорогу (добавит точку трассы)
                  </span>
                </span>
              </Tooltip>
            </Marker>
          )}

          {previewPin && (
            <CircleMarker
              center={[previewPin.lat, previewPin.lng]}
              radius={11}
              eventHandlers={{
                click: (e) => {
                  e.originalEvent?.stopPropagation?.();
                  setPreviewPin(null);
                },
              }}
              pathOptions={{
                color: "#ec4899",
                fillColor: "#f43f5e",
                fillOpacity: 0.95,
                weight: 3,
              }}
            >
              <Tooltip direction="top" permanent interactive>
                <span className="inline-flex items-center gap-1.5 text-xs font-semibold">
                  <MapPin className="w-3.5 h-3.5 text-primary shrink-0" />
                  <span>{previewPin.name}</span>
                  <button
                    type="button"
                    aria-label="Убрать выбранную точку с карты"
                    onClick={(e) => {
                      e.stopPropagation();
                      e.preventDefault();
                      setPreviewPin(null);
                    }}
                    className="ms-1 inline-flex items-center justify-center rounded p-0.5 hover:bg-muted text-muted-foreground hover:text-red-500 font-bold"
                  >
                    <X className="w-3 h-3" />
                  </button>
                </span>
              </Tooltip>
              <Popup>
                <div className="space-y-1.5 text-xs">
                  <div className="font-bold flex items-center gap-1">
                    <MapPin className="w-3.5 h-3.5 text-primary shrink-0" />
                    <span>{previewPin.name}</span>
                  </div>
                  <div className="text-muted-foreground">
                    {previewPin.lat}, {previewPin.lng}
                  </div>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setPreviewPin(null);
                    }}
                    className="inline-flex items-center gap-1 underline text-red-500 font-semibold"
                  >
                    <X className="w-3 h-3" />
                    <span>Убрать маркер</span>
                  </button>
                </div>
              </Popup>
            </CircleMarker>
          )}

          {(!isArchivedTrip || showArchivedGpsMarkers) && consensus && (
            <CircleMarker
              center={[consensus.lat, consensus.lng]}
              radius={9}
              pathOptions={{
                color: "#16a34a",
                fillColor: "#22c55e",
                fillOpacity: 0.9,
              }}
            >
              <Tooltip direction="top" permanent>
                <span className="inline-flex items-center gap-1">
                  <Car className="w-3.5 h-3.5 text-green-600 shrink-0" />
                  <span>Группа ({consensus.user_name})</span>
                </span>
              </Tooltip>
            </CircleMarker>
          )}

          {filteredPlaces.map((pl) => {
            const isDimmed =
              dimPrimaryRoute &&
              (pl.layer_category === "main" ||
                pl.layer_category === "attraction");
            const isHighlighted =
              focusedPlaceId === pl.id ||
              legEndpointIds.has(pl.id) ||
              highlightedRangePlaceIds.has(pl.id) ||
              selectedPlaceIds.includes(pl.id);
            const stopOrderNum = stopOrderMap.get(pl.id) ?? null;
            const isDraggable = Boolean(onMovePlace);
            const baseColor = getLayerColorHex(pl.layer_category, layers);
            const sizePx = isHighlighted ? 28 : stopOrderNum != null ? 22 : 16;
            const borderColor = isHighlighted ? "#f59e0b" : "#ffffff";
            const borderWidth = isHighlighted ? 3 : 2;
            const opacityVal = isHighlighted ? 1.0 : isDimmed ? 0.45 : 0.95;
            const placeIcon = L.divIcon({
              className: "numbered-place-marker",
              html: `<div data-stop-order="${
                stopOrderNum ?? ""
              }" style="width:${sizePx}px;height:${sizePx}px;border-radius:9999px;background:${baseColor};border:${borderWidth}px solid ${borderColor};color:#ffffff;font-weight:800;font-size:${
                isHighlighted ? 12 : 10
              }px;line-height:1;display:flex;align-items:center;justify-content:center;box-shadow:0 2px 6px rgba(0,0,0,0.45);opacity:${opacityVal};cursor:${
                isDraggable ? "grab" : "pointer"
              };-webkit-user-select:none;user-select:none;">${stopOrderNum != null ? stopOrderNum : ""}</div>`,
              iconSize: [sizePx, sizePx],
              iconAnchor: [sizePx / 2, sizePx / 2],
            });
            return (
              <Marker
                key={pl.id}
                position={[pl.lat, pl.lng]}
                draggable={isDraggable}
                icon={placeIcon}
                eventHandlers={{
                  dragstart: () => {
                    isDraggingMarkerRef.current = true;
                  },
                  drag: () => {
                    isDraggingMarkerRef.current = true;
                  },
                  dragend: (e) => {
                    window.setTimeout(() => {
                      isDraggingMarkerRef.current = false;
                    }, 50);
                    if (!onMovePlace) return;
                    const marker = e.target as L.Marker;
                    const pos = marker.getLatLng();
                    if (pos) {
                      void onMovePlace(
                        pl,
                        Number(pos.lat.toFixed(5)),
                        Number(pos.lng.toFixed(5))
                      );
                    }
                  },
                  click: (e: L.LeafletMouseEvent) => {
                    e.originalEvent?.stopPropagation?.();
                    if (L?.DomEvent?.stopPropagation) {
                      L.DomEvent.stopPropagation(e);
                    }
                    if (isDraggingMarkerRef.current) {
                      return;
                    }
                    setPreviewPin(null);
                    const orig = e.originalEvent;
                    if (
                      onSelectPlaceMulti &&
                      (orig?.ctrlKey ||
                        orig?.metaKey ||
                        orig?.shiftKey ||
                        isMultiSelectMode)
                    ) {
                      onSelectPlaceMulti(pl, {
                        ctrlKey: Boolean(orig?.ctrlKey),
                        metaKey: Boolean(orig?.metaKey),
                        shiftKey: Boolean(orig?.shiftKey),
                      });
                      return;
                    }
                    onFocusPlace?.(pl);
                  },
                }}
              >
                <Tooltip direction="top">
                  {stopOrderNum != null
                    ? `#${stopOrderNum} ${pl.name}`
                    : pl.name}
                </Tooltip>
                <Popup>
                  <div className="space-y-1 text-xs">
                    <div className="font-bold">
                      {stopOrderNum != null
                        ? `#${stopOrderNum} ${pl.name}`
                        : pl.name}
                    </div>
                    <PlaceRatingPriceBadges
                      rating={pl.rating}
                      reviewsCount={pl.reviews_count}
                      priceLevel={pl.price_level}
                      hasWc={pl.has_wc}
                      hasCoffee={pl.has_coffee}
                    />
                    <div className="flex gap-1.5 pt-1">
                      <button
                        type="button"
                        onClick={() => onOpenPlaceModal(pl)}
                        className="inline-flex items-center gap-1 underline text-primary font-semibold"
                      >
                        <BookOpen className="w-3 h-3" />
                        <span>Гид / Детали</span>
                      </button>
                      {!pl.is_active_in_route && activeDay !== null && (
                        <button
                          type="button"
                          onClick={() =>
                            onTryInRoute(
                              previewPlaceId === pl.id ? null : pl.id
                            )
                          }
                          className={`underline font-semibold ${
                            previewPlaceId === pl.id
                              ? "text-amber-500"
                              : "text-green-500"
                          }`}
                        >
                          {previewPlaceId === pl.id
                            ? t.removeFromPreview
                            : t.tryInRoute}
                        </button>
                      )}
                    </div>
                  </div>
                </Popup>
              </Marker>
            );
          })}
          </MapContainer>
        </div>
      </div>
    </section>
  );
};
