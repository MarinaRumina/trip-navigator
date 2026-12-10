/**
 * Единая кнопка и контекстное меню управления поездками `TripActionsMenu`.
 * Размещается в `HeaderBar` слева от круглой кнопки профиля пользователя.
 * - Если поездок нет (`trips.length === 0`) — отображает кнопку «Новая поездка» и сразу открывает создание поездки.
 * - Если поездки есть, но ни одна не выбрана — отображает «Поездки» и открывает список `TripsSubmenuList`.
 * - Если выбрана текущая поездка — отображает название поездки
 *   и открывает меню действий: «Импорт», «Настройки поездки», «ИИ-данные», «Отчет» и «Поездки».
 */
import React, { useEffect, useRef, useState } from "react";
import {
  BarChart3,
  ChevronDown,
  ChevronRight,
  Compass,
  FolderPlus,
  LayoutGrid,
  Loader2,
  Settings,
  Sparkles,
  Upload,
} from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import { TripSettings } from "../types";
import { TripsSubmenuList } from "./TripsSubmenuList";

export interface TripActionsMenuProps {
  trips: TripSettings[];
  activeTripSlug: string;
  onSelectTrip: (slug: string) => void;
  onOpenNewTrip: () => void;
  onOpenTripHub?: () => void;
  onOpenCityImportsModal?: () => void;
  onOpenEditTripSettings?: () => void;
  onTriggerKmlUpload: () => void;
  onEnrichPlacesAi?: () => Promise<void>;
  enrichProgress?: {
    isOpen: boolean;
    stepTitle: string;
    percent: number;
    isFinished?: boolean;
  } | null;
  onOpenStats: (dayFilter?: number | null) => void;
  availableDays?: number[];
  t: TranslationDictionary;
}

const DEFAULT_ROUTE_DAYS = [1, 2, 3, 4, 5, 6, 7, 8];

/**
 * Отображает динамическую кнопку текущей поездки и соответствующее выпадающее меню действий.
 *
 * @param props Свойства `TripActionsMenuProps`.
 * @returns JSX-элемент кнопки и контекстного меню поездки.
 */
