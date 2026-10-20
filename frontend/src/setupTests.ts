/**
 * Глобальная настройка тестовой среды Vitest + React Testing Library.
 * Подключает матчеры `@testing-library/jest-dom` и моки браузерных API
 * (`window.speechSynthesis`, `window.matchMedia`, `navigator.geolocation`).
 */
import "@testing-library/jest-dom";
import { vi } from "vitest";

if (typeof window !== "undefined") {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });

  Object.defineProperty(window, "speechSynthesis", {
    writable: true,
    value: {
      speak: vi.fn(),
      cancel: vi.fn(),
      pause: vi.fn(),
      resume: vi.fn(),
      getVoices: vi.fn(() => []),
      speaking: false,
      paused: false,
    },
  });

  if (typeof (window as unknown as Record<string, unknown>).SpeechSynthesisUtterance === "undefined") {
    class MockUtterance {
      text: string;
      lang = "ru-RU";
      rate = 1;
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(text: string) {
        this.text = text;
      }
    }
    Object.defineProperty(window, "SpeechSynthesisUtterance", {
      writable: true,
      value: MockUtterance,
    });
  }
}
