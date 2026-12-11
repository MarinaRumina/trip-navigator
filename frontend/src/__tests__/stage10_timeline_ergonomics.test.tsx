/**
 * @module __tests__/stage10_timeline_ergonomics.test
 * Компонентные тесты Этапа 10:
 * - Отображение времени `17:30 – 18:15` у слотовой точки, отсутствие нулевых `09:42 – 09:42` у точек «Без часов»
 *   и рендер плашек подсказок/конфликтов на всю ширину карточки (`w-full`);
 * - Кнопка «Очистить день» в первой строке управления днем (`day-header-first-row`);
 * - Компактный однострочный `RouteLegCard` только с иконками транспорта (`18px` SVG без текста «Пешком / Транспорт / Такси»);
 * - Кнопка «Дублировать точку» (`order_index + 1`) и пункт `+ Копия в конец этого дня`;
 * - Мягкое удаление места из «Пула опций» (с подтверждением, если место уже в плане) и раздел «Удаленные (N) -> Восстановить».
 */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CityDayTimelineTab } from "../components/itinerary/CityDayTimelineTab";
import { OptionsPoolTab } from "../components/itinerary/OptionsPoolTab";
import { RouteLegCard } from "../components/itinerary/RouteLegCard";
import { Place } from "../types";
import { CityDayStop, CityRouteLeg } from "../types/cityMode";

function buildPlace(
  id: number,
  name: string,
  category = "sight",
  isDeleted = false
): Place {
  return {
    id,
    slug: `place-${id}`,
    name,
    lat: 40.845,
    lng: 14.252,
    day_number: 0,
    sort_order: id,
    layer_category: "attraction",
    categories: [{ category, is_primary: true }],
    status: "planned",
    visit_status: "unvisited",
    is_active_in_route: false,
    is_unplanned: false,
    is_deleted: isDeleted,
    skip_reason: null,
    postponed_from_day: null,
    postponed_to_day: null,
    open_time: null,
    close_time: null,
    requires_daylight: false,
    planned_duration_min: 60,
    external_links: [],
    arrived_at: null,
    departed_at: null,
    actual_duration_min: null,
    rating: null,
    user_review: null,
    photos: [],
    force_keep_despite_conflict: false,
    created_by: "Tester",
    updated_by: "Tester",
    updated_at: "2027-05-01T10:00:00Z",
  };
}

