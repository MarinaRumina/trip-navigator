/**
 * Адаптер векторной карты `Google Maps JS API` (`GoogleMapAdapter`) для TripPilot 2.0.
 *
 * Экономия квот `Map Loads` и защита зума:
 * - Скрипт Google Maps загружается глобально ровно один раз на сессию браузера.
 * - Экземпляр `google.maps.Map` создается один раз в контейнере и остается смонтированным в DOM.
 * - Использует `AdvancedMarkerElement` (при наличии `mapId`) с кастомными векторными пинами.
 * - При пустом ключе или недоступности сети мгновенно переключает родительский `MapViewport`
 *   в мягкий фоллбэк `Leaflet / OSM`.
 */
import React, { useEffect, useMemo, useRef } from "react";
import {
  applyStableFocusCameraRule,
  shouldTriggerExplicitFitBounds,
} from "../../hooks/useMapZoomLock";
import { decodeGooglePolyline } from "../../utils/polylineCodec";
import {
  PLACE_DETAIL_SHEET_MAX_WIDTH_PX,
  computeVisibleMapCameraShiftPx,
  offsetLatLngByPixels,
} from "../../utils/visibleMapCenter";
import { buildCityPinHtml } from "./CategoryIconBadge";
import { CityMapAdapterCommonProps } from "./LeafletCityMapAdapter";

export interface GoogleMapAdapterProps extends CityMapAdapterCommonProps {
  apiKey: string;
  mapId?: string;
  onScriptLoadError: () => void;
}

declare global {
  interface Window {
    google?: any;
  }
}

let googleMapsScriptPromise: Promise<void> | null = null;

