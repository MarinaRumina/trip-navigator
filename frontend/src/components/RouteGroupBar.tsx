/**
 * Модуль UI-компонентов для группировки точек в непрерывные «Участки маршрута» (`RouteSegmentGroup`)
 * от начальной точки `#Start` до конечной точки `#End` (`RouteMultiSelectBar`, `RouteGroupHeader`, `PlaceGroupBadges`).
 * Поддерживает создание непрерывного участка в 2 клика (`#A → #B`) со всеми промежуточными точками
 * и общие стыковочные точки между соседними участками (`[#5 -> #10]` и `[#10 -> #12]`).
 */
import React, { useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronUp,
  FolderPlus,
  Layers,
  X,
} from "lucide-react";
import { Place, RouteSegmentGroup, RouteStopETA } from "../types";
import { computeRouteSegmentStats } from "../utils/navigationLinks";
import { NavigatorDropdownButton } from "./NavigatorLogo";

/** Палитра цветов групп участков в стиле Chrome Tab Groups. */
export const ROUTE_GROUP_COLORS = [
  "#3b82f6",
  "#10b981",
  "#f59e0b",
  "#8b5cf6",
  "#ec4899",
  "#06b6d4",
];

/**
 * Очищает название точки от технических префиксов (`1.2.`, `[ПАРК]`, `Трасса:`)
 * и скобочных дублей на словацком для компактного отображения в шапке участка и попапе выбора.
 *
 * @param rawName Исходное имя точки.
 * @returns Короткое читаемое имя точки.
 */
export function cleanPlaceTitle(rawName: string): string {
  let s = rawName.trim();
  // Убираем начальный номер вида "1.4а. " или "1.4 "
  s = s.replace(/^\d+\.\d+[a-zA-Zа-яА-ЯёЁ]?(?:\.\s*|\s+)/, "");
  // Убираем квадратные скобки категории вида "[ПАРК / ДВОР] "
  s = s.replace(/^\[[^\]]+\]\s*/, "");
  // Убираем хвост в скобках в конце строки, если перед ним остается осмысленный текст
  const withoutParens = s.replace(/\s*\([^)]*\)\s*$/, "").trim();
  if (withoutParens.length >= 3) {
    s = withoutParens;
  }
  return s.trim() || rawName.trim();
}

/**
 * Возвращает непрерывную цепочку активных точек участка от первой до последней точки группы
 * в порядке следования маршрута дня (без пропусков промежуточных точек).
 *
 * @param group Объект группы участка маршрута.
 * @param orderedDayPlaces Упорядоченный список точек дня.
 * @param previewPlaceId Опциональный ID точки в режиме What-If.
 * @returns Непрерывный массив объектов `Place` от `#Start` до `#End`.
 */
export function getContinuousGroupPlaces(
  group: RouteSegmentGroup,
  orderedDayPlaces: Place[],
  previewPlaceId: number | null = null
): Place[] {
  const idSet = new Set(group.place_ids);
  const matchingIndices: number[] = [];
  orderedDayPlaces.forEach((p, idx) => {
    if (idSet.has(p.id)) {
      matchingIndices.push(idx);
    }
  });
  if (matchingIndices.length === 0) return [];
  if (matchingIndices.length === 1) {
    return [orderedDayPlaces[matchingIndices[0]]];
  }
  const firstIdx = Math.min(...matchingIndices);
  const lastIdx = Math.max(...matchingIndices);
  return orderedDayPlaces.slice(firstIdx, lastIdx + 1).filter((p, idx) => {
    const absIdx = firstIdx + idx;
    if (absIdx === firstIdx || absIdx === lastIdx) return true;
    return (
      p.status !== "skipped" &&
      (Boolean(p.is_active_in_route) || p.id === previewPlaceId)
    );
  });
}

export interface RouteMultiSelectBarProps {
  selectedPlaces: Place[];
  routeStops: RouteStopETA[];
  dayGroups: RouteSegmentGroup[];
  onCreateGroup: (title: string, color: string, placeIds: number[]) => Promise<void>;
  onAddPlacesToGroup: (groupId: number, placeIds: number[]) => Promise<void>;
  onClearSelection: () => void;
}