export const TripActionsMenu: React.FC<TripActionsMenuProps> = ({
  trips,
  activeTripSlug,
  onSelectTrip,
  onOpenNewTrip,
  onOpenTripHub,
  onOpenCityImportsModal,
  onOpenEditTripSettings,
  onTriggerKmlUpload,
  onEnrichPlacesAi,
  enrichProgress,
  onOpenStats,
  availableDays = DEFAULT_ROUTE_DAYS,
  t,
}) => {
  const [isOpen, setIsOpen] = useState(false);
  const [activeSubmenu, setActiveSubmenu] = useState<"report" | "trips" | null>(
    null
  );
  const containerRef = useRef<HTMLDivElement | null>(null);

  const activeTrip =
    trips.find((tr) => tr.slug === activeTripSlug) || null;
  const hasTrips = trips.length > 0;
  const isEnrichRunning = Boolean(
    enrichProgress?.isOpen && !enrichProgress.isFinished
  );

  useEffect(() => {
    if (!isOpen) return;
    const handleOutsideClick = (e: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(e.target as Node)
      ) {
        setIsOpen(false);
        setActiveSubmenu(null);
      }
    };
    window.addEventListener("mousedown", handleOutsideClick);
    return () => window.removeEventListener("mousedown", handleOutsideClick);
  }, [isOpen]);

  const handleMainButtonClick = () => {
    if (!hasTrips) {
      onOpenNewTrip();
      return;
    }
    setIsOpen((prev) => !prev);
    setActiveSubmenu(null);
  };

  return (
    <div ref={containerRef} className="relative inline-block">
      <button
        type="button"
        onClick={handleMainButtonClick}
        aria-label="Управление поездкой"
        aria-expanded={isOpen}
        data-testid="trip-actions-menu-btn"
        className="flex items-center gap-1.5 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold shadow-sm transition-colors"
      >
        {!hasTrips ? (
          <>
            <FolderPlus className="w-3.5 h-3.5 text-primary shrink-0" />
            <span>{t.newTrip}</span>
          </>
        ) : activeTrip ? (
          <>
            <Compass className="w-3.5 h-3.5 text-primary shrink-0" />
            <span className="truncate max-w-[160px]">{activeTrip.name}</span>
            <ChevronDown className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
          </>
        ) : (
          <>
            <Compass className="w-3.5 h-3.5 text-primary shrink-0" />
            <span>Поездки</span>
            <ChevronDown className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
          </>
        )}
      </button>

      {isOpen && hasTrips && (
        <div
          role="menu"
          aria-label="Меню текущей поездки"
          data-testid="trip-actions-dropdown"
          className="absolute end-0 mt-2 z-[900]"
        >
          {!activeTrip ? (
            /* Если поездки есть, но конкретная не выбрана — сразу список поездок со звездочками */
            <TripsSubmenuList
              trips={trips}
              activeTripSlug={activeTripSlug}
              onSelectTrip={(slug) => {
                onSelectTrip(slug);
                setIsOpen(false);
              }}
              onOpenNewTrip={() => {
                setIsOpen(false);
                onOpenNewTrip();
              }}
              newTripLabel={t.newTrip}
            />
          ) : (
            /* Если выбрана активная поездка — меню действий */
            <div className="w-56 bg-card text-foreground border border-border rounded-2xl shadow-2xl p-2 space-y-1 text-xs">
              {onOpenTripHub && (
                <button
                  type="button"
                  data-testid="trip-menu-open-hub"
                  onClick={() => {
                    setIsOpen(false);
                    onOpenTripHub();
                  }}
                  className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-primary font-bold transition-colors text-start"
                >
                  <LayoutGrid className="w-4 h-4 shrink-0" />
                  <span>Все поездки и Архив</span>
                </button>
              )}

              <button
                type="button"
                data-testid="trip-menu-create-wizard"
                onClick={() => {
                  setIsOpen(false);
                  onOpenNewTrip();
                }}
                className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-foreground font-semibold transition-colors text-start"
              >
                <FolderPlus className="w-4 h-4 text-primary shrink-0" />
                <span>{t.newTrip}</span>
              </button>

              {onOpenEditTripSettings && (
                <button
                  type="button"
                  data-testid="trip-menu-edit-settings"
                  onClick={() => {
                    setIsOpen(false);
                    onOpenEditTripSettings();
                  }}
                  className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-foreground font-semibold transition-colors text-start"
                >
                  <Settings className="w-4 h-4 text-primary shrink-0" />
                  <span>Настройки и удаление</span>
                </button>
              )}

              {/* 1. Универсальный импорт (Google List + KML/KMZ + Брони) для City Mode или KML для Roadtrip */}
              {activeTrip.trip_mode === "city" && onOpenCityImportsModal ? (
                <button
                  type="button"
                  onClick={() => {
                    setIsOpen(false);
                    onOpenCityImportsModal();
                  }}
                  data-testid="trip-menu-open-city-imports"
                  className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-foreground font-semibold transition-colors text-start"
                >
                  <Upload className="w-4 h-4 text-primary shrink-0" />
                  <span>Импорт мест и броней</span>
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    setIsOpen(false);
                    onTriggerKmlUpload();
                  }}
                  data-testid="trip-menu-import-kml"
                  className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-foreground font-semibold transition-colors text-start"
                >
                  <Upload className="w-4 h-4 text-primary shrink-0" />
                  <span>{t.importKml}</span>
                </button>
              )}

              {/* 2. ИИ-данные */}
              {onEnrichPlacesAi && (
                <button
                  type="button"
                  disabled={isEnrichRunning}
                  onClick={() => {
                    setIsOpen(false);
                    void onEnrichPlacesAi();
                  }}
                  data-testid="trip-menu-ai-enrich"
                  className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-foreground font-semibold transition-colors text-start disabled:opacity-75"
                >
                  {isEnrichRunning ? (
                    <Loader2 className="w-4 h-4 text-primary animate-spin shrink-0" />
                  ) : (
                    <Sparkles className="w-4 h-4 text-primary shrink-0" />
                  )}
                  <span className="truncate">
                    {isEnrichRunning && enrichProgress
                      ? `${enrichProgress.stepTitle} (${Math.round(
                          enrichProgress.percent
                        )}%)`
                      : "ИИ-данные"}
                  </span>
                </button>
              )}

              {/* 3. Отчет ▸ с подменю Вся поездка / День 1..N */}
              <div
                className="relative"
                onMouseEnter={() => setActiveSubmenu("report")}
              >
                <button
                  type="button"
                  onClick={() =>
                    setActiveSubmenu((prev) =>
                      prev === "report" ? null : "report"
                    )
                  }
                  data-testid="trip-menu-report-item"
                  className="w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-foreground font-semibold transition-colors"
                >
                  <span className="inline-flex items-center gap-2">
                    <BarChart3 className="w-4 h-4 text-primary shrink-0" />
                    <span>{t.statsReport}</span>
                  </span>
                  <ChevronRight className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
                </button>

                {activeSubmenu === "report" && (
                  <div
                    data-testid="trip-report-submenu"
                    className="mt-1 sm:mt-0 sm:absolute sm:end-full sm:top-0 sm:me-1.5 w-48 bg-card text-foreground border border-border rounded-xl shadow-xl p-1.5 space-y-0.5 z-[900] max-h-64 overflow-y-auto"
                  >
                    <button
                      type="button"
                      data-testid="report-option-all"
                      onClick={() => {
                        setIsOpen(false);
                        setActiveSubmenu(null);
                        onOpenStats(null);
                      }}
                      className="w-full flex items-center justify-between px-2.5 py-1.5 rounded-lg hover:bg-muted text-foreground font-semibold text-start"
                    >
                      <span>Вся поездка</span>
                    </button>
                    <div className="border-t border-border my-1" />
                    {availableDays.map((dayNum) => (
                      <button
                        key={dayNum}
                        type="button"
                        data-testid={`report-option-day-${dayNum}`}
                        onClick={() => {
                          setIsOpen(false);
                          setActiveSubmenu(null);
                          onOpenStats(dayNum);
                        }}
                        className="w-full flex items-center justify-between px-2.5 py-1.5 rounded-lg hover:bg-muted text-foreground font-medium text-start"
                      >
                        <span>
                          {t.dayPrefix} {dayNum}
                        </span>
                      </button>
                    ))}
                  </div>
                )}
              </div>

              {/* 4. Поездки ▸ с подменю TripsSubmenuList */}
              <div
                className="relative"
                onMouseEnter={() => setActiveSubmenu("trips")}
              >
                <button
                  type="button"
                  onClick={() =>
                    setActiveSubmenu((prev) =>
                      prev === "trips" ? null : "trips"
                    )
                  }
                  data-testid="trip-menu-trips-item"
                  className="w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-foreground font-semibold transition-colors"
                >
                  <span className="inline-flex items-center gap-2">
                    <Compass className="w-4 h-4 text-primary shrink-0" />
                    <span>Поездки</span>
                  </span>
                  <ChevronRight className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
                </button>

                {activeSubmenu === "trips" && (
                  <div className="mt-1 sm:mt-0 sm:absolute sm:end-full sm:top-0 sm:me-1.5 z-[900]">
                    <TripsSubmenuList
                      trips={trips}
                      activeTripSlug={activeTripSlug}
                      onSelectTrip={(slug) => {
                        onSelectTrip(slug);
                        setActiveSubmenu(null);
                        setIsOpen(false);
                      }}
                      onOpenNewTrip={() => {
                        setActiveSubmenu(null);
                        setIsOpen(false);
                        onOpenNewTrip();
                      }}
                      newTripLabel={t.newTrip}
                    />
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
