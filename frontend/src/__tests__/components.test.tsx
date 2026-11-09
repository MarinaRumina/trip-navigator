/**
 * @module __tests__/components.test
 * Интеграционные и модульные тесты ключевых UI-компонентов фронтенда TripPilot
 * (`HeaderBar`, `UnplannedStopsBar`, `DayTimelineSheet`, `PlaceCardModal`, `GeminiChatDrawer`, `StatsExportModal`).
 */
import React from "react";
import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AiEnrichProgressModal } from "../components/AiEnrichProgressModal";
import { AiToastBanner } from "../components/AiToastBanner";
import {
  DayTimelineSheet,
  getNextSheetSnapOnTap,
  resolveSheetSnapFromDrag,
} from "../components/DayTimelineSheet";
import { GeminiChatDrawer } from "../components/GeminiChatDrawer";
import { HeaderBar } from "../components/HeaderBar";
import { HorizontalDragScroll } from "../components/HorizontalDragScroll";
import { MapFloatingControls } from "../components/MapFloatingControls";
import { MapPreviewOverlay } from "../components/MapPreviewOverlay";
import {
  MapToolbar,
  computeDayDateIso,
  formatDayButtonLabel,
  isDayArchived,
  partitionTripDays,
  resolveTripDaysList,
} from "../components/MapToolbar";
import { MarkdownRenderer } from "../components/MarkdownRenderer";
import {
  MorningBriefingModal,
  buildClientFallbackBriefingText,
  compactTextForTelegramShare,
  filterVisitedPlacesFromShareText,
  getTodayIso,
  isPlaceVisited,
  sanitizeChatIdInput,
} from "../components/MorningBriefingModal";
import { ParkingModal } from "../components/ParkingModal";
import { PlaceCardModal } from "../components/PlaceCardModal";
import {
  DEFAULT_PLACE_LAYERS,
  TransportModeToggle,
} from "../components/PlaceLayerSelector";
import { StatsExportModal } from "../components/StatsExportModal";
import { TelegramSettingsModal } from "../components/TelegramSettingsModal";
import { UnplannedStopsBar } from "../components/UnplannedStopsBar";
import { formatAiProgressStage } from "../hooks/useAiTasks";
import { TRANSLATIONS } from "../i18n/translations";
import { Place } from "../types";

vi.mock("../api", () => ({
  fetchPlaceGuide: vi.fn().mockResolvedValue({
    place_id: 1,
    slug: "bojnice",
    markdown_content: "# Бойницкий замок\nЛегенда о замке",
  }),
  savePlaceGuide: vi.fn().mockResolvedValue({
    markdown_content: "# Обновленный гид",
  }),
  generateAiPlaceGuide: vi.fn().mockResolvedValue({
    markdown_content: "# Сгенерировано Gemini\nНовый рассказ",
    model_used: "groq: qwen/qwen3.8-27b",
  }),
  fetchExpenseCategories: vi
    .fn()
    .mockResolvedValue(["Еда", "Билеты", "Парковка"]),
  fetchExpenses: vi.fn().mockResolvedValue({
    items: [
      {
        id: 10,
        place_id: 1,
        day_number: 1,
        title: "Билеты в замок",
        category: "Билеты",
        amount_original: 120,
        currency_original: "ILS",
        amount_base: 30,
        exchange_rate_used: 4.0,
        created_by: "Марина",
        created_at: "2026-10-24T10:00:00Z",
      },
    ],
    total_base_eur: 30,
    by_category_eur: { Билеты: 30 },
    by_original_currency: { ILS: 120 },
  }),
  createExpense: vi.fn().mockResolvedValue({
    id: 11,
    place_id: 1,
    day_number: 1,
    title: "Кофе",
    category: "Еда",
    amount_original: 10,
    currency_original: "EUR",
    amount_base: 10,
    exchange_rate_used: 1.0,
    created_by: "Марина",
    created_at: "2026-10-24T11:00:00Z",
  }),
  updatePlace: vi.fn().mockImplementation((_slug, _id, data) =>
    Promise.resolve({ ...MOCK_PLACE, ...data })
  ),
  suggestPlaceInsertions: vi.fn().mockResolvedValue({
    candidates: [
      {
        day_number: 1,
        sort_order: 2,
        detour_km: 3.4,
        position_type: "between",
        prev_place_name: "Тренчин",
        next_place_name: "Чичманы",
        label: "День 1 — между «Тренчин» и «Чичманы»",
      },
      {
        day_number: 2,
        sort_order: 1,
        detour_km: 12.1,
        position_type: "before_first",
        prev_place_name: null,
        next_place_name: "Оравский Град",
        label: "День 2 — перед «Оравский Град»",
      },
    ],
  }),
  fetchChatHistory: vi.fn().mockResolvedValue([]),
  deleteChatMessage: vi.fn().mockResolvedValue({ status: "deleted", id: 99 }),
  clearChatHistory: vi.fn().mockResolvedValue({ status: "cleared", deleted_count: 1 }),
  sendChatMessage: vi.fn().mockResolvedValue({
    reply: "Ответ штурмана",
    model_used: "groq: qwen/qwen3.8-27b",
    message: {
      id: 99,
      user_name: "Gemini",
      role: "assistant",
      content: "Советую заехать в Чичманы!",
      timestamp: "2026-10-24T12:00:00Z",
      model_used: "groq: qwen/qwen3.8-27b",
    },
  }),
  fetchTripStatsReport: vi.fn().mockResolvedValue({
    trip_name: "Словакия 2026",
    base_currency: "EUR",
    visited_count: 4,
    skipped_count: 1,
    unplanned_count: 1,
    planned_total_min: 300,
    actual_total_min: 280,
    total_spent_base: 145.5,
    days: [
      {
        day_number: 1,
        visited_count: 2,
        skipped_count: 1,
        planned_count: 3,
        planned_duration_min: 180,
        actual_duration_min: 160,
        expenses_base_eur: 85.5,
      },
    ],
    skipped_places: [
      {
        id: 2,
        name: "Старый замок",
        day_number: 1,
        skip_reason: "Не успели до закрытия",
      },
    ],
    markdown_report: "# Отчет Словакия 2026",
  }),
  fetchMorningBriefing: vi.fn().mockResolvedValue({
    day_number: 1,
    date_str: "2026-10-24",
    sunset_time: "16:45",
    total_drive_min: 45,
    total_distance_km: 38.5,
    weather: {
      day_number: 1,
      date_str: "2026-10-24",
      sunset_time: "16:45",
      min_temp_c: 6,
      max_temp_c: 13,
      max_precip_prob_pct: 80,
      dominant_condition: "rain",
      morning_temp_c: 8,
      afternoon_temp_c: 13,
      evening_temp_c: 6,
      elevation_delta_note: "В горах на 5°C прохладнее, чем в долине.",
      stops: [
        {
          place_id: 1,
          name: "Бойницкий замок",
          lat: 48.7799,
          lng: 18.5775,
          eta: "10:00",
          etd: "12:00",
          hour: 10,
          temp_c: 6,
          precip_prob_pct: 80,
          wind_speed_kmh: 12,
          condition: "rain",
          condition_label: "дождь",
          is_outdoor: true,
          rain_warning: "Ожидается дождь на открытой точке — рассмотрите крытую альтернативу или термы",
        },
      ],
    },
    warnings: ["Дождь 80% в районе Бойнице"],
    share_text: "[Утренняя сводка] День 1 (2026-10-24)",
    whatsapp_url: "https://wa.me/?text=test",
    telegram_url: "https://t.me/share/url?text=test",
  }),
  sendMorningBriefing: vi.fn().mockResolvedValue({
    status: "sent",
    telegram_sent: true,
    whatsapp_webhook_sent: true,
    share_text: "[Сводка погоды] День 1 (2026-10-24)",
    whatsapp_url: "https://wa.me/?text=test",
    telegram_url: "https://t.me/share/url?text=test",
    detail: "Отправлено",
  }),
  fetchTelegramConfig: vi.fn().mockResolvedValue({
    configured: false,
    bot_token: "",
    chat_id: "",
    morning_briefing_time: "08:00",
  }),
  detectTelegramChat: vi.fn().mockResolvedValue({
    ok: true,
    chat_id: "-100777888999",
    chat_title: "Семья • Словакия 2026",
    detail: "Найден чат",
  }),
  saveTelegramConfig: vi.fn().mockResolvedValue({
    status: "ok",
    telegram_sent: true,
    whatsapp_webhook_sent: false,
    share_text: "[Сводка погоды] День 1",
    whatsapp_url: "https://wa.me/?text=test",
    telegram_url: "https://t.me/share/url?text=test",
    detail: "Отправлено",
  }),
}));

