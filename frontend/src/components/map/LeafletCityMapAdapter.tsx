/**
 * Адаптер карты `Leaflet / OpenStreetMap` для городского режима TripPilot 2.0 (`LeafletCityMapAdapter`).
 *
 * Особенности:
 * - Экземпляр `MapContainer` остается постоянно смонтированным в DOM (без повторных инициализаций).
 * - Жестко соблюдает `useMapZoomLock`: `fitBounds` только при смене дня или нажатии кнопки «Весь день»;
 *   клик по пину не меняет масштаб карты; клик из списка делает мягкий `panTo` (зум до 15 только если был < 14).
 * - Визуально кодирует полилайны `route_legs`: `walk` (пунктир), `transit` (контрастная линия), `taxi` (акцентная линия).
 */
import React, { useEffect, useMemo, useRef } from "react";
import L from "leaflet";
import {
  MapContainer,
  Marker,
  Polyline,
  TileLayer,
  Tooltip,
  useMap,
  useMapEvents,
} from "react-leaflet";
import {
  FocusSelectionSource,
  applyStableFocusCameraRule,
  shouldTriggerExplicitFitBounds,
} from "../../hooks/useMapZoomLock";
import { CityRouteLeg } from "../../types/cityMode";
import { ResolvedCityMapPin } from "../../utils/cityLayerFilters";
import { decodeGooglePolyline } from "../../utils/polylineCodec";
import { buildCityPinHtml } from "./CategoryIconBadge";

export interface CityCameraFocusRequest {
  lat: number;
  lng: number;
  source: FocusSelectionSource;
  seq: number;
}

export interface CityMapAdapterCommonProps {
  dayKey: string;
  defaultCenter: [number, number];
  pins: ResolvedCityMapPin[];
  legs: CityRouteLeg[];
  showRouteLine: boolean;
  selectedPlaceId: number | null;
  focusRequest: CityCameraFocusRequest | null;
  fitDayTrigger: number;
  isMapPinPlacementMode: boolean;
  onSelectPin: (pin: ResolvedCityMapPin) => void;
  onMapPinDrop: (lat: number, lng: number) => void;
  onSelectNativePoi?: (googlePlaceId: string, lat: number, lng: number) => void;
}

const LeafletStrictZoomController: React.FC<{
  dayKey: string;
  fitPoints: [number, number][];
  fitDayTrigger: number;
  focusRequest: CityCameraFocusRequest | null;
  isMapPinPlacementMode: boolean;
  onMapPinDrop: (lat: number, lng: number) => void;
}> = ({
  dayKey,
  fitPoints,
  fitDayTrigger,
  focusRequest,
  isMapPinPlacementMode,
  onMapPinDrop,
}) => {
  const map = useMap();
  const fitStateRef = useRef<{ dayKey: string | null; fitTrigger: number }>({
    dayKey: null,
    fitTrigger: 0,
  });
  const lastFocusSeqRef = useRef<number>(0);

  useMapEvents({
    click(e) {
      if (isMapPinPlacementMode) {
        onMapPinDrop(e.latlng.lat, e.latlng.lng);
      }
    },
    contextmenu(e) {
      onMapPinDrop(e.latlng.lat, e.latlng.lng);
    },
  });

  // fitBounds ТОЛЬКО при смене дня или явном нажатии кнопки «Показать весь день»
  useEffect(() => {
    if (!map || typeof map.fitBounds !== "function") return;
    if (
      !shouldTriggerExplicitFitBounds(
        fitStateRef.current,
        dayKey,
        fitDayTrigger,
        fitPoints.length
      )
    ) {
      return;
    }
    fitStateRef.current = { dayKey, fitTrigger: fitDayTrigger };
    try {
      map.fitBounds(fitPoints, { padding: [44, 44], maxZoom: 15 });
    } catch {
      /* безопасно в JSDOM */
    }
  }, [map, dayKey, fitDayTrigger, fitPoints]);

  // Фокус без скачков зума: 'pin' -> 0 движений зума, 'list' -> panTo (zoom 15 только если < 14)
  useEffect(() => {
    if (!map || !focusRequest || focusRequest.seq === lastFocusSeqRef.current) {
      return;
    }
    lastFocusSeqRef.current = focusRequest.seq;
    try {
      applyStableFocusCameraRule(
        {
          getZoom: () => (typeof map.getZoom === "function" ? map.getZoom() : 15),
          panTo: (lat, lng) => {
            if (typeof map.panTo === "function") map.panTo([lat, lng]);
          },
          panAndZoomTo: (lat, lng, targetZoom) => {
            if (typeof map.flyTo === "function") {
              map.flyTo([lat, lng], targetZoom, { duration: 0.45 });
            }
          },
          fitBounds: () => {},
        },
        focusRequest.lat,
        focusRequest.lng,
        focusRequest.source
      );
    } catch {
      /* безопасно в JSDOM */
    }
  }, [map, focusRequest]);

  return null;
};