/**
 * Компактная плавающая панель выбранного участка маршрута (при выборе >= 2 точек).
 * Выводит суммарное время и километраж участка (`3 т. • 1 ч 12 м • 64 км`),
 * кнопку `[В группу]` и переиспользуемое меню `[В навигатор]`.
 *
 * @param props Свойства `RouteMultiSelectBarProps`.
 * @returns JSX-элемент компактной панели выбранного участка.
 */
export const RouteMultiSelectBar: React.FC<RouteMultiSelectBarProps> = ({
  selectedPlaces,
  routeStops,
  dayGroups,
  onCreateGroup,
  onAddPlacesToGroup,
  onClearSelection,
}) => {
  const [isGroupMenuOpen, setIsGroupMenuOpen] = useState(false);
  const [groupTitle, setGroupTitle] = useState("");
  const [groupColor, setGroupColor] = useState(
    ROUTE_GROUP_COLORS[dayGroups.length % ROUTE_GROUP_COLORS.length]
  );

  if (selectedPlaces.length < 2) return null;

  const stats = computeRouteSegmentStats(selectedPlaces, routeStops);
  const defaultTitle = `Участок ${dayGroups.length + 1}`;

  const handleConfirmCreateGroup = async (e: React.FormEvent) => {
    e.preventDefault();
    const finalTitle = groupTitle.trim() || defaultTitle;
    await onCreateGroup(
      finalTitle,
      groupColor,
      selectedPlaces.map((p) => p.id)
    );
    setGroupTitle("");
    setIsGroupMenuOpen(false);
  };

  return (
    <div
      role="region"
      aria-label="Панель выбранного участка маршрута"
      className="sticky top-0 z-20 bg-surface border-2 border-primary rounded-xl p-2 shadow-md flex flex-col gap-1.5 text-xs"
    >
      <div className="flex flex-wrap items-center justify-between gap-1.5">
        <span className="font-bold text-foreground truncate">
          {stats.formattedSummary}
        </span>

        <div className="flex flex-wrap items-center gap-1 relative">
          <button
            type="button"
            onClick={() => setIsGroupMenuOpen((v) => !v)}
            className="inline-flex items-center gap-1 bg-card hover:bg-muted text-primary border border-border rounded-lg px-2 py-1 text-[11px] font-semibold"
          >
            <FolderPlus className="w-3 h-3 shrink-0" />
            <span>В группу</span>
          </button>

          <NavigatorDropdownButton
            places={selectedPlaces}
            label="В навигатор"
          />

          <button
            type="button"
            aria-label="Снять выделение точек"
            onClick={onClearSelection}
            className="p-1 rounded-lg bg-card hover:bg-muted text-muted-foreground hover:text-foreground border border-border"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {isGroupMenuOpen && (
        <form
          onSubmit={handleConfirmCreateGroup}
          className="border-t border-border pt-1.5 flex flex-col gap-1.5"
        >
          <div className="flex items-center gap-1.5">
            <input
              type="text"
              aria-label="Название группы участка"
              value={groupTitle}
              onChange={(e) => setGroupTitle(e.target.value)}
              placeholder={defaultTitle}
              className="flex-1 min-w-0 bg-card text-foreground border border-border rounded px-2 py-1 text-xs font-semibold"
              autoFocus
            />
            <div className="flex items-center gap-1 shrink-0">
              {ROUTE_GROUP_COLORS.map((hex) => (
                <button
                  key={hex}
                  type="button"
                  aria-label={`Цвет группы ${hex}`}
                  onClick={() => setGroupColor(hex)}
                  style={{ backgroundColor: hex }}
                  className={`w-4 h-4 rounded-full border ${
                    groupColor === hex
                      ? "ring-2 ring-primary border-foreground"
                      : "border-border"
                  }`}
                />
              ))}
            </div>
            <button
              type="submit"
              className="inline-flex items-center gap-1 bg-accent text-primary-foreground rounded px-2 py-1 font-semibold shrink-0"
            >
              <Check className="w-3 h-3" />
              <span>Создать</span>
            </button>
          </div>

          {dayGroups.length > 0 && (
            <div className="flex flex-wrap items-center gap-1">
              <span className="text-[11px] text-muted-foreground">
                Или в существующую:
              </span>
              {dayGroups.map((grp) => (
                <button
                  key={grp.id}
                  type="button"
                  onClick={async () => {
                    await onAddPlacesToGroup(
                      grp.id,
                      selectedPlaces.map((p) => p.id)
                    );
                    setIsGroupMenuOpen(false);
                  }}
                  className="inline-flex items-center gap-1 bg-card hover:bg-muted text-foreground border border-border rounded-full px-2 py-0.5 text-[11px] font-medium"
                >
                  <span
                    style={{ backgroundColor: grp.color }}
                    className="w-2 h-2 rounded-full shrink-0"
                  />
                  <span>{grp.title}</span>
                </button>
              ))}
            </div>
          )}
        </form>
      )}
    </div>
  );
};

