/**
 * Справочник категорий TripPilot 2.0 с векторными SVG-иконками `lucide-react`
 * (строго Zero Emoji Policy) и генератор HTML-элемента мультикатегорийного маркера карты.
 */
import React from "react";
import {
  Bath,
  BedDouble,
  Camera,
  Coffee,
  Landmark,
  Luggage,
  Mountain,
  ShoppingBag,
  Sparkles,
  TrainFront,
  Utensils,
} from "lucide-react";
import { PlaceCategoryCode } from "../../types/cityMode";
import { ResolvedCityMapPin } from "../../utils/cityLayerFilters";

export interface CategoryMetaInfo {
  code: PlaceCategoryCode;
  labelRu: string;
  labelHe: string;
  accentClass: string;
}

export const CITY_CATEGORIES_META: Record<PlaceCategoryCode, CategoryMetaInfo> = {
  sight: {
    code: "sight",
    labelRu: "Достопримечательность",
    labelHe: "אתר",
    accentClass: "text-primary",
  },
  entertainment: {
    code: "entertainment",
    labelRu: "Развлечения",
    labelHe: "בילוי",
    accentClass: "text-amber-500",
  },
  viewpoint: {
    code: "viewpoint",
    labelRu: "Смотровая",
    labelHe: "תצפית",
    accentClass: "text-primary",
  },
  food_meal: {
    code: "food_meal",
    labelRu: "Обед / Ужин",
    labelHe: "מסעדה",
    accentClass: "text-red-500",
  },
  food_snack: {
    code: "food_snack",
    labelRu: "Кофе / Перекус",
    labelHe: "קפה / נשנוש",
    accentClass: "text-amber-500",
  },
  shopping: {
    code: "shopping",
    labelRu: "Покупки",
    labelHe: "קניות",
    accentClass: "text-primary",
  },
  accommodation: {
    code: "accommodation",
    labelRu: "Жилье",
    labelHe: "לינה",
    accentClass: "text-primary",
  },
  road_pass: {
    code: "road_pass",
    labelRu: "Переход / Тропа",
    labelHe: "מעבר",
    accentClass: "text-muted-foreground",
  },
  transport: {
    code: "transport",
    labelRu: "Транспорт",
    labelHe: "תחבורה",
    accentClass: "text-primary",
  },
  luggage: {
    code: "luggage",
    labelRu: "Багаж",
    labelHe: "שמירת חפצים",
    accentClass: "text-amber-500",
  },
  toilet: {
    code: "toilet",
    labelRu: "Туалет",
    labelHe: "שירותים",
    accentClass: "text-green-500",
  },
};

export const ALL_CITY_CATEGORY_CODES: PlaceCategoryCode[] = [
  "sight",
  "entertainment",
  "viewpoint",
  "food_meal",
  "food_snack",
  "shopping",
  "accommodation",
  "road_pass",
  "transport",
  "luggage",
  "toilet",
];

/**
 * Рендерит векторную SVG-иконку `lucide-react` для заданной категории места.
 */
export const CategorySvgIcon: React.FC<{
  category: PlaceCategoryCode;
  className?: string;
}> = ({ category, className = "w-3.5 h-3.5" }) => {
  switch (category) {
    case "sight":
      return <Landmark className={className} />;
    case "entertainment":
      return <Sparkles className={className} />;
    case "viewpoint":
      return <Camera className={className} />;
    case "food_meal":
      return <Utensils className={className} />;
    case "food_snack":
      return <Coffee className={className} />;
    case "shopping":
      return <ShoppingBag className={className} />;
    case "accommodation":
      return <BedDouble className={className} />;
    case "road_pass":
      return <Mountain className={className} />;
    case "transport":
      return <TrainFront className={className} />;
    case "luggage":
      return <Luggage className={className} />;
    case "toilet":
      return <Bath className={className} />;
    default:
      return <BedDouble className={className} />;
  }
};

