/**
 * Модуль динамической системы слоев / типов точек (`PlaceLayerSelector`),
 * 1-клик переключателя режима движения (`TransportModeToggle`) и бейджей
 * рейтинга Google Maps (`4.8`) и уровня цен (`€–€€€`) (`PlaceRatingPriceBadges`).
 */
import React, { useState } from "react";
import {
  BedDouble,
  Bike,
  Briefcase,
  Bus,
  Camera,
  Car,
  Check,
  Coffee,
  Footprints,
  Landmark,
  Layers,
  ParkingCircle,
  Plus,
  Route,
  ShoppingBag,
  Sparkles,
  Star,
  Ticket,
  Utensils,
  X,
} from "lucide-react";
import { LayerCategory, PlaceLayer, TransportMode } from "../types";

/**
 * Чистая векторная SVG-иконка классического значка туалета `RestroomWcIcon`
 * (мужская и женская фигурки через вертикальную разделительную черту `|`).
 *
 * @param props CSS-класс `className`.
 * @returns Векторная SVG-иконка туалета `М|Ж`.
 */
export const RestroomWcIcon: React.FC<{ className?: string }> = ({
  className = "w-3.5 h-3.5 shrink-0",
}) => (
  <svg
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
    data-testid="restroom-wc-icon"
    className={className}
  >
    {/* Мужская фигурка слева */}
    <circle cx="5.5" cy="4.5" r="2" />
    <path d="M3 10.5c0-1.1.9-2 2-2h1c1.1 0 2 .9 2 2v4" />
    <path d="M4.2 14.5v6M6.8 14.5v6" />
    {/* Вертикальная разделительная черта | */}
    <line x1="12" y1="3" x2="12" y2="21" />
    {/* Женская фигурка справа */}
    <circle cx="18.5" cy="4.5" r="2" />
    <path d="M16.5 8.5h4l1.5 6.5h-7l1.5-6.5z" />
    <path d="M17.3 15v5.5M19.7 15v5.5" />
  </svg>
);

/** Псевдоним векторной SVG-иконки туалета `М|Ж` (`WcRestroomIcon`) для совместимости с `MapToolbar`. */
export const WcRestroomIcon = RestroomWcIcon;

/** Предзаполненные базовые слои маршрута (используются до ответа API или в офлайн-режиме). */
export const DEFAULT_PLACE_LAYERS: PlaceLayer[] = [
  {
    id: 1,
    slug: "attraction",
    title_ru: "Достопримечательности / Замки / Природа",
    title_he: "אטרקציות / טירות / טבע",
    icon_name: "castle",
    color_hex: "#2563eb",
    default_duration_min: 60,
    default_transport_mode: "driving",
    is_system: true,
  },
  {
    id: 2,
    slug: "viewpoint",
    title_ru: "Фото-стопы",
    title_he: "עצירות צילום",
    icon_name: "camera",
    color_hex: "#10b981",
    default_duration_min: 20,
    default_transport_mode: "driving",
    is_system: true,
  },
  {
    id: 3,
    slug: "parking",
    title_ru: "Парковки",
    title_he: "חניה",
    icon_name: "parking",
    color_hex: "#06b6d4",
    default_duration_min: 0,
    default_transport_mode: "driving",
    is_system: true,
  },
  {
    id: 4,
    slug: "waypoint",
    title_ru: "Пути переездов / Живописные трассы",
    title_he: "דרכי מעבר / כבישים נופיים",
    icon_name: "route",
    color_hex: "#64748b",
    default_duration_min: 0,
    default_transport_mode: "pass_through",
    is_system: true,
  },
  {
    id: 5,
    slug: "snack",
    title_ru: "Перекусы / Кафе / Сыроварни",
    title_he: "נשנושים / בתי קפה / מחלבות",
    icon_name: "coffee",
    color_hex: "#f97316",
    default_duration_min: 35,
    default_transport_mode: "driving",
    is_system: true,
  },
  {
    id: 6,
    slug: "meal",
    title_ru: "Обеды и Ужины (Колыбы / Рестораны)",
    title_he: "ארוחות צהריים וערב (מסעדות)",
    icon_name: "utensils",
    color_hex: "#ef4444",
    default_duration_min: 60,
    default_transport_mode: "driving",
    is_system: true,
  },
  {
    id: 7,
    slug: "hotel",
    title_ru: "Ночлег (Отели / Апартаменты)",
    title_he: "לינה (מלונות / דירות)",
    icon_name: "bed",
    color_hex: "#8b5cf6",
    default_duration_min: 0,
    default_transport_mode: "driving",
    is_system: true,
  },
  {
    id: 8,
    slug: "entertainment",
    title_ru: "Развлечения / Мастер-классы / Термы",
    title_he: "בילויים / סדנאות / מרחצאות",
    icon_name: "sparkles",
    color_hex: "#f59e0b",
    default_duration_min: 90,
    default_transport_mode: "driving",
    is_system: true,
  },
  {
    id: 9,
    slug: "shopping",
    title_ru: "Покупки",
    title_he: "קניות / מזכרות",
    icon_name: "shopping-bag",
    color_hex: "#ec4899",
    default_duration_min: 45,
    default_transport_mode: "driving",
    is_system: true,
  },
  {
    id: 10,
    slug: "logistics",
    title_ru: "Логистика (Аэропорт / Прокат авто)",
    title_he: "לוגיסטיקה (שדה תעופה / השכרת רכב)",
    icon_name: "briefcase",
    color_hex: "#0ea5e9",
    default_duration_min: 15,
    default_transport_mode: "driving",
    is_system: true,
  },
];

