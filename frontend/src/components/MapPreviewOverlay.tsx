/**
 * Плавающий Zero-CLS оверлей выбранной точки на карте (`MapPreviewOverlay`).
 * Включает:
 * - Плавающую панель поверх карты (`absolute top-3 inset-x-0 mx-auto z-[1000] backdrop-blur-md shadow-lg`),
 *   не сдвигающую верстку шапки, карты или списка точек (CLS = 0).
 * - Отображение человекопонятного типа места (`placeTypeLabel`, например «Дорога / Трасса», «Достопримечательность / Замок», «Кафе / Ресторан»).
 * - Диалог подтверждения и ввода названия точки при нажатии «Добавить в маршрут»
 *   с кнопкой очистки (`X` в `end-2`) в 1 клик с установкой фокуса.
 * - Защиту от повторных нажатий (`isSubmitting`) со спиннером «Встраиваем точку в маршрут...».
 * - Окно выбора лучшего дня и места вставки («Куда лучше встроить точку?») при вкладке «Все дни».
 * - Поповер выбора навигатора («Waze», «Google Maps», «Mapy.cz») по кнопке «Поехать сюда».
 */
import React, { useEffect, useRef, useState } from "react";
import L from "leaflet";
import {
  Check,
  Loader2,
  MapPin,
  Navigation,
  Plus,
  Route,
  X,
} from "lucide-react";
import { suggestPlaceInsertions } from "../api";
import { TranslationDictionary } from "../i18n/translations";
import {
  InsertionCandidate,
  LayerCategory,
  PlaceLayer,
  TransportMode,
} from "../types";
import { buildNavigationLinks } from "../utils/navigationLinks";
import {
  GoogleMapsLogoSvg,
  MapyCzLogoSvg,
  WazeLogoSvg,
} from "./NavigatorLogo";
import {
  PlaceLayerSelector,
  PlaceRatingPriceBadges,
} from "./PlaceLayerSelector";

export interface PreviewPinState {
  lat: number;
  lng: number;
  name: string;
  placeTypeLabel?: string;
  resolvingName?: boolean;
  suggestedLayerCategory?: LayerCategory;
  rating?: number | null;
  reviewsCount?: number | null;
  priceLevel?: string | null;
  insertAfterPlaceId?: number | null;
  nextPlaceId?: number | null;
}

export interface MapPreviewOverlayProps {
  tripSlug: string;
  previewPin: PreviewPinState;
  activeDay: number | null;
  nearMeMode: boolean;
  layers?: PlaceLayer[];
  onCreateCustomLayer?: (payload: {
    title_ru: string;
    default_duration_min: number;
    default_transport_mode: TransportMode;
  }) => Promise<PlaceLayer | void>;
  onClosePin: () => void;
  onConfirmAddPlace: (
    name: string,
    lat: number,
    lng: number,
    navigateImmediately: boolean,
    targetDay?: number,
    targetSortOrder?: number,
    layerCategory?: LayerCategory
  ) => Promise<void>;
  onAddShapingWaypoint?: (
    name: string,
    lat: number,
    lng: number
  ) => Promise<void>;
  t: TranslationDictionary;
}

/**
 * Отображает плавающий оверлей выбранной точки на карте, диалог имени и выбор навигатора.
 *
 * @param props Свойства `MapPreviewOverlayProps`.
 * @returns JSX-элемент плавающего оверлея.
 */
