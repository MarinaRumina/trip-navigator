/**
 * Карточка одной точки маршрута `DayStopCard` в дневном таймлайне `DayTimelineSheet`.
 * Реализует:
 * - Строго трехстрочную верстку карточки:
 *   - Ряд 1: Ручка перетаскивания (GripVertical) + Чекбокс `[x]` + Название точки в одну строку (`truncate`) + иконка переименования + иконка удаления.
 *   - Ряд 2: Кнопка `[Гид / Детали]` + кнопки навигаторов `[Waze]`, `[Maps]`, `[Mapy]` с SVG-логотипами + бейдж `[Альтернатива]`.
 *   - Ряд 3: Время `ETA — ETD` + кнопки `[-15] (X мин осмотр) [+15]` + плашка `+X мин (Y км)`.
 * - Клик в любом свободном месте карточки (по названию, фону, строке времени) выбирает точку, подсвечивает в списке и приближает на карте.
 * - Поддержку перетаскивания (Drag-and-Drop) для изменения порядка точек дня.
 */
import React, { useEffect, useRef, useState } from "react";
import {
  BookOpen,
  Car,
  Check,
  Footprints,
  GitFork,
  GripVertical,
  Mountain,
  Pencil,
  Trash2,
  TrendingDown,
  TrendingUp,
  X,
} from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import {
  LayerCategory,
  Place,
  PlaceLayer,
  RouteSegmentGroup,
  RouteStopETA,
  StopWeatherForecast,
  TransportMode,
} from "../types";
import { NavCoord } from "../utils/navigationLinks";
import { ConflictDecisionCard } from "./ConflictDecisionCard";
import { NavigatorLinksRow } from "./NavigatorLogo";
import {
  PlaceLayerSelector,
  PlaceRatingPriceBadges,
  TransportModeToggle,
} from "./PlaceLayerSelector";
import { FollowingStopOption, PlaceGroupBadges } from "./RouteGroupBar";
import { WeatherBadge } from "./WeatherBadge";

export interface DayStopCardProps {
  place: Place;
  activeDay: number;
  stopOrderNumber?: number | null;
  followingActiveStops?: FollowingStopOption[];
  canStartNewSegment?: boolean;
  etaInfo?: RouteStopETA;
  weatherInfo?: StopWeatherForecast | null;
  previewPlaceId: number | null;
  isHighlighted: boolean;
  isLegSelected: boolean;
  isSelectedInMulti?: boolean;
  isMultiSelectMode?: boolean;
  memberGroups?: RouteSegmentGroup[];
  allDayGroups?: RouteSegmentGroup[];
  alternativeLabel?: string | null;
  layers?: PlaceLayer[];
  precedingWaypoints?: NavCoord[];
  linkedParkingPlace?: Place | null;
  originCoord?: NavCoord | null;
  onSwitchAlternative?: (place: Place) => Promise<void>;
  onChangeDuration?: (place: Place, newDurationMin: number) => Promise<void>;
  onChangeLayer?: (place: Place, newLayerSlug: LayerCategory) => Promise<void>;
  onCreateCustomLayer?: (payload: {
    title_ru: string;
    default_duration_min: number;
    default_transport_mode: TransportMode;
  }) => Promise<PlaceLayer | void>;
  onChangeTransportMode?: (
    place: Place,
    nextMode: TransportMode
  ) => Promise<void>;
  onTogglePlaceActive: (place: Place, active: boolean) => Promise<void>;
  onForceKeepPlace: (place: Place) => Promise<void>;
  onSkipPlace: (place: Place, reason: string) => Promise<void>;
  onPostponePlace: (place: Place, targetDay: number) => Promise<void>;
  onRenamePlace?: (place: Place, newName: string) => Promise<void>;
  onDeletePlace?: (place: Place) => Promise<void>;
  onOpenPlaceModal: (place: Place) => void;
  onFocusPlace: (place: Place) => void;
  onSelectLeg: (stopPlaceId: number) => void;
  onCardSelectClick?: (
    place: Place,
    modifiers: { ctrlKey: boolean; metaKey: boolean; shiftKey: boolean }
  ) => void;
  onCardLongPress?: (place: Place) => void;
  onSelectGroup?: (groupId: number) => void;
  onCreateContinuousSegment?: (
    startPlace: Place,
    endPlace: Place
  ) => Promise<void>;
  onAddPlaceToGroup?: (groupId: number, placeId: number) => Promise<void>;
  onRemovePlaceFromGroup?: (groupId: number, placeId: number) => Promise<void>;
  onCreateGroupFromSinglePlace?: (place: Place) => Promise<void>;
  isDragOver?: boolean;
  onDragStartCard?: (placeId: number) => void;
  onDragOverCard?: (e: React.DragEvent, placeId: number) => void;
  onDropOnCard?: (placeId: number) => void;
  onDragEndCard?: () => void;
  cardRef?: (el: HTMLDivElement | null) => void;
  t: TranslationDictionary;
}

