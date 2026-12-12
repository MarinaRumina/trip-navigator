/**
 * Компонентные тесты Fine-tuning Этапа 7 во фронтенде:
 * 1. Обязательный экран входа `AuthGateOverlay` (блокировка повторной отправки, спиннер сессии, ошибка доступа);
 * 2. Иконки броней по `booking_type` (`flight` -> Plane, `train` -> TrainFront, `ferry` -> Ship, `accommodation` -> BedDouble, `event_ticket` -> Ticket) и кнопка «Склеить дубли»;
 * 3. Свободный график дня (`dayStartTime = null`), обратный дедлайн `Выйти не позже HH:MM, чтобы успеть к слоту ...` и многократное использование одного места в дне;
 * 4. Бейджи `В плане: Д1, Д3` и переключатель «Скрыть уже в плане / Показать все» в `OptionsPoolTab`;
 * 5. 100% непрозрачные чипсы слоев (`bg-card` / `bg-primary text-primary-foreground`, без `/80` или `/95`) и лаконичные подписи (`Багаж`, `Опции`, `Закрытые`, `Еда`, `Кофе`, `Досуг`, `Импорт`).
 */
import React from "react";
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AuthGateOverlay } from "../components/auth/AuthGateOverlay";
import { MorningBriefingModal } from "../components/MorningBriefingModal";
import { CityDayTimelineTab } from "../components/itinerary/CityDayTimelineTab";
import { CityDayTopBar } from "../components/itinerary/CityDayTopBar";
import { OptionsPoolTab } from "../components/itinerary/OptionsPoolTab";
import { TripImportsAndMembersModal } from "../components/itinerary/TripImportsAndMembersModal";
import { CityLayerChipsBar } from "../components/map/CityLayerChipsBar";
import { Place } from "../types";
import { BookingItem, CityDayStop } from "../types/cityMode";
import { DEFAULT_ENABLED_CITY_LAYERS } from "../utils/cityLayerFilters";

vi.mock("../services/ticketsAndImportsApi", async () => {
  const actual = await vi.importActual<
    typeof import("../services/ticketsAndImportsApi")
  >("../services/ticketsAndImportsApi");
  return {
    ...actual,
    fetchTripMembersList: vi.fn().mockResolvedValue([]),
    deduplicateTripBookings: vi.fn().mockResolvedValue({
      merged_duplicates_count: 2,
      synced_places_count: 2,
      items: [],
      conflicts: [],
    }),
  };
});

function makePlace(id: number, name: string, category = "sight"): Place {
  return {
    id,
    slug: `place-${id}`,
    name,
    lat: 41.387,
    lng: 2.168,
    day_number: null,
    sort_order: 1,
    layer_category: "attraction",
    categories: [{ category: category as never, is_primary: true }],
    status: "planned",
    visit_status: "unvisited",
    is_active_in_route: false,
    is_unplanned: false,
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
    created_by: "Planner",
    updated_by: "Planner",
    updated_at: "2027-05-01T10:00:00Z",
  };
}

