/**
 * Кастомный React-хук для управления цветовой темой (Light / Dark) и направлением интерфейса (LTR / RTL).
 * Синхронизирует выбранную тему с `<meta name="color-scheme">` и `localStorage` по стандарту
 * `dark-mode-toggle`, а выбранный язык (`ru` / `he`) — с атрибутами `lang` и `dir="ltr|rtl"` на `<html>`.
 */
import { useEffect, useState } from "react";
import {
  getDirectionForLocale,
  TRANSLATIONS,
  TranslationDictionary,
} from "../i18n/translations";
import { SupportedLocale } from "../types";

export type ColorSchemeMode = "light" | "dark";

export interface ThemeAndDirectionState {
  theme: ColorSchemeMode;
  toggleTheme: () => void;
  locale: SupportedLocale;
  dir: "ltr" | "rtl";
  setLocale: (loc: SupportedLocale) => void;
  t: TranslationDictionary;
}

/**
 * Управляет переключением светлой/темной темы и локали (`ru` -> `ltr`, `he` -> `rtl`).
 *
 * @returns Объект состояния темы, направления `dir`, словаря переводов `t` и функций переключения.
 */
export function useThemeAndDirection(): ThemeAndDirectionState {
  const [theme, setTheme] = useState<ColorSchemeMode>(() => {
    try {
      const saved = localStorage.getItem("color-scheme");
      if (saved === "dark" || saved === "light") return saved;
    } catch {
      /* ignore */
    }
    return window.matchMedia?.("(prefers-color-scheme: dark)").matches
      ? "dark"
      : "light";
  });

  const [locale, setLocale] = useState<SupportedLocale>(() => {
    try {
      const saved = localStorage.getItem("trippilot-locale");
      if (saved === "he" || saved === "ru") return saved;
    } catch {
      /* ignore */
    }
    return "ru";
  });

  const dir = getDirectionForLocale(locale);

  useEffect(() => {
    const root = document.documentElement;
    root.classList.toggle("dark", theme === "dark");
    root.classList.toggle("light", theme === "light");

    const meta = document.querySelector('meta[name="color-scheme"]');
    const sysDark = window.matchMedia?.("(prefers-color-scheme: dark)").matches;
    const sysScheme: ColorSchemeMode = sysDark ? "dark" : "light";

    try {
      if (theme === sysScheme) {
        localStorage.removeItem("color-scheme");
        if (meta) meta.setAttribute("content", "light dark");
      } else {
        localStorage.setItem("color-scheme", theme);
        if (meta) meta.setAttribute("content", theme);
      }
    } catch {
      if (meta) meta.setAttribute("content", theme);
    }
  }, [theme]);

  useEffect(() => {
    const root = document.documentElement;
    root.setAttribute("dir", dir);
    root.setAttribute("lang", locale);
    try {
      localStorage.setItem("trippilot-locale", locale);
    } catch {
      /* ignore */
    }
  }, [locale, dir]);

  const toggleTheme = () => {
    setTheme((prev) => (prev === "dark" ? "light" : "dark"));
  };

  return {
    theme,
    toggleTheme,
    locale,
    dir,
    setLocale,
    t: TRANSLATIONS[locale],
  };
}