/** Чистые inline-SVG пути для легковесных маркеров Leaflet divIcon / Google AdvancedMarkerElement. */
function getInlineSvgPathForCategory(cat: PlaceCategoryCode): string {
  switch (cat) {
    case "food_meal":
      return '<path d="M3 2v7c0 1.1.9 2 2 2h4a2 2 0 0 0 2-2V2"/><path d="M7 2v20"/><path d="M21 15V2a5 5 0 0 0-5 5v6c0 1.1.9 2 2 2h3Zm0 0v7"/>';
    case "food_snack":
      return '<path d="M10 2v2"/><path d="M14 2v2"/><path d="M16 8a1 1 0 0 1 1 1v8a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4V9a1 1 0 0 1 1-1h14a4 4 0 1 1 0 8h-1"/>';
    case "viewpoint":
      return '<path d="M14.5 4h-5L7 7H4a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2V9a2 2 0 0 0-2-2h-3l-2.5-3z"/><circle cx="12" cy="13" r="3"/>';
    case "entertainment":
      return '<path d="M9.937 15.5A2 2 0 0 0 8.5 14.063l-6.135-1.582a.5.5 0 0 1 0-.962L8.5 9.936A2 2 0 0 0 9.937 8.5l1.582-6.135a.5.5 0 0 1 .963 0L14.063 8.5A2 2 0 0 0 15.5 9.937l6.135 1.581a.5.5 0 0 1 0 .964L15.5 14.063a2 2 0 0 0-1.437 1.437l-1.582 6.135a.5.5 0 0 1-.963 0z"/>';
    case "transport":
      return '<rect width="16" height="16" x="4" y="3" rx="2"/><path d="M4 11h16"/><path d="M8 19l-2 3"/><path d="M18 22l-2-3"/><circle cx="9" cy="15" r="1"/><circle cx="15" cy="15" r="1"/>';
    case "luggage":
      return '<path d="M6 20a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2"/><path d="M8 18V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v14"/>';
    case "toilet":
      return '<path d="M9 6 6.5 3.5a1.5 1.5 0 0 0-1-.5C4.683 3 4 3.683 4 4.5V17a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-5"/><line x1="2" x2="22" y1="12" y2="12"/>';
    case "accommodation":
      return '<path d="M2 20v-8a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v8"/><path d="M4 10V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v4"/><path d="M12 4v6"/><path d="M2 18h20"/>';
    default:
      return '<line x1="3" x2="21" y1="22" y2="22"/><line x1="6" x2="6" y1="18" y2="11"/><line x1="10" x2="10" y1="18" y2="11"/><line x1="14" x2="14" y1="18" y2="11"/><line x1="18" x2="18" y1="18" y2="11"/><polygon points="12 2 20 7 4 7"/>';
  }
}

/**
 * Генерирует безопасную HTML-разметку векторного маркера карты с поддержкой:
 * - номера остановки плана дня (`1..K`);
 * - комбинированного мини-бейджа второй категории (`secondaryCategory`);
 * - полупрозрачного серого стиля и плашки причины для слоя `muted`.
 */
export function buildCityPinHtml(pin: ResolvedCityMapPin, isSelected: boolean): string {
  const ringStyle = isSelected ? "box-shadow: 0 0 0 3px var(--color-accent);" : "";
  const isMuted = pin.kind === "muted";
  const bgStyle =
    pin.kind === "plan_stop"
      ? "background: var(--color-accent); color: var(--accent-foreground);"
      : isMuted
        ? "background: var(--bg-muted); color: var(--text-muted); opacity: 0.72;"
        : "background: var(--bg-card); color: var(--text-foreground);";

  const centerContent =
    pin.kind === "plan_stop" && pin.orderNumber !== undefined
      ? `<span style="font-weight:700;font-size:12px;">${pin.orderNumber}</span>`
      : `<svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">${getInlineSvgPathForCategory(pin.primaryCategory)}</svg>`;

  const secondaryDot = pin.secondaryCategory
    ? `<span data-testid="pin-secondary-cat" style="position:absolute;top:-4px;inset-inline-end:-4px;width:14px;height:14px;border-radius:9999px;background:var(--bg-surface);border:1px solid var(--border-border);display:flex;align-items:center;justify-content:center;color:var(--text-primary);">` +
      `<svg viewBox="0 0 24 24" width="9" height="9" fill="none" stroke="currentColor" stroke-width="2.4">${getInlineSvgPathForCategory(pin.secondaryCategory)}</svg>` +
      `</span>`
    : "";

  const mutedLabel =
    isMuted && pin.mutedBadge
      ? `<span style="margin-top:2px;padding:1px 5px;border-radius:6px;font-size:9px;font-weight:600;white-space:nowrap;background:var(--bg-surface);color:var(--text-muted);border:1px solid var(--border-border);">${pin.mutedBadge}</span>`
      : "";

  return (
    `<div style="display:flex;flex-direction:column;align-items:center;cursor:pointer;">` +
    `<div style="position:relative;width:28px;height:28px;border-radius:9999px;border:2px solid var(--border-border);display:flex;align-items:center;justify-content:center;${bgStyle}${ringStyle}">` +
    centerContent +
    secondaryDot +
    `</div>` +
    mutedLabel +
    `</div>`
  );
}