describe("Этап 7 Fine-tuning UI", () => {
  it("рендерит обязательный экран входа AuthGateOverlay с проверкой сессии и кнопкой входа через Google", () => {
    const onSignIn = vi.fn();
    const { rerender } = render(
      <AuthGateOverlay isCheckingSession={true} onGoogleSignIn={onSignIn} />
    );
    expect(screen.getByTestId("auth-gate-overlay")).toBeInTheDocument();
    const card = screen.getByTestId("auth-gate-card");
    expect(card.className).toContain("bg-white");
    expect(card.className).toContain("dark:bg-slate-900");
    expect(card.className).toContain("border-slate-200");
    expect(card.className).toContain("dark:border-slate-800");

    const title = screen.getByRole("heading", { name: "TripPilot" });
    expect(title.className).toContain("text-slate-900");
    expect(title.className).toContain("dark:text-slate-50");

    const subtitle = screen.getByTestId("auth-gate-subtitle");
    expect(subtitle.className).toContain("text-slate-600");
    expect(subtitle.className).toContain("dark:text-slate-300");
    expect(subtitle.className).toContain("font-normal");

    const sessionNote = screen.getByTestId("auth-gate-session-note");
    expect(sessionNote.className).toContain("text-slate-500");
    expect(sessionNote.className).toContain("dark:text-slate-400");

    expect(screen.getByTestId("auth-gate-checking")).toHaveTextContent(
      "Проверяем сохраненную сессию..."
    );

    rerender(
      <AuthGateOverlay
        isCheckingSession={false}
        authError="Доступ запрещен: email не в списке ALLOWED_EMAILS"
        onGoogleSignIn={onSignIn}
      />
    );
    expect(screen.getByTestId("auth-gate-error")).toHaveTextContent(
      "ALLOWED_EMAILS"
    );
    const btn = screen.getByTestId("auth-gate-google-btn");
    expect(btn).toHaveTextContent("Войти через Google");
    fireEvent.click(btn);
    expect(onSignIn).toHaveBeenCalledTimes(1);
  });

  it("отображает в MorningBriefingModal для City Mode v2 реальные day_stops со Свободным графиком или честную подпись об отсутствии точек", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            day_number: 2,
            date_str: "2026-12-15",
            trip_date_str: "2026-12-15",
            date_mode: "trip_date",
            day_start_time: null,
            total_planned_stops: 0,
            sunset_time: "16:35",
            total_drive_min: 0,
            total_distance_km: 0,
            weather: {
              day_number: 2,
              date_str: "2026-12-15",
              trip_date_str: "2026-12-15",
              date_mode: "trip_date",
              sunset_time: "16:35",
              min_temp_c: 12,
              max_temp_c: 16,
              max_precip_prob_pct: 10,
              max_precip_mm: 0,
              dominant_condition: "clear",
              morning_temp_c: 13,
              afternoon_temp_c: 16,
              evening_temp_c: 12,
              elevation_delta_note: "Температура в течение дня: от +12°C до +16°C",
              stops: [],
            },
            warnings: [],
            share_text: "В план этого дня еще не добавлены точки.",
            whatsapp_url: "https://wa.me/?text=test",
            telegram_url: "https://t.me/share/url?url=test",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        )
      );

    render(
      <MorningBriefingModal
        tripSlug="coastal-city-2026"
        dayPlan={{
          day_number: 2,
          date: "2026-12-15",
          title: "День 2",
          region: "Coastal City",
          start_time: null,
        }}
        places={[makePlace(101, "Museo Civico")]}
        isOpen={true}
        onClose={vi.fn()}
      />
    );

    const emptyNote = await screen.findByTestId("empty-upcoming-stops-note");
    expect(emptyNote).toHaveTextContent("В план этого дня еще не добавлены точки.");
    expect(emptyNote).not.toHaveTextContent("Все активные точки этого дня уже посещены.");
    expect(screen.getByTestId("morning-briefing-modal")).toHaveTextContent("Свободный график");
    expect(screen.getByTestId("morning-briefing-modal")).toHaveTextContent("16:35");

    fetchSpy.mockRestore();
  });

  it("отображает профильные SVG-иконки по типу брони (flight, train, ferry, accommodation, event_ticket) и кнопку склейки дублей", () => {
    const bookings: BookingItem[] = [
      {
        id: 1,
        booking_type: "flight",
        status: "confirmed",
        source: "gcal",
        title: "Flight XY 402",
        confirmation_code: "ZX9911",
        provider_name: "Airline",
        address: null,
        lat: null,
        lng: null,
        start_datetime: "2027-06-10T10:15",
        end_datetime: null,
        price_amount: null,
        price_currency: null,
        attachment_path: null,
        notes: null,
      },
      {
        id: 2,
        booking_type: "train",
        status: "confirmed",
        source: "gmail",
        title: "Express Train 9510",
        confirmation_code: "TR11",
        provider_name: null,
        address: null,
        lat: null,
        lng: null,
        start_datetime: "2027-06-11T09:00",
        end_datetime: null,
        price_amount: null,
        price_currency: null,
        attachment_path: null,
        notes: null,
      },
      {
        id: 3,
        booking_type: "ferry",
        status: "confirmed",
        source: "gmail",
        title: "Island Ferry",
        confirmation_code: null,
        provider_name: null,
        address: null,
        lat: null,
        lng: null,
        start_datetime: "2027-06-12T11:00",
        end_datetime: null,
        price_amount: null,
        price_currency: null,
        attachment_path: null,
        notes: null,
      },
      {
        id: 4,
        booking_type: "accommodation",
        status: "confirmed",
        source: "gmail",
        title: "Harbor Suites",
        confirmation_code: "HB77",
        provider_name: null,
        address: null,
        lat: null,
        lng: null,
        start_datetime: "2027-06-10T15:00",
        end_datetime: "2027-06-13T11:00",
        price_amount: null,
        price_currency: null,
        attachment_path: null,
        notes: null,
      },
      {
        id: 5,
        booking_type: "event_ticket",
        status: "confirmed",
        source: "gmail",
        title: "Modern Art Pavilion Ticket",
        confirmation_code: "TKT55",
        provider_name: null,
        address: null,
        lat: null,
        lng: null,
        start_datetime: "2027-06-11T14:30",
        end_datetime: null,
        price_amount: 28,
        price_currency: "EUR",
        attachment_path: "tickets/t1.pdf",
        notes: null,
      },
    ];

    const { container } = render(
      <TripImportsAndMembersModal
        isOpen={true}
        tripSlug="harbor-2027"
        mapProvider="google"
        bookings={bookings}
        bookingConflicts={[]}
        onClose={vi.fn()}
        onChangeMapProvider={vi.fn()}
        onDataSynced={vi.fn()}
        onNotify={vi.fn()}
      />
    );

    expect(container.querySelector('[data-icon-type="flight"]')).not.toBeNull();
    expect(container.querySelector('[data-icon-type="train"]')).not.toBeNull();
    expect(container.querySelector('[data-icon-type="ferry"]')).not.toBeNull();
    expect(
      container.querySelector('[data-icon-type="accommodation"]')
    ).not.toBeNull();
    expect(container.querySelector('[data-icon-type="ticket"]')).not.toBeNull();
    expect(screen.getByTestId("deduplicate-bookings-btn")).toHaveTextContent(
      "Склеить дубли"
    );
  });

  it("рендерит свободный график дня, обратный дедлайн до жесткого слота и повторное использование жилья в одном дне", () => {
    const apt = makePlace(10, "Base Apartment", "accommodation");
    const walkSpot = makePlace(11, "Old Quarter Walk", "sight");
    const museum = makePlace(12, "National Gallery", "sight");

    const stops: CityDayStop[] = [
      {
        id: 101,
        day_id: 1,
        place_id: 10,
        booking_id: null,
        title: "Base Apartment",
        lat: 41.387,
        lng: 2.168,
        order_index: 1,
        stop_role: "visit",
        planned_duration_min: null,
        fixed_time_slot: null,
        calculated_eta: null,
        calculated_etd: null,
        latest_exit_time: "11:20",
        deadline_hint: "Выйти не позже 11:20, чтобы успеть к слоту 12:00",
        local_weather: null,
        validation_warnings: [],
        suggested_fixes: [],
      },
      {
        id: 102,
        day_id: 1,
        place_id: 11,
        booking_id: null,
        title: "Old Quarter Walk",
        lat: 41.39,
        lng: 2.17,
        order_index: 2,
        stop_role: "visit",
        planned_duration_min: null,
        fixed_time_slot: null,
        calculated_eta: null,
        calculated_etd: null,
        latest_exit_time: "11:45",
        deadline_hint: "Выйти не позже 11:45, чтобы успеть к слоту 12:00",
        local_weather: null,
        validation_warnings: [],
        suggested_fixes: [],
      },
      {
        id: 103,
        day_id: 1,
        place_id: 12,
        booking_id: null,
        title: "National Gallery",
        lat: 41.395,
        lng: 2.175,
        order_index: 3,
        stop_role: "visit",
        planned_duration_min: 60,
        fixed_time_slot: "12:00",
        calculated_eta: "12:00",
        calculated_etd: "13:00",
        local_weather: null,
        validation_warnings: [],
        suggested_fixes: [],
      },
      {
        id: 104,
        day_id: 1,
        place_id: 10,
        booking_id: null,
        title: "Base Apartment",
        lat: 41.387,
        lng: 2.168,
        order_index: 4,
        stop_role: "visit",
        planned_duration_min: null,
        fixed_time_slot: null,
        calculated_eta: null,
        calculated_etd: null,
        flexible_window_hint: "после 13:18",
        local_weather: null,
        validation_warnings: [],
        suggested_fixes: [],
      },
    ];

    render(
      <CityDayTimelineTab
        dayNumber={1}
        dayStartTime={null}
        transportBounds={{
          earliest_start_time: "09:40",
          earliest_start_label: "Прилет рейса в 08:30 (доступно с 09:40)",
          departure_deadline_time: "18:00",
          departure_deadline_label: "Выезд в аэропорт не позже 18:00",
        }}
        stops={stops}
        legs={[]}
        placesById={{ 10: apt, 11: walkSpot, 12: museum }}
        availableViaCandidates={[]}
        selectedPlaceId={null}
        onChangeDayStartTime={vi.fn()}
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

    expect(
      screen.getByTestId("flexible-day-schedule-badge")
    ).toHaveTextContent("Свободный график");
    expect(screen.getByTestId("day-arrival-bound-banner")).toHaveTextContent(
      "09:40"
    );
    expect(
      screen.getByTestId("day-departure-deadline-banner")
    ).toHaveTextContent("18:00");
    expect(screen.getByTestId("stop-deadline-hint-101")).toHaveTextContent(
      "Выйти не позже 11:20, чтобы успеть к слоту 12:00"
    );
    expect(screen.getByTestId("stop-flexible-window-104")).toHaveTextContent(
      "после 13:18"
    );
    // Оба вхождения одного и того же жилья рендерятся с уникальными stop.id (101 и 104)
    expect(screen.getByTestId("city-stop-card-101")).toBeInTheDocument();
    expect(screen.getByTestId("city-stop-card-104")).toBeInTheDocument();
  });

  it("сохраняет запланированные места в Пуле опций с бейджем В плане: Д1, Д3 и фильтрует их по кнопке Скрыть уже в плане", () => {
    const p1 = makePlace(21, "Central Cathedral", "sight");
    const p2 = makePlace(22, "Artisan Cafe", "food_snack");

    render(
      <OptionsPoolTab
        dayNumber={1}
        allDayNumbers={[1, 2, 3]}
        activeOptions={[p1, p2]}
        allPlaces={[p1, p2]}
        plannedPlaceIds={new Set([21])}
        plannedDaysByPlaceId={{ "21": [1, 3] }}
        isMapPinPlacementMode={false}
        onToggleMapPinPlacementMode={vi.fn()}
        onSearchAutocomplete={vi.fn().mockResolvedValue([])}
        onCreatePlaceFromSuggestion={vi.fn()}
        onAddPlaceToDay={vi.fn()}
        onSelectOptionPlace={vi.fn()}
      />
    );

    // По умолчанию запланированная точка остается в списке и доступна для повторного добавления!
    expect(screen.getByTestId("option-card-21")).toBeInTheDocument();
    expect(screen.getByTestId("planned-days-badge-21")).toHaveTextContent(
      "В плане: Д1, Д3"
    );

    // Клик по переключателю «Скрыть уже в плане» скрывает точку 21, оставляя свободную 22
    fireEvent.click(screen.getByTestId("toggle-hide-planned-options-btn"));
    expect(screen.queryByTestId("option-card-21")).toBeNull();
    expect(screen.getByTestId("option-card-22")).toBeInTheDocument();
  });

  it("использует 100% непрозрачные семантические токены чипсов слоев и лаконичные подписи кнопок", () => {
    render(
      <>
        <CityDayTopBar
          days={[
            {
              id: 1,
              day_number: 1,
              trip_date: "2027-06-11",
              title: null,
              day_start_time: null,
              start_booking_id: 1,
              end_booking_id: 2,
              is_accommodation_change_day: true,
              stops_count: 3,
            },
          ]}
          activeDayNumber={1}
          onSelectDay={vi.fn()}
          weatherAndDaylight={null}
          bookings={[
            {
              id: 1,
              booking_type: "accommodation",
              status: "confirmed",
              source: "gmail",
              title: "Harbor Hotel",
              confirmation_code: "HB1",
              provider_name: null,
              address: "Harbor 1",
              lat: 41.38,
              lng: 2.17,
              start_datetime: "2027-06-10T15:00",
              end_datetime: "2027-06-12T11:00",
              price_amount: null,
              price_currency: null,
              attachment_path: null,
              notes: null,
            },
          ]}
          isWalkMode={false}
          onToggleWalkMode={vi.fn()}
          onOpenImportsAndMembers={vi.fn()}
        />
        <CityLayerChipsBar
          enabledLayers={DEFAULT_ENABLED_CITY_LAYERS}
          onToggleLayer={vi.fn()}
          mapProvider="leaflet"
          hasGoogleMapsKey={false}
          onChangeMapProvider={vi.fn()}
          onFitEntireDay={vi.fn()}
        />
      </>
    );

    expect(DEFAULT_ENABLED_CITY_LAYERS.luggage).toBe(false);
    // В Этапе 12 дублирующая кнопка отеля удалена из CityDayTopBar (перенесена в HeaderBar перед «Где машина?»)
    expect(screen.queryByTestId("day-active-hotel-btn")).toBeNull();
    expect(screen.getByTestId("open-city-imports-modal-btn")).toHaveTextContent(
      "Импорт"
    );

    const activePlanChip = screen.getByTestId("city-layer-chip-plan");
    const inactiveMutedChip = screen.getByTestId("city-layer-chip-muted");
    expect(activePlanChip.className).toContain("bg-primary");
    expect(activePlanChip.className).toContain("text-primary-foreground");
    expect(activePlanChip.className).not.toContain("/80");
    expect(activePlanChip.className).not.toContain("/95");

    expect(inactiveMutedChip.className).toContain("bg-card");
    expect(inactiveMutedChip.className).not.toContain("bg-card/");
    expect(inactiveMutedChip).toHaveTextContent("Закрытые");
    expect(
      screen.getByTestId("city-layer-chip-active_options")
    ).toHaveTextContent("Опции");
    expect(screen.getByTestId("city-layer-chip-food_meal")).toHaveTextContent(
      "Еда"
    );
    expect(screen.getByTestId("city-layer-chip-food_snack")).toHaveTextContent(
      "Кофе"
    );
    expect(
      screen.getByTestId("city-layer-chip-entertainment")
    ).toHaveTextContent("Досуг");
  });
});
