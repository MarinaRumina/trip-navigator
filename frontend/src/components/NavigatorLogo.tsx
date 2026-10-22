/**
 * Атомарный модуль узнаваемых цветных SVG-логотипов и кнопок навигаторов
 * (`Waze`, `Google Maps`, `Mapy.cz`) для адаптивного отображения на мобильных и широких экранах.
 */
import React, { useState } from "react";
import { ChevronDown, Footprints, Navigation } from "lucide-react";
import { Place, TransportMode } from "../types";
import { NavCoord, buildNavigationLinks } from "../utils/navigationLinks";

/**
 * Узнаваемый цветной SVG-логотип навигатора Waze.
 *
 * @param props Стандартные SVG-атрибуты.
 * @returns JSX-элемент SVG-иконки Waze.
 */
export const WazeLogoSvg: React.FC<{ className?: string }> = ({
  className = "w-3.5 h-3.5",
}) => (
  <svg
    viewBox="0 0 24 24"
    fill="none"
    aria-hidden="true"
    className={`shrink-0 ${className}`}
  >
    <circle cx="12" cy="12" r="10" fill="#33CCFF" />
    <path
      d="M7.5 14.5C8.5 16 10.2 16.8 12 16.8C13.8 16.8 15.5 16 16.5 14.5"
      stroke="#0F172A"
      strokeWidth="1.8"
      strokeLinecap="round"
    />
    <circle cx="9.2" cy="10.2" r="1.4" fill="#0F172A" />
    <circle cx="14.8" cy="10.2" r="1.4" fill="#0F172A" />
  </svg>
);

/**
 * Узнаваемый цветной SVG-логотип навигатора Google Maps.
 *
 * @param props Стандартные SVG-атрибуты.
 * @returns JSX-элемент SVG-иконки Google Maps.
 */
export const GoogleMapsLogoSvg: React.FC<{ className?: string }> = ({
  className = "w-3.5 h-3.5",
}) => (
  <svg
    viewBox="0 0 24 24"
    fill="none"
    aria-hidden="true"
    className={`shrink-0 ${className}`}
  >
    <path
      d="M12 2C7.58 2 4 5.58 4 10C4 15.25 12 22 12 22C12 22 20 15.25 20 10C20 5.58 16.42 2 12 2Z"
      fill="#EA4335"
    />
    <path
      d="M12 2C7.58 2 4 5.58 4 10C4 12.1 4.9 14.3 6.3 16.3L15.8 6.8C14.8 4.1 13.5 2 12 2Z"
      fill="#4285F4"
    />
    <path
      d="M6.3 16.3C8.5 19.3 12 22 12 22C12 22 15.6 19.1 17.8 16L9.8 12.8L6.3 16.3Z"
      fill="#34A853"
    />
    <circle cx="12" cy="10" r="3.2" fill="#FBBC04" />
  </svg>
);

/**
 * Узнаваемый цветной SVG-логотип туристического навигатора Mapy.cz.
 *
 * @param props Стандартные SVG-атрибуты.
 * @returns JSX-элемент SVG-иконки Mapy.cz.
 */
export const MapyCzLogoSvg: React.FC<{ className?: string }> = ({
  className = "w-3.5 h-3.5",
}) => (
  <svg
    viewBox="0 0 24 24"
    fill="none"
    aria-hidden="true"
    className={`shrink-0 ${className}`}
  >
    <rect x="2" y="2" width="20" height="20" rx="5" fill="#16A34A" />
    <path
      d="M6 16.5V7.5L12 13L18 7.5V16.5"
      stroke="#FFFFFF"
      strokeWidth="2.2"
      strokeLinecap="round"
      strokeLinejoin="round"
    />
  </svg>
);

export interface NavigatorLinksRowProps {
  lat: number;
  lng: number;
  waypoints?: NavCoord[];
  transportMode?: TransportMode;
  origin?: NavCoord | null;
  parkingCoords?: NavCoord | null;
}

/**
 * Отображает компактный ряд кнопок навигаторов (`[Waze]`, `[Maps]`, `[Mapy]`) с цветными SVG-логотипами.
 * Поддерживает передачу транзитных точек трассы (`waypoints`), пешеходного режима (`transportMode === "walking"`)
 * и привязанной парковки (`parkingCoords` -> авто до парковки + кнопка `Пешком от парковки`).
 *
 * @param props Координаты `lat`, `lng` и опции маршрутизации.
 * @returns JSX-элемент группы ссылок навигаторов.
 */
