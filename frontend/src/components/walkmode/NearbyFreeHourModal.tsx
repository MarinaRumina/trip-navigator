/**
 * Модалка радара «Свободный час / Что открыто рядом сейчас» (`NearbyFreeHourModal`).
 *
 * Вызывает `GET /api/trips/{trip_slug}/nearby-now` по текущему GPS смартфона
 * (или координатам текущей остановки) и выводит собственные не посещенные опции
 * и места `food_meal` / `food_snack` в 15 минутах пешком, которые открыты прямо сейчас
 * (не в сиесте и до `last_entry`), с кнопками «Навигация сюда» и «Вставить следующим шагом».
 */
import React, { useEffect, useState } from "react";
import {
  Compass,
  Footprints,
  Navigation,
  Plus,
  X,
} from "lucide-react";
import { fetchNearbyOpenNow } from "../../services/cityModeApi";
import { NearbyOpenItem, PlaceCategoryCode } from "../../types/cityMode";
import { CITY_CATEGORIES_META, CategorySvgIcon } from "../map/CategoryIconBadge";

export interface NearbyFreeHourModalProps {
  isOpen: boolean;
  tripSlug: string;
  fallbackCoords: { lat: number; lng: number };
  onClose: () => void;
  onInsertAsNextStep: (placeId: number) => Promise<void>;
}

/**
 * Рендерит окно радара «Свободный час» для полевого режима `Walk Mode`.
 */
export const NearbyFreeHourModal: React.FC<NearbyFreeHourModalProps> = ({
  isOpen,
  tripSlug,
  fallbackCoords,
  onClose,
  onInsertAsNextStep,
}) => {
  const [items, setItems] = useState<NearbyOpenItem[]>([]);
  const [isLoading, setIsLoading] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setIsLoading(true);

    const runQuery = async (lat: number, lng: number) => {
      try {
        const found = await fetchNearbyOpenNow(tripSlug, lat, lng, 15);
        if (!cancelled) setItems(found);
      } catch {
        if (!cancelled) setItems([]);
      } finally {
        if (!cancelled) setIsLoading(false);
      }
    };

    if (typeof navigator !== "undefined" && navigator.geolocation) {
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          void runQuery(pos.coords.latitude, pos.coords.longitude);
        },
        () => {
          void runQuery(fallbackCoords.lat, fallbackCoords.lng);
        },
        { timeout: 3500, maximumAge: 60000 }
      );
    } else {
      void runQuery(fallbackCoords.lat, fallbackCoords.lng);
    }

    return () => {
      cancelled = true;
    };
  }, [isOpen, tripSlug, fallbackCoords.lat, fallbackCoords.lng]);

  if (!isOpen) return null;

  const openWalkingGoogleMaps = (lat: number, lng: number) => {
    const url = `https://www.google.com/maps/dir/?api=1&destination=${lat},${lng}&travelmode=walking`;
    window.open(url, "_blank", "noopener,noreferrer");
  };

  return (
    <div
      data-testid="nearby-free-hour-modal"
      className="fixed inset-0 z-[1250] bg-background/80 backdrop-blur-sm flex items-end sm:items-center justify-center p-3"
    >
      <div className="w-full max-w-md max-h-[82vh] overflow-y-auto rounded-2xl bg-card border border-border shadow-2xl p-4 space-y-3 text-xs">
        <div className="flex items-center justify-between border-b border-border pb-2.5">
          <span className="inline-flex items-center gap-1.5 text-sm font-bold text-foreground">
            <Compass className="w-4 h-4 text-primary" />
            <span>Свободный час: открыто рядом (до 15 мин)</span>
          </span>
          <button
            type="button"
            aria-label="Закрыть радар"
            onClick={onClose}
            className="p-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {isLoading ? (
          <div className="py-6 text-center text-muted-foreground">
            Проверяем открытые места в пешем радиусе...
          </div>
        ) : items.length === 0 ? (
          <div className="py-6 text-center text-muted-foreground">
            В радиусе 15 минут пешком сейчас нет открытых сохраненных опций.
          </div>
        ) : (
          <div className="space-y-2">
            {items.map((item) => {
              const primaryCat = (item.categories[0] || "sight") as PlaceCategoryCode;
              return (
                <div
                  key={item.place.id}
                  data-testid={`nearby-item-${item.place.id}`}
                  className="p-3 rounded-xl bg-surface border border-border space-y-2"
                >
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="font-bold text-foreground truncate">
                        {item.place.name}
                      </div>
                      <div className="inline-flex items-center gap-1.5 text-[11px] text-muted-foreground mt-0.5">
                        <CategorySvgIcon category={primaryCat} className="w-3 h-3" />
                        <span>
                          {CITY_CATEGORIES_META[primaryCat]?.labelRu || primaryCat}
                        </span>
                        <span>•</span>
                        <Footprints className="w-3 h-3 text-primary" />
                        <span className="font-semibold text-foreground">
                          {item.walk_min} мин ({Math.round(item.distance_m)} м)
                        </span>
                      </div>
                    </div>
                  </div>

                  {item.place.user_notes && (
                    <p className="text-[11px] text-muted-foreground">
                      {item.place.user_notes}
                    </p>
                  )}

                  <div className="flex items-center gap-2 pt-1">
                    <button
                      type="button"
                      onClick={() =>
                        openWalkingGoogleMaps(item.place.lat, item.place.lng)
                      }
                      className="flex-1 inline-flex items-center justify-center gap-1 px-2.5 py-1.5 rounded-xl bg-card hover:bg-muted text-foreground border border-border font-semibold"
                    >
                      <Navigation className="w-3.5 h-3.5 text-primary" />
                      <span>Навигация сюда</span>
                    </button>
                    <button
                      type="button"
                      data-testid={`nearby-insert-${item.place.id}`}
                      onClick={async () => {
                        await onInsertAsNextStep(item.place.id);
                        onClose();
                      }}
                      className="flex-1 inline-flex items-center justify-center gap-1 px-2.5 py-1.5 rounded-xl bg-accent text-accent-foreground font-semibold"
                    >
                      <Plus className="w-3.5 h-3.5" />
                      <span>Вставить следующим</span>
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </div>
  );
};
