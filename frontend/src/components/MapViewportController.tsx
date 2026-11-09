/**
 * Контроллер камеры карты Leaflet (`MapViewportController`).
 * Отвечает за:
 * - Автоматическое масштабирование (`fitBounds`) по всем точкам дня ТОЛЬКО при переключении таба дня
 *   (`activeDay` / `nearMeMode`) или смене поездки (`tripSlug`), без дрожания при переключении чекбоксов.
 * - Плавный наезд камеры (`flyTo` с комфортным обзорным зумом `15`) при выборе карточки места в списке или клике по карте.
 * - Масштабирование (`fitBounds` с `padding: [40, 40]` и `maxZoom: 15`) при выборе участка дороги (`Leg`).
 */
import React, { useEffect, useRef } from "react";
import { useMap, useMapEvents } from "react-leaflet";
import { Place } from "../types";

export interface MapViewportControllerProps {
  tripSlug?: string;
  activeDay: number | null;
  nearMeMode?: boolean;
  dayPlaces: Place[];
  focusedPlaceId?: number | null;
  focusedCoords: [number, number] | null;
  previewCoords?: [number, number] | null;
  selectedLegStopId?: number | null;
  selectedLegCoords: [number, number][] | null;
  selectedGroupId?: number | null;
  selectedGroupCoords?: [number, number][] | null;
  locateUserTrigger?: number;
  userCoords?: [number, number] | null;
  onMapReady?: (map: ReturnType<typeof useMap>) => void;
  onMapClick: (lat: number, lng: number) => void;
}

/**
 * Управляет положением и масштабом карты при смене дня, фокусе на точке, клике по карте или выборе сегмента дороги.
 *
 * @param props Свойства `MapViewportControllerProps`.
 * @returns `null` (невидимый контроллер внутри `MapContainer`).
 */
export const MapViewportController: React.FC<MapViewportControllerProps> = ({
  tripSlug = "slovakia-2026",
  activeDay,
  nearMeMode = false,
  dayPlaces,
  focusedPlaceId = null,
  focusedCoords,
  previewCoords = null,
  selectedLegStopId = null,
  selectedLegCoords,
  selectedGroupId = null,
  selectedGroupCoords = null,
  locateUserTrigger = 0,
  userCoords = null,
  onMapReady,
  onMapClick,
}) => {
  const map = useMap();
  const lastFittedDayKeyRef = useRef<string | null>(null);

  useEffect(() => {
    if (map && onMapReady) {
      onMapReady(map);
    }
  }, [map, onMapReady]);

  useMapEvents({
    click(e) {
      onMapClick(e.latlng.lat, e.latlng.lng);
    },
  });

  const dayKey = `${tripSlug}:${activeDay ?? "all"}:${nearMeMode ? "near" : "day"}`;

  // Авто-зум (fitBounds) срабатывает ТОЛЬКО при смене вкладки дня или первичном появлении точек поездки
  useEffect(() => {
    if (!map || typeof map.fitBounds !== "function") return;
    if (dayPlaces.length === 0) return;
    if (lastFittedDayKeyRef.current === dayKey) return;

    lastFittedDayKeyRef.current = dayKey;
    const bounds: [number, number][] = dayPlaces.map((p) => [p.lat, p.lng]);
    try {
      map.fitBounds(bounds, { padding: [36, 36], maxZoom: 13 });
    } catch {
      /* игнорируем в JSDOM-окружении без реального контейнера */
    }
  }, [map, dayKey, dayPlaces]);

  const focusedLat = focusedCoords ? focusedCoords[0] : null;
  const focusedLng = focusedCoords ? focusedCoords[1] : null;

  // Плавное приближение (flyTo, комфортный обзорный zoom = 15) к выбранной точке маршрута
  useEffect(() => {
    if (
      !map ||
      focusedPlaceId === null ||
      selectedLegStopId !== null ||
      focusedLat === null ||
      focusedLng === null ||
      typeof map.flyTo !== "function"
    ) {
      return;
    }
    try {
      map.flyTo([focusedLat, focusedLng], 15, {
        duration: 0.65,
      });
    } catch {
      /* игнорируем в JSDOM-окружении */
    }
  }, [map, focusedPlaceId, selectedLegStopId, focusedLat, focusedLng]);

  const previewLat = previewCoords ? previewCoords[0] : null;
  const previewLng = previewCoords ? previewCoords[1] : null;

  // Плавное центрирование и приближение (zoom = 15) к произвольной точке клика на карте
  useEffect(() => {
    if (
      !map ||
      previewLat === null ||
      previewLng === null ||
      typeof map.flyTo !== "function"
    ) {
      return;
    }
    try {
      map.flyTo([previewLat, previewLng], 15, {
        duration: 0.6,
      });
    } catch {
      /* игнорируем в JSDOM-окружении */
    }
  }, [map, previewLat, previewLng]);

  // Масштабирование по выбранному участку дороги (A -> B) с padding [40, 40] и maxZoom 15
  useEffect(() => {
    if (
      !map ||
      selectedLegStopId === null ||
      !selectedLegCoords ||
      selectedLegCoords.length < 2 ||
      typeof map.fitBounds !== "function"
    ) {
      return;
    }
    try {
      map.fitBounds(selectedLegCoords, { padding: [40, 40], maxZoom: 15 });
    } catch {
      /* игнорируем в JSDOM-окружении */
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, selectedLegStopId]);

  // Масштабирование по выбранной группе участков маршрута
  useEffect(() => {
    if (
      !map ||
      selectedGroupId === null ||
      !selectedGroupCoords ||
      selectedGroupCoords.length < 2 ||
      typeof map.fitBounds !== "function"
    ) {
      return;
    }
    try {
      map.fitBounds(selectedGroupCoords, { padding: [44, 44], maxZoom: 14 });
    } catch {
      /* игнорируем в JSDOM-окружении */
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [map, selectedGroupId]);

  const userLat = userCoords ? userCoords[0] : null;
  const userLng = userCoords ? userCoords[1] : null;

  // Плавное центрирование карты на координатах пользователя по нажатию круглой кнопки Прицела геопозиции
  useEffect(() => {
    if (
      !map ||
      locateUserTrigger <= 0 ||
      userLat === null ||
      userLng === null ||
      typeof map.flyTo !== "function"
    ) {
      return;
    }
    try {
      map.flyTo([userLat, userLng], 15, {
        duration: 0.6,
      });
    } catch {
      /* игнорируем в JSDOM-окружении */
    }
  }, [map, locateUserTrigger, userLat, userLng]);

  return null;
};