const MOCK_PLACE: Place = {
  id: 1,
  slug: "bojnice",
  name: "Бойницкий замок",
  lat: 48.7799,
  lng: 18.5775,
  day_number: 1,
  sort_order: 1,
  layer_category: "main",
  status: "planned",
  is_active_in_route: true,
  is_unplanned: false,
  skip_reason: null,
  postponed_from_day: null,
  postponed_to_day: null,
  open_time: "09:00",
  close_time: "17:00",
  requires_daylight: true,
  planned_duration_min: 120,
  external_links: [],
  arrived_at: null,
  departed_at: null,
  actual_duration_min: null,
  rating: 5,
  user_review: null,
  photos: [],
  force_keep_despite_conflict: false,
  created_by: "Марина",
  updated_by: "Марина",
  updated_at: "2026-10-24T09:00:00Z",
};

/**
 * Тест 1: Проверяет редизайн `HeaderBar`, круглую кнопку аккаунта `UserMenuPopover` (3 круглые кнопки: Google Login/Logout, язык, тема),
 * подменю поездок со звездочками `TripsSubmenuList`, меню текущей поездки `TripActionsMenu` («Отчет» по всей поездке и дням) и парковку.
 */
export function testHeaderBarAndParkingScenario(): void {
  const onSaveParking = vi.fn().mockResolvedValue(undefined);
  const onChangeLocale = vi.fn();
  const onSelectTrip = vi.fn();
  const onGoogleLogin = vi.fn();
  const onOpenTelegramSettings = vi.fn();
  const onOpenStats = vi.fn();

  const { rerender } = render(
    <HeaderBar
      trips={[
        {
          id: 1,
          name: "Словакия 2026",
          slug: "slovakia-2026",
          base_currency: "EUR",
          start_date: "2026-10-24",
          end_date: "2026-10-31",
          fx_rates: { EUR: 1 },
        },
        {
          id: 2,
          name: "Австрия 2027",
          slug: "austria-2027",
          base_currency: "EUR",
          start_date: "2027-05-01",
          end_date: "2027-05-07",
          fx_rates: { EUR: 1 },
        },
      ]}
      activeTripSlug="slovakia-2026"
      onSelectTrip={onSelectTrip}
      onCreateTrip={vi.fn()}
      onImportKml={vi.fn()}
      onEnrichPlacesAi={vi.fn()}
      userAccount={null}
      onGoogleLogin={onGoogleLogin}
      onOpenTelegramSettings={onOpenTelegramSettings}
      onSaveParking={onSaveParking}
      parkingPlace={{ ...MOCK_PLACE, layer_category: "parking" }}
      totalSpentEur={125.5}
      onOpenChat={vi.fn()}
      onOpenStats={onOpenStats}
      theme="light"
      onToggleTheme={vi.fn()}
      locale="ru"
      onChangeLocale={onChangeLocale}
      activeAiTaskLabel="ИИ готовит ответ: «Бойницкий замок» (4 с)..."
      t={TRANSLATIONS.ru}
    />
  );

  expect(screen.getByText("125.50 €")).toBeInTheDocument();
  expect(
    screen.getByText(/ИИ готовит ответ: «Бойницкий замок»/)
  ).toBeInTheDocument();
  expect(formatAiProgressStage(1)).toContain("Определяем локацию");
  expect(formatAiProgressStage(3)).toContain("Собираем легенды и факты");
  expect(formatAiProgressStage(7)).toContain("Оформляем рассказ");

  // В HeaderBar оставлена ТОЛЬКО ОДНА компактная кнопка парковки "Где [Car]?", кнопка [Пешком к машине] убрана из шапки
  expect(screen.queryByText(TRANSLATIONS.ru.walkToCar)).toBeNull();
  const parkingHeaderBtn = screen.getByTestId("header-parking-btn");
  expect(parkingHeaderBtn).toHaveTextContent("Где");
  expect(parkingHeaderBtn).toHaveTextContent("?");

  // Проверяем строго однострочную верстку HeaderBar (flex items-center justify-between flex-nowrap h-14, z-[700])
  expect(screen.getByTestId("header-bar").className).toContain("z-[700]");
  expect(screen.getByTestId("header-bar").className).toContain("h-14");
  const headerRow = screen.getByTestId("header-bar-row");
  expect(headerRow.className).toContain("flex");
  expect(headerRow.className).toContain("items-center");
  expect(headerRow.className).toContain("justify-between");
  expect(headerRow.className).toContain("flex-nowrap");
  expect(headerRow.className).toContain("h-14");

  // Блок инструментов прижат вправо (ms-auto flex items-center gap-1.5) вплотную перед выбором поездки и профилем
  const toolsGroup = screen.getByTestId("header-tools-group");
  expect(toolsGroup.className).toContain("ms-auto");
  expect(toolsGroup.className).toContain("flex");
  expect(toolsGroup.className).toContain("items-center");
  expect(toolsGroup.className).toContain("gap-1.5");
  expect(toolsGroup.nextElementSibling).toBe(
    screen.getByTestId("header-right-group")
  );

  // Проверяем мобильное выпадающее меню инструментов [•••] (z-[900]) для узких экранов (< sm)
  const mobileToolsBtn = screen.getByTestId("header-mobile-tools-btn");
  fireEvent.click(mobileToolsBtn);
  const mobileToolsMenu = screen.getByTestId("header-mobile-tools-menu");
  expect(mobileToolsMenu.className).toContain("z-[900]");
  fireEvent.click(screen.getByTestId("mobile-menu-budget-btn"));
  expect(onOpenStats).toHaveBeenCalledWith(null);

  // Старый селектор участников удален из шапки
  expect(screen.queryByLabelText("Активный участник")).toBeNull();

  fireEvent.click(parkingHeaderBtn);
  expect(onSaveParking).toHaveBeenCalled();

  // Проверяем кнопку текущей поездки слева от кружка пользователя («Словакия 2026»)
  const tripMenuBtn = screen.getByTestId("trip-actions-menu-btn");
  expect(tripMenuBtn).toHaveTextContent("Словакия 2026");
  fireEvent.click(tripMenuBtn);
  expect(screen.getByTestId("trip-menu-import-kml")).toBeInTheDocument();
  expect(screen.getByTestId("trip-menu-ai-enrich")).toBeInTheDocument();

  // Открываем подменю «Отчет ▸» и выбираем «День 2»
  fireEvent.click(screen.getByTestId("trip-menu-report-item"));
  expect(screen.getByTestId("report-option-all")).toHaveTextContent(
    "Вся поездка"
  );
  fireEvent.click(screen.getByTestId("report-option-day-2"));
  expect(onOpenStats).toHaveBeenCalledWith(2);

  // Открываем кружок аккаунта в правом верхнем углу
  fireEvent.click(screen.getByTestId("user-account-button"));
  expect(screen.getByTestId("user-menu-popover")).toBeInTheDocument();

  // Верхняя строка: 3 круглые кнопки (Google G, язык RU/עב, тема)
  fireEvent.click(screen.getByTestId("google-login-btn"));
  expect(onGoogleLogin).toHaveBeenCalled();

  fireEvent.click(
    screen.getByLabelText("Переключить язык и направление текста")
  );
  expect(onChangeLocale).toHaveBeenCalledWith("he");

  // Пункт «Поездки» открывает переиспользуемый единый список TripsSubmenuList без секций АКТИВНАЯ / ВСЕ ПОЕЗДКИ и без двойного плюса
  fireEvent.click(screen.getByTestId("user-menu-trips-item"));
  expect(screen.getByTestId("trips-submenu-list")).toBeInTheDocument();
  expect(screen.getByTestId("trips-search-input")).toBeInTheDocument();
  expect(screen.queryByText("АКТИВНАЯ")).toBeNull();
  expect(screen.queryByText("ВСЕ ПОЕЗДКИ")).toBeNull();
  const newTripBtn = screen.getByTestId("submenu-new-trip-btn");
  expect(newTripBtn).toHaveTextContent("Новая поездка");
  expect(newTripBtn.textContent).not.toContain("+");

  // В едином списке активная поездка со звездочкой всегда отображается первой
  const unifiedList = screen.getByTestId("trips-unified-list");
  expect(unifiedList.children[0]).toHaveAttribute(
    "data-testid",
    "trip-item-slovakia-2026"
  );

  // Клик по звездочке неактивной поездки «Австрия 2027» делает её единственной активной
  fireEvent.click(screen.getByTestId("trip-star-austria-2027"));
  expect(onSelectTrip).toHaveBeenCalledWith("austria-2027");

  // Проверяем кнопку текущей поездки, когда поездок нет вообще («Новая поездка»)
  rerender(
    <HeaderBar
      trips={[]}
      activeTripSlug=""
      onSelectTrip={onSelectTrip}
      onCreateTrip={vi.fn()}
      onImportKml={vi.fn()}
      userAccount={{
        id: 1,
        google_sub: "sub-1",
        email: "marina@gmail.com",
        name: "Марина",
        picture_url: "",
        active_trip_slug: null,
        preferred_lang: "ru",
        preferred_theme: "light",
      }}
      onSaveParking={onSaveParking}
      parkingPlace={null}
      totalSpentEur={0}
      onOpenChat={vi.fn()}
      onOpenStats={onOpenStats}
      theme="light"
      onToggleTheme={vi.fn()}
      locale="ru"
      onChangeLocale={onChangeLocale}
      t={TRANSLATIONS.ru}
    />
  );
  expect(screen.getByTestId("trip-actions-menu-btn")).toHaveTextContent(
    "Новая поездка"
  );
  expect(screen.getByTestId("user-avatar-initials")).toHaveTextContent("МА");
}

