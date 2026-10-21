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
  stripMarkdownForSpeech,
} from "../utils/navigationLinks";
import { isLocalDev } from "../utils/env";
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