/** Возвращает короткую русскую подпись для слоя точки. */
export function getShortLayerLabel(
  slug: string,
  layers: PlaceLayer[] = DEFAULT_PLACE_LAYERS
): string {
  const normalized =
    slug === "main"
      ? "attraction"
      : slug === "food"
      ? "meal"
      : slug === "optional"
      ? "viewpoint"
      : slug;
  const found = layers.find((l) => l.slug === normalized);
  if (found) {
    return found.title_ru.split("/")[0].split("(")[0].trim();
  }
  return slug;
}

/** Возвращает цвет HEX для маркера на карте по коду слоя. */
export function getLayerColorHex(
  slug: string,
  layers: PlaceLayer[] = DEFAULT_PLACE_LAYERS
): string {
  const normalized =
    slug === "main"
      ? "attraction"
      : slug === "food"
      ? "meal"
      : slug === "optional"
      ? "viewpoint"
      : slug;
  const found = layers.find((l) => l.slug === normalized);
  return found?.color_hex || "#2563eb";
}

/** Возвращает SVG-иконку Lucide для заданного кода слоя. */
export const LayerIcon: React.FC<{
  slug: string;
  className?: string;
}> = ({ slug, className = "w-3.5 h-3.5 shrink-0" }) => {
  switch (slug) {
    case "attraction":
    case "main":
      return <Landmark className={className} />;
    case "viewpoint":
    case "optional":
      return <Camera className={className} />;
    case "parking":
      return <ParkingCircle className={className} />;
    case "waypoint":
      return <Route className={className} />;
    case "snack":
      return <Coffee className={className} />;
    case "meal":
    case "food":
      return <Utensils className={className} />;
    case "hotel":
      return <BedDouble className={className} />;
    case "entertainment":
      return <Sparkles className={className} />;
    case "shopping":
      return <ShoppingBag className={className} />;
    case "logistics":
      return <Briefcase className={className} />;
    default:
      return <Layers className={className} />;
  }
};

export interface PlaceLayerSelectorProps {
  value: LayerCategory;
  layers?: PlaceLayer[];
  onChangeLayer: (newLayerSlug: LayerCategory) => void;
  onCreateCustomLayer?: (payload: {
    title_ru: string;
    default_duration_min: number;
    default_transport_mode: TransportMode;
  }) => Promise<PlaceLayer | void>;
  compact?: boolean;
}