export interface RouteGroupHeaderProps {
  group: RouteSegmentGroup;
  groupPlaces: Place[];
  routeStops: RouteStopETA[];
  stopOrderMap?: Map<number, number>;
  isSelected: boolean;
  onSelectGroup: (groupId: number) => void;
  onToggleCollapse: (group: RouteSegmentGroup) => Promise<void>;
  onDeleteGroup: (group: RouteSegmentGroup) => Promise<void>;
  onDropPlaceOnGroup?: (groupId: number) => Promise<void>;
}

/**
 * Шапка созданного непрерывного участка маршрута (`RouteSegmentGroup`) в списке дня.
 * Над начальной точкой участка рисует четкую плашку:
 * `Участок: #5 Будмерице → #10 Замок Бецков (N т. • X мин • Y км)`
 * с кнопками `[В навигатор ▾]` (передает всю цепочку точек от `#Start` до `#End`) и `[✕]` (удалить участок).
 *
 * @param props Свойства `RouteGroupHeaderProps`.
 * @returns JSX-элемент заголовка участка.
 */
export const RouteGroupHeader: React.FC<RouteGroupHeaderProps> = ({
  group,
  groupPlaces,
  routeStops,
  stopOrderMap,
  isSelected,
  onSelectGroup,
  onToggleCollapse,
  onDeleteGroup,
  onDropPlaceOnGroup,
}) => {
  const [isDragOver, setIsDragOver] = useState(false);
  const stats = computeRouteSegmentStats(groupPlaces, routeStops);

  const startPlace = groupPlaces[0];
  const endPlace = groupPlaces[groupPlaces.length - 1];
  const startNum = startPlace ? stopOrderMap?.get(startPlace.id) ?? 1 : 1;
  const endNum = endPlace
    ? stopOrderMap?.get(endPlace.id) ?? groupPlaces.length
    : groupPlaces.length;

  const rangeHeadline =
    startPlace && endPlace
      ? startPlace.id !== endPlace.id
        ? `Участок: #${startNum} ${cleanPlaceTitle(
            startPlace.name
          )} → #${endNum} ${cleanPlaceTitle(endPlace.name)}`
        : `Участок: #${startNum} ${cleanPlaceTitle(startPlace.name)}`
      : group.title;

  const hasCustomTitle =
    Boolean(group.title) &&
    !group.title.startsWith("Участок") &&
    group.title !== rangeHeadline;

  return (
    <div
      role="region"
      aria-label={`Группа маршрута ${rangeHeadline}`}
      onClick={() => onSelectGroup(group.id)}
      onDragOver={(e) => {
        e.preventDefault();
        setIsDragOver(true);
      }}
      onDragLeave={() => setIsDragOver(false)}
      onDrop={async (e) => {
        e.preventDefault();
        setIsDragOver(false);
        await onDropPlaceOnGroup?.(group.id);
      }}
      className={`rounded-xl border px-2.5 py-1.5 transition-all cursor-pointer flex flex-wrap items-center justify-between gap-1.5 text-xs ${
        isDragOver || isSelected
          ? "bg-surface border-primary ring-2 ring-primary"
          : "bg-surface border-border hover:bg-muted"
      }`}
    >
      <div className="flex flex-wrap items-center gap-1.5 min-w-0">
        <span
          style={{ backgroundColor: group.color }}
          className="w-3 h-3 rounded-full shrink-0"
        />
        <span className="font-bold text-foreground truncate" title={rangeHeadline}>
          {rangeHeadline}
        </span>
        {hasCustomTitle && (
          <span className="text-muted-foreground font-semibold truncate">
            {group.title}
          </span>
        )}
        <span className="text-muted-foreground font-medium shrink-0">
          ({stats.formattedSummary})
        </span>
      </div>

      <div
        className="flex items-center gap-1 shrink-0"
        onClick={(e) => e.stopPropagation()}
      >
        <NavigatorDropdownButton places={groupPlaces} label="В навигатор" />

        <button
          type="button"
          aria-label={
            group.is_collapsed
              ? `Развернуть группу ${group.title}`
              : `Свернуть группу ${group.title}`
          }
          title={group.is_collapsed ? "Развернуть участок" : "Свернуть участок"}
          onClick={() => onToggleCollapse(group)}
          className="p-1 rounded bg-card hover:bg-muted text-muted-foreground hover:text-foreground border border-border"
        >
          {group.is_collapsed ? (
            <ChevronDown className="w-3.5 h-3.5" />
          ) : (
            <ChevronUp className="w-3.5 h-3.5" />
          )}
        </button>

        <button
          type="button"
          aria-label={`Удалить участок ${group.title}`}
          title="Удалить участок (точки останутся в списке)"
          onClick={() => onDeleteGroup(group)}
          className="p-1 rounded bg-card hover:bg-muted text-muted-foreground hover:text-red-500 border border-border"
        >
          <X className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>
  );
};

