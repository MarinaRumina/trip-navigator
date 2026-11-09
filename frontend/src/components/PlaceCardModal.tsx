/**
 * Модальное окно карточки локации `PlaceCardModal` с 3 вкладками:
 * 1) `PlaceGuideTab` (Гид `.md` + Gemini + аудио-рассказчик TTS).
 * 2) `PlaceReviewsTab` (Впечатления, тайминг прибытия/выезда и загрузка фото).
 * 3) `PlaceExpensesTab` (Мультивалютные расходы `EUR`, `USD`, `ILS`).
 */
import React, { useEffect, useState } from "react";
import { BookOpen, Star, Wallet, X } from "lucide-react";
import {
  GoogleMapsLogoSvg,
  MapyCzLogoSvg,
  WazeLogoSvg,
} from "./NavigatorLogo";
import {
  createExpense,
  fetchExpenseCategories,
  fetchExpenses,
  fetchPlaceGuide,
  generateAiPlaceGuide,
  savePlaceGuide,
  updatePlace,
  uploadPlacePhoto,
} from "../api";
import {
  PlaceAiResult,
  formatAiProgressStage,
} from "../hooks/useAiTasks";
import { useSpeechGuide } from "../hooks/useSpeechGuide";
import { TranslationDictionary } from "../i18n/translations";
import {
  CurrencyCode,
  ExpenseItem,
  LayerCategory,
  ParticipantName,
  Place,
  PlaceLayer,
  PlaceStatus,
  StopWeatherInfo,
  TransportMode,
} from "../types";
import { buildNavigationLinks } from "../utils/navigationLinks";
import { PlaceExpensesTab } from "./PlaceExpensesTab";
import { PlaceGuideTab } from "./PlaceGuideTab";
import {
  PlaceLayerSelector,
  PlaceRatingPriceBadges,
} from "./PlaceLayerSelector";
import { PlaceReviewsTab } from "./PlaceReviewsTab";
import { WeatherBadge } from "./WeatherBadge";

export interface PlaceCardModalProps {
  tripSlug: string;
  place: Place | null;
  weatherInfo?: StopWeatherInfo | null;
  layers?: PlaceLayer[];
  onCreateCustomLayer?: (payload: {
    title_ru: string;
    default_duration_min: number;
    default_transport_mode: TransportMode;
  }) => Promise<PlaceLayer | void>;
  activeUser: ParticipantName;
  onClose: () => void;
  onPlaceUpdated: (updated: Place) => void;
  onExpenseAdded: () => void;
  isGlobalAiLoading?: boolean;
  globalAiProgressText?: string | null;
  globalAiResult?: PlaceAiResult | null;
  onStartBackgroundAiGuide?: (
    place: Place,
    mode: "generate" | "append"
  ) => Promise<PlaceAiResult | null>;
  t: TranslationDictionary;
}

/**
 * Отображает модальное окно точки маршрута с 3 изолированными вкладками.
 *
 * @param props Свойства `PlaceCardModalProps`.
 * @returns JSX-элемент модального окна или `null`, если точка не выбрана.
 */