/**
 * Выпадающий селектор выбора Слоя/Типа точки с поддержкой пункта `+ Создать новый слой...`.
 *
 * @param props Свойства `PlaceLayerSelectorProps`.
 * @returns JSX-элемент селектора слоя.
 */
export const PlaceLayerSelector: React.FC<PlaceLayerSelectorProps> = ({
  value,
  layers = DEFAULT_PLACE_LAYERS,
  onChangeLayer,
  onCreateCustomLayer,
  compact = true,
}) => {
  const [creatingCustom, setCreatingCustom] = useState(false);
  const [customTitle, setCustomTitle] = useState("");
  const [customDuration, setCustomDuration] = useState("45");

  const effectiveLayers = layers.length > 0 ? layers : DEFAULT_PLACE_LAYERS;
  const normalizedValue =
    value === "main"
      ? "attraction"
      : value === "food"
      ? "meal"
      : value === "optional"
      ? "viewpoint"
      : value;

  const handleSelectChange = (e: React.ChangeEvent<HTMLSelectElement>) => {
    e.stopPropagation();
    const nextVal = e.target.value;
    if (nextVal === "__create_new__") {
      setCreatingCustom(true);
      return;
    }
    onChangeLayer(nextVal);
  };

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (!customTitle.trim()) return;
    const dur = Math.max(0, parseInt(customDuration, 10) || 45);
    if (onCreateCustomLayer) {
      const created = await onCreateCustomLayer({
        title_ru: customTitle.trim(),
        default_duration_min: dur,
        default_transport_mode: "driving",
      });
      if (created && created.slug) {
        onChangeLayer(created.slug);
      }
    }
    setCustomTitle("");
    setCreatingCustom(false);
  };

  if (creatingCustom) {
    return (
      <div
        onClick={(e) => e.stopPropagation()}
        className="relative z-[900] inline-flex flex-wrap items-center gap-1 bg-surface border border-primary rounded-lg px-2 py-1 text-[11px]"
      >
        <Plus className="w-3 h-3 text-primary shrink-0" />
        <input
          type="text"
          value={customTitle}
          onChange={(e) => setCustomTitle(e.target.value)}
          placeholder="Название нового слоя..."
          aria-label="Название нового слоя"
          className="bg-card text-foreground border border-border rounded px-1.5 py-0.5 text-[11px] w-36"
          autoFocus
        />
        <input
          type="number"
          min={0}
          max={360}
          step={5}
          value={customDuration}
          onChange={(e) => setCustomDuration(e.target.value)}
          title="Длительность по умолчанию (мин)"
          aria-label="Длительность нового слоя в минутах"
          className="bg-card text-foreground border border-border rounded px-1 py-0.5 text-[11px] w-12 text-center"
        />
        <button
          type="button"
          onClick={handleCreateSubmit}
          aria-label="Сохранить новый слой"
          className="bg-accent text-primary-foreground rounded p-0.5 font-semibold"
        >
          <Check className="w-3 h-3" />
        </button>
        <button
          type="button"
          onClick={() => setCreatingCustom(false)}
          aria-label="Отменить создание слоя"
          className="bg-card text-muted-foreground border border-border rounded p-0.5"
        >
          <X className="w-3 h-3" />
        </button>
      </div>
    );
  }

  return (
    <div
      onClick={(e) => e.stopPropagation()}
      className="inline-flex items-center gap-1 bg-surface border border-border rounded-lg px-1.5 py-0.5 text-[11px]"
    >
      <LayerIcon
        slug={normalizedValue}
        className="w-3 h-3 text-primary shrink-0"
      />
      <select
        aria-label="Тип точки (слой)"
        value={normalizedValue}
        onChange={handleSelectChange}
        className={`bg-transparent text-foreground font-medium focus:outline-none cursor-pointer ${
          compact ? "max-w-[140px] truncate" : ""
        }`}
      >
        {effectiveLayers.map((layer) => (
          <option key={layer.slug} value={layer.slug}>
            {compact ? getShortLayerLabel(layer.slug, effectiveLayers) : layer.title_ru}
          </option>
        ))}
        {onCreateCustomLayer && (
          <option value="__create_new__">+ Создать новый слой...</option>
        )}
      </select>
    </div>
  );
};