export const MapPreviewOverlay: React.FC<MapPreviewOverlayProps> = ({
  tripSlug,
  previewPin,
  activeDay,
  nearMeMode,
  layers,
  onCreateCustomLayer,
  onClosePin,
  onConfirmAddPlace,
  onAddShapingWaypoint,
  t,
}) => {
  const overlayRef = useRef<HTMLDivElement | null>(null);
  const nameInputRef = useRef<HTMLInputElement | null>(null);
  const submittedCoordKeyRef = useRef<string | null>(null);

  const [isAddDialogOpen, setIsAddDialogOpen] = useState(false);
  const [draftName, setDraftName] = useState(previewPin.name);
  const [selectedLayer, setSelectedLayer] = useState<LayerCategory>(
    previewPin.suggestedLayerCategory || "attraction"
  );
  const [isDriveMenuOpen, setIsDriveMenuOpen] = useState(false);
  const [candidates, setCandidates] = useState<InsertionCandidate[]>([]);
  const [loadingCandidates, setLoadingCandidates] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Защита от проваливания кликов сквозь плавающий оверлей на карту Leaflet
  useEffect(() => {
    if (overlayRef.current && L?.DomEvent?.disableClickPropagation) {
      L.DomEvent.disableClickPropagation(overlayRef.current);
    }
  }, [isAddDialogOpen, isDriveMenuOpen]);

  useEffect(() => {
    setDraftName(previewPin.name);
  }, [previewPin.name]);

  useEffect(() => {
    if (previewPin.suggestedLayerCategory) {
      setSelectedLayer(previewPin.suggestedLayerCategory);
    }
  }, [previewPin.suggestedLayerCategory]);

  useEffect(() => {
    setIsAddDialogOpen(false);
    setIsDriveMenuOpen(false);
    setIsSubmitting(false);
    submittedCoordKeyRef.current = null;
  }, [previewPin.lat, previewPin.lng]);

  const fallbackCoordName = `Точка на карте (${previewPin.lat.toFixed(
    3
  )}, ${previewPin.lng.toFixed(3)})`;
  const coordKey = `${previewPin.lat.toFixed(5)}:${previewPin.lng.toFixed(5)}`;

  const handleOpenAddDialog = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (isSubmitting) return;
    setIsDriveMenuOpen(false);
    setDraftName(previewPin.name || fallbackCoordName);
    setIsAddDialogOpen(true);

    if (activeDay === null || nearMeMode) {
      setLoadingCandidates(true);
      try {
        const res = await suggestPlaceInsertions(
          tripSlug,
          previewPin.lat,
          previewPin.lng,
          3
        );
        setCandidates(res.candidates || []);
      } catch {
        setCandidates([
          {
            day_number: 1,
            sort_order: 1,
            detour_km: 0,
            position_type: "after_last",
            prev_place_name: null,
            next_place_name: null,
            label: "День 1 — в маршрут дня",
          },
        ]);
      } finally {
        setLoadingCandidates(false);
      }
    }
  };

  const handleClearDraftName = (e: React.MouseEvent) => {
    e.stopPropagation();
    setDraftName("");
    nameInputRef.current?.focus();
  };

  const handleSubmitSingleDay = async (e: React.FormEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (isSubmitting || submittedCoordKeyRef.current === coordKey) return;
    setIsSubmitting(true);
    submittedCoordKeyRef.current = coordKey;
    try {
      const finalName = draftName.trim() || previewPin.name || fallbackCoordName;
      await onConfirmAddPlace(
        finalName,
        previewPin.lat,
        previewPin.lng,
        false,
        activeDay ?? 1,
        undefined,
        selectedLayer
      );
      onClosePin();
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleSelectCandidate = async (
    e: React.MouseEvent,
    cand: InsertionCandidate
  ) => {
    e.stopPropagation();
    if (isSubmitting || submittedCoordKeyRef.current === coordKey) return;
    setIsSubmitting(true);
    submittedCoordKeyRef.current = coordKey;
    try {
      const finalName = draftName.trim() || previewPin.name || fallbackCoordName;
      await onConfirmAddPlace(
        finalName,
        previewPin.lat,
        previewPin.lng,
        false,
        cand.day_number,
        cand.sort_order,
        selectedLayer
      );
      onClosePin();
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleDriveWithNavigator = async (
    e: React.MouseEvent,
    navUrl: string
  ) => {
    e.stopPropagation();
    if (isSubmitting || submittedCoordKeyRef.current === coordKey) return;
    setIsSubmitting(true);
    submittedCoordKeyRef.current = coordKey;
    try {
      window.open(navUrl, "_blank", "noopener,noreferrer");
      const finalName = draftName.trim() || previewPin.name || fallbackCoordName;
      await onConfirmAddPlace(
        finalName,
        previewPin.lat,
        previewPin.lng,
        true,
        activeDay ?? 1,
        undefined,
        selectedLayer
      );
      onClosePin();
    } finally {
      setIsSubmitting(false);
    }
  };

  const handleQuickShapingWaypoint = async (e: React.MouseEvent) => {
    e.stopPropagation();
    if (
      !onAddShapingWaypoint ||
      isSubmitting ||
      submittedCoordKeyRef.current === coordKey
    ) {
      return;
    }
    setIsSubmitting(true);
    submittedCoordKeyRef.current = coordKey;
    try {
      const finalName =
        previewPin.name && !previewPin.name.startsWith("Точка на карте")
          ? `Трасса: ${previewPin.name}`
          : `Точка трассы (${previewPin.lat.toFixed(3)}, ${previewPin.lng.toFixed(
              3
            )})`;
      await onAddShapingWaypoint(finalName, previewPin.lat, previewPin.lng);
      onClosePin();
    } finally {
      setIsSubmitting(false);
    }
  };

  const navLinks = buildNavigationLinks(previewPin.lat, previewPin.lng);
  const isAllDaysMode = activeDay === null || nearMeMode;

  return (
    <div
      ref={overlayRef}
      onClick={(e) => e.stopPropagation()}
      role="region"
      aria-label="Новая точка на карте"
      className="absolute top-3 inset-x-0 mx-auto z-[1000] max-w-xl w-[calc(100%-1.5rem)] bg-card/95 backdrop-blur-md border border-border rounded-2xl shadow-lg px-3.5 py-2.5 text-xs flex flex-col gap-2"
    >
      {/* Основная строка плавающего оверлея выбранной точки */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-1.5 min-w-0">
          <MapPin className="w-3.5 h-3.5 text-primary shrink-0" />
          {previewPin.placeTypeLabel && (
            <span className="bg-surface text-primary border border-border rounded px-1.5 py-0.5 text-[10px] font-semibold shrink-0">
              {previewPin.placeTypeLabel}
            </span>
          )}
          <span className="font-bold text-foreground truncate">
            {previewPin.name}
          </span>
          <PlaceRatingPriceBadges
            rating={previewPin.rating}
            reviewsCount={previewPin.reviewsCount}
            priceLevel={previewPin.priceLevel}
          />
          <span className="text-muted-foreground shrink-0">
            ({previewPin.lat}, {previewPin.lng})
          </span>
        </div>

        <div className="flex flex-wrap items-center gap-1.5 relative">
          {onAddShapingWaypoint && activeDay !== null && !nearMeMode && (
            <button
              type="button"
              disabled={isSubmitting}
              onClick={handleQuickShapingWaypoint}
              title="Встроить транзитную точку трассы (0 мин осмотра) и пустить маршрут через эту дорогу"
              className="flex items-center gap-1 bg-surface hover:bg-muted text-primary border border-primary/50 rounded-lg px-2 py-1 font-semibold disabled:opacity-50"
            >
              <Route className="w-3.5 h-3.5 shrink-0" />
              <span>+ Через эту дорогу</span>
            </button>
          )}

          <button
            type="button"
            disabled={isSubmitting}
            onClick={handleOpenAddDialog}
            className="flex items-center gap-1 bg-surface hover:bg-muted text-primary border border-border rounded-lg px-2.5 py-1 font-semibold disabled:opacity-50"
          >
            <Plus className="w-3.5 h-3.5" />
            <span>{t.addUnplannedStop}</span>
          </button>

          <div className="relative">
            <button
              type="button"
              disabled={isSubmitting}
              onClick={(e) => {
                e.stopPropagation();
                setIsAddDialogOpen(false);
                setIsDriveMenuOpen((v) => !v);
              }}
              className="flex items-center gap-1 bg-accent text-primary-foreground rounded-lg px-2.5 py-1 font-semibold disabled:opacity-50"
            >
              <Navigation className="w-3.5 h-3.5" />
              <span>{t.driveHereNow}</span>
            </button>

            {isDriveMenuOpen && (
              <div
                role="menu"
                aria-label="Выбор навигатора"
                className="absolute top-full mt-1.5 end-0 z-[1050] w-44 bg-card border border-border rounded-xl shadow-xl p-1.5 flex flex-col gap-1"
              >
                <button
                  type="button"
                  role="menuitem"
                  disabled={isSubmitting}
                  onClick={(e) => handleDriveWithNavigator(e, navLinks.waze)}
                  className="flex items-center gap-2 w-full px-2.5 py-1.5 rounded-lg hover:bg-muted text-foreground font-medium text-start disabled:opacity-50"
                >
                  <WazeLogoSvg className="w-4 h-4" />
                  <span>Waze</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={isSubmitting}
                  onClick={(e) =>
                    handleDriveWithNavigator(e, navLinks.googleDriving)
                  }
                  className="flex items-center gap-2 w-full px-2.5 py-1.5 rounded-lg hover:bg-muted text-foreground font-medium text-start disabled:opacity-50"
                >
                  <GoogleMapsLogoSvg className="w-4 h-4" />
                  <span>Google Maps</span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  disabled={isSubmitting}
                  onClick={(e) => handleDriveWithNavigator(e, navLinks.mapyCz)}
                  className="flex items-center gap-2 w-full px-2.5 py-1.5 rounded-lg hover:bg-muted text-foreground font-medium text-start disabled:opacity-50"
                >
                  <MapyCzLogoSvg className="w-4 h-4" />
                  <span>Mapy.cz</span>
                </button>
              </div>
            )}
          </div>

          <button
            type="button"
            aria-label="Закрыть точку на карте"
            onClick={(e) => {
              e.stopPropagation();
              e.preventDefault();
              onClosePin();
            }}
            className="bg-surface hover:bg-muted text-foreground border border-border rounded-lg p-1 font-bold"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Диалог подтверждения названия точки и выбора позиции гео-вставки */}
      {isAddDialogOpen && (
        <form
          onSubmit={handleSubmitSingleDay}
          className="border-t border-border pt-2 flex flex-col gap-2"
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label
              htmlFor="add-place-name-input"
              className="font-semibold text-foreground"
            >
              Название и слой точки в маршруте:
            </label>
            <PlaceLayerSelector
              value={selectedLayer}
              layers={layers}
              onChangeLayer={setSelectedLayer}
              onCreateCustomLayer={onCreateCustomLayer}
              compact={false}
            />
          </div>
          <div className="relative flex items-center">
            <input
              ref={nameInputRef}
              id="add-place-name-input"
              type="text"
              disabled={isSubmitting}
              value={draftName}
              onChange={(e) => setDraftName(e.target.value)}
              onKeyDown={(e) => {
                if (
                  e.key === "Enter" &&
                  (e.nativeEvent.isComposing || e.keyCode === 229)
                ) {
                  e.preventDefault();
                }
              }}
              placeholder={fallbackCoordName}
              className="w-full bg-surface text-foreground border border-border rounded-lg ps-2.5 pe-8 py-1.5 font-semibold"
              autoFocus
            />
            <button
              type="button"
              onClick={handleClearDraftName}
              aria-label="Очистить поле названия"
              title="Очистить поле в 1 клик"
              className="absolute end-2 text-muted-foreground hover:text-foreground font-bold p-0.5"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          {!isAllDaysMode ? (
            <div className="flex items-center justify-end gap-2">
              <button
                type="button"
                disabled={isSubmitting}
                onClick={() => setIsAddDialogOpen(false)}
                className="bg-surface hover:bg-muted text-muted-foreground border border-border rounded-lg px-2.5 py-1 font-medium disabled:opacity-50"
              >
                Отмена
              </button>
              <button
                type="submit"
                disabled={isSubmitting}
                className="flex items-center gap-1 bg-accent text-primary-foreground rounded-lg px-3 py-1 font-semibold disabled:opacity-60"
              >
                {isSubmitting ? (
                  <>
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                    <span>Встраиваем точку в маршрут...</span>
                  </>
                ) : (
                  <>
                    <Check className="w-3.5 h-3.5" />
                    <span>Подтвердить и встроить в День {activeDay}</span>
                  </>
                )}
              </button>
            </div>
          ) : (
            <div className="space-y-1.5">
              <div className="font-semibold text-primary">
                Куда лучше встроить точку «{draftName.trim() || previewPin.name}»?
              </div>
              {loadingCandidates ? (
                <div className="text-muted-foreground py-1 flex items-center gap-1.5">
                  <Loader2 className="w-3.5 h-3.5 animate-spin text-primary" />
                  <span>Вычисляем оптимальные точки гео-вставки...</span>
                </div>
              ) : (
                <div className="flex flex-col gap-1.5">
                  {candidates.map((cand, idx) => (
                    <div
                      key={`${cand.day_number}-${cand.sort_order}-${idx}`}
                      className="flex items-center justify-between gap-2 bg-surface border border-border rounded-lg px-2.5 py-1.5"
                    >
                      <span className="font-medium text-foreground">
                        <strong>{cand.label}</strong> (+{cand.detour_km} км)
                      </span>
                      <button
                        type="button"
                        disabled={isSubmitting}
                        onClick={(e) => handleSelectCandidate(e, cand)}
                        className="flex items-center gap-1 bg-accent text-primary-foreground rounded-lg px-2.5 py-1 font-semibold shrink-0 disabled:opacity-60"
                      >
                        {isSubmitting ? (
                          <>
                            <Loader2 className="w-3.5 h-3.5 animate-spin" />
                            <span>Встраиваем...</span>
                          </>
                        ) : (
                          <>
                            <Check className="w-3.5 h-3.5" />
                            <span>Выбрать</span>
                          </>
                        )}
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </form>
      )}
    </div>
  );
};