/**
 * Отображает карточку остановки дневного маршрута в 3 этажа с синхронизацией с картой и Drag-and-Drop.
 *
 * @param props Свойства `DayStopCardProps`.
 * @returns JSX-элемент карточки остановки.
 */
export const DayStopCard: React.FC<DayStopCardProps> = ({
  place,
  activeDay,
  stopOrderNumber,
  followingActiveStops = [],
  canStartNewSegment,
  etaInfo,
  weatherInfo,
  previewPlaceId,
  isHighlighted,
  isLegSelected,
  isSelectedInMulti = false,
  isMultiSelectMode = false,
  memberGroups = [],
  allDayGroups = [],
  alternativeLabel,
  layers,
  precedingWaypoints,
  linkedParkingPlace,
  originCoord,
  onSwitchAlternative,
  onChangeDuration,
  onChangeLayer,
  onCreateCustomLayer,
  onChangeTransportMode,
  onTogglePlaceActive,
  onForceKeepPlace,
  onSkipPlace,
  onPostponePlace,
  onRenamePlace,
  onDeletePlace,
  onOpenPlaceModal,
  onFocusPlace,
  onSelectLeg,
  onCardSelectClick,
  onCardLongPress,
  onSelectGroup,
  onCreateContinuousSegment,
  onAddPlaceToGroup,
  onRemovePlaceFromGroup,
  onCreateGroupFromSinglePlace,
  isDragOver = false,
  onDragStartCard,
  onDragOverCard,
  onDropOnCard,
  onDragEndCard,
  cardRef,
  t,
}) => {
  const [editingDuration, setEditingDuration] = useState(false);
  const [durationDraft, setDurationDraft] = useState(
    String(place.planned_duration_min ?? 60)
  );
  const [isRenaming, setIsRenaming] = useState(false);
  const [nameDraft, setNameDraft] = useState(place.name);
  const longPressTimerRef = useRef<number | null>(null);
  const longPressTriggeredRef = useRef(false);
  const longPressStartCoordsRef = useRef<{ x: number; y: number } | null>(null);

  const clearLongPressTimer = () => {
    if (longPressTimerRef.current !== null) {
      window.clearTimeout(longPressTimerRef.current);
      longPressTimerRef.current = null;
    }
    longPressStartCoordsRef.current = null;
  };

  const isInteractiveOrDragHandle = (target: EventTarget | null): boolean => {
    if (!(target instanceof Element)) return false;
    return Boolean(
      target.closest(
        '[data-drag-handle="true"], button, input, select, textarea, a, label, [role="button"]'
      )
    );
  };

  const startLongPressTimer = (x: number, y: number) => {
    clearLongPressTimer();
    longPressTriggeredRef.current = false;
    longPressStartCoordsRef.current = { x, y };
    longPressTimerRef.current = window.setTimeout(() => {
      longPressTriggeredRef.current = true;
      longPressTimerRef.current = null;
      onCardLongPress?.(place);
    }, 400);
  };

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    // Для мыши вообще не запускаем Long Press (на десктопе есть Ctrl/Cmd+клик, Shift+клик и кнопка [Выбор])
    if (e.pointerType === "mouse") {
      clearLongPressTimer();
      return;
    }
    if (isInteractiveOrDragHandle(e.target)) {
      clearLongPressTimer();
      return;
    }
    startLongPressTimer(e.clientX, e.clientY);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (longPressTimerRef.current === null) return;
    const start = longPressStartCoordsRef.current;
    if (!start || Math.hypot(e.clientX - start.x, e.clientY - start.y) > 5) {
      clearLongPressTimer();
    }
  };

  const handleTouchStart = (e: React.TouchEvent<HTMLDivElement>) => {
    if (isInteractiveOrDragHandle(e.target)) {
      clearLongPressTimer();
      return;
    }
    if (longPressTimerRef.current !== null) return;
    const t0 = e.touches?.[0];
    startLongPressTimer(t0?.clientX ?? 0, t0?.clientY ?? 0);
  };

  const handleTouchMove = (e: React.TouchEvent<HTMLDivElement>) => {
    if (longPressTimerRef.current === null) return;
    const t0 = e.touches?.[0];
    const start = longPressStartCoordsRef.current;
    if (
      !t0 ||
      !start ||
      Math.hypot(t0.clientX - start.x, t0.clientY - start.y) > 5
    ) {
      clearLongPressTimer();
    }
  };

  useEffect(() => {
    setNameDraft(place.name);
  }, [place.name]);

  const isPostponedAway =
    place.postponed_from_day === activeDay && place.day_number !== activeDay;
  const currentDuration = place.planned_duration_min ?? 60;
  const isCurrentlyChecked = Boolean(
    place.is_active_in_route || place.id === previewPlaceId
  );
  const effectiveTransportMode: TransportMode =
    etaInfo?.transport_mode ||
    place.transport_mode ||
    (place.layer_category === "waypoint" ? "pass_through" : "driving");

  const handleStepDuration = (delta: number) => {
    const nextVal = Math.max(0, currentDuration + delta);
    onChangeDuration?.(place, nextVal);
  };

  const handleCommitDraft = () => {
    setEditingDuration(false);
    const parsed = parseInt(durationDraft, 10);
    if (!Number.isNaN(parsed) && parsed >= 0 && parsed !== currentDuration) {
      onChangeDuration?.(place, parsed);
    } else {
      setDurationDraft(String(currentDuration));
    }
  };

  const handleCommitRename = async () => {
    const trimmed = nameDraft.trim();
    setIsRenaming(false);
    if (trimmed && trimmed !== place.name) {
      await onRenamePlace?.(place, trimmed);
    } else {
      setNameDraft(place.name);
    }
  };

  return (
    <div
      ref={cardRef}
      data-place-id={place.id}
      draggable={!isRenaming && !editingDuration}
      onDragStart={() => {
        clearLongPressTimer();
        onDragStartCard?.(place.id);
      }}
      onDragOver={(e) => onDragOverCard?.(e, place.id)}
      onDrop={(e) => {
        e.preventDefault();
        onDropOnCard?.(place.id);
      }}
      onDragEnd={() => {
        clearLongPressTimer();
        onDragEndCard?.();
      }}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={clearLongPressTimer}
      onPointerCancel={clearLongPressTimer}
      onPointerLeave={clearLongPressTimer}
      onTouchStart={handleTouchStart}
      onTouchMove={handleTouchMove}
      onTouchEnd={clearLongPressTimer}
      onTouchCancel={clearLongPressTimer}
      onClick={(e) => {
        if (longPressTriggeredRef.current) {
          longPressTriggeredRef.current = false;
          return;
        }
        if (e.ctrlKey || e.metaKey || e.shiftKey || isMultiSelectMode) {
          onCardSelectClick?.(place, {
            ctrlKey: e.ctrlKey,
            metaKey: e.metaKey,
            shiftKey: e.shiftKey,
          });
          return;
        }
        onFocusPlace(place);
      }}
      className={`rounded-xl border p-2.5 transition-all cursor-pointer flex flex-col gap-1.5 ${
        isDragOver
          ? "border-primary border-dashed ring-2 ring-primary bg-surface"
          : isSelectedInMulti || isHighlighted
          ? "border-primary ring-2 ring-primary bg-surface"
          : "border-border"
      } ${
        isPostponedAway || place.status === "skipped"
          ? "bg-surface opacity-55"
          : isSelectedInMulti || isHighlighted
          ? "bg-surface"
          : "bg-card"
      }`}
    >
      {/* РЯД 1 (На всю ширину): Ручка перетаскивания + Чекбокс [x] + Название точки в 1 строку + переименование + удаление */}
      <div className="flex items-center gap-1.5 w-full min-w-0">
        <span
          data-drag-handle="true"
          aria-label={`Перетащить ${place.name}`}
          title="Перетащите карточку для изменения порядка"
          className="cursor-grab active:cursor-grabbing text-muted-foreground hover:text-foreground select-none shrink-0"
        >
          <GripVertical className="w-3.5 h-3.5" />
        </span>

        {!isPostponedAway && place.status !== "skipped" && (
          <input
            type="checkbox"
            aria-label={`Включить ${place.name} в маршрут`}
            checked={isCurrentlyChecked}
            onClick={(e) => e.stopPropagation()}
            onChange={() => onTogglePlaceActive(place, !isCurrentlyChecked)}
            className="h-4 w-4 rounded border-border shrink-0"
          />
        )}

        {stopOrderNumber != null && (
          <span
            data-testid={`stop-order-badge-${stopOrderNumber}`}
            title={`Порядковый номер в маршруте дня: #${stopOrderNumber}`}
            className={`inline-flex items-center justify-center rounded-md px-1.5 py-0.5 text-[11px] font-extrabold shrink-0 transition-colors ${
              isSelectedInMulti || isHighlighted || isLegSelected
                ? "bg-accent text-primary-foreground ring-2 ring-primary/40 shadow-sm"
                : "bg-surface text-primary border border-border"
            }`}
          >
            #{stopOrderNumber}
          </span>
        )}

        {isRenaming ? (
          <div
            className="flex items-center gap-1 flex-1 min-w-0"
            onClick={(e) => e.stopPropagation()}
          >
            <input
              type="text"
              aria-label="Новое название точки"
              value={nameDraft}
              onChange={(e) => setNameDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                  handleCommitRename();
                } else if (e.key === "Escape") {
                  setIsRenaming(false);
                  setNameDraft(place.name);
                }
              }}
              className="flex-1 min-w-0 bg-surface text-foreground border border-primary rounded px-2 py-0.5 text-xs font-semibold"
              autoFocus
            />
            <button
              type="button"
              aria-label="Сохранить новое название"
              onClick={handleCommitRename}
              className="p-1 rounded bg-accent text-primary-foreground shrink-0"
            >
              <Check className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              aria-label="Отменить переименование"
              onClick={() => {
                setIsRenaming(false);
                setNameDraft(place.name);
              }}
              className="p-1 rounded bg-surface text-muted-foreground border border-border shrink-0"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>
        ) : (
          <span
            title={place.name}
            className="flex-1 min-w-0 truncate font-semibold text-sm text-foreground hover:text-primary text-start"
          >
            {place.name}
          </span>
        )}

        {!isRenaming && (
          <div
            className="flex items-center gap-0.5 shrink-0"
            onClick={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              aria-label={`Переименовать ${place.name}`}
              title="Быстрое переименование точки"
              onClick={() => {
                setNameDraft(place.name);
                setIsRenaming(true);
              }}
              className="p-1 rounded hover:bg-muted text-muted-foreground hover:text-primary"
            >
              <Pencil className="w-3.5 h-3.5" />
            </button>
            <button
              type="button"
              aria-label={`Удалить ${place.name}`}
              title="Удалить точку из маршрута"
              onClick={() => onDeletePlace?.(place)}
              className="p-1 rounded hover:bg-muted text-muted-foreground hover:text-red-500"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          </div>
        )}
      </div>

      {/* РЯД 2 (Под названием): Кнопка [Гид / Детали] + селектор Слоя + режим движения + рейтинг/цены + навигаторы */}
      <div className="flex flex-wrap items-center gap-1.5">
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation();
            onOpenPlaceModal(place);
          }}
          aria-label={`Гид и детали ${place.name}`}
          title="Гид и детали точки"
          className="inline-flex items-center gap-1 bg-surface hover:bg-muted text-primary border border-border rounded px-2 py-0.5 text-[11px] font-semibold"
        >
          <BookOpen className="w-3 h-3 shrink-0" />
          <span className="hidden sm:inline">Гид / Детали</span>
        </button>

        {onChangeLayer && (
          <PlaceLayerSelector
            value={place.layer_category}
            layers={layers}
            onChangeLayer={(slug) => onChangeLayer(place, slug)}
            onCreateCustomLayer={onCreateCustomLayer}
            compact
          />
        )}

        {onChangeTransportMode && (
          <TransportModeToggle
            mode={effectiveTransportMode}
            onChangeMode={(nextMode) => onChangeTransportMode(place, nextMode)}
          />
        )}

        <PlaceRatingPriceBadges
          rating={place.rating}
          reviewsCount={place.reviews_count}
          priceLevel={place.price_level}
          hasWc={place.has_wc}
          hasCoffee={place.has_coffee}
        />

        <div onClick={(e) => e.stopPropagation()}>
          <NavigatorLinksRow
            lat={place.lat}
            lng={place.lng}
            waypoints={precedingWaypoints}
            transportMode={effectiveTransportMode}
            origin={originCoord}
            parkingCoords={
              linkedParkingPlace
                ? { lat: linkedParkingPlace.lat, lng: linkedParkingPlace.lng }
                : null
            }
          />
        </div>

        <PlaceGroupBadges
          place={place}
          stopOrderNumber={stopOrderNumber}
          followingActiveStops={followingActiveStops}
          canStartNewSegment={canStartNewSegment}
          memberGroups={memberGroups}
          allDayGroups={allDayGroups}
          onSelectGroup={onSelectGroup}
          onCreateContinuousSegment={onCreateContinuousSegment}
          onAddPlaceToGroup={onAddPlaceToGroup}
          onRemovePlaceFromGroup={onRemovePlaceFromGroup}
          onCreateGroupFromSinglePlace={onCreateGroupFromSinglePlace}
        />

        {alternativeLabel && (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              if (isCurrentlyChecked || !onSwitchAlternative) {
                onTogglePlaceActive(place, !isCurrentlyChecked);
              } else {
                onSwitchAlternative(place);
              }
            }}
            title="Нажмите, чтобы переключить вариант или включить/отключить точку"
            className={`inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full font-semibold border transition-colors ${
              isCurrentlyChecked
                ? "bg-accent text-primary-foreground border-primary"
                : "bg-surface hover:bg-muted text-primary border-border"
            }`}
          >
            <GitFork className="w-3 h-3 shrink-0" />
            <span>{alternativeLabel}</span>
          </button>
        )}

        {isPostponedAway && (
          <span className="inline-block bg-muted text-muted-foreground text-[11px] px-2 py-0.5 rounded-full">
            Перенесено на День {place.day_number}
          </span>
        )}
      </div>

      {/* РЯД 3 (Тайминг и перегон): Время ETA — ETD + Погода + [-15] (X мин осмотр) [+15] + плашка +X мин (Y км) + рельеф */}
      <div className="text-xs text-muted-foreground flex flex-wrap items-center gap-2">
        {etaInfo && (
          <span className="font-semibold text-foreground">
            {etaInfo.eta} — {etaInfo.etd}
          </span>
        )}

        <WeatherBadge weather={weatherInfo} />

        <div
          onClick={(e) => e.stopPropagation()}
          className="inline-flex items-center gap-1 bg-surface border border-border rounded-md px-1.5 py-0.5"
        >
          <button
            type="button"
            aria-label={`Уменьшить время осмотра ${place.name} на 15 минут`}
            onClick={() => handleStepDuration(-15)}
            className="text-muted-foreground hover:text-foreground font-bold px-1"
          >
            −15
          </button>
          {editingDuration ? (
            <input
              type="number"
              min={0}
              max={600}
              step={5}
              value={durationDraft}
              onChange={(e) => setDurationDraft(e.target.value)}
              onBlur={handleCommitDraft}
              onKeyDown={(e) => {
                if (e.key === "Enter") handleCommitDraft();
              }}
              className="w-12 bg-card text-foreground text-center border border-border rounded px-1 py-0 text-xs font-semibold"
              autoFocus
            />
          ) : (
            <button
              type="button"
              onClick={() => {
                setDurationDraft(String(currentDuration));
                setEditingDuration(true);
              }}
              title="Нажмите, чтобы ввести точное время осмотра в минутах"
              className="font-medium text-foreground hover:text-primary px-0.5"
            >
              ({currentDuration} мин осмотр)
            </button>
          )}
          <button
            type="button"
            aria-label={`Увеличить время осмотра ${place.name} на 15 минут`}
            onClick={() => handleStepDuration(15)}
            className="text-muted-foreground hover:text-foreground font-bold px-1"
          >
            +15
          </button>
        </div>

        {etaInfo &&
          (etaInfo.drive_from_prev_min > 0 ||
            etaInfo.distance_from_prev_km > 0 ||
            Boolean(etaInfo.prev_place_id)) && (
          <button
            type="button"
            onClick={(e) => {
              e.stopPropagation();
              onSelectLeg(place.id);
            }}
            title={
              etaInfo.prev_place_name
                ? `Показать переход от «${etaInfo.prev_place_name}»`
                : "Показать участок маршрута на карте"
            }
            className={`inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-semibold border transition-colors ${
              isLegSelected
                ? "bg-accent text-primary-foreground border-primary"
                : effectiveTransportMode === "walking"
                ? "text-emerald-900 dark:text-emerald-200 bg-emerald-100/90 dark:bg-emerald-950/60 border-emerald-300 dark:border-emerald-700 hover:bg-emerald-200/80 dark:hover:bg-emerald-900/70"
                : "bg-surface hover:bg-muted text-primary border-border"
            }`}
          >
            {effectiveTransportMode === "walking" ? (
              <Footprints className="w-3 h-3 shrink-0" />
            ) : (
              <Car className="w-3 h-3 shrink-0" />
            )}
            <span>
              {effectiveTransportMode === "walking" ? "Пешком " : ""}+
              {etaInfo.drive_from_prev_min} мин (
              {etaInfo.distance_from_prev_km} км)
            </span>
          </button>
        )}

        {etaInfo?.slope_warning && (
          <span
            title="Перепад высот на пешем участке (учтено в тайминге)"
            className="inline-flex items-center gap-1 text-amber-900 dark:text-amber-200 bg-amber-100/90 dark:bg-amber-950/60 border border-amber-300 dark:border-amber-700 rounded-md px-1.5 py-0.5 text-[11px] font-semibold"
          >
            {(etaInfo.elevation_gain_m ?? 0) < 0 ? (
              <TrendingDown className="w-3 h-3 shrink-0" />
            ) : (
              <TrendingUp className="w-3 h-3 shrink-0" />
            )}
            <Mountain className="w-3 h-3 shrink-0" />
            <span>{etaInfo.slope_warning.replace(/^[↗↘]\s*/, "")}</span>
          </span>
        )}

        {etaInfo?.return_to_car_warning && (
          <span
            title="Обязательный пеший возврат к припаркованной машине перед следующим переездом"
            className="inline-flex items-center gap-1 text-emerald-900 dark:text-emerald-200 bg-emerald-100/90 dark:bg-emerald-950/60 border border-emerald-300 dark:border-emerald-700 rounded-md px-1.5 py-0.5 text-[11px] font-semibold"
          >
            <Footprints className="w-3 h-3 shrink-0" />
            <span>{etaInfo.return_to_car_warning}</span>
          </span>
        )}
      </div>

      {etaInfo?.has_conflict && (
        <div onClick={(e) => e.stopPropagation()}>
          <ConflictDecisionCard
            place={place}
            etaInfo={etaInfo}
            activeDay={activeDay}
            onForceKeep={onForceKeepPlace}
            onSkip={onSkipPlace}
            onPostpone={onPostponePlace}
            t={t}
          />
        </div>
      )}
    </div>
  );
};
