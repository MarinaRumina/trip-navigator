/**
 * Переиспользуемый компонент подменю списка поездок `TripsSubmenuList`.
 * Отображает поле быстрого поиска с иконкой лупы, кнопку «Новая поездка» с одной SVG-иконкой `<Plus />`
 * и единый список поездок без разделения на секции, где текущая активная поездка со звездочкой (`Star`)
 * всегда отображается первой, а за ней идут остальные поездки.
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
 * Отображает выпадающий единый список поездок с поиском и активной поездкой со звездочкой на первом месте.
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

  /**
   * Единый отфильтрованный список поездок, где текущая активная поездка всегда идет первой.
   */
  const orderedTrips = useMemo(() => {
    const filtered = !normalizedQuery
      ? trips
      : trips.filter(
          (tr) =>
            tr.name.toLowerCase().includes(normalizedQuery) ||
            tr.slug.toLowerCase().includes(normalizedQuery)
        );
    return [...filtered].sort((a, b) => {
      const aActive = a.slug === activeTripSlug ? 1 : 0;
      const bActive = b.slug === activeTripSlug ? 1 : 0;
      return bActive - aActive;
    });
  }, [trips, normalizedQuery, activeTripSlug]);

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

      {/* Первая строка в списке: SVG <Plus /> + текст Новая поездка (без дублирующего текстового '+') */}
      <button
        type="button"
        onClick={onOpenNewTrip}
        data-testid="submenu-new-trip-btn"
        className="w-full flex items-center gap-2 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-muted text-primary font-semibold transition-colors text-start"
      >
        <Plus className="w-3.5 h-3.5 shrink-0" />
        <span>{newTripLabel.replace(/^\+\s*/, "")}</span>
      </button>

      {/* Единый список поездок: активная поездка со звездочкой всегда первая */}
      <div
        data-testid="trips-unified-list"
        className="max-h-56 overflow-y-auto space-y-0.5 pt-0.5"
      >
        {orderedTrips.length === 0 ? (
          <div className="px-2.5 py-2 text-muted-foreground text-center">
            Поездки не найдены
          </div>
        ) : (
          orderedTrips.map((tr) => {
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
                    ? "bg-surface border border-primary/30 text-foreground font-semibold"
                    : "hover:bg-muted text-foreground"
                }`}
              >
                <span className="truncate">{tr.name}</span>
                <button
                  type="button"
                  aria-label={
                    isSelected
                      ? `Активная поездка ${tr.name}`
                      : `Выбрать поездку ${tr.name}`
                  }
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
                        : "w-3.5 h-3.5 text-muted-foreground hover:text-amber-500"
                    }
                  />
                </button>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
};