export interface TransportModeToggleProps {
  mode: TransportMode;
  onChangeMode: (nextMode: TransportMode) => void;
}

export const TRANSPORT_MODE_OPTIONS: Array<{
  value: TransportMode;
  label: string;
}> = [
  { value: "driving", label: "На авто" },
  { value: "walking", label: "Пешком" },
  { value: "pass_through", label: "Точка трассы" },
  { value: "transit", label: "Транспорт" },
  { value: "cycling", label: "Вело/Самокат" },
];

/**
 * Всегда видимый компактный выпадающий селектор (`<select>`) способа достижения точки:
 * `На авто`, `Пешком`, `Точка трассы`, `Транспорт`, `Вело/Самокат` с векторной SVG-иконкой.
 *
 * @param props Свойства `TransportModeToggleProps`.
 * @returns JSX-элемент выпадающего селектора режима передвижения.
 */
export const TransportModeToggle: React.FC<TransportModeToggleProps> = ({
  mode,
  onChangeMode,
}) => {
  const safeMode: TransportMode = mode || "driving";

  return (
    <div
      onClick={(e) => e.stopPropagation()}
      className={`inline-flex items-center gap-1 border rounded-lg px-1.5 py-0.5 text-[11px] ${
        safeMode === "walking"
          ? "text-emerald-900 dark:text-emerald-200 bg-emerald-100/90 dark:bg-emerald-950/60 border-emerald-300 dark:border-emerald-700 font-semibold"
          : safeMode === "pass_through"
          ? "bg-surface text-muted-foreground border-border font-semibold"
          : "bg-surface text-foreground border-border font-medium"
      }`}
    >
      {safeMode === "walking" ? (
        <Footprints className="w-3 h-3 text-emerald-800 dark:text-emerald-300 shrink-0" />
      ) : safeMode === "pass_through" ? (
        <Route className="w-3 h-3 text-muted-foreground shrink-0" />
      ) : safeMode === "transit" ? (
        <Bus className="w-3 h-3 text-primary shrink-0" />
      ) : safeMode === "cycling" ? (
        <Bike className="w-3 h-3 text-primary shrink-0" />
      ) : (
        <Car className="w-3 h-3 text-primary shrink-0" />
      )}
      <select
        aria-label="Способ передвижения до точки"
        title="Выберите способ передвижения до этой точки"
        value={safeMode}
        onChange={(e) => {
          e.stopPropagation();
          onChangeMode(e.target.value as TransportMode);
        }}
        className={`bg-transparent focus:outline-none cursor-pointer ${
          safeMode === "walking"
            ? "text-emerald-900 dark:text-emerald-200 font-semibold"
            : "text-foreground font-medium"
        }`}
      >
        {TRANSPORT_MODE_OPTIONS.map((opt) => (
          <option key={opt.value} value={opt.value}>
            {opt.label}
          </option>
        ))}
      </select>
    </div>
  );
};

export const TransportModeSelector = TransportModeToggle;

export interface PlaceRatingPriceBadgesProps {
  rating?: number | null;
  reviewsCount?: number | null;
  priceLevel?: string | null;
  hasWc?: boolean;
  hasCoffee?: boolean;
  onToggleAmenity?: (field: "has_wc" | "has_coffee", nextVal: boolean) => void;
}

/**
 * Компактные информационные бейджи оценки Google Maps (`4.8`), стоимости билетов / чека (`€–€€€`)
 * и санитарных индикаторов `WC` и `Кофе` (`has_wc`, `has_coffee`).
 *
 * @param props Свойства `PlaceRatingPriceBadgesProps`.
 * @returns JSX-элемент бейджей или `null`.
 */
