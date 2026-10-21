/**
 * Интерактивная карта маршрута `MapView` на базе `react-leaflet` + OpenStreetMap.
 * Поддерживает:
 * - Авто-зум (`fitBounds`) ТОЛЬКО при переключении вкладки дня (`День 1`..`День 8`) через `MapViewportController`.
 * - Двустороннюю подсветку пинов и карточек списка (`focusedPlaceId`) и плавный наезд (`flyTo`, zoom >= 16).
 * - Отрисовку и интерактивный выбор отдельных сегментов маршрута (`A -> B`) с подсветкой обеих точек без синей рамки фокуса.
 * - Обратный геокодинг координат клика через Nominatim (`/reverse`) с категорией объекта без залипания текста поиска.
 * - Снятие выделения с маршрута при клике в произвольную точку карты и плавное приближение к месту клика.
 */
import React, { useEffect, useMemo, useState } from "react";
import {
  CircleMarker,
  MapContainer,
  Polyline,
  Popup,
  TileLayer,
  Tooltip,
} from "react-leaflet";
import { BookOpen, Car, MapPin, X } from "lucide-react";
import { reverseGeocodePoint } from "../api";
import { TranslationDictionary } from "../i18n/translations";
import {
  ConsensusLocation,
  LayerCategory,
  Place,
  RouteStopETA,
} from "../types";
import { calculateDistanceMeters } from "../utils/navigationLinks";
import { MapPreviewOverlay, PreviewPinState } from "./MapPreviewOverlay";
import { MapToolbar } from "./MapToolbar";
import { MapViewportController } from "./MapViewportController";

const CATEGORY_COLORS: Record<LayerCategory, string> = {
  main: "#2563eb",
  optional: "#10b981",
  entertainment: "#f59e0b",
  food: "#ef4444",
  hotel: "#8b5cf6",
  parking: "#06b6d4",
};