describe("Этап 10 — Тайминг слотов, однострочные переходы, дублирование и мягкое удаление опций", () => {
  it("показывает 17:30 – 18:15 у слота, скрывает 09:42 – 09:42 у точек Без часов, держит Очистить день в 1-й строке и выводит подсказку на w-full", () => {
    const p1 = buildPlace(1, "Morning Square");
    const p2 = buildPlace(2, "Chapel Museum");

    const stops: CityDayStop[] = [
      {
        id: 201,
        day_id: 3,
        place_id: 1,
        booking_id: null,
        title: "Morning Square",
        lat: 40.845,
        lng: 14.252,
        order_index: 0,
        stop_role: "visit",
        planned_duration_min: null,
        fixed_time_slot: null,
        // Даже если из старого кэша пришел нулевой интервал 09:42 – 09:42 при Без часов, UI не выводит его
        calculated_eta: "09:42",
        calculated_etd: "09:42",
        deadline_hint:
          "Выйти к «Chapel Museum» не позже 17:24 (~6 мин в пути к слоту 17:30)",
        local_weather: null,
        validation_warnings: [],
        suggested_fixes: [],
      },
      {
        id: 202,
        day_id: 3,
        place_id: 2,
        booking_id: null,
        title: "Chapel Museum",
        lat: 40.849,
        lng: 14.254,
        order_index: 1,
        stop_role: "visit",
        planned_duration_min: 45,
        fixed_time_slot: "17:30",
        calculated_eta: "17:30",
        calculated_etd: "18:15",
        local_weather: null,
        validation_warnings: [
          {
            code: "missed_last_entry",
            message: "Опоздание к фиксированному слоту билета (17:30)",
          },
        ],
        suggested_fixes: [],
      },
    ];

    const onDuplicateStop = vi.fn().mockResolvedValue(undefined);

    render(
      <CityDayTimelineTab
        dayNumber={3}
        allDayNumbers={[1, 2, 3]}
        dayStartTime="09:30"
        stops={stops}
        legs={[]}
        placesById={{ 1: p1, 2: p2 }}
        availableViaCandidates={[]}
        selectedPlaceId={null}
        onChangeDayStartTime={vi.fn()}
        onDuplicateStop={onDuplicateStop}
        onClearDayStops={vi.fn()}
        onSelectStopFromList={vi.fn()}
        onOpenPlaceDetail={vi.fn()}
        onReorderStops={vi.fn()}
        onUpdateStopMeta={vi.fn()}
        onDeleteStop={vi.fn()}
        onChangeLegMode={vi.fn()}
        onUpdateLegViaPoints={vi.fn()}
        onOpenLiveNavigation={vi.fn()}
        onApplySuggestedFix={vi.fn()}
      />
    );

    // 1. Кнопка «Очистить день» находится строго в первой строке управления днем рядом со временем старта
    const firstRow = screen.getByTestId("day-header-first-row");
    expect(firstRow).toContainElement(screen.getByTestId("clear-day-stops-btn"));
    expect(firstRow).toHaveClass("flex-nowrap");

    // 2. У точки «Без часов» НЕТ бессмысленного интервала 09:42 – 09:42, а у слота 17:30 (+45 мин) показано ровно 17:30 – 18:15
    expect(screen.queryByTestId("stop-visit-time-201")).toBeNull();
    expect(screen.getByTestId("stop-visit-time-202")).toHaveTextContent(
      "17:30 – 18:15"
    );

    // 3. Плашка подсказки выхода и блок конфликта занимают полную ширину карточки (w-full)
    expect(screen.getByTestId("stop-deadline-hint-201")).toHaveClass("w-full");
    expect(screen.getByTestId("stop-202-conflict-box")).toHaveClass("w-full");

    // 4. Дублирование точки сразу ниже (order_index + 1) и через меню «+ Копия в конец этого дня»
    fireEvent.click(screen.getByTestId("city-stop-duplicate-201"));
    expect(onDuplicateStop).toHaveBeenCalledWith(201, "after");

    fireEvent.change(screen.getByTestId("move-stop-day-select-201"), {
      target: { value: "__copy_end__" },
    });
    expect(onDuplicateStop).toHaveBeenCalledWith(201, "end");
  });

  it("рендерит компактную однострочную карточку перехода RouteLegCard только с SVG-иконками транспорта без текстовых подписей", () => {
    const leg: CityRouteLeg = {
      id: 55,
      day_id: 1,
      from_stop_id: 1,
      to_stop_id: 2,
      transport_mode: "walk",
      duration_min: 12,
      distance_m: 710,
      elevation_gain_m: 21,
      encoded_polyline: null,
      estimation_source: "draft_haversine",
      leg_warnings: [],
      via_points: [],
    };
    const onChangeMode = vi.fn().mockResolvedValue(undefined);
    const onCalcExact = vi.fn().mockResolvedValue(undefined);

    render(
      <RouteLegCard
        leg={leg}
        availableViaCandidates={[]}
        onChangeMode={onChangeMode}
        onUpdateViaPoints={vi.fn()}
        onOpenLiveNavigation={vi.fn()}
        onCalculateExactLeg={onCalcExact}
      />
    );

    const mainRow = screen.getByTestId("route-leg-main-row-55");
    expect(mainRow).toHaveClass("flex", "items-center", "justify-between");

    const walkBtn = screen.getByTestId("leg-55-mode-walk");
    const transitBtn = screen.getByTestId("leg-55-mode-transit");
    const taxiBtn = screen.getByTestId("leg-55-mode-taxi");

    // Только иконки с доступными aria-label и title, без текстовых подписей внутри кнопок
    expect(walkBtn).toHaveAttribute("aria-label", "Пешком");
    expect(transitBtn).toHaveAttribute("aria-label", "Общественный транспорт");
    expect(taxiBtn).toHaveAttribute("aria-label", "Такси / Авто");
    expect(walkBtn.textContent).toBe("");
    expect(transitBtn.textContent).toBe("");
    expect(taxiBtn.textContent).toBe("");

    expect(mainRow).toHaveTextContent("~12 мин • 0.71 км");
    expect(screen.getByTestId("leg-55-elevation")).toHaveTextContent("+21 м");
    expect(mainRow).toContainElement(
      screen.getByTestId("leg-55-calc-exact-btn")
    );
    expect(mainRow).toContainElement(screen.getByTestId("leg-55-nav-btn"));
  });

  it("мягко удаляет точку из Пула опций (с подтверждением для запланированных) и позволяет восстановить из Удаленные (N)", async () => {
    const plannedPlace = buildPlace(10, "Planned Museum");
    const freeOption = buildPlace(11, "Free Cafe");
    const deletedOption = buildPlace(12, "Removed Souvenir Shop", "shopping", true);

    const onSoftDelete = vi.fn().mockResolvedValue(undefined);
    const onRestore = vi.fn().mockResolvedValue(undefined);

    render(
      <OptionsPoolTab
        dayNumber={1}
        allDayNumbers={[1, 2]}
        activeOptions={[plannedPlace, freeOption]}
        allPlaces={[plannedPlace, freeOption]}
        plannedPlaceIds={new Set([10])}
        plannedDaysByPlaceId={{ "10": [1] }}
        isMapPinPlacementMode={false}
        onToggleMapPinPlacementMode={vi.fn()}
        onSearchAutocomplete={vi.fn().mockResolvedValue([])}
        onCreatePlaceFromSuggestion={vi.fn()}
        onAddPlaceToDay={vi.fn()}
        onSelectOptionPlace={vi.fn()}
        deletedPlaces={[deletedOption]}
        onSoftDeletePlace={onSoftDelete}
        onRestoreDeletedPlace={onRestore}
      />
    );

    // Незапланированная точка удаляется в 1 клик
    fireEvent.click(screen.getByTestId("delete-option-place-11"));
    await waitFor(() => expect(onSoftDelete).toHaveBeenCalledWith(freeOption));

    // Запланированная точка сначала запрашивает подтверждение удаления из дня
    fireEvent.click(screen.getByTestId("delete-option-place-10"));
    expect(
      screen.getByTestId("confirm-delete-planned-option-10")
    ).toBeInTheDocument();
    fireEvent.click(screen.getByTestId("confirm-delete-option-yes-10"));
    await waitFor(() =>
      expect(onSoftDelete).toHaveBeenCalledWith(plannedPlace)
    );

    // Переключатель «Удаленные (1)» раскрывает список и восстанавливает точку
    const toggleDeletedBtn = screen.getByTestId("toggle-deleted-places-btn");
    expect(toggleDeletedBtn).toHaveTextContent("Удаленные (1)");
    fireEvent.click(toggleDeletedBtn);
    expect(screen.getByTestId("deleted-place-card-12")).toHaveTextContent(
      "Removed Souvenir Shop"
    );
    fireEvent.click(screen.getByTestId("restore-place-btn-12"));
    await waitFor(() => expect(onRestore).toHaveBeenCalledWith(deletedOption));
  });
});