export interface FollowingStopOption {
  place: Place;
  stopNumber: number;
}

export interface PlaceGroupBadgesProps {
  place: Place;
  stopOrderNumber?: number | null;
  followingActiveStops?: FollowingStopOption[];
  canStartNewSegment?: boolean;
  memberGroups: RouteSegmentGroup[];
  allDayGroups: RouteSegmentGroup[];
  onSelectGroup?: (groupId: number) => void;
  onCreateContinuousSegment?: (
    startPlace: Place,
    endPlace: Place
  ) => Promise<void>;
  onAddPlaceToGroup?: (groupId: number, placeId: number) => Promise<void>;
  onRemovePlaceFromGroup?: (groupId: number, placeId: number) => Promise<void>;
  onCreateGroupFromSinglePlace?: (place: Place) => Promise<void>;
}

/**
 * Отображает цветные бейджи участков, в которые входит точка, и кнопку `[В группу]`
 * для создания непрерывного участка `#Start → #End` в 2 клика.
 * Конечная точка существующего участка остается полностью доступной как начальная точка
 * для следующего участка (`#10 → #12`), тогда как внутри уже сгруппированного участка
 * лишние кнопки `[В группу]` не дублируются.
 *
 * @param props Свойства `PlaceGroupBadgesProps`.
 * @returns JSX-элемент бейджей участка и попапа выбора конечной точки.
 */