/**
 * Рендерит постоянно смонтированную карту Leaflet для режима `city`.
 */
export const LeafletCityMapAdapter: React.FC<CityMapAdapterCommonProps> = ({
  dayKey,
  defaultCenter,
  pins,
  legs,
  showRouteLine,
  selectedPlaceId,
  focusRequest,
  fitDayTrigger,
  isMapPinPlacementMode,
  onSelectPin,
  onMapPinDrop,
}) => {
  const fitPoints = useMemo<[number, number][]>(() => {
    const planPts = pins
      .filter((p) => p.kind === "plan_stop" || p.kind === "booking_anchor")
      .map((p): [number, number] => [p.lat, p.lng]);
    return planPts.length > 0
      ? planPts
      : pins.map((p): [number, number] => [p.lat, p.lng]);
  }, [pins]);

  const decodedLegs = useMemo(
    () =>
      legs
        .map((leg) => ({
          id: leg.id,
          mode: leg.transport_mode,
          coords: decodeGooglePolyline(leg.encoded_polyline),
        }))
        .filter((item) => item.coords.length >= 2),
    [legs]
  );

  return (
    <div
      data-testid="city-leaflet-adapter"
      className={`w-full h-full relative z-0 isolate ${
        isMapPinPlacementMode ? "cursor-crosshair" : ""
      }`}
    >
      <MapContainer
        center={defaultCenter}
        zoom={14}
        zoomControl={false}
        className="w-full h-full"
      >
        <TileLayer
          attribution='&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>'
          url="https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"
        />

        <LeafletStrictZoomController
          dayKey={dayKey}
          fitPoints={fitPoints}
          fitDayTrigger={fitDayTrigger}
          focusRequest={focusRequest}
          isMapPinPlacementMode={isMapPinPlacementMode}
          onMapPinDrop={onMapPinDrop}
        />

        {showRouteLine &&
          decodedLegs.map((leg) => {
            const pathOptions =
              leg.mode === "walk"
                ? { color: "#2563eb", weight: 4, dashArray: "6 8", opacity: 0.9 }
                : leg.mode === "transit"
                  ? { color: "#7c3aed", weight: 5, opacity: 0.92 }
                  : { color: "#ea580c", weight: 4, opacity: 0.9 };
            return (
              <Polyline
                key={`city-leg-line-${leg.id}`}
                positions={leg.coords}
                pathOptions={pathOptions}
              />
            );
          })}

        {pins.map((pin) => {
          const isSelected = Boolean(
            pin.placeId !== null && pin.placeId === selectedPlaceId
          );
          const icon = L.divIcon({
            className: "trippilot-city-div-icon",
            html: buildCityPinHtml(pin, isSelected),
            iconSize: [32, 36],
            iconAnchor: [16, 16],
          });
          return (
            <Marker
              key={pin.key}
              position={[pin.lat, pin.lng]}
              icon={icon}
              eventHandlers={{
                click: () => onSelectPin(pin),
              }}
            >
              <Tooltip direction="top" offset={[0, -14]}>
                <span>{pin.title}</span>
              </Tooltip>
            </Marker>
          );
        })}
      </MapContainer>
    </div>
  );
};
