/**
 * Вкладка «Пул опций» и ручного добавления точек (`OptionsPoolTab`).
 *
 * Отвечает за:
 * - Живой поиск `Places Autocomplete` со строгим удержанием одного `session_token`
 *   на всю сессию набора текста (`AutocompleteSessionManager`) и сбросом токена
 *   только после выбора конкретной подсказки;
 * - Включение режима «Поставить точку на карте» (`source = 'map_pin'`) без вызовов внешних API;
 * - Фильтрацию доступных опций дня по мультикатегориям и добавление точки в выбранный День N.
 */
import React, { useEffect, useRef, useState } from "react";
import {
  CalendarCheck,
  Eye,
  EyeOff,
  Loader2,
  MapPin,
  Plus,
  RotateCcw,
  Search,
  Trash2,
  Wand2,
  X,
} from "lucide-react";
import { Place } from "../../types";
import {
  AutocompleteSuggestion,
  PlaceCategoryCode,
} from "../../types/cityMode";
import { extractPlaceCategories } from "../../utils/cityLayerFilters";
import { AutocompleteSessionManager } from "../../utils/polylineCodec";
import {
  ALL_CITY_CATEGORY_CODES,
  CITY_CATEGORIES_META,
  CategorySvgIcon,
} from "../map/CategoryIconBadge";

export interface OptionsPoolTabProps {
  dayNumber: number;
  allDayNumbers?: number[];
  activeOptions: Place[];
  allPlaces: Place[];
  plannedPlaceIds: Set<number>;
  plannedDaysByPlaceId?: Record<string, number[]>;
  selectedPlaceId?: number | null;
  isActiveTab?: boolean;
  isMapPinPlacementMode: boolean;
  isAutoGrouping?: boolean;
  onToggleMapPinPlacementMode: () => void;
  onSearchAutocomplete: (
    query: string,
    sessionToken: string
  ) => Promise<AutocompleteSuggestion[]>;
  onCreatePlaceFromSuggestion: (
    suggestion: AutocompleteSuggestion,
    addToCurrentDay: boolean
  ) => Promise<void>;
  onAddPlaceToDay: (placeId: number, targetDayNumber?: number) => Promise<void>;
  onRunAutoGroupDraft?: () => Promise<void>;
  onSelectOptionPlace: (place: Place) => void;
  deletedPlaces?: Place[];
  onSoftDeletePlace?: (place: Place) => Promise<void>;
  onRestoreDeletedPlace?: (place: Place) => Promise<void>;
}

/**
 * Рендерит вкладку «Пул опций» с экономным поиском Autocomplete и фильтрами категорий.
 */