export const PlaceGroupBadges: React.FC<PlaceGroupBadgesProps> = ({
  place,
  stopOrderNumber = null,
  followingActiveStops = [],
  canStartNewSegment,
  memberGroups,
  onSelectGroup,
  onCreateContinuousSegment,
}) => {
  const [menuOpen, setMenuOpen] = useState(false);
  const [popoverCoords, setPopoverCoords] = useState<{
    top: number;
    left: number;
  } | null>(null);
  const triggerBtnRef = useRef<HTMLButtonElement | null>(null);

  const allowStartSegment =
    canStartNewSegment !== undefined
      ? canStartNewSegment
      : Boolean(
          stopOrderNumber != null &&
            followingActiveStops.length > 0 &&
            onCreateContinuousSegment
        );

  if (memberGroups.length === 0 && !allowStartSegment) {
    return null;
  }

  const handleToggleGroupMenu = () => {
    setMenuOpen((prev) => {
      const next = !prev;
      if (next && triggerBtnRef.current) {
        const rect = triggerBtnRef.current.getBoundingClientRect();
        if (rect.width > 0 || rect.height > 0) {
          const vw = window.innerWidth || 1024;
          const vh = window.innerHeight || 768;
          const left = Math.max(8, Math.min(rect.left, vw - 268));
          const top = Math.max(8, Math.min(rect.bottom + 4, vh - 252));
          setPopoverCoords({ top, left });
        } else {
          setPopoverCoords(null);
        }
      }
      return next;
    });
  };

  return (
    <div
      className="inline-flex flex-wrap items-center gap-1 relative"
      onClick={(e) => e.stopPropagation()}
    >
      {memberGroups.map((grp) => (
        <span
          key={grp.id}
          onClick={() => onSelectGroup?.(grp.id)}
          title={`Точка входит в участок «${grp.title}» (нажмите для подсветки всего участка)`}
          className="inline-flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-full px-1.5 py-0.5 text-[10px] font-semibold cursor-pointer"
        >
          <span
            style={{ backgroundColor: grp.color }}
            className="w-2 h-2 rounded-full shrink-0"
          />
          <span className="truncate max-w-[140px]">{grp.title}</span>
        </span>
      ))}

      {allowStartSegment && onCreateContinuousSegment && (
        <div className="relative inline-block">
          <button
            ref={triggerBtnRef}
            type="button"
            data-testid={`place-group-btn-${place.id}`}
            aria-label={`Добавить ${place.name} в группу`}
            title={`Создать непрерывный участок маршрута от #${stopOrderNumber}`}
            onClick={handleToggleGroupMenu}
            className="inline-flex items-center gap-0.5 bg-surface hover:bg-muted text-muted-foreground hover:text-primary border border-border rounded px-1.5 py-0.5 text-[10px] font-semibold"
          >
            <Layers className="w-2.5 h-2.5 shrink-0" />
            <span className="hidden sm:inline">В группу</span>
          </button>

          {menuOpen && (
            <div
              role="menu"
              data-testid={`place-group-popover-${place.id}`}
              aria-label={`Выберите конечную точку участка (от #${stopOrderNumber})`}
              style={
                popoverCoords
                  ? { top: popoverCoords.top, left: popoverCoords.left }
                  : undefined
              }
              className={`${
                popoverCoords ? "fixed" : "absolute top-full mt-1 start-0"
              } z-[900] w-64 max-h-60 overflow-y-auto bg-card border border-border rounded-xl shadow-2xl p-2 flex flex-col gap-1 text-[11px]`}
            >
              <div className="flex items-center justify-between gap-1 pb-1 border-b border-border text-muted-foreground font-semibold">
                <span>
                  Выберите конечную точку участка (от #{stopOrderNumber}):
                </span>
                <button
                  type="button"
                  aria-label="Закрыть выбор участка"
                  onClick={() => setMenuOpen(false)}
                  className="p-0.5 rounded hover:bg-muted text-muted-foreground hover:text-foreground"
                >
                  <X className="w-3 h-3" />
                </button>
              </div>
              {followingActiveStops.map((item) => (
                <button
                  key={item.place.id}
                  type="button"
                  role="menuitem"
                  title={`Создать непрерывный участок #${stopOrderNumber} → #${item.stopNumber} ${item.place.name}`}
                  onClick={async () => {
                    setMenuOpen(false);
                    await onCreateContinuousSegment(place, item.place);
                  }}
                  className="flex items-center gap-1.5 w-full px-2 py-1 rounded hover:bg-muted text-foreground font-medium text-start"
                >
                  <span className="inline-flex items-center justify-center rounded bg-surface text-primary border border-border px-1 py-0.2 text-[10px] font-extrabold shrink-0">
                    #{item.stopNumber}
                  </span>
                  <span className="truncate">
                    {cleanPlaceTitle(item.place.name)}
                  </span>
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
