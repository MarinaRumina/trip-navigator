/**
 * Модуль UI-компонентов для группировки точек в «Участки маршрута» (`RouteSegmentGroup`)
 * и компактной панели мульти-выбора (`RouteMultiSelectBar`, `RouteGroupHeader`, `PlaceGroupBadges`).
 * Поддерживает общие граничные (стыковочные) точки между смежными группами (`[A -> B -> C]` и `[C -> D -> E]`).
 */
import React, { useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronUp,
  FolderPlus,
  Layers,
  Trash2,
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
 * кнопку `[В группу]` и переиспользуемое меню `[В навигатор ▾]`.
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
            label="В навигатор ▾"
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
  isSelected: boolean;
  onSelectGroup: (groupId: number) => void;
  onToggleCollapse: (group: RouteSegmentGroup) => Promise<void>;
  onDeleteGroup: (group: RouteSegmentGroup) => Promise<void>;
  onDropPlaceOnGroup?: (groupId: number) => Promise<void>;
}

/**
 * Шапка созданной группы участков маршрута (`RouteSegmentGroup`) в списке дня.
 * При клике ярко подсвечивает весь маршрут группы на карте, выводит суммарное время
 * и километраж (`3 т. • 1 ч 12 м • 64 км`) и позволяет отправить весь участок в навигатор.
 *
 * @param props Свойства `RouteGroupHeaderProps`.
 * @returns JSX-элемент заголовка группы.
 */
export const RouteGroupHeader: React.FC<RouteGroupHeaderProps> = ({
  group,
  groupPlaces,
  routeStops,
  isSelected,
  onSelectGroup,
  onToggleCollapse,
  onDeleteGroup,
  onDropPlaceOnGroup,
}) => {
  const [isDragOver, setIsDragOver] = useState(false);
  const stats = computeRouteSegmentStats(groupPlaces, routeStops);

  return (
    <div
      role="region"
      aria-label={`Группа маршрута ${group.title}`}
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
      <div className="flex items-center gap-1.5 min-w-0">
        <span
          style={{ backgroundColor: group.color }}
          className="w-3 h-3 rounded-full shrink-0"
        />
        <span className="font-bold text-foreground truncate">{group.title}</span>
        <span className="text-muted-foreground font-medium shrink-0">
          ({stats.formattedSummary})
        </span>
      </div>

      <div
        className="flex items-center gap-1 shrink-0"
        onClick={(e) => e.stopPropagation()}
      >
        <NavigatorDropdownButton places={groupPlaces} label="В навигатор ▾" />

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
          aria-label={`Разгруппировать ${group.title}`}
          title="Разгруппировать участок (точки останутся в списке)"
          onClick={() => onDeleteGroup(group)}
          className="p-1 rounded bg-card hover:bg-muted text-muted-foreground hover:text-red-500 border border-border"
        >
          <Trash2 className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>
  );
};

export interface PlaceGroupBadgesProps {
  place: Place;
  memberGroups: RouteSegmentGroup[];
  allDayGroups: RouteSegmentGroup[];
  onSelectGroup?: (groupId: number) => void;
  onAddPlaceToGroup?: (groupId: number, placeId: number) => Promise<void>;
  onRemovePlaceFromGroup?: (groupId: number, placeId: number) => Promise<void>;
  onCreateGroupFromSinglePlace?: (place: Place) => Promise<void>;
}

/**
 * Отображает цветные бейджи всех групп, в которые входит точка (включая смежные группы
 * на общих граничных точках), и компактное меню `[В группу]` внутри карточки `DayStopCard`.
 *
 * @param props Свойства `PlaceGroupBadgesProps`.
 * @returns JSX-элемент бейджей членства в группах.
 */
export const PlaceGroupBadges: React.FC<PlaceGroupBadgesProps> = ({
  place,
  memberGroups,
  allDayGroups,
  onSelectGroup,
  onAddPlaceToGroup,
  onRemovePlaceFromGroup,
  onCreateGroupFromSinglePlace,
}) => {
  const [menuOpen, setMenuOpen] = useState(false);
  const availableGroups = allDayGroups.filter(
    (g) => !g.place_ids.includes(place.id)
  );

  return (
    <div
      className="inline-flex flex-wrap items-center gap-1 relative"
      onClick={(e) => e.stopPropagation()}
    >
      {memberGroups.map((grp) => (
        <span
          key={grp.id}
          onClick={() => onSelectGroup?.(grp.id)}
          title={`Точка входит в группу «${grp.title}» (нажмите для подсветки всего участка)`}
          className="inline-flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-full px-1.5 py-0.5 text-[10px] font-semibold cursor-pointer"
        >
          <span
            style={{ backgroundColor: grp.color }}
            className="w-2 h-2 rounded-full shrink-0"
          />
          <span className="truncate max-w-[110px]">{grp.title}</span>
          {onRemovePlaceFromGroup && (
            <button
              type="button"
              aria-label={`Убрать ${place.name} из группы ${grp.title}`}
              onClick={(e) => {
                e.stopPropagation();
                onRemovePlaceFromGroup(grp.id, place.id);
              }}
              className="text-muted-foreground hover:text-red-500 ms-0.5"
            >
              <X className="w-2.5 h-2.5" />
            </button>
          )}
        </span>
      ))}

      {(onAddPlaceToGroup || onCreateGroupFromSinglePlace) && (
        <div className="relative inline-block">
          <button
            type="button"
            aria-label={`Добавить ${place.name} в группу`}
            onClick={() => setMenuOpen((v) => !v)}
            className="inline-flex items-center gap-0.5 bg-surface hover:bg-muted text-muted-foreground hover:text-primary border border-border rounded px-1.5 py-0.5 text-[10px] font-semibold"
          >
            <Layers className="w-2.5 h-2.5 shrink-0" />
            <span>В группу</span>
          </button>

          {menuOpen && (
            <div
              role="menu"
              aria-label="Меню добавления в группу"
              className="absolute top-full mt-1 start-0 z-30 w-44 bg-card border border-border rounded-xl shadow-lg p-1.5 flex flex-col gap-1 text-[11px]"
            >
              {availableGroups.map((grp) => (
                <button
                  key={grp.id}
                  type="button"
                  role="menuitem"
                  onClick={async () => {
                    await onAddPlaceToGroup?.(grp.id, place.id);
                    setMenuOpen(false);
                  }}
                  className="flex items-center gap-1.5 w-full px-2 py-1 rounded hover:bg-muted text-foreground font-medium text-start"
                >
                  <span
                    style={{ backgroundColor: grp.color }}
                    className="w-2.5 h-2.5 rounded-full shrink-0"
                  />
                  <span className="truncate">{grp.title}</span>
                </button>
              ))}
              {onCreateGroupFromSinglePlace && (
                <button
                  type="button"
                  role="menuitem"
                  onClick={async () => {
                    await onCreateGroupFromSinglePlace(place);
                    setMenuOpen(false);
                  }}
                  className="flex items-center gap-1.5 w-full px-2 py-1 rounded hover:bg-muted text-primary font-semibold text-start"
                >
                  <FolderPlus className="w-3 h-3 shrink-0" />
                  <span>+ Новая группа</span>
                </button>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};