/**
 * Тест 2: Проверяет отображение баннера `UnplannedStopsBar` и подтверждение 4+ минутной остановки.
 */
export function testUnplannedStopsBarScenario(): void {
  const onPromote = vi.fn().mockResolvedValue(undefined);
  const onDiscard = vi.fn().mockResolvedValue(undefined);

  render(
    <UnplannedStopsBar
      stops={[
        {
          id: 7,
          lat: 49.1,
          lng: 19.5,
          started_at: "2026-10-25T12:00:00Z",
          ended_at: "2026-10-25T12:08:00Z",
          duration_min: 8,
          suggested_name: "Панорама Татр",
          status: "pending",
          detected_by_user: "Дима",
        },
        {
          id: 8,
          lat: 49.1002,
          lng: 19.5002,
          started_at: "2026-10-25T12:01:00Z",
          ended_at: "2026-10-25T12:12:00Z",
          duration_min: 11,
          suggested_name: "Панорама Татр (дубль в 30м)",
          status: "pending",
          detected_by_user: "Марина",
        },
      ]}
      onPromote={onPromote}
      onDiscard={onDiscard}
      t={TRANSLATIONS.ru}
    />
  );

  expect(screen.getByText(/Панорама Татр \(8 мин\)/)).toBeInTheDocument();
  expect(screen.queryByText(/дубль в 30м/)).not.toBeInTheDocument();
  fireEvent.click(screen.getByText("Сохранить"));
  expect(onPromote).toHaveBeenCalled();
}

/**
 * Тест 3: Проверяет отображение конфликта заката/закрытия в `DayTimelineSheet`, What-If крюк и действия Force Keep / Skip / Postpone.
 */