export const OptionsPoolTab: React.FC<OptionsPoolTabProps> = ({
  dayNumber,
  allDayNumbers = [1],
  activeOptions,
  allPlaces,
  plannedPlaceIds,
  plannedDaysByPlaceId = {},
  selectedPlaceId = null,
  isActiveTab = true,
  isMapPinPlacementMode,
  isAutoGrouping = false,
  onToggleMapPinPlacementMode,
  onSearchAutocomplete,
  onCreatePlaceFromSuggestion,
  onAddPlaceToDay,
  onRunAutoGroupDraft,
  onSelectOptionPlace,
  deletedPlaces = [],
  onSoftDeletePlace,
  onRestoreDeletedPlace,
}) => {
  const sessionManagerRef = useRef(new AutocompleteSessionManager());
  const [searchQuery, setSearchQuery] = useState("");
  const [suggestions, setSuggestions] = useState<AutocompleteSuggestion[]>([]);
  const [isSearching, setIsSearching] = useState(false);
  const [selectedCategory, setSelectedCategory] = useState<
    PlaceCategoryCode | "all"
  >("all");
  const [hideAlreadyPlanned, setHideAlreadyPlanned] = useState(false);
  const [confirmDeletePlaceId, setConfirmDeletePlaceId] = useState<number | null>(
    null
  );
  const [busyPlaceId, setBusyPlaceId] = useState<number | null>(null);
  const [showDeletedPlaces, setShowDeletedPlaces] = useState(false);
  const optionCardRefs = useRef<Record<number, HTMLDivElement | null>>({});

  const handleQueryChange = async (nextVal: string) => {
    setSearchQuery(nextVal);
    const trimmed = nextVal.trim();
    if (trimmed.length < 2) {
      setSuggestions([]);
      return;
    }
    const token = sessionManagerRef.current.getOrCreateToken();
    setIsSearching(true);
    try {
      const items = await onSearchAutocomplete(trimmed, token);
      setSuggestions(items);
    } catch {
      setSuggestions([]);
    } finally {
      setIsSearching(false);
    }
  };

  const handlePickSuggestion = async (
    suggestion: AutocompleteSuggestion,
    addToDay: boolean
  ) => {
    // Схлопываем сессию ввода и сбрасываем session_token только при выборе подсказки
    sessionManagerRef.current.consumeAndReset();
    setSearchQuery("");
    setSuggestions([]);
    await onCreatePlaceFromSuggestion(suggestion, addToDay);
  };

  // Формируем единый пул всех доступных не удаленных мест (жилье, транспорт, кафе, достопримечательности)
  const mergedPoolMap = new Map<number, Place>();
  activeOptions.forEach((pl) => {
    if (!pl.is_deleted) mergedPoolMap.set(pl.id, pl);
  });
  allPlaces.forEach((pl) => {
    if (!pl.is_deleted && pl.status !== "skipped" && !mergedPoolMap.has(pl.id)) {
      mergedPoolMap.set(pl.id, pl);
    }
  });
  const poolSource = Array.from(mergedPoolMap.values());

  const resolveScheduledDays = (placeId: number): number[] => {
    const fromCtx =
      plannedDaysByPlaceId[String(placeId)] ||
      (plannedDaysByPlaceId as Record<number, number[]>)[placeId] ||
      [];
    if (fromCtx.length > 0) return fromCtx;
    if (plannedPlaceIds.has(placeId)) return [dayNumber];
    return [];
  };

  const filteredPool = poolSource.filter((pl) => {
    // Выбранная на карте точка ВСЕГДА гарантированно присутствует в списке «Пула опций»,
    // даже если сейчас включен фильтр «Скрыть уже в плане» или выбрана другая категория!
    if (selectedPlaceId !== null && pl.id === selectedPlaceId) {
      return true;
    }
    const scheduledDays = resolveScheduledDays(pl.id);
    if (hideAlreadyPlanned && scheduledDays.length > 0) return false;
    if (selectedCategory === "all") return true;
    const cats = extractPlaceCategories(pl);
    return cats.includes(selectedCategory);
  });

  // Автопрокрутка к выбранной на карте точке в «Пуле опций» (и в фоне, и при переключении вкладки)
  useEffect(() => {
    if (selectedPlaceId === null) return;
    const el = optionCardRefs.current[selectedPlaceId];
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [selectedPlaceId, isActiveTab, filteredPool.length]);

  return (
    <div data-testid="city-options-pool-tab" className="p-3 space-y-3">
      {/* Поиск Google Places Autocomplete с единым session_token + кнопка пина на карте */}
      <div className="space-y-2">
        <div className="flex items-center gap-1.5">
          <div className="relative flex-1">
            <Search className="w-3.5 h-3.5 text-muted-foreground absolute start-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              data-testid="city-autocomplete-input"
              value={searchQuery}
              onChange={(e) => handleQueryChange(e.target.value)}
              placeholder="Поиск места или адреса..."
              className="w-full bg-surface text-foreground border border-border rounded-xl ps-8 pe-7 py-2 text-xs font-medium"
            />
            {searchQuery && (
              <button
                type="button"
                aria-label="Очистить поиск"
                onClick={() => {
                  setSearchQuery("");
                  setSuggestions([]);
                }}
                className="absolute end-2 top-1/2 -translate-y-1/2 text-muted-foreground hover:text-foreground"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          <button
            type="button"
            data-testid="toggle-map-pin-mode-btn"
            onClick={onToggleMapPinPlacementMode}
            title="Поставить произвольную точку кликом на карте"
            className={`inline-flex items-center gap-1 px-2.5 py-2 rounded-xl text-xs font-semibold border transition-colors shrink-0 ${
              isMapPinPlacementMode
                ? "bg-accent text-accent-foreground border-border"
                : "bg-surface hover:bg-muted text-foreground border-border"
            }`}
          >
            <MapPin className="w-3.5 h-3.5 text-primary" />
            <span>На карте</span>
          </button>
        </div>

        {/* Выпадающий список подсказок Autocomplete */}
        {(isSearching || suggestions.length > 0) && (
          <div
            data-testid="city-autocomplete-dropdown"
            className="rounded-xl bg-card border border-border shadow-md divide-y divide-border overflow-hidden"
          >
            {isSearching && suggestions.length === 0 && (
              <div className="px-3 py-2 text-xs text-muted-foreground">
                Поиск подсказок...
              </div>
            )}
            {suggestions.map((sug) => (
              <div
                key={sug.google_place_id}
                data-testid={`autocomplete-item-${sug.google_place_id}`}
                className="px-3 py-2 flex items-center justify-between gap-2 hover:bg-surface text-xs"
              >
                <button
                  type="button"
                  data-testid={`pick-suggestion-pool-${sug.google_place_id}`}
                  onClick={() => handlePickSuggestion(sug, false)}
                  className="min-w-0 flex-1 text-start"
                >
                  <div className="font-semibold text-foreground truncate">
                    {sug.main_text}
                  </div>
                  {sug.secondary_text && (
                    <div className="text-[11px] text-muted-foreground truncate">
                      {sug.secondary_text}
                    </div>
                  )}
                </button>
                <button
                  type="button"
                  data-testid={`pick-suggestion-day-${sug.google_place_id}`}
                  onClick={() => handlePickSuggestion(sug, true)}
                  className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-accent text-accent-foreground font-semibold text-[11px] shrink-0"
                >
                  <Plus className="w-3 h-3" />
                  <span>В Д{dayNumber}</span>
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Кнопка локальной черновой автогруппировки по дням (0 платных запросов API) */}
      {onRunAutoGroupDraft && poolSource.length > 0 && (
        <button
          type="button"
          disabled={isAutoGrouping}
          data-testid="run-draft-auto-group-btn"
          onClick={onRunAutoGroupDraft}
          className="w-full flex items-center justify-between gap-2 px-3 py-2 rounded-xl bg-surface hover:bg-muted text-foreground border border-border text-xs font-semibold transition-colors"
        >
          <span className="inline-flex items-center gap-1.5 text-primary font-bold">
            {isAutoGrouping ? (
              <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
            ) : (
              <Wand2 className="w-3.5 h-3.5 shrink-0" />
            )}
            <span>Черновая автогруппировка по дням</span>
          </span>
          <span className="text-[10px] text-muted-foreground">
            Локально • 0 API
          </span>
        </button>
      )}

      {/* Чипсы фильтрации по категориям + переключатель «Скрыть уже в плане / Показать все» */}
      <div className="flex items-center justify-between gap-2">
        <button
          type="button"
          data-testid="toggle-hide-planned-options-btn"
          onClick={() => setHideAlreadyPlanned((v) => !v)}
          className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[11px] font-semibold border transition-colors ${
            hideAlreadyPlanned
              ? "bg-primary text-primary-foreground border-primary"
              : "bg-surface hover:bg-muted text-foreground border-border"
          }`}
        >
          {hideAlreadyPlanned ? (
            <>
              <Eye className="w-3 h-3" />
              <span>Показать все</span>
            </>
          ) : (
            <>
              <EyeOff className="w-3 h-3" />
              <span>Скрыть уже в плане</span>
            </>
          )}
        </button>
        <span className="text-[11px] text-muted-foreground">
          Доступно: {filteredPool.length}
        </span>
      </div>

      <div className="flex items-center gap-1.5 overflow-x-auto no-scrollbar pb-0.5">
        <button
          type="button"
          onClick={() => setSelectedCategory("all")}
          className={`px-2.5 py-1 rounded-full text-xs font-semibold border whitespace-nowrap ${
            selectedCategory === "all"
              ? "bg-accent text-accent-foreground border-border"
              : "bg-surface text-foreground border-border"
          }`}
        >
          Все ({poolSource.length})
        </button>
        {ALL_CITY_CATEGORY_CODES.map((cat) => {
          const meta = CITY_CATEGORIES_META[cat];
          const active = selectedCategory === cat;
          return (
            <button
              key={cat}
              type="button"
              data-testid={`pool-filter-${cat}`}
              onClick={() => setSelectedCategory(cat)}
              className={`inline-flex items-center gap-1 px-2.5 py-1 rounded-full text-xs font-semibold border whitespace-nowrap ${
                active
                  ? "bg-accent text-accent-foreground border-border"
                  : "bg-surface text-foreground border-border"
              }`}
            >
              <CategorySvgIcon category={cat} className="w-3 h-3" />
              <span>{meta.labelRu}</span>
            </button>
          );
        })}
      </div>

      {/* Карточки пула опций */}
      <div className="space-y-2">
        {filteredPool.length === 0 ? (
          <div className="p-4 rounded-xl bg-surface border border-border text-xs text-muted-foreground text-center">
            Нет доступных локаций по выбранному фильтру. Используйте поиск выше или импортируйте список Google Maps.
          </div>
        ) : (
          filteredPool.map((place) => {
            const cats = extractPlaceCategories(place);
            const scheduledDays = resolveScheduledDays(place.id);
            const isSelected =
              selectedPlaceId !== null && place.id === selectedPlaceId;
            return (
              <div
                key={place.id}
                ref={(node) => {
                  optionCardRefs.current[place.id] = node;
                }}
                data-testid={`option-card-${place.id}`}
                className={`p-3 rounded-xl border transition-colors space-y-2 ${
                  isSelected
                    ? "ring-2 ring-primary bg-primary/5 border-primary"
                    : "bg-card border-border"
                }`}
              >
                {/* Строка 1: Название места на полную ширину (многострочное, без truncate и без кнопок справа) */}
                <button
                  type="button"
                  data-testid={`option-select-title-${place.id}`}
                  onClick={() => onSelectOptionPlace(place)}
                  className="w-full block text-start space-y-1"
                >
                  <div
                    data-testid={`option-title-${place.id}`}
                    className="w-full text-xs font-semibold leading-snug break-words text-foreground hover:text-primary"
                  >
                    {place.name}
                  </div>
                  {place.user_notes && (
                    <p className="text-[11px] text-muted-foreground line-clamp-2 break-words">
                      {place.user_notes}
                    </p>
                  )}
                </button>

                {/* Строка 2: Бейджи категорий, «В плане: Д1...» и кнопки действий ниже заголовка */}
                <div className="flex flex-wrap items-center justify-between gap-2 pt-1 border-t border-border/60">
                  <div className="flex flex-wrap items-center gap-1 text-[11px] text-muted-foreground">
                    {scheduledDays.length > 0 && (
                      <span
                        data-testid={`planned-days-badge-${place.id}`}
                        className="inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-md bg-primary/15 text-primary border border-primary/30 text-[10px] font-bold whitespace-nowrap shrink-0"
                      >
                        <CalendarCheck className="w-2.5 h-2.5 shrink-0" />
                        <span>
                          В плане: {scheduledDays.map((d) => `Д${d}`).join(", ")}
                        </span>
                      </span>
                    )}
                    {cats.map((c) => (
                      <span
                        key={c}
                        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md bg-surface border border-border text-foreground whitespace-nowrap shrink-0"
                      >
                        <CategorySvgIcon category={c} className="w-3 h-3 shrink-0" />
                        <span>{CITY_CATEGORIES_META[c]?.labelRu || c}</span>
                      </span>
                    ))}
                    {place.planned_duration_min ? (
                      <span className="whitespace-nowrap shrink-0">
                        • {place.planned_duration_min} мин
                      </span>
                    ) : null}
                  </div>

                  <div className="flex flex-wrap items-center gap-1 ms-auto">
                    <button
                      type="button"
                      data-testid={`add-option-to-day-${place.id}`}
                      onClick={() => onAddPlaceToDay(place.id, dayNumber)}
                      className="inline-flex items-center gap-1 px-2.5 py-1 rounded-xl bg-surface hover:bg-accent hover:text-accent-foreground text-primary border border-border text-xs font-semibold transition-colors whitespace-nowrap shrink-0"
                    >
                      <Plus className="w-3.5 h-3.5 shrink-0" />
                      <span>В Д{dayNumber}</span>
                    </button>

                    {allDayNumbers.length > 1 && (
                      <select
                        aria-label={`Выбрать день для ${place.name}`}
                        data-testid={`add-option-select-day-${place.id}`}
                        value=""
                        onChange={(e) => {
                          const targetDay = Number(e.target.value);
                          if (targetDay) {
                            void onAddPlaceToDay(place.id, targetDay);
                          }
                        }}
                        className="bg-surface text-muted-foreground hover:text-foreground border border-border rounded-lg px-1.5 py-1 text-[10px] font-semibold whitespace-nowrap shrink-0"
                      >
                        <option value="">Другой день...</option>
                        {allDayNumbers.map((d) => (
                          <option key={d} value={d}>
                            + В День {d}
                          </option>
                        ))}
                      </select>
                    )}

                    {onSoftDeletePlace && (
                      <button
                        type="button"
                        disabled={busyPlaceId === place.id}
                        data-testid={`delete-option-place-${place.id}`}
                        title="Удалить место из Пула опций поездки"
                        aria-label={`Удалить ${place.name} из поездки`}
                        onClick={async () => {
                          if (
                            scheduledDays.length > 0 &&
                            confirmDeletePlaceId !== place.id
                          ) {
                            setConfirmDeletePlaceId(place.id);
                            return;
                          }
                          setBusyPlaceId(place.id);
                          try {
                            await onSoftDeletePlace(place);
                            setConfirmDeletePlaceId(null);
                          } finally {
                            setBusyPlaceId(null);
                          }
                        }}
                        className="p-1.5 rounded-xl bg-surface hover:bg-muted text-muted-foreground hover:text-red-500 border border-border transition-colors disabled:opacity-50 shrink-0"
                      >
                        {busyPlaceId === place.id ? (
                          <Loader2 className="w-3.5 h-3.5 animate-spin" />
                        ) : (
                          <Trash2 className="w-3.5 h-3.5" />
                        )}
                      </button>
                    )}
                  </div>
                </div>

                {confirmDeletePlaceId === place.id && onSoftDeletePlace && (
                  <div
                    data-testid={`confirm-delete-planned-option-${place.id}`}
                    className="w-full flex flex-wrap items-center justify-end gap-1.5 pt-1 text-[10px]"
                  >
                    <button
                      type="button"
                      disabled={busyPlaceId === place.id}
                      data-testid={`confirm-delete-option-yes-${place.id}`}
                      onClick={async () => {
                        setBusyPlaceId(place.id);
                        try {
                          await onSoftDeletePlace(place);
                          setConfirmDeletePlaceId(null);
                        } finally {
                          setBusyPlaceId(null);
                        }
                      }}
                      className="px-2 py-1 rounded-md bg-red-500 text-primary-foreground font-bold"
                    >
                      Убрать из {scheduledDays.map((d) => `Д${d}`).join(", ")} и удалить
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmDeletePlaceId(null)}
                      className="px-2 py-1 rounded-md bg-surface border border-border text-muted-foreground font-semibold"
                    >
                      Отмена
                    </button>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      {/* Ненавязчивый переключатель «Удаленные (N)» с возможностью восстановления */}
      {deletedPlaces.length > 0 && onRestoreDeletedPlace && (
        <div className="pt-2 border-t border-border space-y-2">
          <button
            type="button"
            data-testid="toggle-deleted-places-btn"
            onClick={() => setShowDeletedPlaces((v) => !v)}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground border border-border text-[11px] font-semibold transition-colors"
          >
            <Trash2 className="w-3 h-3" />
            <span>Удаленные ({deletedPlaces.length})</span>
          </button>

          {showDeletedPlaces && (
            <div
              data-testid="deleted-places-list"
              className="space-y-1.5"
            >
              {deletedPlaces.map((delPlace) => (
                <div
                  key={delPlace.id}
                  data-testid={`deleted-place-card-${delPlace.id}`}
                  className="px-2.5 py-2 rounded-xl bg-surface border border-border flex items-center justify-between gap-2 text-xs"
                >
                  <span className="text-muted-foreground line-through truncate">
                    {delPlace.name}
                  </span>
                  <button
                    type="button"
                    disabled={busyPlaceId === delPlace.id}
                    data-testid={`restore-place-btn-${delPlace.id}`}
                    onClick={async () => {
                      setBusyPlaceId(delPlace.id);
                      try {
                        await onRestoreDeletedPlace(delPlace);
                      } finally {
                        setBusyPlaceId(null);
                      }
                    }}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-card hover:bg-muted text-primary border border-border text-[11px] font-semibold shrink-0 disabled:opacity-50"
                  >
                    {busyPlaceId === delPlace.id ? (
                      <Loader2 className="w-3 h-3 animate-spin" />
                    ) : (
                      <RotateCcw className="w-3 h-3" />
                    )}
                    <span>Восстановить</span>
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
