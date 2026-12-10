/**
 * Компактная плавающая карточка быстрого добавления любого места прямо с карты (`MapQuickAddPlaceCard`).
 *
 * Покрывает все 3 сценария добавления с карты без перехода во вкладку поиска:
 * 1. Клик по нативному объекту POI на подложке Google Maps (`event.placeId` -> детали через `Quota Guard`);
 * 2. Клик по ЛЮБОМУ нашему пину на карте (любой категории и слоя: жилье, еда, кофе, транспорт, опции, закрытые и точки плана);
 * 3. Постановка произвольной точки (`+ Точка` или правый клик `contextmenu`) с вводом названия и выбором категории.
 *
 * Использует 100% непрозрачный фон `bg-card`, семантические цвета, логические свойства RTL/LTR и векторные иконки `lucide-react`.
 */
import React, { useEffect, useState } from "react";
import {
  BookOpen,
  CalendarCheck,
  Loader2,
  MapPin,
  Plus,
  X,
} from "lucide-react";
import {
  NativeMapPoiDetails,
  PlaceCategoryCode,
} from "../../types/cityMode";
import { ResolvedCityMapPin } from "../../utils/cityLayerFilters";
import {
  ALL_CITY_CATEGORY_CODES,
  CITY_CATEGORIES_META,
} from "./CategoryIconBadge";

export type MapQuickSelectionState =
  | {
      mode: "existing_pin";
      pin: ResolvedCityMapPin;
    }
  | {
      mode: "native_poi";
      googlePlaceId: string;
      lat: number;
      lng: number;
      isLoading: boolean;
      details: NativeMapPoiDetails | null;
    }
  | {
      mode: "custom_coords";
      lat: number;
      lng: number;
    };

export interface MapQuickAddPlaceCardProps {
  selection: MapQuickSelectionState;
  activeDayNumber: number;
  allDayNumbers: number[];
  plannedDaysByPlaceId?: Record<string, number[]>;
  onAddExistingPlaceToDay: (placeId: number, targetDay: number) => Promise<void>;
  onOpenExistingPlaceDetails: (placeId: number) => void;
  onCreatePlaceFromMap: (params: {
    name: string;
    lat: number;
    lng: number;
    category: PlaceCategoryCode;
    googlePlaceId?: string | null;
    address?: string | null;
    officialWebsite?: string | null;
    source: "google_poi" | "map_pin";
    targetDayNumber: number | null;
  }) => Promise<void>;
  onClose: () => void;
}

