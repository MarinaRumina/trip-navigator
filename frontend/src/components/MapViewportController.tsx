/**
 * Контроллер камеры карты Leaflet (`MapViewportController`).
 * Отвечает за:
 * - Автоматическое масштабирование (`fitBounds`) по всем точкам дня при переключении таба дня (`День 1`..`День 8`).
 * - Плавный наезд камеры (`flyTo`) при выборе карточки места в списке или сегмента маршрута.
 * - Перехват кликов по карте для создания произвольной точки (`previewPin`) или ручной фиксации GPS.
 */
import React, { useEffect } from "react";
import { useMap, useMapEvents } from "react-leaflet";
import { Place } from "../types";

export interface MapViewportControllerProps {
  activeDay: number | null;
  dayPlaces: Place[];
  focusedCoords: [number, number] | null;
  selectedLegCoords: [number, number][] | null;
  onMapClick: (lat: number, lng: number) => void;
}

/**
 * Управляет положением и масштабом карты при смене дня, фокусе на точке или выборе сегмента дороги.
 *
 * @param props Свойства `MapViewportControllerProps`.
 * @returns `null` (невидимый контроллер внутри `MapContainer`).
 */
export const MapViewportController: React.FC<MapViewportControllerProps> = ({
  activeDay,
  dayPlaces,
  focusedCoords,
  selectedLegCoords,
  onMapClick,
}) => {
  const map = useMap();

  useMapEvents({
    click(e) {
      onMapClick(e.latlng.lat, e.latlng.lng);
    },
  });

  // Авто-зум (fitBounds) по точкам выбранного дня при переключении таба День 1..8
  useEffect(() => {
    if (!map || typeof map.fitBounds !== "function") return;
    if (dayPlaces.length === 0) return;

    const bounds: [number, number][] = dayPlaces.map((p) => [p.lat, p.lng]);
    try {
      map.fitBounds(bounds, { padding: [36, 36], maxZoom: 13 });
    } catch {
      /* игнорируем в JSDOM-окружении без реального контейнера */
    }
  }, [map, activeDay, dayPlaces.length]);

  // Плавное наведение (flyTo) на выбранную точку из списка
  useEffect(() => {
    if (!map || !focusedCoords || typeof map.flyTo !== "function") return;
    try {
      const currentZoom =
        typeof map.getZoom === "function" ? map.getZoom() : 13;
      map.flyTo(focusedCoords, Math.max(currentZoom, 13), { duration: 0.75 });
    } catch {
      /* игнорируем в JSDOM-окружении */
    }
  }, [map, focusedCoords]);

  // Масштабирование по выбранному сегменту переезда (A -> B)
  useEffect(() => {
    if (
      !map ||
      !selectedLegCoords ||
      selectedLegCoords.length < 2 ||
      typeof map.fitBounds !== "function"
    ) {
      return;
    }
    try {
      map.fitBounds(selectedLegCoords, { padding: [48, 48], maxZoom: 13 });
    } catch {
      /* игнорируем в JSDOM-окружении */
    }
  }, [map, selectedLegCoords]);

  return null;
};
