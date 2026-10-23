/**
 * Переиспользуемый компонент подменю списка поездок `TripsSubmenuList`.
 * Отображает поле быстрого поиска с иконкой лупы, строку «+ Новая поездка»,
 * секцию «АКТИВНАЯ» и список «ВСЕ ПОЕЗДКИ» с интерактивными SVG-звездочками (`Star`),
 * где одновременно может быть выбрана только одна активная поездка.
 */
import React, { useMemo, useState } from "react";
import { Plus, Search, Star, X } from "lucide-react";
import { TripSettings } from "../types";

export interface TripsSubmenuListProps {
  trips: TripSettings[];
  activeTripSlug: string;
  onSelectTrip: (slug: string) => void;
  onOpenNewTrip: () => void;
  newTripLabel?: string;
}

/**
 * Отображает выпадающий список поездок с поиском и выбором единственной активной поездки со звездочкой.
 *
 * @param props Свойства `TripsSubmenuListProps`.
 * @returns JSX-элемент списка поездок.
 */
export const TripsSubmenuList: React.FC<TripsSubmenuListProps> = ({
  trips,
  activeTripSlug,
  onSelectTrip,
  onOpenNewTrip,
  newTripLabel = "Новая поездка",
}) => {
  const [query, setQuery] = useState("");

  const normalizedQuery = query.trim().toLowerCase();

  const filteredTrips = useMemo(() => {
    if (!normalizedQuery) return trips;
    return trips.filter(
      (tr) =>
        tr.name.toLowerCase().includes(normalizedQuery) ||
        tr.slug.toLowerCase().includes(normalizedQuery)
    );
  }, [trips, normalizedQuery]);

  const activeTrip = useMemo(
    () =>
      filteredTrips.find((tr) => tr.slug === activeTripSlug) ||
      (!normalizedQuery
        ? trips.find((tr) => tr.slug === activeTripSlug) || null
        : null),
    [filteredTrips, trips, activeTripSlug, normalizedQuery]
  );

  return (
    <div
      data-testid="trips-submenu-list"
      className="w-64 bg-card text-foreground border border-border rounded-xl shadow-xl p-2 space-y-1.5 text-xs"
      onClick={(e) => e.stopPropagation()}
    >
      {/* Поле быстрого поиска сверху */}
      <div className="relative flex items-center">
        <Search className="w-3.5 h-3.5 text-muted-foreground absolute start-2.5 pointer-events-none" />
        <input
          type="text"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Поиск..."
          aria-label="Поиск поездки"
          data-testid="trips-search-input"
          className="w-full bg-surface text-foreground border border-border rounded-lg ps-8 pe-7 py-1.5 text-xs focus:outline-none focus:border-primary"
        />
        {query && (
          <button
            type="button"
            onClick={() => setQuery("")}
            aria-label="Очистить поиск поездок"
            className="absolute end-2 text-muted-foreground hover:text-foreground"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        )}
      </div>

      {/* Первая строка в списке: + Новая поездка */}
      <button
        type="button"
        onClick={onOpenNewTrip}
        data-testid="submenu-new-trip-btn"
        className="w-full flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-muted text-primary font-semibold transition-colors text-start"
      >
        <Plus className="w-3.5 h-3.5 shrink-0" />
        <span>+ {newTripLabel}</span>
      </button>

      {/* Секция АКТИВНАЯ */}
      {activeTrip && (
        <div className="pt-1 space-y-1">
          <div className="px-2 text-[10px] font-bold uppercase tracking-wider text-muted-foreground">
            АКТИВНАЯ
          </div>
          <div
            role="button"
            tabIndex={0}
            data-testid={`active-section-trip-${activeTrip.slug}`}
            onClick={() => onSelectTrip(activeTrip.slug)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelectTrip(activeTrip.slug);
              }
            }}
            className="w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-muted border border-primary/30 text-foreground font-semibold cursor-pointer"
          >
            <span className="truncate">{activeTrip.name}</span>
            <button
              type="button"
              aria-label={`Активная поездка ${activeTrip.name}`}
              onClick={(e) => {
                e.stopPropagation();
                onSelectTrip(activeTrip.slug);
              }}
              className="shrink-0 p-0.5"
            >
              <Star className="w-3.5 h-3.5 fill-amber-500 text-amber-500" />
            </button>
          </div>
        </div>
      )}

      {/* Секция ВСЕ ПОЕЗДКИ */}
      <div className="pt-1 space-y-1">
        <div className="px-2 text-[10px] font-bold uppercase tracking-wider text-muted-foreground">
          ВСЕ ПОЕЗДКИ
        </div>
        <div className="max-h-48 overflow-y-auto space-y-0.5">
          {filteredTrips.length === 0 ? (
            <div className="px-2.5 py-2 text-muted-foreground text-center">
              Поездки не найдены
            </div>
          ) : (
            filteredTrips.map((tr) => {
              const isSelected = tr.slug === activeTripSlug;
              return (
                <div
                  key={tr.slug}
                  role="button"
                  tabIndex={0}
                  data-testid={`trip-item-${tr.slug}`}
                  onClick={() => onSelectTrip(tr.slug)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onSelectTrip(tr.slug);
                    }
                  }}
                  className={`w-full flex items-center justify-between gap-2 px-2.5 py-1.5 rounded-lg transition-colors cursor-pointer ${
                    isSelected
                      ? "bg-surface text-foreground font-semibold"
                      : "hover:bg-muted text-foreground"
                  }`}
                >
                  <span className="truncate">{tr.name}</span>
                  <button
                    type="button"
                    aria-label={`Выбрать поездку ${tr.name}`}
                    data-testid={`trip-star-${tr.slug}`}
                    onClick={(e) => {
                      e.stopPropagation();
                      onSelectTrip(tr.slug);
                    }}
                    className="shrink-0 p-0.5"
                  >
                    <Star
                      className={
                        isSelected
                          ? "w-3.5 h-3.5 fill-amber-500 text-amber-500"
                          : "w-3.5 h-3.5 text-text-muted text-muted-foreground hover:text-amber-500"
                      }
                    />
                  </button>
                </div>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
};