export const NavigatorLinksRow: React.FC<NavigatorLinksRowProps> = ({
  lat,
  lng,
  waypoints,
  transportMode,
  origin,
  parkingCoords,
}) => {
  const navLinks = buildNavigationLinks(lat, lng, {
    waypoints,
    transportMode,
    origin,
    parkingCoords,
  });
  const isWalkingOnly = transportMode === "walking" && !parkingCoords;

  return (
    <div className="inline-flex flex-wrap items-center gap-1">
      {!isWalkingOnly && (
        <a
          href={navLinks.waze}
          target="_blank"
          rel="noreferrer"
          title={
            parkingCoords
              ? "Открыть авто-маршрут до парковки в Waze"
              : "Открыть маршрут в Waze"
          }
          aria-label="Открыть маршрут в Waze"
          className="inline-flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded px-1.5 py-0.5 text-[11px] font-medium"
        >
          <WazeLogoSvg />
          <span className="hidden sm:inline">Waze</span>
        </a>
      )}
      <a
        href={isWalkingOnly ? navLinks.googleWalking : navLinks.googleDriving}
        target="_blank"
        rel="noreferrer"
        title={
          isWalkingOnly
            ? "Открыть пеший маршрут в Google Maps"
            : parkingCoords
            ? "Открыть авто-маршрут до парковки в Google Maps"
            : waypoints && waypoints.length > 0
            ? `Открыть маршрут через ${waypoints.length} трасс(ы) в Google Maps`
            : "Открыть маршрут в Google Maps"
        }
        aria-label="Открыть маршрут в Google Maps"
        className="inline-flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded px-1.5 py-0.5 text-[11px] font-medium"
      >
        <GoogleMapsLogoSvg />
        <span className="hidden sm:inline">
          {isWalkingOnly ? "Пешком" : "Maps"}
        </span>
      </a>
      <a
        href={navLinks.mapyCz}
        target="_blank"
        rel="noreferrer"
        title="Открыть тропы в Mapy.cz"
        aria-label="Открыть тропы в Mapy.cz"
        className="inline-flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded px-1.5 py-0.5 text-[11px] font-medium"
      >
        <MapyCzLogoSvg />
        <span className="hidden sm:inline">Mapy</span>
      </a>
      {navLinks.walkingFromParkingUrl && (
        <a
          href={navLinks.walkingFromParkingUrl}
          target="_blank"
          rel="noreferrer"
          title="Пешеходный маршрут от привязанной парковки до объекта в Google Maps"
          className="inline-flex items-center gap-1 text-emerald-900 dark:text-emerald-200 bg-emerald-100/90 dark:bg-emerald-950/60 border border-emerald-300 dark:border-emerald-700 hover:bg-emerald-200/80 dark:hover:bg-emerald-900/70 rounded px-1.5 py-0.5 text-[11px] font-semibold"
        >
          <Footprints className="w-3 h-3 shrink-0" />
          <span>Пешком от парковки</span>
        </a>
      )}
    </div>
  );
};

export interface NavigatorDropdownButtonProps {
  /** Упорядоченный список точек выбранного участка или группы (от первой до последней). */
  places: Place[];
  /** Текст на кнопке открытия меню (по умолчанию `В навигатор`). */
  label?: string;
}

/**
 * Переиспользуемое выпадающее меню выбора навигатора (`Waze`, `Google Maps`, `Mapy.cz`) с цветными SVG-логотипами.
 * Передает в навигатор весь выбранный участок / всю группу целиком от первой до последней точки со всеми промежуточными точками (`waypoints`).
 *
 * @param props Свойства `NavigatorDropdownButtonProps`.
 * @returns JSX-элемент компактной кнопки с выпадающим списком навигаторов.
 */
export const NavigatorDropdownButton: React.FC<NavigatorDropdownButtonProps> = ({
  places,
  label = "В навигатор",
}) => {
  const [open, setOpen] = useState(false);

  if (places.length === 0) return null;

  const firstPlace = places[0];
  const lastPlace = places[places.length - 1];
  const intermediateWaypoints: NavCoord[] =
    places.length > 2
      ? places.slice(1, -1).map((p) => ({ lat: p.lat, lng: p.lng }))
      : [];

  const navLinks = buildNavigationLinks(lastPlace.lat, lastPlace.lng, {
    origin:
      places.length >= 2 ? { lat: firstPlace.lat, lng: firstPlace.lng } : null,
    waypoints: intermediateWaypoints,
    transportMode: "driving",
  });

  return (
    <div className="relative inline-block" onClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="inline-flex items-center gap-1 bg-accent text-primary-foreground rounded-lg px-2 py-1 text-[11px] font-semibold"
      >
        <Navigation className="w-3 h-3 shrink-0" />
        <span>{label}</span>
        <ChevronDown className="w-3 h-3 shrink-0" />
      </button>

      {open && (
        <div
          role="menu"
          aria-label="Выбор навигатора"
          className="absolute top-full mt-1 end-0 z-[1050] w-44 bg-card border border-border rounded-xl shadow-xl p-1.5 flex flex-col gap-1 text-xs"
        >
          <a
            href={navLinks.waze}
            target="_blank"
            rel="noreferrer"
            role="menuitem"
            onClick={() => setOpen(false)}
            className="flex items-center gap-2 w-full px-2.5 py-1.5 rounded-lg hover:bg-muted text-foreground font-medium text-start"
          >
            <WazeLogoSvg className="w-4 h-4" />
            <span>Waze</span>
          </a>
          <a
            href={navLinks.googleDriving}
            target="_blank"
            rel="noreferrer"
            role="menuitem"
            onClick={() => setOpen(false)}
            className="flex items-center gap-2 w-full px-2.5 py-1.5 rounded-lg hover:bg-muted text-foreground font-medium text-start"
          >
            <GoogleMapsLogoSvg className="w-4 h-4" />
            <span>Google Maps</span>
          </a>
          <a
            href={navLinks.mapyCz}
            target="_blank"
            rel="noreferrer"
            role="menuitem"
            onClick={() => setOpen(false)}
            className="flex items-center gap-2 w-full px-2.5 py-1.5 rounded-lg hover:bg-muted text-foreground font-medium text-start"
          >
            <MapyCzLogoSvg className="w-4 h-4" />
            <span>Mapy.cz</span>
          </a>
        </div>
      )}
    </div>
  );
};

