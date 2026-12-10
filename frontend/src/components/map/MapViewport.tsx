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
import { BookOpen, CalendarCheck, MapPin, Plus, X } from "lucide-react";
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
  quickAssignOptionPin?: ResolvedCityMapPin | null;
  plannedDaysByPlaceId?: Record<string, number[]>;
  allDayNumbers?: number[];
  onQuickAddOptionToDay?: (placeId: number, dayNum: number) => Promise<void>;
  onOpenOptionDetails?: (placeId: number) => void;
  onDismissQuickOption?: () => void;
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
  quickAssignOptionPin = null,
  plannedDaysByPlaceId = {},
  allDayNumbers = [1],
  onQuickAddOptionToDay,
  onOpenOptionDetails,
  onDismissQuickOption,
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

      {!isWalkMode && quickAssignOptionPin?.placeId && (
        <div
          data-testid="map-option-quick-assign-card"
          className="absolute bottom-3 start-3 end-3 sm:max-w-md z-[465] rounded-2xl bg-card border border-border shadow-xl p-3 space-y-2 text-xs"
        >
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0 space-y-0.5">
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="font-bold text-foreground truncate">
                  {quickAssignOptionPin.title}
                </span>
                {(plannedDaysByPlaceId[String(quickAssignOptionPin.placeId)] ||
                  []).length > 0 && (
                  <span
                    data-testid="map-popup-planned-days-badge"
                    className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md bg-primary/15 text-primary border border-primary/30 text-[10px] font-bold"
                  >
                    <CalendarCheck className="w-2.5 h-2.5" />
                    <span>
                      В плане:{" "}
                      {(
                        plannedDaysByPlaceId[
                          String(quickAssignOptionPin.placeId)
                        ] || []
                      )
                        .map((d) => `Д${d}`)
                        .join(", ")}
                    </span>
                  </span>
                )}
              </div>
              {quickAssignOptionPin.place?.user_notes && (
                <p className="text-[11px] text-muted-foreground truncate">
                  {quickAssignOptionPin.place.user_notes}
                </p>
              )}
            </div>
            <button
              type="button"
              aria-label="Закрыть попап пина"
              onClick={onDismissQuickOption}
              className="p-1 rounded-lg bg-surface text-muted-foreground hover:text-foreground"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {allDayNumbers.map((d) => (
              <button
                key={d}
                type="button"
                data-testid={`quick-assign-pin-day-${d}`}
                onClick={() =>
                  onQuickAddOptionToDay?.(quickAssignOptionPin.placeId!, d)
                }
                className="inline-flex items-center gap-0.5 px-2.5 py-1 rounded-lg bg-accent text-accent-foreground font-bold text-[11px]"
              >
                <Plus className="w-3 h-3" />
                <span>В Д{d}</span>
              </button>
            ))}

            <button
              type="button"
              data-testid="quick-assign-open-details-btn"
              onClick={() => onOpenOptionDetails?.(quickAssignOptionPin.placeId!)}
              className="inline-flex items-center gap-1 px-2.5 py-1 rounded-lg bg-surface hover:bg-muted text-primary border border-border font-semibold ms-auto"
            >
              <BookOpen className="w-3.5 h-3.5" />
              <span>Детали</span>
            </button>
          </div>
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