export const PlaceCardModal: React.FC<PlaceCardModalProps> = ({
  tripSlug,
  place,
  weatherInfo,
  layers,
  onCreateCustomLayer,
  activeUser,
  onClose,
  onPlaceUpdated,
  onExpenseAdded,
  isGlobalAiLoading = false,
  globalAiProgressText = null,
  globalAiResult = null,
  onStartBackgroundAiGuide,
  t,
}) => {
  const [activeTab, setActiveTab] = useState<"guide" | "reviews" | "expenses">("guide");
  const [markdown, setMarkdown] = useState("");
  const [isEditingMd, setIsEditingMd] = useState(false);
  const [loadingAi, setLoadingAi] = useState(false);
  const [localElapsedSec, setLocalElapsedSec] = useState(0);
  const [aiModelUsed, setAiModelUsed] = useState<string | null>(null);
  const [aiError, setAiError] = useState<string | null>(null);

  const [status, setStatus] = useState<PlaceStatus>("planned");
  const [skipReason, setSkipReason] = useState("");
  const [arrivedAt, setArrivedAt] = useState("");
  const [departedAt, setDepartedAt] = useState("");
  const [rating, setRating] = useState<number>(5);
  const [review, setReview] = useState("");

  const [categories, setCategories] = useState<string[]>([]);
  const [placeExpenses, setPlaceExpenses] = useState<ExpenseItem[]>([]);
  const [expTitle, setExpTitle] = useState("");
  const [expAmount, setExpAmount] = useState("");
  const [expCurrency, setExpCurrency] = useState<CurrencyCode>("EUR");
  const [expCategory, setExpCategory] = useState("Билеты");
  const [customCategory, setCustomCategory] = useState("");

  const speech = useSpeechGuide();

  useEffect(() => {
    if (!place) return;
    setStatus(place.status);
    setSkipReason(place.skip_reason || "");
    setArrivedAt(place.arrived_at ? place.arrived_at.slice(0, 16) : "");
    setDepartedAt(place.departed_at ? place.departed_at.slice(0, 16) : "");
    setRating(place.rating || 5);
    setReview(place.user_review || "");
    setAiModelUsed(null);
    setAiError(null);

    fetchPlaceGuide(tripSlug, place.id)
      .then((res) => setMarkdown(res.markdown_content || ""))
      .catch(() => setMarkdown(""));

    fetchExpenseCategories(tripSlug)
      .then(setCategories)
      .catch(() => setCategories(["Еда", "Билеты", "Парковка"]));

    fetchExpenses(tripSlug, place.id)
      .then((res) => setPlaceExpenses(res.items || []))
      .catch(() => setPlaceExpenses([]));
  }, [tripSlug, place]);

  useEffect(() => {
    if (!globalAiResult) return;
    if (globalAiResult.markdownContent) {
      setMarkdown(globalAiResult.markdownContent);
    }
    if (globalAiResult.modelUsed) {
      setAiModelUsed(globalAiResult.modelUsed);
    }
    if (globalAiResult.error) {
      setAiError(globalAiResult.error);
    }
  }, [globalAiResult]);

  useEffect(() => {
    if (!loadingAi) {
      setLocalElapsedSec(0);
      return;
    }
    const timer = window.setInterval(() => {
      setLocalElapsedSec((s) => s + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [loadingAi]);

  if (!place) return null;

  const navLinks = buildNavigationLinks(place.lat, place.lng);
  const effectiveLoadingAi = loadingAi || isGlobalAiLoading;
  const effectiveProgressText =
    globalAiProgressText ||
    (effectiveLoadingAi ? formatAiProgressStage(localElapsedSec) : null);

  const handleAiGuide = async (mode: "generate" | "append") => {
    setAiError(null);
    if (onStartBackgroundAiGuide) {
      const res = await onStartBackgroundAiGuide(place, mode);
      if (res?.markdownContent) setMarkdown(res.markdownContent);
      if (res?.modelUsed) setAiModelUsed(res.modelUsed);
      if (res?.error) setAiError(res.error);
      return;
    }
    setLoadingAi(true);
    try {
      const res = await generateAiPlaceGuide(tripSlug, place.id, mode, activeUser);
      setMarkdown(res.markdown_content);
      setAiModelUsed(res.model_used || null);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      setAiError(msg);
    } finally {
      setLoadingAi(false);
    }
  };

  const handleSaveManualMd = async () => {
    const res = await savePlaceGuide(tripSlug, place.id, markdown, activeUser);
    setMarkdown(res.markdown_content);
    setIsEditingMd(false);
  };

  const handleSaveReviews = async (e: React.FormEvent) => {
    e.preventDefault();
    const updated = await updatePlace(tripSlug, place.id, {
      status,
      skip_reason: skipReason || null,
      arrived_at: arrivedAt ? new Date(arrivedAt).toISOString() : null,
      departed_at: departedAt ? new Date(departedAt).toISOString() : null,
      rating,
      user_review: review,
      updated_by: activeUser,
    });
    onPlaceUpdated(updated);
  };

  const handlePhotoUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const updated = await uploadPlacePhoto(tripSlug, place.id, file, activeUser);
    onPlaceUpdated(updated);
  };

  const handleAddExpense = async (e: React.FormEvent) => {
    e.preventDefault();
    const num = parseFloat(expAmount);
    if (!expTitle.trim() || isNaN(num) || num <= 0) return;
    const finalCat = customCategory.trim() || expCategory;
    const item = await createExpense(tripSlug, {
      place_id: place.id,
      day_number: place.day_number || 1,
      title: expTitle.trim(),
      category: finalCat,
      amount_original: num,
      currency_original: expCurrency,
      created_by: activeUser,
    });
    setPlaceExpenses((prev) => [item, ...prev]);
    setExpTitle("");
    setExpAmount("");
    setCustomCategory("");
    onExpenseAdded();
  };

  const handleChangeModalLayer = async (newLayerSlug: LayerCategory) => {
    const updated = await updatePlace(tripSlug, place.id, {
      layer_category: newLayerSlug,
      updated_by: activeUser,
    });
    onPlaceUpdated(updated);
  };

  const handleToggleAmenity = async (
    field: "has_wc" | "has_coffee",
    nextVal: boolean
  ) => {
    const updated = await updatePlace(tripSlug, place.id, {
      [field]: nextVal,
      updated_by: activeUser,
    });
    onPlaceUpdated(updated);
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={place.name}
      className="fixed inset-0 z-[1100] flex items-center justify-center bg-background/80 backdrop-blur-sm p-3"
    >
      <div className="w-full max-w-2xl bg-card text-foreground border border-border rounded-2xl shadow-xl flex flex-col max-h-[90vh] overflow-hidden">
        <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-surface">
          <div>
            <h3 className="font-bold text-base text-foreground">{place.name}</h3>
            <div className="flex flex-wrap items-center gap-2 mt-1.5 text-xs">
              <PlaceLayerSelector
                value={place.layer_category}
                layers={layers}
                onChangeLayer={handleChangeModalLayer}
                onCreateCustomLayer={onCreateCustomLayer}
                compact={false}
              />
              <PlaceRatingPriceBadges
                rating={place.rating}
                reviewsCount={place.reviews_count}
                priceLevel={place.price_level}
                hasWc={place.has_wc}
                hasCoffee={place.has_coffee}
                onToggleAmenity={handleToggleAmenity}
              />
              <WeatherBadge weather={weatherInfo} />
              <a
                href={navLinks.waze}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-primary underline font-semibold"
              >
                <WazeLogoSvg />
                <span>Waze</span>
              </a>
              <a
                href={navLinks.googleDriving}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-primary underline font-semibold"
              >
                <GoogleMapsLogoSvg />
                <span>Google Maps</span>
              </a>
              <a
                href={navLinks.mapyCz}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1 text-primary underline font-semibold"
              >
                <MapyCzLogoSvg />
                <span>Mapy.cz (Тропы)</span>
              </a>
            </div>
          </div>
          <button
            type="button"
            onClick={() => {
              speech.stopSpeech();
              onClose();
            }}
            aria-label="Закрыть карточку"
            className="p-1.5 rounded-lg bg-card hover:bg-muted border border-border"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="flex border-b border-border bg-surface px-4 gap-2 pt-2">
          {(
            [
              ["guide", t.tabGuide, BookOpen],
              ["reviews", t.tabReviews, Star],
              ["expenses", t.tabExpenses, Wallet],
            ] as const
          ).map(([key, label, IconComponent]) => (
            <button
              key={key}
              type="button"
              onClick={() => setActiveTab(key)}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-t-lg border-b-2 ${
                activeTab === key
                  ? "border-primary text-primary bg-card"
                  : "border-transparent text-muted-foreground"
              }`}
            >
              <IconComponent className="w-3.5 h-3.5" />
              <span>{label}</span>
            </button>
          ))}
        </div>

        <div className="p-4 overflow-y-auto flex-1 space-y-3 text-sm">
          {activeTab === "guide" && (
            <PlaceGuideTab
              placeName={place.name}
              layerCategory={place.layer_category}
              markdown={markdown}
              onChangeMarkdown={setMarkdown}
              isEditingMd={isEditingMd}
              onToggleEditMd={() => setIsEditingMd((v) => !v)}
              onSaveManualMd={handleSaveManualMd}
              loadingAi={effectiveLoadingAi}
              aiProgressText={effectiveProgressText}
              onGenerateAi={handleAiGuide}
              modelUsed={aiModelUsed}
              aiError={aiError}
              speech={speech}
              t={t}
            />
          )}

          {activeTab === "reviews" && (
            <PlaceReviewsTab
              status={status}
              onChangeStatus={setStatus}
              skipReason={skipReason}
              onChangeSkipReason={setSkipReason}
              arrivedAt={arrivedAt}
              onChangeArrivedAt={setArrivedAt}
              departedAt={departedAt}
              onChangeDepartedAt={setDepartedAt}
              rating={rating}
              onChangeRating={setRating}
              review={review}
              onChangeReview={setReview}
              onPhotoUpload={handlePhotoUpload}
              onSaveReviews={handleSaveReviews}
            />
          )}

          {activeTab === "expenses" && (
            <PlaceExpensesTab
              categories={categories}
              placeExpenses={placeExpenses}
              expTitle={expTitle}
              onChangeExpTitle={setExpTitle}
              expAmount={expAmount}
              onChangeExpAmount={setExpAmount}
              expCurrency={expCurrency}
              onChangeExpCurrency={setExpCurrency}
              expCategory={expCategory}
              onChangeExpCategory={setExpCategory}
              customCategory={customCategory}
              onChangeCustomCategory={setCustomCategory}
              onAddExpense={handleAddExpense}
            />
          )}
        </div>
      </div>
    </div>
  );
};