export const MapQuickAddPlaceCard: React.FC<MapQuickAddPlaceCardProps> = ({
  selection,
  activeDayNumber,
  allDayNumbers,
  plannedDaysByPlaceId = {},
  onAddExistingPlaceToDay,
  onOpenExistingPlaceDetails,
  onCreatePlaceFromMap,
  onClose,
}) => {
  const [customName, setCustomName] = useState("");
  const [selectedCategory, setSelectedCategory] =
    useState<PlaceCategoryCode>("sight");
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    if (selection.mode === "custom_coords") {
      setCustomName(
        `Точка на карте (${selection.lat.toFixed(4)}, ${selection.lng.toFixed(4)})`
      );
      setSelectedCategory("sight");
    } else if (selection.mode === "native_poi" && selection.details) {
      setCustomName(selection.details.name || "Объект Google Maps");
      setSelectedCategory(selection.details.suggested_category || "sight");
    }
  }, [selection]);

  // 1. Существующий пин на карте (включая нативный POI, который уже есть в базе поездки!)
  const resolvedExistingPlaceId =
    selection.mode === "existing_pin"
      ? selection.pin.placeId
      : selection.mode === "native_poi"
      ? selection.details?.existing_place_id ?? null
      : null;

  if (selection.mode === "existing_pin" || resolvedExistingPlaceId !== null) {
    const placeId = resolvedExistingPlaceId;
    const nativeDetails =
      selection.mode === "native_poi" ? selection.details : null;
    const title =
      selection.mode === "existing_pin"
        ? selection.pin.title
        : nativeDetails?.name || "Локация поездки";
    const subtitle =
      selection.mode === "existing_pin"
        ? selection.pin.place?.user_notes || selection.pin.place?.address || null
        : nativeDetails?.address || null;
    const primaryCat: PlaceCategoryCode =
      selection.mode === "existing_pin"
        ? selection.pin.primaryCategory
        : nativeDetails?.suggested_category || "sight";
    const scheduledDays =
      placeId !== null ? plannedDaysByPlaceId[String(placeId)] || [] : [];
    const otherDays = allDayNumbers.filter((d) => d !== activeDayNumber);

    const handleQuickAddDay = async (dayNum: number) => {
      if (!placeId || submitting) return;
      setSubmitting(true);
      try {
        await onAddExistingPlaceToDay(placeId, dayNum);
      } finally {
        setSubmitting(false);
      }
    };

    return (
      <div
        data-testid="map-option-quick-assign-card"
        className="absolute bottom-3 start-3 end-3 sm:max-w-md z-[465] rounded-2xl bg-card border border-border shadow-2xl p-3 space-y-2.5 text-xs"
      >
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0 space-y-0.5">
            <div className="flex flex-wrap items-center gap-1.5">
              <span className="font-bold text-foreground break-words">
                {title}
              </span>
              <span className="px-1.5 py-0.5 rounded-md bg-surface border border-border text-[10px] font-semibold text-muted-foreground">
                {CITY_CATEGORIES_META[primaryCat]?.labelRu || primaryCat}
              </span>
              {scheduledDays.length > 0 && (
                <span
                  data-testid="map-popup-planned-days-badge"
                  className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md bg-primary/15 text-primary border border-primary/30 text-[10px] font-bold"
                >
                  <CalendarCheck className="w-2.5 h-2.5" />
                  <span>
                    В плане: {scheduledDays.map((d) => `Д${d}`).join(", ")}
                  </span>
                </span>
              )}
            </div>
            {subtitle && (
              <p className="text-[11px] text-muted-foreground line-clamp-2 break-words">
                {subtitle}
              </p>
            )}
          </div>
          <button
            type="button"
            aria-label="Закрыть попап пина"
            onClick={onClose}
            className="p-1 rounded-lg bg-surface text-muted-foreground hover:text-foreground shrink-0"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {placeId !== null && (
            <>
              <button
                type="button"
                disabled={submitting}
                data-testid={`quick-assign-pin-day-${activeDayNumber}`}
                onClick={() => void handleQuickAddDay(activeDayNumber)}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-primary text-primary-foreground font-bold text-[11px] disabled:opacity-50"
              >
                {submitting ? (
                  <Loader2 className="w-3 h-3 animate-spin" />
                ) : (
                  <Plus className="w-3 h-3" />
                )}
                <span>+ В Д{activeDayNumber}</span>
              </button>

              {otherDays.map((d) => (
                <button
                  key={d}
                  type="button"
                  disabled={submitting}
                  data-testid={`quick-assign-pin-day-${d}`}
                  onClick={() => void handleQuickAddDay(d)}
                  className="inline-flex items-center gap-0.5 px-2 py-1.5 rounded-lg bg-surface hover:bg-muted text-foreground border border-border font-bold text-[11px] disabled:opacity-50"
                >
                  <Plus className="w-3 h-3 text-primary" />
                  <span>Д{d}</span>
                </button>
              ))}

              <button
                type="button"
                data-testid="quick-assign-open-details-btn"
                onClick={() => onOpenExistingPlaceDetails(placeId)}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-muted text-primary border border-border font-semibold ms-auto"
              >
                <BookOpen className="w-3.5 h-3.5" />
                <span>Детали</span>
              </button>
            </>
          )}
        </div>
      </div>
    );
  }

  // 2. Новый объект с карты: Нативный POI Google Maps или Произвольная координата (+ Точка / Правый клик)
  const isNativeLoading = selection.mode === "native_poi" && selection.isLoading;
  const latVal =
    selection.mode === "native_poi"
      ? selection.details?.lat ?? selection.lat
      : selection.lat;
  const lngVal =
    selection.mode === "native_poi"
      ? selection.details?.lng ?? selection.lng
      : selection.lng;

  const handleSubmitNewMapPlace = async (targetDayNumber: number | null) => {
    const cleanTitle = customName.trim();
    if (!cleanTitle || submitting || isNativeLoading) return;
    setSubmitting(true);
    try {
      await onCreatePlaceFromMap({
        name: cleanTitle,
        lat: latVal,
        lng: lngVal,
        category: selectedCategory,
        googlePlaceId:
          selection.mode === "native_poi" ? selection.googlePlaceId : null,
        address:
          selection.mode === "native_poi"
            ? selection.details?.address || null
            : null,
        officialWebsite:
          selection.mode === "native_poi"
            ? selection.details?.official_website || null
            : null,
        source: selection.mode === "native_poi" ? "google_poi" : "map_pin",
        targetDayNumber,
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      data-testid="map-new-place-quick-card"
      className="absolute bottom-3 start-3 end-3 sm:max-w-md z-[465] rounded-2xl bg-card border border-border shadow-2xl p-3.5 space-y-2.5 text-xs"
    >
      <div className="flex items-start justify-between gap-2">
        <div className="inline-flex items-center gap-1.5 font-bold text-foreground">
          <MapPin className="w-4 h-4 text-primary shrink-0" />
          <span>
            {selection.mode === "native_poi"
              ? "Объект на карте Google Maps"
              : "Новая точка на карте"}
          </span>
        </div>
        <button
          type="button"
          aria-label="Закрыть карточку точки карты"
          onClick={onClose}
          className="p-1 rounded-lg bg-surface text-muted-foreground hover:text-foreground shrink-0"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>

      {isNativeLoading ? (
        <div
          data-testid="native-poi-loading"
          className="py-2 inline-flex items-center gap-2 text-muted-foreground font-medium"
        >
          <Loader2 className="w-4 h-4 animate-spin text-primary" />
          <span>Загружаем данные места...</span>
        </div>
      ) : (
        <>
          <div className="space-y-1.5">
            <input
              type="text"
              data-testid="map-quick-place-name-input"
              value={customName}
              onChange={(e) => setCustomName(e.target.value)}
              placeholder="Название места, смотровой или кафе..."
              className="w-full bg-surface text-foreground border border-border rounded-xl px-2.5 py-1.5 font-semibold"
            />
            {selection.mode === "native_poi" && selection.details?.address && (
              <p className="text-[11px] text-muted-foreground break-words">
                {selection.details.address}
              </p>
            )}
            <div className="flex items-center gap-1.5">
              <span className="text-[11px] text-muted-foreground shrink-0">
                Категория:
              </span>
              <select
                aria-label="Категория точки с карты"
                data-testid="map-quick-place-category-select"
                value={selectedCategory}
                onChange={(e) =>
                  setSelectedCategory(e.target.value as PlaceCategoryCode)
                }
                className="flex-1 bg-surface text-foreground border border-border rounded-lg px-2 py-1 text-[11px] font-semibold"
              >
                {ALL_CITY_CATEGORY_CODES.map((cat) => (
                  <option key={cat} value={cat}>
                    {CITY_CATEGORIES_META[cat].labelRu}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            <button
              type="button"
              disabled={submitting || !customName.trim()}
              data-testid={`map-quick-add-to-day-${activeDayNumber}`}
              onClick={() => void handleSubmitNewMapPlace(activeDayNumber)}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-primary text-primary-foreground font-bold text-[11px] disabled:opacity-50"
            >
              {submitting ? (
                <Loader2 className="w-3 h-3 animate-spin" />
              ) : (
                <Plus className="w-3 h-3" />
              )}
              <span>+ В Д{activeDayNumber}</span>
            </button>

            {allDayNumbers.length > 1 && (
              <select
                aria-label="Добавить точку с карты в другой день"
                data-testid="map-quick-other-day-select"
                disabled={submitting || !customName.trim()}
                value=""
                onChange={(e) => {
                  const d = Number(e.target.value);
                  if (d) void handleSubmitNewMapPlace(d);
                }}
                className="bg-surface text-foreground border border-border rounded-lg px-2 py-1.5 text-[11px] font-bold"
              >
                <option value="">+ Д1..Д{allDayNumbers.length}</option>
                {allDayNumbers.map((d) => (
                  <option key={d} value={d}>
                    + В День {d}
                  </option>
                ))}
              </select>
            )}

            <button
              type="button"
              disabled={submitting || !customName.trim()}
              data-testid="map-quick-add-to-options-btn"
              onClick={() => void handleSubmitNewMapPlace(null)}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-muted text-primary border border-border font-bold text-[11px] ms-auto disabled:opacity-50"
            >
              <Plus className="w-3 h-3" />
              <span>+ В опции</span>
            </button>
          </div>
        </>
      )}
    </div>
  );
};