export function testDayTimelineConflictResolutionScenario(): void {
  const onForceKeep = vi.fn().mockResolvedValue(undefined);
  const onSkip = vi.fn().mockResolvedValue(undefined);
  const onPostpone = vi.fn().mockResolvedValue(undefined);
  const onRenamePlace = vi.fn().mockResolvedValue(undefined);
  const onDeletePlace = vi.fn().mockResolvedValue(undefined);
  const onReorderPlaces = vi.fn().mockResolvedValue(undefined);
  const onFocusPlace = vi.fn();
  const onSelectLeg = vi.fn();
  const onOpenPlaceModal = vi.fn();
  const onChangeDuration = vi.fn().mockResolvedValue(undefined);
  const onSwitchAlternative = vi.fn().mockResolvedValue(undefined);
  const onTogglePlaceActive = vi.fn().mockResolvedValue(undefined);
  const onSetPreviewPlaceId = vi.fn();
  const onAcceptPreviewPlace = vi.fn().mockResolvedValue(undefined);
  const onApplyBranchPreset = vi.fn().mockResolvedValue(undefined);
  const onChangeLayer = vi.fn().mockResolvedValue(undefined);
  const onChangeTransportMode = vi.fn().mockResolvedValue(undefined);
  const onLongPressPlace = vi.fn();

  const altPlaceA: Place = {
    ...MOCK_PLACE,
    id: 1,
    name: "1.9а. [ПАРКОВКА] Замок Бойнице",
    layer_category: "parking",
    is_active_in_route: false,
    planned_duration_min: 0,
    branch_group: "day1_bojnice_branch",
    branch_option: 1,
  };
  const altPlaceB: Place = {
    ...MOCK_PLACE,
    id: 2,
    name: "1.9б. [ПАРК / ДВОР] Замок Бойнице",
    layer_category: "attraction",
    transport_mode: "walking",
    linked_place_id: 1,
    rating: 4.8,
    reviews_count: 14500,
    price_level: "Вход ~15 €",
    is_active_in_route: true,
    planned_duration_min: 120,
    branch_group: "day1_bojnice_branch",
    branch_option: 2,
  };
  const optionalPlace: Place = {
    ...MOCK_PLACE,
    id: 3,
    name: "1.7б. [ОПЦ / ФОТО-СТОП] Вид с моста на Тренчинский замок",
    layer_category: "viewpoint",
    is_optional: true,
    is_active_in_route: false,
    planned_duration_min: 20,
  };

  render(
    <DayTimelineSheet
      activeDay={1}
      places={[altPlaceA, altPlaceB, optionalPlace]}
      routeResult={{
        day_number: 1,
        date_str: "2026-10-24",
        sunset_time: "16:45",
        total_drive_min: 45,
        total_distance_km: 38.5,
        detour_delta_min: 25,
        detour_delta_km: 18.0,
        geometry_coords: [],
        warnings: [
          "⚠️ ВНИМАНИЕ: ВЫ ОПАЗДЫВАЕТЕ В АЭРОПОРТ БРАТИСЛАВЫ (возврат машины к 14:30)!",
        ],
        stops: [
          {
            place_id: 2,
            name: "1.9б. [ПАРК / ДВОР] Замок Бойнице",
            lat: 48.7799,
            lng: 18.5775,
            eta: "16:20",
            etd: "18:20",
            planned_duration_min: 120,
            drive_from_prev_min: 45,
            distance_from_prev_km: 38.5,
            transport_mode: "walking",
            elevation_gain_m: 42,
            slope_warning: "↗ Подъем +42 м",
            sunset_time: "16:45",
            close_time: "17:00",
            requires_daylight: true,
            has_conflict: true,
            conflict_type: "closing",
            conflict_reason: "Не успеваем до закрытия (17:00)",
            recommended_postpone_day: 2,
            recommended_postpone_detour_km: 12.4,
          },
        ],
      }}
      previewPlaceId={3}
      onSetPreviewPlaceId={onSetPreviewPlaceId}
      onAcceptPreviewPlace={onAcceptPreviewPlace}
      onTogglePlaceActive={onTogglePlaceActive}
      onSwitchAlternative={onSwitchAlternative}
      onApplyBranchPreset={onApplyBranchPreset}
      onChangeDuration={onChangeDuration}
      onChangeLayer={onChangeLayer}
      onChangeTransportMode={onChangeTransportMode}
      onForceKeepPlace={onForceKeep}
      onSkipPlace={onSkip}
      onPostponePlace={onPostpone}
      onRestoreSkippedPlace={vi.fn()}
      onRenamePlace={onRenamePlace}
      onDeletePlace={onDeletePlace}
      onReorderPlaces={onReorderPlaces}
      onUnloopDay={vi.fn().mockResolvedValue(undefined)}
      onOpenPlaceModal={onOpenPlaceModal}
      onFocusPlace={onFocusPlace}
      onSelectLeg={onSelectLeg}
      routeGroups={[
        {
          id: 101,
          day_number: 1,
          title: "Участок до замка",
          color: "#3b82f6",
          place_ids: [1, 2],
          is_collapsed: false,
          created_at: "2026-10-22T10:00:00Z",
          updated_at: "2026-10-22T10:00:00Z",
        },
      ]}
      selectedPlaceIds={[1, 2]}
      isMultiSelectMode={false}
      onToggleMultiSelectMode={vi.fn()}
      onSelectPlaceMulti={vi.fn()}
      onLongPressPlace={onLongPressPlace}
      onClearMultiSelect={vi.fn()}
      onCreateRouteGroup={vi.fn().mockResolvedValue(undefined)}
      onAddPlacesToGroup={vi.fn().mockResolvedValue(undefined)}
      onRemovePlaceFromGroup={vi.fn().mockResolvedValue(undefined)}
      canUndo={true}
      undoLabel="удаление точки"
      onUndo={vi.fn()}
      hotelLinks={null}
      onLoadHotelLinks={vi.fn()}
      t={TRANSLATIONS.ru}
    />
  );

  expect(screen.getByText(/Не успеваем до закрытия/)).toBeInTheDocument();
  expect(screen.getByText(/\+25 мин крюк/)).toBeInTheDocument();
  expect(screen.getByText(/ОПАЗДЫВАЕТЕ В АЭРОПОРТ/)).toBeInTheDocument();
  expect(screen.getByText("Подъем +42 м")).toBeInTheDocument();
  expect(screen.getByText("Вход ~15 €")).toBeInTheDocument();
  expect(screen.getByText("Пешком от парковки")).toBeInTheDocument();
  expect(screen.getByText("Распутать петли")).toBeInTheDocument();
  expect(screen.getByText("Выбор")).toBeInTheDocument();
  expect(screen.getByText("Отменить")).toBeInTheDocument();

  // Проверяем управление выдвижной панелью за язычок (Drag Handle) со стопами 0%, 30%, 50%, 75%, 100% без кнопок процентов
  expect(getNextSheetSnapOnTap(0)).toBe(50);
  expect(getNextSheetSnapOnTap(30)).toBe(50);
  expect(getNextSheetSnapOnTap(50)).toBe(75);
  expect(getNextSheetSnapOnTap(75)).toBe(100);
  expect(getNextSheetSnapOnTap(100)).toBe(0);
  expect(resolveSheetSnapFromDrag(50, 60)).toBe(75);
  expect(resolveSheetSnapFromDrag(50, -60)).toBe(30);
  expect(resolveSheetSnapFromDrag(30, -250)).toBe(0);
  expect(resolveSheetSnapFromDrag(0, 4)).toBe(50);

  // Кнопки с процентами [30%], [50%], [100%] полностью убраны
  expect(screen.queryByTestId("sheet-snap-30")).toBeNull();
  expect(screen.queryByTestId("sheet-snap-50")).toBeNull();
  expect(screen.queryByTestId("sheet-snap-100")).toBeNull();

  const timelineSheet = screen.getByTestId("day-timeline-sheet");
  expect(timelineSheet).toHaveAttribute("data-sheet-snap", "50");
  expect(timelineSheet).toHaveAttribute("data-desktop-collapsed", "false");

  // Оба выступающих язычка (вертикальный w-12 h-1.5 и горизонтальный h-12 w-1.5) присутствуют и работают по единым стопам
  const verticalHandle = screen.getByTestId("bottom-sheet-drag-handle");
  const horizontalHandle = screen.getByTestId("desktop-sidebar-toggle-btn");
  expect(screen.getByTestId("bottom-sheet-tap-pill").className).toContain(
    "w-12 h-1.5 rounded-full"
  );
  expect(screen.getByTestId("desktop-sidebar-grab-pill").className).toContain(
    "h-12 w-1.5 rounded-full"
  );

  // Клик по язычку шагает 50% -> 75% -> 100% -> 0% (скрыта) -> 50% (сразу открывается на 50% из 0%!)
  fireEvent.click(verticalHandle);
  expect(timelineSheet).toHaveAttribute("data-sheet-snap", "75");
  fireEvent.click(verticalHandle);
  expect(timelineSheet).toHaveAttribute("data-sheet-snap", "100");
  fireEvent.click(horizontalHandle);
  expect(timelineSheet).toHaveAttribute("data-sheet-snap", "0");
  expect(timelineSheet).toHaveAttribute("data-desktop-collapsed", "true");
  fireEvent.click(horizontalHandle);
  expect(timelineSheet).toHaveAttribute("data-sheet-snap", "50");
  expect(timelineSheet).toHaveAttribute("data-desktop-collapsed", "false");

  // Перетягивание горизонтального язычка вправо сжимает панель с 50% до 30%
  fireEvent.pointerDown(horizontalHandle, { clientX: 600, clientY: 300 });
  fireEvent.pointerMove(horizontalHandle, { clientX: 680, clientY: 300 });
  fireEvent.pointerUp(horizontalHandle, { clientX: 680, clientY: 300 });
  expect(timelineSheet).toHaveAttribute("data-sheet-snap", "30");
  // Сквозная порядковая нумерация (#1, #2, #3...) активных точек маршрута
  expect(screen.getByTestId("stop-order-badge-1")).toHaveTextContent("#1");
  expect(screen.getByTestId("stop-order-badge-2")).toHaveTextContent("#2");
  expect(screen.getAllByText(/Участок: #1/).length).toBeGreaterThanOrEqual(1);
  expect(screen.getAllByText("Участок до замка").length).toBeGreaterThanOrEqual(1);
  expect(screen.getAllByText("В навигатор").length).toBeGreaterThanOrEqual(1);

  // Конечная точка первого участка (#1 Замок Бойнице) доступна как старт следующего участка (#1 -> #2) в 2 клика
  fireEvent.click(
    screen.getByLabelText(
      "Добавить 1.9б. [ПАРК / ДВОР] Замок Бойнице в группу"
    )
  );
  expect(
    screen.getByText("Выберите конечную точку участка (от #1):")
  ).toBeInTheDocument();
  fireEvent.click(
    screen.getByTitle(
      /Создать непрерывный участок #1 → #2/
    )
  );

  // Проверяем кнопку [Принять в маршрут] в баннере What-If
  fireEvent.click(screen.getByText("Принять в маршрут"));
  expect(onAcceptPreviewPlace).toHaveBeenCalledWith(3);

  // Проверяем кнопки быстрых пресетов над развилкой [Вариант 1] | [Вариант 2] | [Включить оба]
  fireEvent.click(screen.getByText("Включить оба"));
  expect(onApplyBranchPreset).toHaveBeenCalledWith(
    "day1_bojnice_branch",
    "both",
    [altPlaceA, altPlaceB]
  );

  // Проверяем, что у примеренной точки 1.7б чекбокс отмечен и клик снимает галочку (передает false)
  const optCheckbox = screen.getByLabelText(
    "Включить 1.7б. [ОПЦ / ФОТО-СТОП] Вид с моста на Тренчинский замок в маршрут"
  ) as HTMLInputElement;
  expect(optCheckbox.checked).toBe(true);
  fireEvent.click(optCheckbox);
  expect(onTogglePlaceActive).toHaveBeenCalledWith(optionalPlace, false);

  // В блоке опций внизу кнопка для примеренной точки меняется на "Убрать из примерки (✕)"
  const removePreviewBtn = screen.getByText(TRANSLATIONS.ru.removeFromPreview);
  fireEvent.click(removePreviewBtn);
  expect(onSetPreviewPlaceId).toHaveBeenCalledWith(null);

  // Проверяем бейджик взаимоисключающих альтернатив Альтернатива 1.9
  const altButtons = screen.getAllByText(/Альтернатива 1\.9/);
  expect(altButtons.length).toBe(2);
  fireEvent.click(altButtons[0]);
  expect(onSwitchAlternative).toHaveBeenCalledWith(altPlaceA, [altPlaceB]);

  // Проверяем инлайн-кнопку +15 мин для быстрого редактирования времени осмотра
  fireEvent.click(
    screen.getByLabelText(
      "Увеличить время осмотра 1.9б. [ПАРК / ДВОР] Замок Бойнице на 15 минут"
    )
  );
  expect(onChangeDuration).toHaveBeenCalledWith(altPlaceB, 135);

  // Клик по карточке/названию фокусирует карту, а кнопка "Гид / Детали" открывает модалку
  const titleEl = screen.getByText("1.9б. [ПАРК / ДВОР] Замок Бойнице");
  fireEvent.pointerDown(titleEl, {
    pointerType: "mouse",
    clientX: 10,
    clientY: 10,
  });
  fireEvent.dragStart(titleEl);
  expect(onLongPressPlace).not.toHaveBeenCalled();

  const dragHandle = screen.getByLabelText(
    "Перетащить 1.9б. [ПАРК / ДВОР] Замок Бойнице"
  );
  fireEvent.pointerDown(dragHandle, {
    pointerType: "touch",
    clientX: 15,
    clientY: 15,
  });
  expect(onLongPressPlace).not.toHaveBeenCalled();

  fireEvent.click(titleEl);
  expect(onFocusPlace).toHaveBeenCalledWith(altPlaceB);

  fireEvent.click(screen.getAllByText(/Гид \/ Детали/)[1]);
  expect(onOpenPlaceModal).toHaveBeenCalledWith(altPlaceB);

  // Проверяем инлайн-переименование по карандашику
  fireEvent.click(
    screen.getByLabelText("Переименовать 1.9б. [ПАРК / ДВОР] Замок Бойнице")
  );
  const renameInput = screen.getByLabelText("Новое название точки");
  fireEvent.change(renameInput, {
    target: { value: "Обновленный Замок Бойнице" },
  });
  fireEvent.click(screen.getByLabelText("Сохранить новое название"));
  expect(onRenamePlace).toHaveBeenCalledWith(
    altPlaceB,
    "Обновленный Замок Бойнице"
  );

  // Проверяем кнопку удаления точки
  fireEvent.click(
    screen.getByLabelText("Удалить 1.9б. [ПАРК / ДВОР] Замок Бойнице")
  );
  expect(onDeletePlace).toHaveBeenCalledWith(altPlaceB);

  // Клик по плашке переезда выбирает сегмент дороги A -> B
  fireEvent.click(screen.getByText(/\+45 мин \(38\.5 км\)/));
  expect(onSelectLeg).toHaveBeenCalledWith(2);

  fireEvent.click(screen.getByText(/Всё равно едем/));
  expect(onForceKeep).toHaveBeenCalledWith(altPlaceB);

  fireEvent.click(screen.getByText(/Пропускаем/));
  expect(onSkip).toHaveBeenCalled();

  fireEvent.click(screen.getByText(/Переносим → День 2/));
  expect(onPostpone).toHaveBeenCalledWith(altPlaceB, 2);
}

/**
 * Тест 4: Проверяет открытие `PlaceCardModal`, загрузку `.md` гида и переключение вкладок «Впечатления» и «Расходы».
 */
export async function testPlaceCardModalTabsScenario(): Promise<void> {
  render(
    <PlaceCardModal
      tripSlug="slovakia-2026"
      place={MOCK_PLACE}
      activeUser="Марина"
      onClose={vi.fn()}
      onPlaceUpdated={vi.fn()}
      onExpenseAdded={vi.fn()}
      t={TRANSLATIONS.ru}
    />
  );

  await waitFor(() => {
    expect(screen.getByText(/Легенда о замке/)).toBeInTheDocument();
  });

  // Проверяем генерацию ИИ-гида и отображение бейджа модели на Local Dev
  fireEvent.click(screen.getByText(TRANSLATIONS.ru.generateGeminiGuide));
  await waitFor(() => {
    expect(
      screen.getByText(/Ответ от модели \(Local Dev\): groq: qwen\/qwen3\.8-27b/)
    ).toBeInTheDocument();
  });

  fireEvent.click(screen.getByText(TRANSLATIONS.ru.tabExpenses));
  await waitFor(() => {
    expect(screen.getByText(/Билеты в замок/)).toBeInTheDocument();
  });
}

/**
 * Тест 5: Проверяет отправку вопроса в шторке ИИ-штурмана `GeminiChatDrawer` и отображение отчета `StatsExportModal`.
 */
export async function testChatAndStatsModalsScenario(): Promise<void> {
  const onOpenToastTarget = vi.fn();
  render(
    <>
      <GeminiChatDrawer
        isOpen={true}
        onClose={vi.fn()}
        tripSlug="slovakia-2026"
        activeUser="Вика"
        consensus={{
          user_name: "Вика",
          lat: 48.8,
          lng: 19.5,
          accuracy_meters: 10,
          is_manual_override: false,
        }}
        activeDay={1}
        places={[MOCK_PLACE]}
        t={TRANSLATIONS.ru}
      />
      <StatsExportModal
        isOpen={true}
        onClose={vi.fn()}
        tripSlug="slovakia-2026"
      />
      <AiToastBanner
        toasts={[
          {
            id: "guide-1",
            kind: "guide",
            title: "Бойницкий замок",
            placeId: 1,
          },
        ]}
        actionToasts={[
          {
            id: "act-1",
            message: "Точка «Бойницкий замок» удалена из маршрута",
            createdAtMs: Date.now(),
            persistent: false,
            onUndo: onOpenToastTarget,
          },
        ]}
        onOpenToastTarget={onOpenToastTarget}
        onDismissToast={vi.fn()}
        onDismissActionToast={vi.fn()}
      />
    </>
  );

  await waitFor(() => {
    expect(screen.getByText(/145.50 EUR/)).toBeInTheDocument();
  });

  expect(
    screen.getByText(/Гид для «Бойницкий замок» готов!/)
  ).toBeInTheDocument();
  expect(
    screen.getByText(/Точка «Бойницкий замок» удалена из маршрута/)
  ).toBeInTheDocument();
  fireEvent.click(screen.getByText("Отменить"));
  expect(onOpenToastTarget).toHaveBeenCalled();
  fireEvent.click(screen.getByText("Открыть гид"));
  expect(onOpenToastTarget).toHaveBeenCalled();

  const input = screen.getByPlaceholderText(
    /Спросить штурмана о маршруте, еде или погоде/
  );
  fireEvent.change(input, { target: { value: "Куда поехать?" } });
  fireEvent.click(screen.getByLabelText("Отправить сообщение"));

  await waitFor(() => {
    expect(screen.getByText(/Советую заехать в Чичманы!/)).toBeInTheDocument();
    expect(
      screen.getByText(/Модель: groq: qwen\/qwen3\.8-27b/)
    ).toBeInTheDocument();
  });

  // Переключаемся во вкладку Архив бесед и сохраняем ответ в заметки места
  fireEvent.click(screen.getByText(/Архив бесед \(/));
  fireEvent.click(screen.getByText(/Сохранить ответ в заметки места/));
  await waitFor(() => {
    expect(
      screen.getByText(/Добавлено в «Бойницкий замок»/)
    ).toBeInTheDocument();
  });
}

/**
 * Тест 6: Проверяет `MarkdownRenderer` и плавающий оверлей `MapPreviewOverlay` (диалог подтверждения названия с кнопкой очистки ✕, выбор гео-вставки и меню навигаторов).
 */
export async function testMapPreviewOverlayAndMarkdownRendererScenario(): Promise<void> {
  const onConfirmAddPlace = vi.fn().mockResolvedValue(undefined);
  const onClosePin = vi.fn();
  const onChangeTransportMode = vi.fn();

  // Проверяем обновленные слои "Фото-стопы" (viewpoint) и "Покупки" (shopping)
  expect(
    DEFAULT_PLACE_LAYERS.find((l) => l.slug === "viewpoint")?.title_ru
  ).toBe("Фото-стопы");
  expect(
    DEFAULT_PLACE_LAYERS.find((l) => l.slug === "shopping")?.title_ru
  ).toBe("Покупки");

  render(
    <>
      <MarkdownRenderer content={"### Главная легенда\n- **Колодец любви** в замке"} />
      <TransportModeToggle
        mode="driving"
        onChangeMode={onChangeTransportMode}
      />
      <AiEnrichProgressModal
        progress={{
          isOpen: true,
          stepTitle:
            "Шаг 2/3: ИИ проверяет типы мест, входные билеты и рейтинги (День 3 из 8)...",
          stepDetail: "Проверено 24 точек",
          percent: 55,
        }}
        onClose={vi.fn()}
      />
      <MapPreviewOverlay
        tripSlug="slovakia-2026"
        previewPin={{
          lat: 48.95,
          lng: 19.1,
          name: "Дорога / Трасса № 1753 (в районе Липтов)",
          placeTypeLabel: "Дорога / Трасса",
        }}
        activeDay={null}
        nearMeMode={false}
        onClosePin={onClosePin}
        onConfirmAddPlace={onConfirmAddPlace}
        t={TRANSLATIONS.ru}
      />
    </>
  );

  // Проверяем всегда видимый выпадающий список <select> выбора способа передвижения (5 режимов)
  const modeSelect = screen.getByLabelText(
    "Способ передвижения до точки"
  ) as HTMLSelectElement;
  expect(modeSelect.options.length).toBe(5);
  fireEvent.change(modeSelect, { target: { value: "transit" } });
  expect(onChangeTransportMode).toHaveBeenCalledWith("transit");

  // Проверяем модальное окно прогресса ИИ-проверки точек (Шаг 1/3, Шаг 2/3, Шаг 3/3)
  expect(
    screen.getByText(/Шаг 2\/3: ИИ проверяет типы мест, входные билеты/)
  ).toBeInTheDocument();

  // MarkdownRenderer рендерит заголовок и жирный текст без сырых звездочек и решеток
  expect(screen.getByText("Главная легенда")).toBeInTheDocument();
  expect(screen.getByText("Колодец любви")).toBeInTheDocument();
  expect(screen.getByText("Дорога / Трасса")).toBeInTheDocument();

  // Открываем поповер выбора навигатора по кнопке «Поехать сюда»
  fireEvent.click(screen.getByText("Поехать сюда"));
  expect(screen.getByLabelText("Выбор навигатора")).toBeInTheDocument();

  // Открываем диалог подтверждения названия по кнопке «Добавить в маршрут»
  fireEvent.click(screen.getByText("Добавить в маршрут"));
  const nameInput = screen.getByLabelText(
    "Название и слой точки в маршруте:"
  ) as HTMLInputElement;
  expect(nameInput.value).toBe("Дорога / Трасса № 1753 (в районе Липтов)");

  // Кнопка ✕ внутри поля ввода очищает старое имя в 1 клик
  fireEvent.click(screen.getByLabelText("Очистить поле названия"));
  expect(nameInput.value).toBe("");

  fireEvent.change(nameInput, { target: { value: "Кофейня у перевала" } });

  // В режиме «Все дни» отображаются варианты гео-вставки с минимальным крюком
  await waitFor(() => {
    expect(
      screen.getByText(/День 1 — между «Тренчин» и «Чичманы»/)
    ).toBeInTheDocument();
  });
  const chooseButtons = screen.getAllByText("Выбрать");
  fireEvent.click(chooseButtons[0]);

  await waitFor(() => {
    expect(onConfirmAddPlace).toHaveBeenCalledWith(
      "Кофейня у перевала",
      48.95,
      19.1,
      false,
      1,
      2,
      "attraction"
    );
  });
}

describe("HeaderBar и UnplannedStopsBar", () => {
  it(
    "отображает HeaderBar, кнопку парковки, маршрут к машине и переключает язык",
    testHeaderBarAndParkingScenario
  );
  it(
    "отображает UnplannedStopsBar и вызывает сохранение или отклонение остановки",
    testUnplannedStopsBarScenario
  );
});

describe("DayTimelineSheet — симуляция маршрута и разрешение конфликтов", () => {
  it(
    "отображает конфликт заката/закрытия и вызывает действия Force Keep / Skip / Postpone",
    testDayTimelineConflictResolutionScenario
  );
});

/**
 * Тест 7: Проверяет функции Этапа 2:
 * - Живой погодный бейдж `WeatherBadge` (`+6°C • 80% дождь` + плашка крытой альтернативы / терм) и индикаторы `WC` + `Кофе`.
 * - Окно «Утренняя сводка дня» (`MorningBriefingModal`) и шаринг в WhatsApp / Telegram.
 * - Таймер оплаченной парковки (`ParkingModal`: `[+30 мин]`, `[+1 час]`, `[+2 часа]`, `[+3 часа]`, `[Бесплатная]`),
 *   счетчик в `HeaderBar` (`Парковка: осталось 42 мин`) и Persistent Toast с кнопкой `[Пешком к машине]`.
 * - Фильтр `[WC + Кофе по пути]` в `MapToolbar` (коридор ≤5 км).
 * - Гастро-шпаргалку «Что заказать здесь (Шпаргалка по меню)» в `PlaceCardModal` для точек `snack`/`meal`.
 */
export async function testStage2WeatherBriefingParkingGastroScenario(): Promise<void> {
  const onSaveParkingWithTimer = vi.fn().mockResolvedValue(undefined);
  const onToggleWcCoffee = vi.fn();
  const onSelectPitStop = vi.fn();
  const windowOpenSpy = vi
    .spyOn(window, "open")
    .mockImplementation(() => null);

  const gastroPlace: Place = {
    ...MOCK_PLACE,
    id: 42,
    name: "Salaš Krajinka",
    layer_category: "snack",
    has_wc: true,
    has_coffee: true,
  };

  render(
    <>
      <HeaderBar
        trips={[
          {
            id: 1,
            name: "Словакия 2026",
            slug: "slovakia-2026",
            base_currency: "EUR",
            start_date: "2026-10-24",
            end_date: "2026-10-31",
            fx_rates: { EUR: 1 },
          },
        ]}
        activeTripSlug="slovakia-2026"
        onSelectTrip={vi.fn()}
        onCreateTrip={vi.fn()}
        onImportKml={vi.fn()}
        activeUser="Марина"
        onSelectUser={vi.fn()}
        onSaveParking={vi.fn()}
        parkingCountdownLabel="Парковка: осталось 42 мин"
        isParkingWarning={false}
        parkingPlace={{ ...MOCK_PLACE, layer_category: "parking" }}
        totalSpentEur={50}
        onOpenChat={vi.fn()}
        onOpenStats={vi.fn()}
        theme="light"
        onToggleTheme={vi.fn()}
        locale="ru"
        onChangeLocale={vi.fn()}
        t={TRANSLATIONS.ru}
      />

      <ParkingModal
        isOpen={true}
        parkingPlace={{ ...MOCK_PLACE, layer_category: "parking" }}
        countdownLabel="Парковка: осталось 42 мин"
        onClose={vi.fn()}
        onSaveParkingWithTimer={onSaveParkingWithTimer}
      />

      <MorningBriefingModal
        tripSlug="slovakia-2026"
        dayPlan={{
          day_number: 1,
          date: "2026-10-24",
          title: "День 1: Бойнице",
          region: "Тренчинский край",
          start_time: "09:00",
        }}
        places={[
          MOCK_PLACE,
          {
            ...MOCK_PLACE,
            id: 77,
            slug: "trencin-visited",
            name: "Тренчинский замок",
            sort_order: 0,
            status: "visited",
            arrived_at: "2026-10-24T09:15:00Z",
          },
        ]}
        isOpen={true}
        onClose={vi.fn()}
      />

      <TelegramSettingsModal
        tripSlug="slovakia-2026"
        activeDayNumber={1}
        isOpen={true}
        onClose={vi.fn()}
      />

      <MapToolbar
        activeDay={1}
        nearMeMode={false}
        tripStartDate="2026-10-24"
        todayIsoOverride="2026-10-26"
        totalDaysCount={22}
        onSelectDay={vi.fn()}
        wcCoffeeCorridorMode={true}
        onToggleWcCoffeeCorridor={onToggleWcCoffee}
        pitStopCandidates={[{ place: gastroPlace, distanceKm: 1.4 }]}
        onSelectPitStop={onSelectPitStop}
        enabledLayers={{}}
        onToggleLayer={vi.fn()}
        dimPrimaryRoute={true}
        onToggleDimPrimary={vi.fn()}
        t={TRANSLATIONS.ru}
      />

      <MapFloatingControls
        searchQuery="Бойнице"
        onChangeSearchQuery={vi.fn()}
        onSearchSubmit={vi.fn((e) => e.preventDefault())}
        places={[MOCK_PLACE, gastroPlace]}
        onSelectSearchPlace={vi.fn()}
        fixingGpsMode={false}
        onToggleFixingGps={vi.fn()}
        onCenterUserLocation={vi.fn()}
        onZoomIn={vi.fn()}
        onZoomOut={vi.fn()}
        t={TRANSLATIONS.ru}
      />

      <HorizontalDragScroll dataTestId="test-drag-scroll">
        <button type="button">Чип 1</button>
        <button type="button">Чип 2</button>
      </HorizontalDragScroll>

      <PlaceCardModal
        tripSlug="slovakia-2026"
        place={gastroPlace}
        weatherInfo={{
          place_id: 42,
          name: "Salaš Krajinka",
          lat: 49.08,
          lng: 19.22,
          eta: "13:00",
          etd: "14:00",
          hour: 13,
          temp_c: 8,
          precip_prob_pct: 65,
          precip_mm: 1.8,
          precip_intensity_label: "65% умеренный дождь (1.8 мм)",
          wind_speed_kmh: 15,
          condition: "rain",
          condition_label: "Умеренный дождь",
          is_outdoor: true,
          rain_warning:
            "Умеренный дождь (вероятность 65%, ~1.8 мм/ч) на открытой точке — рассмотрите крытую альтернативу или термы",
        }}
        activeUser="Марина"
        onClose={vi.fn()}
        onPlaceUpdated={vi.fn()}
        onExpenseAdded={vi.fn()}
        t={TRANSLATIONS.ru}
      />

      <AiToastBanner
        toasts={[]}
        actionToasts={[
          {
            id: "park-warn-15",
            message:
              "Внимание: оплаченное время парковки заканчивается через 15 минут!",
            createdAtMs: Date.now(),
            persistent: true,
            actionLabel: "Пешком к машине",
            actionUrl: "https://www.google.com/maps/dir/?api=1&travelmode=walking",
          },
        ]}
        onOpenToastTarget={vi.fn()}
        onDismissToast={vi.fn()}
        onDismissActionToast={vi.fn()}
      />
    </>
  );

  // 1. Таймер парковки в HeaderBar, карточка активной парковки с крупной кнопкой «Пешком к машине» в ParkingModal и Persistent Toast
  expect(
    screen.getByTestId("parking-countdown-badge")
  ).toHaveTextContent("Парковка: осталось 42 мин");
  expect(screen.getByTestId("active-parking-card")).toBeInTheDocument();
  expect(screen.getByTestId("parking-modal-walk-btn")).toHaveTextContent(
    "Пешком к машине"
  );
  expect(
    screen.getByText(
      "Внимание: оплаченное время парковки заканчивается через 15 минут!"
    )
  ).toBeInTheDocument();

  // Проверяем группировку прошедших дней в выпадающий список «Архив (2)» в MapToolbar во время активной поездки
  expect(computeDayDateIso("2026-10-24", 1)).toBe("2026-10-24");
  expect(computeDayDateIso("2026-10-24", 3)).toBe("2026-10-26");
  expect(
    isDayArchived(2, {
      tripStartDate: "2026-10-24",
      todayIso: "2026-10-26",
    })
  ).toBe(true);
  expect(
    isDayArchived(3, {
      tripStartDate: "2026-10-24",
      todayIso: "2026-10-26",
    })
  ).toBe(false);
  const partitioned = partitionTripDays([1, 2, 3, 4], {
    tripStartDate: "2026-10-24",
    todayIso: "2026-10-26",
  });
  expect(partitioned.archivedDays).toEqual([1, 2]);
  expect(partitioned.upcomingDays).toEqual([3, 4]);

  // Если сегодняшняя дата находится ПОСЛЕ окончания дат поездки (или ДО её начала),
  // дни НЕ сваливаются все в Архив по дате, а остаются открытыми (в Архив идут только полностью посещенные дни)
  const afterTripPartition = partitionTripDays([1, 2, 3, 4, 5, 6, 7, 8], {
    tripStartDate: "2026-10-24",
    todayIso: "2026-11-08",
    places: [
      { ...MOCK_PLACE, id: 901, day_number: 1, status: "visited" },
      { ...MOCK_PLACE, id: 902, day_number: 2, status: "planned" },
    ],
  });
  expect(afterTripPartition.archivedDays).toEqual([1]);
  expect(afterTripPartition.upcomingDays).toEqual([2, 3, 4, 5, 6, 7, 8]);

  const archiveBtn = screen.getByTestId("days-archive-dropdown-btn");
  expect(archiveBtn).toHaveTextContent("Архив (2) • День 1");
  fireEvent.click(archiveBtn);
  expect(screen.getByTestId("days-archive-dropdown-menu")).toBeInTheDocument();
  expect(screen.getByTestId("archive-day-option-1")).toHaveTextContent(
    "Д1 • 24.10"
  );
  expect(screen.getByTestId("archive-day-option-2")).toHaveTextContent(
    "Д2 • 25.10"
  );
  expect(screen.getByTestId("layers-chip-strip").className).toContain(
    "no-scrollbar"
  );

  // Проверяем форматирование дат на кнопках дней без года (Д3 • 26.10 .. Д22 • 14.11) и выпадающий Календарь поездки (20+ дней)
  expect(formatDayButtonLabel(1, "2026-10-24", "День")).toBe("Д1 • 24.10");
  expect(formatDayButtonLabel(3, "2026-10-24", "День")).toBe("Д3 • 26.10");
  expect(formatDayButtonLabel(1, undefined, "День")).toBe("День 1");
  expect(resolveTripDaysList([], 22)).toHaveLength(22);
  expect(screen.getByTestId("day-tab-btn-3")).toHaveTextContent("Д3 • 26.10");
  expect(screen.getByTestId("day-tab-btn-22")).toHaveTextContent("Д22 • 14.11");

  const calendarBtn = screen.getByTestId("trip-calendar-dropdown-btn");
  // Слово «Календарь» убрано с кнопки — оставлена только компактная кнопка с SVG-иконкой и шевроном
  expect(calendarBtn.textContent).not.toContain("Календарь");
  expect(
    screen.getByTestId("trip-calendar-icon").getAttribute("class")
  ).toContain("text-primary");

  fireEvent.click(calendarBtn);
  // В нажатом (активном) состоянии иконка календаря и шеврон меняют цвет на белый (text-primary-foreground stroke-current)
  expect(
    screen.getByTestId("trip-calendar-icon").getAttribute("class")
  ).toContain("text-primary-foreground");
  expect(
    screen.getByTestId("trip-calendar-icon").getAttribute("class")
  ).toContain("stroke-current");
  expect(
    screen.getByTestId("trip-calendar-chevron").getAttribute("class")
  ).toContain("text-primary-foreground");

  const calendarPopover = screen.getByTestId("trip-calendar-popover");
  expect(calendarPopover).toBeInTheDocument();
  expect(calendarPopover.className).toContain("z-[900]");
  expect(screen.getByTestId("calendar-day-cell-1")).toHaveTextContent("24");
  expect(screen.getByTestId("calendar-day-cell-1")).toHaveTextContent("Д1");

  // Сегодняшняя дата (todayIsoOverride="2026-10-26" -> День 3) визуально выделена ring-2 ring-primary и бейджем «Сегодня»
  const todayTripCell = screen.getByTestId("calendar-day-cell-3");
  expect(todayTripCell).toHaveAttribute("data-today", "true");
  expect(todayTripCell.className).toContain("ring-2");
  expect(todayTripCell.className).toContain("ring-primary");
  expect(screen.getByTestId("calendar-today-badge")).toBeInTheDocument();

  // Переключаем месяц календаря вперед (Ноябрь 2026) и проверяем наличие Д22 (14 ноября)
  fireEvent.click(screen.getByTestId("calendar-next-month-btn"));
  expect(screen.getByTestId("calendar-day-cell-22")).toHaveTextContent("14");
  expect(screen.getByTestId("calendar-day-cell-22")).toHaveTextContent("Д22");
  fireEvent.click(screen.getByTestId("calendar-day-cell-22"));
  expect(screen.queryByTestId("trip-calendar-popover")).toBeNull();

  // Проверяем, что «Рядом со мной» и «Кофе + М|Ж по пути» находятся в блоке инструментов HeaderBar
  expect(screen.getByTestId("header-near-me-btn")).toHaveTextContent(
    TRANSLATIONS.ru.nearMe
  );
  expect(screen.getByTestId("header-tools-group")).toContainElement(
    screen.getByTestId("header-near-me-btn")
  );
  expect(screen.getByTestId("header-tools-group")).toContainElement(
    screen.getByTestId("wc-coffee-filter-btn")
  );

  // Проверяем плавающие контролы карты (Search, Locate, +, −): единый стиль, z-[400] и отсутствие сдвига при раскрытии поиска
  const floatingControls = screen.getByTestId("map-floating-controls");
  expect(floatingControls.className).toContain("z-[400]");
  const searchSlot = screen.getByTestId("map-search-slot");
  expect(searchSlot.className).toContain("w-10");
  expect(searchSlot.className).toContain("h-10");
  expect(searchSlot.className).toContain("relative");

  const searchToggleBtn = screen.getByTestId("map-search-toggle-btn");
  const locateBtn = screen.getByTestId("map-locate-control-btn");
  const zoomInBtn = screen.getByTestId("map-zoom-in-btn");
  const zoomOutBtn = screen.getByTestId("map-zoom-out-btn");
  for (const ctrlBtn of [searchToggleBtn, locateBtn, zoomInBtn, zoomOutBtn]) {
    expect(ctrlBtn.className).toContain("w-10");
    expect(ctrlBtn.className).toContain("h-10");
    expect(ctrlBtn.className).toContain("rounded-xl");
    expect(ctrlBtn.className).toContain("bg-surface/95");
  }

  fireEvent.click(searchToggleBtn);
  const searchExpanded = screen.getByTestId("map-search-expanded");
  expect(searchExpanded).toBeInTheDocument();
  expect(searchExpanded.className).toContain("absolute");
  expect(searchExpanded.className).toContain("start-0");
  expect(searchExpanded.className).toContain("top-0");
  expect(searchExpanded.className).toContain("h-10");
  expect(screen.getByTestId("map-search-suggestions")).toHaveTextContent(
    "Бойницкий замок"
  );
  fireEvent.click(screen.getByTestId("map-search-close-btn"));
  expect(screen.queryByTestId("map-search-expanded")).toBeNull();

  fireEvent.click(locateBtn);
  expect(screen.getByTestId("map-locate-tooltip")).toBeInTheDocument();
  expect(screen.getByTestId("map-manual-gps-toggle-btn")).toHaveTextContent(
    "Указать мою геопозицию кликом на карте"
  );

  // Проверяем Drag-to-Scroll в HorizontalDragScroll: захват поверх дочерней кнопки и блокировка случайного клика после перетягивания
  const dragStrip = screen.getByTestId("test-drag-scroll");
  const chip1Btn = screen.getByText("Чип 1");
  const onChipClick = vi.fn();
  chip1Btn.onclick = onChipClick;
  fireEvent.mouseDown(chip1Btn, { button: 0, clientX: 200, pageX: 200 });
  fireEvent.mouseMove(dragStrip, { clientX: 120, pageX: 120 });
  fireEvent.mouseUp(chip1Btn);
  fireEvent.click(chip1Btn);
  expect(onChipClick).not.toHaveBeenCalled();
  // Обычный клик без перетягивания проходит штатно
  fireEvent.mouseDown(chip1Btn, { button: 0, clientX: 120, pageX: 120 });
  fireEvent.mouseUp(chip1Btn);
  fireEvent.click(chip1Btn);
  expect(onChipClick).toHaveBeenCalledTimes(1);
  fireEvent.wheel(dragStrip, { deltaY: 80, deltaX: 0 });

  fireEvent.click(screen.getByTestId("parking-preset-60"));
  await waitFor(() => {
    expect(onSaveParkingWithTimer).toHaveBeenCalledWith("Парковка группы", 60);
  });

  // 2. Модалка «Сводка погоды» (MorningBriefingModal), переключатель даты, скелетоны, посещенные точки и 1-клик настройка Telegram-бота
  expect(screen.getByText("Сводка погоды")).toBeInTheDocument();
  expect(screen.getByTestId("weather-mode-trip-date-btn")).toHaveTextContent(
    "На 24.10.2026"
  );
  expect(
    screen.getByTestId("weather-mode-trip-date-btn").textContent
  ).not.toContain("На дату маршрута");
  expect(screen.getByTestId("weather-mode-today-btn")).toHaveTextContent(
    "Погода сегодня"
  );
  // Кнопка WhatsApp скрыта флагом SHOW_WHATSAPP_SHARE = false
  expect(screen.queryByTestId("briefing-whatsapp-btn")).toBeNull();

  // Пока идет первичная загрузка — отображаются скелетоны фиксированной высоты (animate-pulse bg-surface-muted rounded-lg)
  const initialCardSkeletons = screen.queryAllByTestId("weather-card-skeleton");
  if (initialCardSkeletons.length > 0) {
    expect(initialCardSkeletons[0].className).toContain("animate-pulse");
    expect(initialCardSkeletons[0].className).toContain("bg-surface-muted");
    expect(initialCardSkeletons[0].className).toContain("rounded-lg");
  }

  await waitFor(() => {
    expect(
      screen.getByText(/В горах на 5°C прохладнее, чем в долине/)
    ).toBeInTheDocument();
  });

  // Предстоящая точка показана в основном списке, а посещенная скрыта в свернутом по умолчанию аккордеоне «Посещенные места (1)»
  expect(screen.getByTestId("upcoming-stops-list")).toHaveTextContent(
    "Бойницкий замок"
  );
  expect(screen.getByTestId("upcoming-stops-list")).not.toHaveTextContent(
    "Тренчинский замок"
  );
  const visitedAccordionBtn = screen.getByTestId(
    "visited-places-accordion-btn"
  );
  expect(visitedAccordionBtn).toHaveTextContent("Посещенные места (1)");
  expect(visitedAccordionBtn).toHaveAttribute("aria-expanded", "false");
  expect(screen.queryByTestId("visited-places-accordion-list")).toBeNull();

  // По клику аккордеон разворачивается и показывает посещенную точку
  fireEvent.click(visitedAccordionBtn);
  expect(visitedAccordionBtn).toHaveAttribute("aria-expanded", "true");
  expect(
    screen.getByTestId("visited-places-accordion-list")
  ).toHaveTextContent("Тренчинский замок");

  // Проверяем фильтрацию посещенных точек при формировании текста для Telegram
  const visitedPlaceObj: Place = {
    ...MOCK_PLACE,
    id: 77,
    name: "Тренчинский замок",
    status: "visited",
  };
  expect(isPlaceVisited(visitedPlaceObj)).toBe(true);
  expect(isPlaceVisited(MOCK_PLACE)).toBe(false);
  const fallbackBriefingText = buildClientFallbackBriefingText(
    {
      day_number: 1,
      date: "2026-10-24",
      title: "День 1",
      region: "Тренчин",
      start_time: "09:00",
    },
    [visitedPlaceObj, MOCK_PLACE]
  );
  expect(fallbackBriefingText).toContain("Бойницкий замок");
  expect(fallbackBriefingText).not.toContain("Тренчинский замок");

  const filteredShare = filterVisitedPlacesFromShareText(
    "1. 09:00–10:30 Тренчинский замок (Старт)\n   Навигация: https://www.google.com/maps/dir/?api=1&destination=48.8,18.0\n2. 11:00–13:00 Бойницкий замок (+30 мин / 25 км)\n   Навигация: https://www.google.com/maps/dir/?api=1&destination=48.7,18.5",
    [visitedPlaceObj]
  );
  expect(filteredShare).not.toContain("Тренчинский замок");
  expect(filteredShare).toContain("Бойницкий замок");

  fireEvent.click(screen.getByTestId("briefing-telegram-btn"));
  await waitFor(() => {
    expect(
      screen.getByText(
        /Сводка погоды и маршрута напрямую отправлена ботом в семейный чат Telegram!/
      )
    ).toBeInTheDocument();
  });

  // Внутри MorningBriefingModal кнопка настройки Telegram удалена (перенесена в TelegramSettingsModal из меню пользователя)
  expect(screen.queryByTestId("briefing-telegram-settings-btn")).toBeNull();

  // В MapToolbar оставлена только одна кнопка «Основной план» (при dimPrimaryRoute=true отображает (40%)), без второй кнопки EyeOff
  expect(screen.getByTestId("primary-plan-layer-btn")).toHaveTextContent(
    "Основной план"
  );
  expect(screen.getByTestId("primary-plan-dim-badge")).toHaveTextContent(
    "(40%)"
  );
  expect(
    screen.queryByText(TRANSLATIONS.ru.dimPrimaryRoute)
  ).not.toBeInTheDocument();

  // Проверяем отдельное модальное окно настройки Telegram (TelegramSettingsModal), пустое поле Chat ID и авто-определение
  expect(sanitizeChatIdInput("-100123456789")).toBe("");
  expect(sanitizeChatIdInput("-5561332063")).toBe("-5561332063");

  const initialChatIdInput = screen.getByTestId(
    "telegram-chat-id-input"
  ) as HTMLInputElement;
  expect(initialChatIdInput.value).toBe("");
  expect(initialChatIdInput.placeholder).toBe("Определится автоматически");
  expect(initialChatIdInput.className).toContain("min-w-[160px]");

  const tokenInput = screen.getByTestId(
    "telegram-bot-token-input"
  ) as HTMLInputElement;
  fireEvent.change(tokenInput, { target: { value: "999888:BOT_TOKEN" } });
  fireEvent.click(screen.getByTestId("telegram-detect-chat-btn"));
  await waitFor(() => {
    const chatIdInput = screen.getByTestId(
      "telegram-chat-id-input"
    ) as HTMLInputElement;
    expect(chatIdInput.value).toBe("-100777888999");
    expect(
      screen.getByText(/Найден чат: «Семья • Словакия 2026» \(ID: -100777888999\)/)
    ).toBeInTheDocument();
  });
  fireEvent.click(screen.getByTestId("telegram-evening-enabled-checkbox"));
  fireEvent.change(screen.getByTestId("telegram-evening-time-input"), {
    target: { value: "20:30" },
  });
  fireEvent.click(screen.getByTestId("telegram-save-test-btn"));
  await waitFor(() => {
    expect(
      screen.getByText(
        /Настройки сохранены, тестовая сводка успешно отправлена в Telegram/
      )
    ).toBeInTheDocument();
  });

  // Проверяем защиту от ошибки 400 Bad Request (усечение текста до <= 1500 символов без длинных URL)
  const rawLongText = Array.from(
    { length: 40 },
    (_, i) =>
      `${i + 1}. 09:00 Точка ${i + 1}\n   Навигация: https://www.google.com/maps/dir/?api=1&destination=48.7,18.5`
  ).join("\n");
  const compacted = compactTextForTelegramShare(rawLongText, 1500);
  expect(compacted.length).toBeLessThanOrEqual(1500);
  expect(compacted).not.toContain("Навигация: http");

  // 3. Погодный радар (+8°C • 65% умеренный дождь (1.8 мм) + плашка крытой альтернативы) и векторная иконка М|Ж (RestroomWcIcon)
  expect(screen.getByTestId("weather-badge-42")).toHaveTextContent(
    "+8°C • 65% умеренный дождь (1.8 мм)"
  );
  expect(
    screen.getByTestId("weather-rain-advisory-42")
  ).toHaveTextContent("Дождь на открытой точке — крытая альтернатива / термы");
  expect(screen.getAllByTestId("restroom-wc-icon").length).toBeGreaterThanOrEqual(
    2
  );

  // 4. Кнопка [[SVG Кофе] + [SVG М|Ж] по пути] в MapToolbar (без слова WC) и выбор санитарной остановки в радиусе 5 км
  const wcCoffeeBtn = screen.getByTestId("wc-coffee-filter-btn");
  expect(wcCoffeeBtn).toHaveTextContent("+");
  expect(wcCoffeeBtn).toHaveTextContent("по пути");
  expect(wcCoffeeBtn.textContent).not.toContain("WC");
  expect(screen.getByTestId("wc-coffee-corridor-bar")).toHaveTextContent(
    "Salaš Krajinka"
  );
  fireEvent.click(screen.getByText("(1.4 км)"));
  expect(onSelectPitStop).toHaveBeenCalledWith(gastroPlace);

  // 5. Гастро-шпаргалка «Что заказать здесь (Шпаргалка по меню)» для Salaš Krajinka
  expect(screen.getByTestId("gastro-cheat-sheet")).toHaveTextContent(
    "Что заказать здесь (Шпаргалка по меню)"
  );
  expect(screen.getByTestId("gastro-cheat-sheet")).toHaveTextContent(
    "Bryndzové halušky so slaninou"
  );

  // 6. Если дата маршрута совпадает с сегодняшней календарной датой (routeDateIso === todayIso), переключатель дат скрыт
  const todayIso = getTodayIso();
  const { unmount: unmountSameDay } = render(
    <MorningBriefingModal
      tripSlug="slovakia-2026"
      dayPlan={{
        day_number: 2,
        date: todayIso,
        title: "Сегодняшний маршрут",
        region: "Липтов",
        start_time: "09:00",
      }}
      places={[MOCK_PLACE]}
      isOpen={true}
      onClose={vi.fn()}
    />
  );
  expect(screen.getAllByTestId("weather-date-switcher-bar")).toHaveLength(1);
  unmountSameDay();

  windowOpenSpy.mockRestore();
}

describe("PlaceCardModal, GeminiChatDrawer, StatsExportModal и MapPreviewOverlay", () => {
  it(
    "открывает PlaceCardModal, загружает .md гид и переключает вкладки Впечатления и Расходы",
    testPlaceCardModalTabsScenario
  );
  it(
    "отправляет вопрос в GeminiChatDrawer и рендерит StatsExportModal",
    testChatAndStatsModalsScenario
  );
  it(
    "рендерит MarkdownRenderer и проверяет диалог ввода имени, гео-вставку и выбор навигатора в MapPreviewOverlay",
    testMapPreviewOverlayAndMarkdownRendererScenario
  );
  it(
    "проверяет Погодный радар, Утреннюю сводку (WhatsApp/Telegram), Таймер паркомата, фильтр WC + Кофе по пути и Гастро-шпаргалку",
    testStage2WeatherBriefingParkingGastroScenario
  );
});
