/**
 * @module __tests__/utils_and_hooks.test
 * Модульные тесты для утилит навигации (`navigationLinks.ts`), локализации (`translations.ts`)
 * и пользовательских хуков (`useThemeAndDirection`, `useSpeechGuide`).
 */
import { renderHook, act } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { getDirectionForLocale, TRANSLATIONS } from "../i18n/translations";
import {
  buildNavigationLinks,
  calculateDistanceMeters,
  computeRouteSegmentStats,
  stripMarkdownForSpeech,
} from "../utils/navigationLinks";
import { isLocalDev } from "../utils/env";
import {
  getGastroCheatSheetItems,
  isGastroPlace,
} from "../utils/gastroCheatSheet";
import {
  computeParkingTimerState,
  useParkingTimer,
} from "../hooks/useParkingTimer";
import { useThemeAndDirection } from "../hooks/useThemeAndDirection";
import { useSpeechGuide } from "../hooks/useSpeechGuide";

/**
 * Тест 1: Проверяет корректность формирования Deep Links для Waze, Google Maps (авто и пешком) и Mapy.cz.
 */
export function testBuildNavigationLinksScenario(): void {
  const links = buildNavigationLinks(48.7799, 18.5775, {
    waypoints: [{ lat: 48.5918, lng: 17.8272 }],
    parkingCoords: { lat: 48.7795, lng: 18.577 },
    transportMode: "walking",
  });
  expect(links.waze).toContain("waze.com/ul?ll=48.7795,18.577");
  expect(links.googleDriving).toContain("destination=48.7795,18.577");
  expect(links.googleDriving).toContain("waypoints=48.5918,17.8272");
  expect(links.walkingFromParkingUrl).toContain("origin=48.7795,18.577");
  expect(links.walkingFromParkingUrl).toContain("travelmode=walking");
  expect(links.mapyCz).toContain("turisticka?x=18.5775&y=48.7799");

  const segmentLinks = buildNavigationLinks(48.8945, 18.0444, {
    origin: { lat: 48.1486, lng: 17.1077 },
    waypoints: [{ lat: 48.7556, lng: 17.8992 }],
  });
  expect(segmentLinks.googleDriving).toContain("origin=48.1486,17.1077");

  const stats = computeRouteSegmentStats(
    [
      { id: 1, lat: 48.1486, lng: 17.1077 } as never,
      { id: 2, lat: 48.7556, lng: 17.8992 } as never,
      { id: 3, lat: 48.8945, lng: 18.0444 } as never,
    ],
    [
      {
        place_id: 1,
        name: "A",
        eta: "09:00",
        etd: "09:30",
        planned_duration_min: 30,
        drive_from_prev_min: 0,
        distance_from_prev_km: 0,
        lat: 48.1486,
        lng: 17.1077,
        sunset_time: "16:45",
        close_time: null,
        requires_daylight: false,
        has_conflict: false,
        conflict_type: null,
        conflict_reason: null,
        recommended_postpone_day: null,
        recommended_postpone_detour_km: null,
      },
      {
        place_id: 2,
        name: "B",
        eta: "10:15",
        etd: "11:00",
        planned_duration_min: 45,
        drive_from_prev_min: 45,
        distance_from_prev_km: 38.4,
        lat: 48.7556,
        lng: 17.8992,
        sunset_time: "16:45",
        close_time: null,
        requires_daylight: false,
        has_conflict: false,
        conflict_type: null,
        conflict_reason: null,
        recommended_postpone_day: null,
        recommended_postpone_detour_km: null,
      },
      {
        place_id: 3,
        name: "C",
        eta: "11:27",
        etd: "12:30",
        planned_duration_min: 60,
        drive_from_prev_min: 27,
        distance_from_prev_km: 25.6,
        lat: 48.8945,
        lng: 18.0444,
        sunset_time: "16:45",
        close_time: null,
        requires_daylight: false,
        has_conflict: false,
        conflict_type: null,
        conflict_reason: null,
        recommended_postpone_day: null,
        recommended_postpone_detour_km: null,
      },
    ]
  );
  expect(stats.pointCount).toBe(3);
  expect(stats.driveMin).toBe(72);
  expect(stats.distanceKm).toBe(64);
  expect(stats.formattedSummary).toBe("3 т. • 1 ч 12 м • 64 км");
}

/**
 * Тест 2: Проверяет очистку Markdown-символов (`#`, `**`, `[text](url)`) перед передачей текста в синтезатор речи TTS.
 */
export function testStripMarkdownForSpeechScenario(): void {
  const raw =
    "# Бойницкий замок\n\nЭто **очень** красивый [замок](https://castle.sk)!";
  const clean = stripMarkdownForSpeech(raw);
  expect(clean).toBe("Бойницкий замок. Это очень красивый замок!");
}

/**
 * Тест 3: Проверяет расчет расстояния в метрах между двумя GPS-точками по формуле гаверсинуса.
 */
export function testCalculateDistanceMetersScenario(): void {
  const dist = calculateDistanceMeters(48.7799, 18.5775, 48.7799, 18.5775);
  expect(dist).toBeCloseTo(0, 1);
  expect(isLocalDev()).toBe(true);
}

/**
 * Тест 4: Проверяет возврат `dir="rtl"` для иврита (`he`) и `dir="ltr"` для русского языка (`ru`).
 */
export function testGetDirectionForLocaleScenario(): void {
  expect(getDirectionForLocale("ru")).toBe("ltr");
  expect(getDirectionForLocale("he")).toBe("rtl");
  expect(TRANSLATIONS.he.saveParking).toContain("איפה חנינו");
}