function loadGoogleMapsJsSingleton(apiKey: string): Promise<void> {
  if (typeof window !== "undefined" && window.google?.maps?.Map) {
    return Promise.resolve();
  }
  if (googleMapsScriptPromise) {
    return googleMapsScriptPromise;
  }
  googleMapsScriptPromise = new Promise<void>((resolve, reject) => {
    if (typeof document === "undefined") {
      reject(new Error("No DOM"));
      return;
    }
    const script = document.createElement("script");
    script.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(
      apiKey
    )}&v=weekly&libraries=marker,places`;
    script.async = true;
    script.defer = true;
    script.onload = () => resolve();
    script.onerror = () => {
      googleMapsScriptPromise = null;
      reject(new Error("Failed to load Google Maps JS API"));
    };
    document.head.appendChild(script);
  });
  return googleMapsScriptPromise;
}

/** Обрабатывает событие клика по карте Google Maps: перехватывает нативный `event.placeId` (`event.stop()`) или режим `+ Точка`. */
export function handleGoogleMapClickEvent(
  ev: {
    placeId?: string;
    latLng?: { lat: () => number; lng: () => number };
    stop?: () => void;
  } | null,
  options: {
    isPinPlacementMode: boolean;
    onMapPinDrop: (lat: number, lng: number) => void;
    onSelectNativePoi?: (googlePlaceId: string, lat: number, lng: number) => void;
  }
): void {
  if (!ev?.latLng) return;
  const lat = ev.latLng.lat();
  const lng = ev.latLng.lng();

  if (options.isPinPlacementMode) {
    if (typeof ev.stop === "function") ev.stop();
    options.onMapPinDrop(lat, lng);
    return;
  }

  if (ev.placeId && options.onSelectNativePoi) {
    // Подавляем стандартный баббл Google Maps без наших кнопок и открываем нашу карточку добавления
    if (typeof ev.stop === "function") ev.stop();
    options.onSelectNativePoi(String(ev.placeId), lat, lng);
  }
}

/**
 * Рендерит постоянно смонтированную векторную карту Google Maps без скачков зума.
 */
export const GoogleMapAdapter: React.FC<GoogleMapAdapterProps> = ({
  apiKey,
  mapId,
  dayKey,
  defaultCenter,
  pins,
  legs,
  showRouteLine,
  selectedPlaceId,
  focusRequest,
  fitDayTrigger,
  isMapPinPlacementMode,
  isDetailSheetOpen = false,
  isRtl = false,
  onSelectPin,
  onMapPinDrop,
  onSelectNativePoi,
  onScriptLoadError,
}) => {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapInstanceRef = useRef<any>(null);
  const markersRef = useRef<any[]>([]);
  const polylinesRef = useRef<any[]>([]);
  const fitStateRef = useRef<{ dayKey: string | null; fitTrigger: number }>({
    dayKey: null,
    fitTrigger: 0,
  });
  const lastFocusSeqRef = useRef<number>(0);
  const pinDropModeRef = useRef(isMapPinPlacementMode);
  pinDropModeRef.current = isMapPinPlacementMode;
  const onMapPinDropRef = useRef(onMapPinDrop);
  onMapPinDropRef.current = onMapPinDrop;
  const onSelectNativePoiRef = useRef(onSelectNativePoi);
  onSelectNativePoiRef.current = onSelectNativePoi;

  const fitPoints = useMemo<[number, number][]>(() => {
    const planPts = pins
      .filter((p) => p.kind === "plan_stop" || p.kind === "booking_anchor")
      .map((p): [number, number] => [p.lat, p.lng]);
    return planPts.length > 0
      ? planPts
      : pins.map((p): [number, number] => [p.lat, p.lng]);
  }, [pins]);

  // 1. Однократная инициализация экземпляра google.maps.Map (экономия Map Load!)
  useEffect(() => {
    let cancelled = false;
    if (!apiKey.trim()) {
      onScriptLoadError();
      return;
    }

    loadGoogleMapsJsSingleton(apiKey)
      .then(() => {
        if (cancelled || !containerRef.current || mapInstanceRef.current) return;
        const gmaps = window.google?.maps;
        if (!gmaps?.Map) {
          onScriptLoadError();
          return;
        }
        const mapInstance = new gmaps.Map(containerRef.current, {
          center: { lat: defaultCenter[0], lng: defaultCenter[1] },
          zoom: 14,
          mapId: mapId || undefined,
          disableDefaultUI: true,
          zoomControl: true,
          clickableIcons: true,
        });
        mapInstance.addListener("click", (ev: any) => {
          handleGoogleMapClickEvent(ev, {
            isPinPlacementMode: pinDropModeRef.current,
            onMapPinDrop: (lat, lng) => onMapPinDropRef.current(lat, lng),
            onSelectNativePoi: (pid, lat, lng) =>
              onSelectNativePoiRef.current?.(pid, lat, lng),
          });
        });
        mapInstance.addListener("contextmenu", (ev: any) => {
          if (ev?.latLng) {
            onMapPinDropRef.current(ev.latLng.lat(), ev.latLng.lng());
          }
        });
        mapInstanceRef.current = mapInstance;
      })
      .catch(() => {
        if (!cancelled) onScriptLoadError();
      });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [apiKey]);

  // 2. Обновление векторных пинов на существующем экземпляре карты без пересоздания Map
  useEffect(() => {
    const map = mapInstanceRef.current;
    const gmaps = window.google?.maps;
    if (!map || !gmaps) return;

    markersRef.current.forEach((m) => {
      if (m.setMap) m.setMap(null);
      else m.map = null;
    });
    markersRef.current = [];

    pins.forEach((pin) => {
      const isSelected = Boolean(pin.placeId !== null && pin.placeId === selectedPlaceId);
      const pos = { lat: pin.lat, lng: pin.lng };

      if (mapId && gmaps.marker?.AdvancedMarkerElement) {
        const el = document.createElement("div");
        el.innerHTML = buildCityPinHtml(pin, isSelected);
        el.addEventListener("click", (e) => {
          e.stopPropagation();
          onSelectPin(pin);
        });
        const advMarker = new gmaps.marker.AdvancedMarkerElement({
          map,
          position: pos,
          title: pin.title,
          content: el,
        });
        markersRef.current.push(advMarker);
      } else {
        const stdMarker = new gmaps.Marker({
          map,
          position: pos,
          title: pin.title,
          label:
            pin.kind === "plan_stop" && pin.orderNumber
              ? String(pin.orderNumber)
              : undefined,
        });
        stdMarker.addListener("click", () => onSelectPin(pin));
        markersRef.current.push(stdMarker);
      }
    });
  }, [pins, selectedPlaceId, mapId, onSelectPin]);

  // 3. Отрисовка кодированных полилайнов route_legs
  useEffect(() => {
    const map = mapInstanceRef.current;
    const gmaps = window.google?.maps;
    if (!map || !gmaps) return;

    polylinesRef.current.forEach((p) => p.setMap(null));
    polylinesRef.current = [];

    if (!showRouteLine) return;

    legs.forEach((leg) => {
      const pts = decodeGooglePolyline(leg.encoded_polyline);
      if (pts.length < 2) return;
      const strokeColor =
        leg.transport_mode === "walk"
          ? "#2563eb"
          : leg.transport_mode === "transit"
            ? "#7c3aed"
            : "#ea580c";
      const poly = new gmaps.Polyline({
        map,
        path: pts.map(([lat, lng]) => ({ lat, lng })),
        strokeColor,
        strokeOpacity: leg.transport_mode === "walk" ? 0.75 : 0.92,
        strokeWeight: leg.transport_mode === "transit" ? 5 : 4,
      });
      polylinesRef.current.push(poly);
    });
  }, [legs, showRouteLine]);

  // 4. Жесткий замок fitBounds (только при смене дня или кнопке «Весь день»)
  useEffect(() => {
    const map = mapInstanceRef.current;
    const gmaps = window.google?.maps;
    if (!map || !gmaps?.LatLngBounds) return;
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
    const bounds = new gmaps.LatLngBounds();
    fitPoints.forEach(([lat, lng]) => bounds.extend({ lat, lng }));
    const containerW = containerRef.current?.clientWidth ?? 0;
    const viewportW =
      typeof window !== "undefined" ? window.innerWidth : containerW;
    const extraEndPad =
      isDetailSheetOpen &&
      containerW - Math.min(PLACE_DETAIL_SHEET_MAX_WIDTH_PX, viewportW) >= 80
        ? Math.min(PLACE_DETAIL_SHEET_MAX_WIDTH_PX, viewportW)
        : 0;
    if (extraEndPad > 0) {
      map.fitBounds(bounds, {
        top: 48,
        bottom: 48,
        left: isRtl ? 48 + extraEndPad : 48,
        right: isRtl ? 48 : 48 + extraEndPad,
      });
    } else {
      map.fitBounds(bounds, 48);
    }
  }, [dayKey, fitDayTrigger, fitPoints, isDetailSheetOpen, isRtl]);

  // 5. Мягкий фокус без скачков зума, центрирующий точку строго по видимому (не закрытому панелью описания) полю карты
  useEffect(() => {
    const map = mapInstanceRef.current;
    if (!map || !focusRequest || focusRequest.seq === lastFocusSeqRef.current) {
      return;
    }
    lastFocusSeqRef.current = focusRequest.seq;

    const containerW = containerRef.current?.clientWidth ?? 0;
    const viewportW =
      typeof window !== "undefined" ? window.innerWidth : containerW;
    const shiftXPx = computeVisibleMapCameraShiftPx({
      isDetailSheetOpen,
      mapContainerWidthPx: containerW,
      viewportWidthPx: viewportW,
      isRtl,
    });

    applyStableFocusCameraRule(
      {
        getZoom: () => map.getZoom?.() ?? 15,
        panTo: (lat, lng) => {
          const z = map.getZoom?.() ?? 15;
          const [adjLat, adjLng] = offsetLatLngByPixels(
            lat,
            lng,
            shiftXPx,
            0,
            z
          );
          map.panTo?.({ lat: adjLat, lng: adjLng });
        },
        panAndZoomTo: (lat, lng, targetZoom) => {
          const [adjLat, adjLng] = offsetLatLngByPixels(
            lat,
            lng,
            shiftXPx,
            0,
            targetZoom
          );
          map.setZoom?.(targetZoom);
          map.panTo?.({ lat: adjLat, lng: adjLng });
        },
        fitBounds: () => {},
      },
      focusRequest.lat,
      focusRequest.lng,
      focusRequest.source
    );
  }, [focusRequest, isDetailSheetOpen, isRtl]);

  return (
    <div
      ref={containerRef}
      data-testid="city-google-map-adapter"
      className="w-full h-full relative z-0"
    />
  );
};
