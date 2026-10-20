/**
 * Интерактивная карта маршрута `MapView` на базе `react-leaflet` + OpenStreetMap.
 * Поддерживает:
 * - Авто-зум (`fitBounds`) при переключении дня (`День 1`..`День 8`) через `MapViewportController`.
 * - Двустороннюю подсветку пинов и карточек списка (`focusedPlaceId`) и плавный наезд (`flyTo`).
 * - Отрисовку и интерактивный выбор отдельных сегментов маршрута (`A -> B`) с подсветкой обеих точек.
 * - Заметный маркер с попапом на карте при клике в произвольную точку (`previewPin`) и закрытие
 *   по кнопке `[✕]`, повторному клику по пину, клавише `Escape` или смене таба дня.
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import {
  CircleMarker,
  MapContainer,
  Polyline,
  Popup,
  TileLayer,
  Tooltip,
} from "react-leaflet";
import { Plus } from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import {
  ConsensusLocation,
  LayerCategory,
  Place,
  RouteStopETA,
} from "../types";
import {
  buildNavigationLinks,
  calculateDistanceMeters,
} from "../utils/navigationLinks";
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
  consensus: ConsensusLocation | null;
  onManualFixGps: (lat: number, lng: number) => Promise<void>;
  onAddUnplannedPlace: (
    name: string,
    lat: number,
    lng: number,
    navigateImmediately: boolean
  ) => Promise<void>;
  onOpenPlaceModal: (place: Place) => void;
  onTryInRoute: (placeId: number) => void;
  t: TranslationDictionary;
}

/**
 * Отображает интерактивную карту маршрута с сегментами дорог, пинами и превью-маркером.
 *
 * @param props Свойства `MapViewProps`.
 * @returns JSX-элемент блока карты.
 */
export const MapView: React.FC<MapViewProps> = ({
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
  consensus,
  onManualFixGps,
  onAddUnplannedPlace,
  onOpenPlaceModal,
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
  const [previewPin, setPreviewPin] = useState<{
    lat: number;
    lng: number;
    name: string;
  } | null>(null);
  const previewBannerRef = useRef<HTMLDivElement | null>(null);

  // Защита от проваливания кликов сквозь плашку previewPin на карту Leaflet
  useEffect(() => {
    if (previewBannerRef.current && L?.DomEvent?.disableClickPropagation) {
      L.DomEvent.disableClickPropagation(previewBannerRef.current);
    }
  }, [previewPin]);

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
    setPreviewPin({
      lat: Number(lat.toFixed(5)),
      lng: Number(lng.toFixed(5)),
      name:
        searchQuery.trim() ||
        `Точка на карте (${lat.toFixed(3)}, ${lng.toFixed(3)})`,
    });
  };

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!searchQuery.trim()) return;
    const matched = places.find((p) =>
      p.name.toLowerCase().includes(searchQuery.trim().toLowerCase())
    );
    if (matched) {
      onFocusPlace?.(matched);
      onOpenPlaceModal(matched);
      return;
    }
    setPreviewPin({
      lat: consensus?.lat || 48.95,
      lng: consensus?.lng || 19.55,
      name: searchQuery.trim(),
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

      {previewPin && (
        <div
          ref={previewBannerRef}
          onClick={(e) => e.stopPropagation()}
          role="region"
          aria-label="Новая точка на карте"
          className="bg-card border-b border-border px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-xs z-30 relative"
        >
          <div className="flex items-center gap-2">
            <input
              type="text"
              value={previewPin.name}
              onChange={(e) =>
                setPreviewPin({ ...previewPin, name: e.target.value })
              }
              className="bg-surface text-foreground border border-border rounded px-2 py-1 font-semibold"
            />
            <span className="text-muted-foreground">
              ({previewPin.lat}, {previewPin.lng})
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={async (e) => {
                e.stopPropagation();
                await onAddUnplannedPlace(
                  previewPin.name,
                  previewPin.lat,
                  previewPin.lng,
                  false
                );
                setPreviewPin(null);
              }}
              className="flex items-center gap-1 bg-surface hover:bg-muted text-primary border border-border rounded-lg px-2.5 py-1 font-semibold"
            >
              <Plus className="w-3.5 h-3.5" />
              <span>{t.addUnplannedStop}</span>
            </button>
            <button
              type="button"
              onClick={async (e) => {
                e.stopPropagation();
                const links = buildNavigationLinks(
                  previewPin.lat,
                  previewPin.lng
                );
                window.open(links.waze, "_blank", "noopener,noreferrer");
                await onAddUnplannedPlace(
                  previewPin.name,
                  previewPin.lat,
                  previewPin.lng,
                  true
                );
                setPreviewPin(null);
              }}
              className="flex items-center gap-1 bg-accent text-primary-foreground rounded-lg px-2.5 py-1 font-semibold"
            >
              <span>{t.driveHereNow}</span>
            </button>
            <button
              type="button"
              aria-label="Закрыть точку на карте"
              onClick={(e) => {
                e.stopPropagation();
                e.preventDefault();
                setPreviewPin(null);
              }}
              className="bg-surface hover:bg-muted text-foreground border border-border rounded px-2 py-1 font-bold"
            >
              ✕
            </button>
          </div>
        </div>
      )}

      <div className="flex-1 min-h-[340px] relative">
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
            activeDay={activeDay}
            dayPlaces={dayBoundsPlaces}
            focusedCoords={
              focusedPlace ? [focusedPlace.lat, focusedPlace.lng] : null
            }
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
                      click: () =>
                        onSelectLeg?.(isSelected ? null : stop.place_id),
                    }}
                    pathOptions={{
                      color: isSelected ? "#f59e0b" : "#2563eb",
                      weight: isSelected ? 7 : 4,
                      opacity: isSelected ? 1.0 : dimPrimaryRoute ? 0.4 : 0.85,
                    }}
                  >
                    <Tooltip sticky>
                      🚗 +{stop.drive_from_prev_min} мин (
                      {stop.distance_from_prev_km} км) → {stop.name}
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
              <Tooltip direction="top" permanent>
                📍 {previewPin.name} (клик — убрать)
              </Tooltip>
              <Popup>
                <div className="space-y-1.5 text-xs">
                  <div className="font-bold">📍 {previewPin.name}</div>
                  <div className="text-muted-foreground">
                    {previewPin.lat}, {previewPin.lng}
                  </div>
                  <button
                    type="button"
                    onClick={(e) => {
                      e.stopPropagation();
                      setPreviewPin(null);
                    }}
                    className="underline text-red-500 font-semibold"
                  >
                    ✕ Убрать маркер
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
                🚗 Группа ({consensus.user_name})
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
                  click: () => onFocusPlace?.(pl),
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
                        className="underline text-primary font-semibold"
                      >
                        📖 Гид / Детали
                      </button>
                      {!pl.is_active_in_route && activeDay !== null && (
                        <button
                          type="button"
                          onClick={() => onTryInRoute(pl.id)}
                          className="underline text-green-500 font-semibold"
                        >
                          {t.tryInRoute}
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
