/**
 * Богатая плавающая карточка предпросмотра и быстрого добавления места прямо с карты (`MapQuickAddPlaceCard`).
 *
 * Покрывает все 3 сценария добавления с карты без перехода во вкладку поиска:
 * 1. Клик по нативному объекту POI на подложке Google Maps (`event.placeId`):
 *    - название, адрес, автокатегория по `types`, рейтинг + число отзывов, статус «Открыто сейчас / Закрыто»,
 *      часы работы на выбранный день поездки (с обоими окнами сиесты) + раскрывающееся недельное расписание,
 *      краткое описание, ссылки на официальный сайт и Google Maps, а также кнопка «Запросить справку и часы у ИИ»;
 *    - честное сообщение об ошибке, если оба источника (бэкенд и браузерный Google Maps SDK) отклонили запрос;
 * 2. Клик по ЛЮБОМУ нашему пину на карте (все слои и категории);
 * 3. Постановка произвольной точки (`+ Точка` или правый клик `contextmenu`).
 *
 * Без дублирования текстовых плюсов рядом с иконкой `<Plus />` (`В Д1`, `В опции`).
 */
import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  CalendarCheck,
  ChevronDown,
  ChevronUp,
  Clock,
  ExternalLink,
  Globe,
  Loader2,
  MapPin,
  Plus,
  Sparkles,
  Star,
  Trash2,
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
      errorMessage?: string | null;
    }
  | {
      mode: "custom_coords";
      lat: number;
      lng: number;
      osmSuggestedDetails?: NativeMapPoiDetails | null;
    };

