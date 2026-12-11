/**
 * Единый постоянно смонтированный в DOM фасад карты `MapViewport` для TripPilot 2.0.
 *
 * Гарантирует:
 * - Переключение между `GoogleMapAdapter` и `LeafletCityMapAdapter` с мягким автоматическим
 *   фоллбэком на Leaflet/OSM, если `google_maps_frontend_api_key` пуст или недоступен.
 * - Постоянное присутствие контейнера карты в DOM при открытии `PlaceDetailSheet`,
 *   движении `Bottom Sheet`, смене вкладок и переходе в `Walk Mode` (0 повторных `Map Load`).
 * - Быстрое добавление любого места прямо с карты (`MapQuickAddPlaceCard`):
 *   1) нативный POI на подложке Google Maps (`event.placeId`),
 *   2) любой собственный пин любого слоя/категории (`plan`, `active_options`, `food_meal`, `transport`, `accommodation`, `muted`),
 *   3) произвольная точка по кнопке `+ Точка` или правому клику (`contextmenu`).
 */
import React, { useEffect, useState } from "react";
import { MapPin } from "lucide-react";
import { SupportedLocale } from "../../types";
import {
  CityMapLayerId,
  CityRouteLeg,
  MapProviderId,
  PlaceCategoryCode,
  PublicClientConfig,
} from "../../types/cityMode";
import { ResolvedCityMapPin } from "../../utils/cityLayerFilters";
import { CityLayerChipsBar } from "./CityLayerChipsBar";
import { GoogleMapAdapter } from "./GoogleMapAdapter";
import {
  CityCameraFocusRequest,
  LeafletCityMapAdapter,
} from "./LeafletCityMapAdapter";
import {
  MapQuickAddPlaceCard,
  MapQuickSelectionState,
} from "./MapQuickAddPlaceCard";

export interface MapViewportProps {
  dayKey: string;
  activeDayNumber?: number;
  activeDayDate?: string | null;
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
  onToggleMapPinMode?: () => void;
  onCancelMapPinMode: () => void;
  onSelectPin: (pin: ResolvedCityMapPin) => void;
  onMapPinDrop: (lat: number, lng: number) => void;
  onSelectNativePoi?: (googlePlaceId: string, lat: number, lng: number) => void;
  quickMapSelection?: MapQuickSelectionState | null;
  quickAssignOptionPin?: ResolvedCityMapPin | null;
  plannedDaysByPlaceId?: Record<string, number[]>;
  allDayNumbers?: number[];
  onQuickAddOptionToDay?: (placeId: number, dayNum: number) => Promise<void>;
  onQuickRemovePlaceFromActiveDay?: (
    placeId: number,
    stopId?: number | null
  ) => Promise<void>;
  onQuickSoftDeletePlace?: (placeId: number) => Promise<void>;
  onCreatePlaceFromMap?: (params: {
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
  }) => Promise<void>;
  onOpenOptionDetails?: (placeId: number) => void;
  onDismissQuickOption?: () => void;
  isDetailSheetOpen?: boolean;
  isWalkMode?: boolean;
  locale?: SupportedLocale;
}

export const MapViewport: React.FC<MapViewportProps> = ({
  dayKey,
  activeDayNumber = 1,
  activeDayDate = null,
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
  onToggleMapPinMode,
  onCancelMapPinMode,
  onSelectPin,
  onMapPinDrop,
  onSelectNativePoi,
  quickMapSelection = null,
  quickAssignOptionPin = null,
  plannedDaysByPlaceId = {},
  allDayNumbers = [1],
  onQuickAddOptionToDay,
  onQuickRemovePlaceFromActiveDay,
  onQuickSoftDeletePlace,
  onCreatePlaceFromMap,
  onOpenOptionDetails,
  onDismissQuickOption,
  isDetailSheetOpen = false,
  isWalkMode = false,
  locale = "ru",
}) => {
  const isRtl = locale === "he";
  const [googleScriptFailed, setGoogleScriptFailed] = useState(false);
  const googleKey = (publicConfig?.google_maps_frontend_api_key || "").trim();
  const hasGoogleKey = Boolean(googleKey) && !googleScriptFailed;

  useEffect(() => {
    setGoogleScriptFailed(false);
  }, [googleKey]);

  const effectiveProvider: MapProviderId =
    preferredProvider === "google" && hasGoogleKey ? "google" : "leaflet";

  const activeSelection: MapQuickSelectionState | null =
    quickMapSelection ||
    (quickAssignOptionPin
      ? { mode: "existing_pin", pin: quickAssignOptionPin }
      : null);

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
          isMapPinPlacementMode={isMapPinPlacementMode}
          onToggleMapPinMode={onToggleMapPinMode}
          locale={locale}
        />
      )}

      {isMapPinPlacementMode && (
        <div
          data-testid="map-pin-placement-banner"
          className="absolute top-14 start-1/2 -translate-x-1/2 z-[460] inline-flex items-center gap-2 px-3.5 py-1.5 rounded-full bg-card text-foreground border border-border shadow-lg text-xs font-semibold"
        >
          <MapPin className="w-3.5 h-3.5 text-primary" />
          <span>Нажмите на карту, чтобы поставить точку</span>
          <button
            type="button"
            onClick={onCancelMapPinMode}
            className="text-primary underline ms-1"
          >
            Отмена
          </button>
        </div>
      )}

      {!isWalkMode && activeSelection && (
        <MapQuickAddPlaceCard
          selection={activeSelection}
          activeDayNumber={activeDayNumber}
          activeDayDate={activeDayDate}
          allDayNumbers={allDayNumbers}
          plannedDaysByPlaceId={plannedDaysByPlaceId}
          onAddExistingPlaceToDay={async (placeId, targetDay) => {
            await onQuickAddOptionToDay?.(placeId, targetDay);
          }}
          onRemovePlaceFromActiveDay={
            onQuickRemovePlaceFromActiveDay
              ? async (placeId, stopId) => {
                  await onQuickRemovePlaceFromActiveDay(placeId, stopId);
                }
              : undefined
          }
          onSoftDeleteExistingPlace={
            onQuickSoftDeletePlace
              ? async (placeId) => {
                  await onQuickSoftDeletePlace(placeId);
                }
              : undefined
          }
          onOpenExistingPlaceDetails={(placeId) => {
            onOpenOptionDetails?.(placeId);
          }}
          onCreatePlaceFromMap={async (params) => {
            await onCreatePlaceFromMap?.(params);
          }}
          onClose={() => onDismissQuickOption?.()}
        />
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
          isDetailSheetOpen={isDetailSheetOpen}
          isRtl={isRtl}
          onSelectPin={onSelectPin}
          onMapPinDrop={onMapPinDrop}
          onSelectNativePoi={onSelectNativePoi}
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
          isDetailSheetOpen={isDetailSheetOpen}
          isRtl={isRtl}
          onSelectPin={onSelectPin}
          onMapPinDrop={onMapPinDrop}
          onSelectNativePoi={onSelectNativePoi}
        />
      )}
    </div>
  );
};