export const PlaceRatingPriceBadges: React.FC<PlaceRatingPriceBadgesProps> = ({
  rating,
  reviewsCount,
  priceLevel,
  hasWc,
  hasCoffee,
  onToggleAmenity,
}) => {
  if (
    rating == null &&
    !priceLevel &&
    !hasWc &&
    !hasCoffee &&
    !onToggleAmenity
  ) {
    return null;
  }

  const formattedReviews =
    reviewsCount && reviewsCount >= 1000
      ? `${(reviewsCount / 1000).toFixed(1)}k`
      : reviewsCount
      ? String(reviewsCount)
      : null;

  return (
    <span className="inline-flex flex-wrap items-center gap-1 text-[11px]">
      {rating != null && (
        <span
          title={
            reviewsCount
              ? `Оценка в Google Maps: ${rating.toFixed(1)} (${reviewsCount} отзывов)`
              : `Оценка в Google Maps: ${rating.toFixed(1)}`
          }
          className="inline-flex items-center gap-0.5 text-amber-900 dark:text-amber-200 bg-amber-100/90 dark:bg-amber-950/60 border border-amber-300 dark:border-amber-700 rounded px-1.5 py-0.5 font-semibold"
        >
          <Star className="w-3 h-3 fill-amber-600 dark:fill-amber-400 text-amber-700 dark:text-amber-300 shrink-0" />
          <span>{rating.toFixed(1)}</span>
          {formattedReviews && (
            <span className="text-amber-800/80 dark:text-amber-300/80 font-normal text-[10px]">
              ({formattedReviews})
            </span>
          )}
        </span>
      )}
      {priceLevel && (
        <span
          title={`Ориентировочная стоимость / чек: ${priceLevel}`}
          className="inline-flex items-center gap-0.5 bg-surface text-foreground border border-border rounded px-1.5 py-0.5 font-medium"
        >
          <Ticket className="w-3 h-3 text-primary shrink-0" />
          <span>{priceLevel}</span>
        </span>
      )}
      {(hasWc || onToggleAmenity) && (
        <button
          type="button"
          disabled={!onToggleAmenity}
          onClick={(e) => {
            e.stopPropagation();
            onToggleAmenity?.("has_wc", !hasWc);
          }}
          title={
            onToggleAmenity
              ? "Нажмите, чтобы отметить/снять наличие туалета (WC)"
              : "Есть туалет (WC)"
          }
          className={`inline-flex items-center gap-1 rounded px-1.5 py-0.5 font-semibold border ${
            hasWc
              ? "bg-surface text-primary border-border"
              : "bg-surface text-muted-foreground border-border opacity-55"
          } ${onToggleAmenity ? "cursor-pointer hover:bg-muted" : "cursor-default"}`}
        >
          <RestroomWcIcon className="w-3 h-3 shrink-0" />
          <span>WC</span>
        </button>
      )}
      {(hasCoffee || onToggleAmenity) && (
        <button
          type="button"
          disabled={!onToggleAmenity}
          onClick={(e) => {
            e.stopPropagation();
            onToggleAmenity?.("has_coffee", !hasCoffee);
          }}
          title={
            onToggleAmenity
              ? "Нажмите, чтобы отметить/снять наличие кофе"
              : "Есть кофе / горячие напитки"
          }
          className={`inline-flex items-center gap-0.5 rounded px-1.5 py-0.5 font-semibold border ${
            hasCoffee
              ? "text-amber-900 dark:text-amber-200 bg-amber-100/90 dark:bg-amber-950/60 border-amber-300 dark:border-amber-700"
              : "bg-surface text-muted-foreground border-border opacity-55"
          } ${onToggleAmenity ? "cursor-pointer hover:bg-muted" : "cursor-default"}`}
        >
          <Coffee className="w-3 h-3 shrink-0" />
          <span>Кофе</span>
        </button>
      )}
    </span>
  );
};