export interface MapQuickAddPlaceCardProps {
  selection: MapQuickSelectionState;
  activeDayNumber: number;
  activeDayDate?: string | null;
  allDayNumbers: number[];
  plannedDaysByPlaceId?: Record<string, number[]>;
  onAddExistingPlaceToDay: (placeId: number, targetDay: number) => Promise<void>;
  onRemovePlaceFromActiveDay?: (placeId: number, stopId?: number | null) => Promise<void>;
  onSoftDeleteExistingPlace?: (placeId: number) => Promise<void>;
  onOpenExistingPlaceDetails: (placeId: number) => void;
  onCreatePlaceFromMap: (params: {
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
  onClose: () => void;
}

const WEEKDAY_CODES = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"] as const;
const ORDERED_WEEKDAYS = [
  { code: "mon", label: "Пн" },
  { code: "tue", label: "Вт" },
  { code: "wed", label: "Ср" },
  { code: "thu", label: "Чт" },
  { code: "fri", label: "Пт" },
  { code: "sat", label: "Сб" },
  { code: "sun", label: "Вс" },
];

function resolveWeekdayCodeFromIso(isoDate?: string | null): string {
  if (isoDate && /^\d{4}-\d{2}-\d{2}/.test(isoDate)) {
    const [y, m, d] = isoDate.slice(0, 10).split("-").map(Number);
    const dt = new Date(Date.UTC(y, (m || 1) - 1, d || 1));
    return WEEKDAY_CODES[dt.getUTCDay()] || "mon";
  }
  return WEEKDAY_CODES[new Date().getDay()] || "mon";
}

function formatDayWindows(
  windows: Array<{ open_time: string; close_time: string }> | undefined
): string {
  if (!windows || windows.length === 0) return "Закрыто";
  return windows.map((w) => `${w.open_time}–${w.close_time}`).join(", ");
}

export const MapQuickAddPlaceCard: React.FC<MapQuickAddPlaceCardProps> = ({
  selection,
  activeDayNumber,
  activeDayDate,
  allDayNumbers,
  plannedDaysByPlaceId = {},
  onAddExistingPlaceToDay,
  onRemovePlaceFromActiveDay,
  onSoftDeleteExistingPlace,
  onOpenExistingPlaceDetails,
  onCreatePlaceFromMap,
  onClose,
}) => {
  const [customName, setCustomName] = useState("");
  const [selectedCategory, setSelectedCategory] =
    useState<PlaceCategoryCode>("sight");
  const [showWeeklyHours, setShowWeeklyHours] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [confirmDeleteTripOpen, setConfirmDeleteTripOpen] = useState(false);

  useEffect(() => {
    setShowWeeklyHours(false);
    setConfirmDeleteTripOpen(false);
    if (selection.mode === "custom_coords") {
      if (selection.osmSuggestedDetails?.name) {
        setCustomName((prev) => prev || selection.osmSuggestedDetails?.name || "");
        setSelectedCategory(
          selection.osmSuggestedDetails.suggested_category || "sight"
        );
      } else {
        setCustomName("");
        setSelectedCategory("sight");
      }
    } else if (selection.mode === "native_poi" && selection.details) {
      setCustomName(selection.details.name || "");
      setSelectedCategory(selection.details.suggested_category || "sight");
    } else if (selection.mode === "native_poi" && selection.errorMessage) {
      setCustomName("");
      setSelectedCategory("sight");
    }
  }, [selection]);

  // 1. Существующий пин на карте (или нативный POI, который уже сохранен в поездке)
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
    const ratingVal =
      selection.mode === "existing_pin"
        ? selection.pin.place?.rating ?? null
        : nativeDetails?.rating ?? null;
    const scheduledDays =
      placeId !== null ? plannedDaysByPlaceId[String(placeId)] || [] : [];
    const pinStopId =
      selection.mode === "existing_pin" ? selection.pin.stopId : null;
    const isInActiveDay =
      scheduledDays.includes(activeDayNumber) || Boolean(pinStopId);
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

    const handleQuickRemoveFromActiveDay = async () => {
      if (!placeId || !onRemovePlaceFromActiveDay || submitting) return;
      setSubmitting(true);
      try {
        await onRemovePlaceFromActiveDay(placeId, pinStopId);
      } finally {
        setSubmitting(false);
      }
    };

    const handleQuickSoftDeleteFromTrip = async () => {
      if (!placeId || !onSoftDeleteExistingPlace || submitting) return;
      if (scheduledDays.length > 0 && !confirmDeleteTripOpen) {
        setConfirmDeleteTripOpen(true);
        return;
      }
      setSubmitting(true);
      try {
        await onSoftDeleteExistingPlace(placeId);
        setConfirmDeleteTripOpen(false);
      } finally {
        setSubmitting(false);
      }
    };

    return (
      <div
        data-testid="map-option-quick-assign-card"
        className="absolute bottom-3 start-3 end-3 sm:max-w-md z-[465] rounded-2xl bg-card border border-border shadow-2xl p-3.5 space-y-2.5 text-xs"
      >
        {/* Крестик закрытия плашки строго в углу top-2.5 end-2.5 без резервирования пустого правого столбца под остальными строками */}
        <button
          type="button"
          data-testid="close-map-quick-card-btn"
          aria-label="Закрыть попап пина"
          onClick={onClose}
          className="absolute top-2.5 end-2.5 p-1.5 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground"
        >
          <X className="w-3.5 h-3.5" />
        </button>

        <div className="w-full min-w-0 space-y-1">
          <div className="w-full pe-8 font-bold text-sm text-foreground leading-snug break-words">
            {title}
          </div>
          <div className="w-full flex flex-wrap items-center gap-1.5">
            <span className="px-1.5 py-0.5 rounded-md bg-surface border border-border text-[10px] font-semibold text-muted-foreground whitespace-nowrap shrink-0">
              {CITY_CATEGORIES_META[primaryCat]?.labelRu || primaryCat}
            </span>
            {typeof ratingVal === "number" && ratingVal > 0 && (
              <span className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md bg-amber-500/15 text-amber-500 font-bold text-[10px] whitespace-nowrap shrink-0">
                <Star className="w-2.5 h-2.5 fill-current" />
                <span>{ratingVal.toFixed(1)}</span>
              </span>
            )}
            {scheduledDays.length > 0 && (
              <span
                data-testid="map-popup-planned-days-badge"
                className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md bg-primary/15 text-primary border border-primary/30 text-[10px] font-bold whitespace-nowrap shrink-0"
              >
                <CalendarCheck className="w-2.5 h-2.5" />
                <span>
                  В плане: {scheduledDays.map((d) => `Д${d}`).join(", ")}
                </span>
              </span>
            )}
          </div>
          {subtitle && (
            <p className="w-full text-[11px] text-muted-foreground line-clamp-2 break-words">
              {subtitle}
            </p>
          )}
        </div>

        {placeId !== null && (
          <>
            <div className="w-full flex flex-wrap items-center gap-1.5">
              <button
                type="button"
                disabled={submitting}
                data-testid={`quick-assign-pin-day-${activeDayNumber}`}
                onClick={() => void handleQuickAddDay(activeDayNumber)}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-primary text-primary-foreground font-bold text-[11px] disabled:opacity-50 whitespace-nowrap shrink-0"
              >
                {submitting ? (
                  <Loader2 className="w-3 h-3 animate-spin" />
                ) : (
                  <Plus className="w-3 h-3" />
                )}
                <span>В Д{activeDayNumber}</span>
              </button>

              {otherDays.map((d) => (
                <button
                  key={d}
                  type="button"
                  disabled={submitting}
                  data-testid={`quick-assign-pin-day-${d}`}
                  onClick={() => void handleQuickAddDay(d)}
                  className="inline-flex items-center gap-0.5 px-2 py-1.5 rounded-lg bg-surface hover:bg-muted text-foreground border border-border font-bold text-[11px] disabled:opacity-50 whitespace-nowrap shrink-0"
                >
                  <Plus className="w-3 h-3 text-primary" />
                  <span>Д{d}</span>
                </button>
              ))}
            </div>

            {/* Единая общая нижняя строка: слева (start) — удаление из дня/поездки, справа (end) — «Детали» */}
            <div
              data-testid="map-quick-card-delete-row"
              className="w-full flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-border"
            >
              {onSoftDeleteExistingPlace && confirmDeleteTripOpen ? (
                <div
                  data-testid="quick-card-confirm-delete-trip"
                  className="w-full flex flex-wrap items-center justify-between gap-2 text-[11px]"
                >
                  <span className="text-foreground font-medium">
                    В плане ({scheduledDays.map((d) => `Д${d}`).join(", ")}). Удалить из поездки?
                  </span>
                  <div className="inline-flex items-center gap-1.5 ms-auto">
                    <button
                      type="button"
                      disabled={submitting}
                      data-testid="quick-card-confirm-delete-trip-yes"
                      onClick={() => void handleQuickSoftDeleteFromTrip()}
                      className="px-2.5 py-1 rounded-lg bg-red-500 text-primary-foreground font-bold disabled:opacity-50"
                    >
                      Да, удалить
                    </button>
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={() => setConfirmDeleteTripOpen(false)}
                      className="px-2 py-1 rounded-lg bg-surface border border-border text-foreground font-semibold"
                    >
                      Отмена
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {isInActiveDay && onRemovePlaceFromActiveDay && (
                      <button
                        type="button"
                        disabled={submitting}
                        data-testid={`quick-card-remove-from-day-${activeDayNumber}`}
                        onClick={() => void handleQuickRemoveFromActiveDay()}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-muted text-foreground hover:text-red-500 border border-border font-semibold text-[11px] disabled:opacity-50 whitespace-nowrap shrink-0"
                      >
                        <Trash2 className="w-3 h-3 shrink-0" />
                        <span>Убрать из Д{activeDayNumber}</span>
                      </button>
                    )}

                    {onSoftDeleteExistingPlace && (
                      <button
                        type="button"
                        disabled={submitting}
                        data-testid="quick-card-delete-from-trip-btn"
                        onClick={() => void handleQuickSoftDeleteFromTrip()}
                        className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-red-500/10 text-red-500 border border-border font-semibold text-[11px] disabled:opacity-50 whitespace-nowrap shrink-0"
                      >
                        <Trash2 className="w-3 h-3 shrink-0" />
                        <span>Удалить из поездки</span>
                      </button>
                    )}
                  </div>

                  <button
                    type="button"
                    data-testid="quick-assign-open-details-btn"
                    onClick={() => onOpenExistingPlaceDetails(placeId)}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-muted text-primary border border-border font-semibold ms-auto whitespace-nowrap shrink-0"
                  >
                    <BookOpen className="w-3.5 h-3.5" />
                    <span>Детали</span>
                  </button>
                </>
              )}
            </div>
          </>
        )}
      </div>
    );
  }

  // 2. Новый объект с карты: Нативный POI Google Maps или Произвольная точка (с OSM-подсказкой)
  const isNative = selection.mode === "native_poi";
  const isNativeLoading = isNative && selection.isLoading;
  const nativeDetails = isNative
    ? selection.details
    : selection.mode === "custom_coords"
    ? selection.osmSuggestedDetails || null
    : null;
  const nativeError =
    isNative && !nativeDetails ? selection.errorMessage : null;

  const latVal = isNative
    ? nativeDetails?.lat ?? selection.lat
    : selection.lat;
  const lngVal = isNative
    ? nativeDetails?.lng ?? selection.lng
    : selection.lng;

  const activeWdCode = resolveWeekdayCodeFromIso(activeDayDate);
  const weeklyHoursMap = nativeDetails?.logistics?.weekly_hours || null;
  const hasParsedWeekly =
    weeklyHoursMap &&
    Object.values(weeklyHoursMap).some((arr) => Array.isArray(arr) && arr.length > 0);
  const activeDayHoursStr = hasParsedWeekly
    ? formatDayWindows(weeklyHoursMap?.[activeWdCode])
    : null;
  const weekdayDescriptions = nativeDetails?.weekday_descriptions || [];
  const gmapsUrl =
    nativeDetails?.google_maps_url ||
    (isNative
      ? `https://www.google.com/maps/place/?q=place_id:${selection.googlePlaceId}`
      : `https://www.google.com/maps/search/?api=1&query=${latVal},${lngVal}`);

  const handleSubmitNewMapPlace = async (
    targetDayNumber: number | null,
    requestAiEnrich = false
  ) => {
    const cleanTitle = (customName || nativeDetails?.name || "").trim();
    if (!cleanTitle || submitting || isNativeLoading) return;
    setSubmitting(true);
    try {
      await onCreatePlaceFromMap({
        name: cleanTitle,
        lat: latVal,
        lng: lngVal,
        category: selectedCategory,
        googlePlaceId: isNative ? selection.googlePlaceId : null,
        address: nativeDetails?.address || null,
        officialWebsite: nativeDetails?.official_website || null,
        googleMapsUrl: gmapsUrl,
        rating: nativeDetails?.rating ?? null,
        logistics:
          (nativeDetails?.logistics as Record<string, unknown> | null) || null,
        requestAiEnrich,
        source: isNative ? "google_poi" : "map_pin",
        targetDayNumber,
      });
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      data-testid="map-new-place-quick-card"
      className="absolute bottom-3 start-3 end-3 sm:max-w-md max-h-[68vh] overflow-y-auto z-[465] rounded-2xl bg-card border border-border shadow-2xl p-3.5 space-y-2.5 text-xs"
    >
      <button
        type="button"
        aria-label="Закрыть карточку точки карты"
        onClick={onClose}
        className="absolute top-2.5 end-2.5 p-1.5 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground"
      >
        <X className="w-3.5 h-3.5" />
      </button>

      <div className="w-full min-w-0 space-y-0.5">
        {isNative && nativeDetails?.name ? (
          <>
            <div
              data-testid="native-poi-resolved-title"
              className="w-full pe-8 text-sm font-bold text-foreground leading-snug break-words"
            >
              {nativeDetails.name}
            </div>
            {nativeDetails.local_name &&
              nativeDetails.local_name !== nativeDetails.name && (
                <div className="w-full text-[11px] text-muted-foreground break-words">
                  {nativeDetails.local_name}
                </div>
              )}
          </>
        ) : (
          <div className="w-full pe-8 inline-flex items-center gap-1.5 font-bold text-foreground">
            <MapPin className="w-4 h-4 text-primary shrink-0" />
            <span>
              {isNative
                ? "Информация о месте на карте"
                : "Новая точка на карте"}
            </span>
          </div>
        )}
      </div>

      {isNativeLoading ? (
        <div
          data-testid="native-poi-loading"
          className="py-3 space-y-2"
        >
          <div className="inline-flex items-center gap-2 text-foreground font-semibold">
            <Loader2 className="w-4 h-4 animate-spin text-primary shrink-0" />
            <span>Загружаем информацию о месте...</span>
          </div>
          <div className="space-y-1.5 animate-pulse">
            <div className="h-3.5 w-3/4 rounded bg-surface" />
            <div className="h-3 w-1/2 rounded bg-surface" />
          </div>
        </div>
      ) : (
        <>
          {nativeError && !nativeDetails && (
            <div
              data-testid="native-poi-error-banner"
              className="p-2.5 rounded-xl bg-red-500/10 border border-red-500/40 text-foreground flex items-start gap-2"
            >
              <AlertTriangle className="w-4 h-4 text-red-500 shrink-0 mt-0.5" />
              <div className="whitespace-pre-wrap break-words leading-snug">
                {nativeError}
              </div>
            </div>
          )}

          {/* Богатый блок метаданных POI: адрес, рейтинг, статус работы, часы и описание */}
          {nativeDetails && (
            <div className="space-y-1.5">
              {nativeDetails.address && (
                <p
                  data-testid="native-poi-address"
                  className="text-[11px] text-muted-foreground break-words"
                >
                  {nativeDetails.address}
                </p>
              )}

              <div className="flex flex-wrap items-center gap-1.5">
                {typeof nativeDetails.rating === "number" &&
                  nativeDetails.rating > 0 && (
                    <span
                      data-testid="native-poi-rating"
                      className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-amber-500/15 text-amber-500 font-bold text-[11px]"
                    >
                      <Star className="w-3 h-3 fill-current" />
                      <span>{nativeDetails.rating.toFixed(1)}</span>
                      {typeof nativeDetails.user_rating_count === "number" && (
                        <span className="text-muted-foreground font-normal">
                          ({nativeDetails.user_rating_count})
                        </span>
                      )}
                    </span>
                  )}

                {typeof nativeDetails.open_now === "boolean" && (
                  <span
                    data-testid="native-poi-open-status"
                    className={`px-2 py-0.5 rounded-md font-bold text-[11px] ${
                      nativeDetails.open_now
                        ? "bg-green-500/15 text-green-500"
                        : "bg-red-500/15 text-red-500"
                    }`}
                  >
                    {nativeDetails.open_now ? "Открыто сейчас" : "Закрыто"}
                  </span>
                )}

                {activeDayHoursStr && (
                  <span
                    data-testid="native-poi-day-hours"
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md bg-surface border border-border text-[11px] font-semibold text-foreground"
                  >
                    <Clock className="w-3 h-3 text-primary shrink-0" />
                    <span>
                      В Д{activeDayNumber}: {activeDayHoursStr}
                    </span>
                  </span>
                )}

                {nativeDetails.data_source === "openstreetmap" && (
                  <span
                    data-testid="native-poi-osm-source-badge"
                    className="px-2 py-0.5 rounded-md bg-surface border border-border text-[10px] font-semibold text-muted-foreground"
                  >
                    OpenStreetMap
                  </span>
                )}
              </div>

              {(hasParsedWeekly || weekdayDescriptions.length > 0) && (
                <div>
                  <button
                    type="button"
                    data-testid="toggle-poi-weekly-hours-btn"
                    onClick={() => setShowWeeklyHours((v) => !v)}
                    className="inline-flex items-center gap-1 text-[11px] font-semibold text-primary hover:underline"
                  >
                    <Clock className="w-3 h-3" />
                    <span>Часы работы по дням недели</span>
                    {showWeeklyHours ? (
                      <ChevronUp className="w-3 h-3" />
                    ) : (
                      <ChevronDown className="w-3 h-3" />
                    )}
                  </button>

                  {showWeeklyHours && (
                    <div
                      data-testid="native-poi-weekly-hours-list"
                      className="mt-1.5 p-2 rounded-xl bg-surface border border-border space-y-0.5 text-[11px]"
                    >
                      {weekdayDescriptions.length > 0
                        ? weekdayDescriptions.map((line, i) => (
                            <div key={i} className="text-foreground">
                              {line}
                            </div>
                          ))
                        : ORDERED_WEEKDAYS.map((wd) => (
                            <div
                              key={wd.code}
                              className="flex items-center justify-between gap-2"
                            >
                              <span className="font-semibold text-muted-foreground">
                                {wd.label}
                              </span>
                              <span className="text-foreground font-medium">
                                {formatDayWindows(weeklyHoursMap?.[wd.code])}
                              </span>
                            </div>
                          ))}
                    </div>
                  )}
                </div>
              )}

              {nativeDetails.editorial_summary && (
                <p
                  data-testid="native-poi-summary"
                  className="text-[11px] text-foreground bg-surface border border-border rounded-xl p-2 leading-relaxed whitespace-pre-wrap break-words"
                >
                  {nativeDetails.editorial_summary}
                </p>
              )}

              <div className="flex flex-wrap items-center gap-2 pt-0.5">
                {nativeDetails.official_website && (
                  <a
                    href={nativeDetails.official_website}
                    target="_blank"
                    rel="noopener noreferrer"
                    data-testid="native-poi-website-link"
                    className="inline-flex items-center gap-1 text-[11px] font-semibold text-primary hover:underline"
                  >
                    <Globe className="w-3 h-3" />
                    <span>Официальный сайт</span>
                  </a>
                )}
                <a
                  href={gmapsUrl}
                  target="_blank"
                  rel="noopener noreferrer"
                  data-testid="native-poi-gmaps-link"
                  className="inline-flex items-center gap-1 text-[11px] font-semibold text-primary hover:underline"
                >
                  <ExternalLink className="w-3 h-3" />
                  <span>Открыть в Google Maps</span>
                </a>
              </div>
            </div>
          )}

          {/* Поле названия (для произвольной точки или если пользователь хочет скорректировать имя) и селектор категории */}
          <div className="space-y-1.5 pt-1 border-t border-border">
            {(!isNative || !nativeDetails?.name) && (
              <input
                type="text"
                data-testid="map-quick-place-name-input"
                value={customName}
                onChange={(e) => setCustomName(e.target.value)}
                placeholder="Введите название точки (смотровая, кафе, переулок)..."
                className="w-full bg-surface text-foreground border border-border rounded-xl px-2.5 py-1.5 font-semibold"
              />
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

          {/* Кнопки добавления в день / опции (без двойных плюсов!) и запрос ИИ-справки */}
          <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
            <button
              type="button"
              disabled={
                submitting || !(customName || nativeDetails?.name || "").trim()
              }
              data-testid={`map-quick-add-to-day-${activeDayNumber}`}
              onClick={() => void handleSubmitNewMapPlace(activeDayNumber, false)}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-primary text-primary-foreground font-bold text-[11px] disabled:opacity-50"
            >
              {submitting ? (
                <Loader2 className="w-3 h-3 animate-spin" />
              ) : (
                <Plus className="w-3 h-3" />
              )}
              <span>В Д{activeDayNumber}</span>
            </button>

            {allDayNumbers.length > 1 && (
              <select
                aria-label="Добавить точку с карты в другой день"
                data-testid="map-quick-other-day-select"
                disabled={
                  submitting || !(customName || nativeDetails?.name || "").trim()
                }
                value=""
                onChange={(e) => {
                  const d = Number(e.target.value);
                  if (d) void handleSubmitNewMapPlace(d, false);
                }}
                className="bg-surface text-foreground border border-border rounded-lg px-2 py-1.5 text-[11px] font-bold"
              >
                <option value="">Д1..Д{allDayNumbers.length}</option>
                {allDayNumbers.map((d) => (
                  <option key={d} value={d}>
                    В День {d}
                  </option>
                ))}
              </select>
            )}

            <button
              type="button"
              disabled={
                submitting || !(customName || nativeDetails?.name || "").trim()
              }
              data-testid="map-quick-add-to-options-btn"
              onClick={() => void handleSubmitNewMapPlace(null, false)}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-muted text-primary border border-border font-bold text-[11px] disabled:opacity-50"
            >
              <Plus className="w-3 h-3" />
              <span>В опции</span>
            </button>

            <button
              type="button"
              disabled={
                submitting || !(customName || nativeDetails?.name || "").trim()
              }
              data-testid="map-quick-ai-enrich-btn"
              title="Сохранить в опции и сразу запросить у ИИ часы работы, правила входа и краткую справку"
              onClick={() => void handleSubmitNewMapPlace(null, true)}
              className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-muted text-foreground border border-border font-semibold text-[11px] ms-auto disabled:opacity-50"
            >
              <Sparkles className="w-3 h-3 text-primary" />
              <span>Справка ИИ</span>
            </button>
          </div>
        </>
      )}
    </div>
  );
};