/**
 * Тест 5: Проверяет переключение цветовой темы (`light`/`dark`) и установку атрибута `dir="rtl"` на `<html>` через хук `useThemeAndDirection`.
 */
export function testUseThemeAndDirectionScenario(): void {
  const { result } = renderHook(() => useThemeAndDirection());
  expect(result.current.dir).toBe("ltr");

  act(() => {
    result.current.setLocale("he");
  });
  expect(result.current.dir).toBe("rtl");
  expect(document.documentElement.getAttribute("dir")).toBe("rtl");

  const initialTheme = result.current.theme;
  act(() => {
    result.current.toggleTheme();
  });
  expect(result.current.theme).not.toBe(initialTheme);
}

/**
 * Тест 6: Проверяет запуск и остановку голосового плеера Web Speech API через хук `useSpeechGuide`.
 */
export function testUseSpeechGuideScenario(): void {
  const speakSpy = vi.spyOn(window.speechSynthesis, "speak");
  const cancelSpy = vi.spyOn(window.speechSynthesis, "cancel");

  const { result } = renderHook(() => useSpeechGuide());
  act(() => {
    result.current.playText("# Заголовок\nТекст рассказа");
  });
  expect(speakSpy).toHaveBeenCalled();
  expect(result.current.isPlaying).toBe(true);

  act(() => {
    result.current.stopSpeech();
  });
  expect(cancelSpy).toHaveBeenCalled();
  expect(result.current.isPlaying).toBe(false);
}

/**
 * Тест 7: Проверяет расчет таймера оплаченной парковки (`computeParkingTimerState` / `useParkingTimer`),
 * генерацию Persistent Toast за 15 минут до истечения и гастро-шпаргалку (`gastroCheatSheet.ts`).
 */
export function testParkingTimerAndGastroCheatSheetScenario(): void {
  const nowMs = Date.parse("2026-10-24T12:00:00Z");
  const active42 = computeParkingTimerState("2026-10-24T12:42:00Z", nowMs);
  expect(active42.remainingMinutes).toBe(42);
  expect(active42.countdownLabel).toBe("Парковка: осталось 42 мин");
  expect(active42.isWarning15m).toBe(false);

  const warn15 = computeParkingTimerState("2026-10-24T12:15:00Z", nowMs);
  expect(warn15.remainingMinutes).toBe(15);
  expect(warn15.isWarning15m).toBe(true);
  expect(warn15.isExpired).toBe(false);

  const expired = computeParkingTimerState("2026-10-24T11:55:00Z", nowMs);
  expect(expired.isExpired).toBe(true);
  expect(expired.countdownLabel).toBe("Парковка: время истекло!");

  // Проверяем отправку Persistent Toast за 15 минут до окончания парковки с кнопкой «Пешком к машине»
  const onNotify = vi.fn();
  const in12MinIso = new Date(Date.now() + 12 * 60000).toISOString();
  renderHook(() =>
    useParkingTimer(
      {
        id: 77,
        slug: "parking-pin",
        name: "Парковка группы",
        lat: 48.7799,
        lng: 18.5775,
        day_number: 1,
        sort_order: 1,
        layer_category: "parking",
        status: "planned",
        is_active_in_route: false,
        is_unplanned: true,
        skip_reason: null,
        postponed_from_day: null,
        postponed_to_day: null,
        open_time: null,
        close_time: null,
        requires_daylight: false,
        planned_duration_min: 0,
        external_links: [],
        arrived_at: null,
        departed_at: in12MinIso,
        actual_duration_min: null,
        rating: null,
        user_review: null,
        photos: [],
        force_keep_despite_conflict: false,
        created_by: "Марина",
        updated_by: "Марина",
        updated_at: "2026-10-24T12:00:00Z",
      },
      onNotify
    )
  );
  expect(onNotify).toHaveBeenCalledWith(
    "Внимание: оплаченное время парковки заканчивается через 15 минут!",
    expect.objectContaining({
      persistent: true,
      actionLabel: "Пешком к машине",
    })
  );

  // Проверяем гастрономический разговорник (Шпаргалка по меню) для сыроварен, кафе и колыб
  expect(isGastroPlace("snack", "Кофейня")).toBe(true);
  expect(isGastroPlace("meal", "Koliba")).toBe(true);
  expect(isGastroPlace("attraction", "Бойницкий замок")).toBe(false);

  const salasDishes = getGastroCheatSheetItems("Salaš Krajinka", "snack", "");
  expect(salasDishes.length).toBeGreaterThanOrEqual(3);
  expect(salasDishes[0].localName).toContain("Bryndzové halušky");
  expect(salasDishes[0].pricePerPerson).toContain("€");
}

describe("Утилиты навигации и обработки Markdown", () => {
  it(
    "генерирует ссылки 1-клик навигации для Waze, Google Maps и Mapy.cz",
    testBuildNavigationLinksScenario
  );
  it(
    "очищает Markdown-разметку для синтеза речи TTS",
    testStripMarkdownForSpeechScenario
  );
  it(
    "вычисляет расстояние в метрах между двумя точками",
    testCalculateDistanceMetersScenario
  );
  it(
    "вычисляет таймер паркомата, триггерит 15-минутный Persistent Toast и формирует гастро-шпаргалку",
    testParkingTimerAndGastroCheatSheetScenario
  );
});

describe("Локализация и хук темы/направления (RTL / LTR)", () => {
  it(
    "возвращает корректное направление текста для русского и иврита",
    testGetDirectionForLocaleScenario
  );
  it(
    "переключает тему light/dark и атрибут dir='rtl' при выборе иврита",
    testUseThemeAndDirectionScenario
  );
  it(
    "запускает и останавливает озвучивание через useSpeechGuide",
    testUseSpeechGuideScenario
  );
});