export interface MapViewProps {
  tripSlug?: string;
  places: Place[];
  activeDay: number | null;
  nearMeMode: boolean;
  onSelectDay: (day: number | null, nearMe?: boolean) => void;
  routeGeometry: [number, number][];
  routeStops?: RouteStopETA[];
  focusedPlaceId?: number | null;
  selectedLegStopId?: number | null;
  onFocusPlace?: (place: Place) => void;
  onSelectLeg?: (stopPlaceId: number | null) => void;
  onClearSelection?: () => void;
  consensus: ConsensusLocation | null;
  onManualFixGps: (lat: number, lng: number) => Promise<void>;
  onAddUnplannedPlace: (
    name: string,
    lat: number,
    lng: number,
    navigateImmediately: boolean,
    targetDay?: number,
    targetSortOrder?: number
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
  places,
  activeDay,
  nearMeMode,
  onSelectDay,
  routeGeometry,
  routeStops = [],
  focusedPlaceId = null,
  selectedLegStopId = null,
  onFocusPlace,
  onSelectLeg,
  onClearSelection,
  consensus,
  onManualFixGps,
  onAddUnplannedPlace,
  onOpenPlaceModal,
  previewPlaceId = null,
  onTryInRoute,
  t,
}) => {
  const [enabledLayers, setEnabledLayers] = useState<
    Record<LayerCategory, boolean>
  >({
    main: true,
    optional: true,
    entertainment: true,
    food: true,
    hotel: true,
    parking: true,
  });
  const [dimPrimaryRoute, setDimPrimaryRoute] = useState(false);
  const [fixingGpsMode, setFixingGpsMode] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [previewPin, setPreviewPin] = useState<PreviewPinState | null>(null);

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
    if (cat === "main") return;
    setEnabledLayers((prev) => ({ ...prev, [cat]: !prev[cat] }));
  };

  const handleMapClick = async (lat: number, lng: number) => {
    if (fixingGpsMode) {
      await onManualFixGps(lat, lng);
      setFixingGpsMode(false);
      return;
    }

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

  const filteredPlaces = useMemo(
    () =>
      places.filter((p) => {
        if (!enabledLayers[p.layer_category]) return false;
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
          return (
            p.day_number === activeDay ||
            p.day_number === 0 ||
            p.layer_category === "parking"
          );
        }
        return true;
      }),
    [places, enabledLayers, nearMeMode, consensus, activeDay]
  );

  const dayBoundsPlaces = useMemo(
    () =>
      activeDay !== null
        ? filteredPlaces.filter((p) => p.day_number === activeDay)
        : filteredPlaces,
    [filteredPlaces, activeDay]
  );

  const focusedPlace = useMemo(
    () => places.find((p) => p.id === focusedPlaceId) || null,
    [places, focusedPlaceId]
  );

  const selectedLegStop = useMemo(
    () => routeStops.find((s) => s.place_id === selectedLegStopId) || null,
    [routeStops, selectedLegStopId]
  );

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

  return (
    <section className="flex-1 flex flex-col bg-background overflow-hidden relative">
      <MapToolbar
        activeDay={activeDay}
        nearMeMode={nearMeMode}
        onSelectDay={(day, nearMe) => {
          setPreviewPin(null);
          onSelectDay(day, nearMe);
        }}
        enabledLayers={enabledLayers}
        onToggleLayer={toggleLayer}
        dimPrimaryRoute={dimPrimaryRoute}
        onToggleDimPrimary={() => setDimPrimaryRoute((v) => !v)}
        searchQuery={searchQuery}
        onChangeSearchQuery={setSearchQuery}
        onSearchSubmit={handleSearchSubmit}
        fixingGpsMode={fixingGpsMode}
        onToggleFixingGps={() => setFixingGpsMode((v) => !v)}
        t={t}
      />

      <div className="flex-1 min-h-[340px] relative">
        {previewPin && (
          <MapPreviewOverlay
            tripSlug={tripSlug}
            previewPin={previewPin}
            activeDay={activeDay}
            nearMeMode={nearMeMode}
            onClosePin={() => setPreviewPin(null)}
            onConfirmAddPlace={onAddUnplannedPlace}
            t={t}
          />
        )}

        <MapContainer
          center={[48.95, 19.55]}
          zoom={8}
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
            onMapClick={handleMapClick}
          />

          {legsWithCoords.length > 0
            ? legsWithCoords.map((stop) => {
                const isSelected = selectedLegStopId === stop.place_id;
                return (
                  <Polyline
                    key={`leg-${stop.place_id}`}
                    positions={stop.leg_coords!}
                    eventHandlers={{
                      click: () => {
                        setPreviewPin(null);
                        onSelectLeg?.(isSelected ? null : stop.place_id);
                      },
                    }}
                    pathOptions={{
                      color: isSelected ? "#f59e0b" : "#2563eb",
                      weight: isSelected ? 7 : 4,
                      opacity: isSelected ? 1.0 : dimPrimaryRoute ? 0.4 : 0.85,
                    }}
                  >
                    <Tooltip sticky>
                      <span className="inline-flex items-center gap-1">
                        <Car className="w-3.5 h-3.5 text-primary shrink-0" />
                        <span>
                          +{stop.drive_from_prev_min} мин (
                          {stop.distance_from_prev_km} км) — {stop.name}
                        </span>
                      </span>
                    </Tooltip>
                  </Polyline>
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

          {consensus && (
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
            const isDimmed = dimPrimaryRoute && pl.layer_category === "main";
            const isHighlighted =
              focusedPlaceId === pl.id || legEndpointIds.has(pl.id);
            const baseColor = CATEGORY_COLORS[pl.layer_category] || "#2563eb";
            return (
              <CircleMarker
                key={pl.id}
                center={[pl.lat, pl.lng]}
                radius={isHighlighted ? 12 : 8}
                eventHandlers={{
                  click: () => {
                    setPreviewPin(null);
                    onFocusPlace?.(pl);
                  },
                }}
                pathOptions={{
                  color: isHighlighted ? "#f59e0b" : baseColor,
                  fillColor: baseColor,
                  weight: isHighlighted ? 4 : 2,
                  fillOpacity: isHighlighted ? 1.0 : isDimmed ? 0.4 : 0.85,
                  opacity: isHighlighted ? 1.0 : isDimmed ? 0.4 : 1.0,
                }}
              >
                <Tooltip direction="top">{pl.name}</Tooltip>
                <Popup>
                  <div className="space-y-1 text-xs">
                    <div className="font-bold">{pl.name}</div>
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
              </CircleMarker>
            );
          })}
        </MapContainer>
      </div>
    </section>
  );
};
