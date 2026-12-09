/**
 * Единый постоянно смонтированный в DOM фасад карты `MapViewport` для TripPilot 2.0.
 *
 * Гарантирует:
 * - Переключение между `GoogleMapAdapter` и `LeafletCityMapAdapter` с мягким автоматическим
 *   фоллбэком на Leaflet/OSM, если `google_maps_frontend_api_key` пуст или недоступен.
 * - Постоянное присутствие контейнера карты в DOM при открытии `PlaceDetailSheet`,
 *   движении `Bottom Sheet`, смене вкладок и переходе в `Walk Mode` (0 повторных `Map Load`).
 */
import React, { useEffect, useState } from "react";
import { MapPin } from "lucide-react";
import { SupportedLocale } from "../../types";
import {
  CityMapLayerId,
  CityRouteLeg,
  MapProviderId,
  PublicClientConfig,
} from "../../types/cityMode";
import { ResolvedCityMapPin } from "../../utils/cityLayerFilters";
import { CityLayerChipsBar } from "./CityLayerChipsBar";
import { GoogleMapAdapter } from "./GoogleMapAdapter";
import {
  CityCameraFocusRequest,
  LeafletCityMapAdapter,
} from "./LeafletCityMapAdapter";

export interface MapViewportProps {
  dayKey: string;
  defaultCenter: [number, number];
  preferredProvider: MapProviderId;
  publicConfig: PublicClientConfig | null;
  enabledLayers: Record<CityMapLayerId, boolean>;
  onToggleLayer: (layerId: CityMapLayerId) => void;
  onChangeProvider: (provider: MapProviderId) => void;
  pins: ResolvedCityMapPin[];
  legs: CityRouteLeg[];
  selectedPlaceId: number | null;
  focusRequest: CityCameraFocusRequest | null;
  fitDayTrigger: number;
  onFitEntireDay: () => void;
  isMapPinPlacementMode: boolean;
  onCancelMapPinMode: () => void;
  onSelectPin: (pin: ResolvedCityMapPin) => void;
  onMapPinDrop: (lat: number, lng: number) => void;
  isWalkMode?: boolean;
  locale?: SupportedLocale;
}

/**
 * Рендерит постоянно смонтированный фасад карты с чипсами слоев и контролем зума.
 */
export const MapViewport: React.FC<MapViewportProps> = ({
  dayKey,
  defaultCenter,
  preferredProvider,
  publicConfig,
  enabledLayers,
  onToggleLayer,
  onChangeProvider,
  pins,
  legs,
  selectedPlaceId,
  focusRequest,
  fitDayTrigger,
  onFitEntireDay,
  isMapPinPlacementMode,
  onCancelMapPinMode,
  onSelectPin,
  onMapPinDrop,
  isWalkMode = false,
  locale = "ru",
}) => {
  const [googleScriptFailed, setGoogleScriptFailed] = useState(false);
  const googleKey = (publicConfig?.google_maps_frontend_api_key || "").trim();
  const hasGoogleKey = Boolean(googleKey) && !googleScriptFailed;

  useEffect(() => {
    setGoogleScriptFailed(false);
  }, [googleKey]);

  const effectiveProvider: MapProviderId =
    preferredProvider === "google" && hasGoogleKey ? "google" : "leaflet";

  return (
    <div
      data-testid="city-map-viewport"
      className="relative flex-1 w-full h-full overflow-hidden bg-surface"
    >
      {!isWalkMode && (
        <CityLayerChipsBar
          enabledLayers={enabledLayers}
          onToggleLayer={onToggleLayer}
          mapProvider={effectiveProvider}
          hasGoogleMapsKey={hasGoogleKey}
          onChangeMapProvider={onChangeProvider}
          onFitEntireDay={onFitEntireDay}
          locale={locale}
        />
      )}

      {isMapPinPlacementMode && (
        <div
          data-testid="map-pin-placement-banner"
          className="absolute top-14 start-1/2 -translate-x-1/2 z-[460] inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-card text-foreground border border-border shadow-lg text-xs font-semibold"
        >
          <MapPin className="w-3.5 h-3.5 text-primary" />
          <span>Нажмите на карту, чтобы поставить произвольную точку</span>
          <button
            type="button"
            onClick={onCancelMapPinMode}
            className="text-primary underline ms-1"
          >
            Отмена
          </button>
        </div>
      )}

      {effectiveProvider === "google" ? (
        <GoogleMapAdapter
          apiKey={googleKey}
          mapId={publicConfig?.google_maps_map_id}
          dayKey={dayKey}
          defaultCenter={defaultCenter}
          pins={pins}
          legs={legs}
          showRouteLine={Boolean(enabledLayers.route_line)}
          selectedPlaceId={selectedPlaceId}
          focusRequest={focusRequest}
          fitDayTrigger={fitDayTrigger}
          isMapPinPlacementMode={isMapPinPlacementMode}
          onSelectPin={onSelectPin}
          onMapPinDrop={onMapPinDrop}
          onScriptLoadError={() => setGoogleScriptFailed(true)}
        />
      ) : (
        <LeafletCityMapAdapter
          dayKey={dayKey}
          defaultCenter={defaultCenter}
          pins={pins}
          legs={legs}
          showRouteLine={Boolean(enabledLayers.route_line)}
          selectedPlaceId={selectedPlaceId}
          focusRequest={focusRequest}
          fitDayTrigger={fitDayTrigger}
          isMapPinPlacementMode={isMapPinPlacementMode}
          onSelectPin={onSelectPin}
          onMapPinDrop={onMapPinDrop}
        />
      )}
    </div>
  );
};
