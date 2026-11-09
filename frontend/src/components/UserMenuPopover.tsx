/**
 * Компонент круглой кнопки профиля пользователя и выпадающего меню `UserMenuPopover`.
 * Располагается в правом верхнем углу `HeaderBar`:
 * - Когда пользователь не авторизован — круглая кнопка с векторной SVG-иконкой пользователя;
 * - После входа через Google — круглая аватарка (`picture_url`) с fallback-инициалами.
 * Внутри меню сверху вниз:
 * 1. Ряд из 3 небольших круглых кнопок: [Вход через Google (G) / Выход (LogOut)], [Язык RU / עב], [Тема Sun / Moon].
 * 2. Пункт «Поездки» с открывающимся подменю `TripsSubmenuList` (поиск, «+ Новая поездка», звездочки).
 * 3. Пункт «Настройка Telegram» (открывает `TelegramSettingsModal`).
 */
import React, { useEffect, useRef, useState } from "react";
import {
  ChevronRight,
  Compass,
  LogOut,
  Moon,
  Send,
  Sun,
  User,
} from "lucide-react";
import { SupportedLocale, TripSettings, UserAccount } from "../types";
import { TripsSubmenuList } from "./TripsSubmenuList";

/**
 * Векторная цветная SVG-иконка логотипа Google («G»).
 *
 * @param props Свойства SVG-элемента.
 * @returns JSX SVG-элемент буквы G в фирменных цветах Google.
 */
export const GoogleGIcon: React.FC<{ className?: string }> = ({
  className = "w-4 h-4",
}) => (
  <svg
    viewBox="0 0 24 24"
    aria-hidden="true"
    data-testid="google-g-svg-icon"
    className={className}
  >
    <path
      fill="#4285F4"
      d="M23.49 12.27c0-.79-.07-1.54-.19-2.27H12v4.51h6.47c-.29 1.48-1.14 2.73-2.4 3.58v3h3.86c2.26-2.09 3.56-5.17 3.56-8.82z"
    />
    <path
      fill="#34A853"
      d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.86-3c-1.08.72-2.45 1.16-4.07 1.16-3.13 0-5.78-2.11-6.73-4.96H1.29v3.09C3.26 21.3 7.31 24 12 24z"
    />
    <path
      fill="#FBBC05"
      d="M5.27 14.29c-.25-.72-.38-1.49-.38-2.29s.14-1.57.38-2.29V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.98-3.09z"
    />
    <path
      fill="#EA4335"
      d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.98 3.09c.95-2.85 3.6-4.96 6.73-4.96z"
    />
  </svg>
);

export interface UserMenuPopoverProps {
  userAccount: UserAccount | null;
  onGoogleLogin: () => Promise<void> | void;
  onLogout: () => Promise<void> | void;
  trips: TripSettings[];
  activeTripSlug: string;
  onSelectTrip: (slug: string) => void;
  onOpenNewTrip: () => void;
  onOpenTelegramSettings: () => void;
  theme: "light" | "dark";
  onToggleTheme: () => void;
  locale: SupportedLocale;
  onChangeLocale: (loc: SupportedLocale) => void;
  newTripLabel?: string;
}

/**
 * Вычисляет 1–2 заглавных инициала из имени или почты пользователя для fallback-аватара.
 *
 * @param name Имя пользователя.
 * @param email Почта пользователя.
 * @returns Строка из 1–2 заглавных символов.
 */
export function getUserInitials(name?: string | null, email?: string | null): string {
  const source = (name || email || "U").trim();
  const parts = source.split(/\s+/).filter(Boolean);
  if (parts.length >= 2) {
    return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  }
  return source.slice(0, 2).toUpperCase();
}

/**
 * Отображает круглую кнопку аккаунта в стиле Chrome и выпадающее меню пользователя.
 *
 * @param props Свойства `UserMenuPopoverProps`.
 * @returns JSX-элемент меню пользователя.
 */
export const UserMenuPopover: React.FC<UserMenuPopoverProps> = ({
  userAccount,
  onGoogleLogin,
  onLogout,
  trips,
  activeTripSlug,
  onSelectTrip,
  onOpenNewTrip,
  onOpenTelegramSettings,
  theme,
  onToggleTheme,
  locale,
  onChangeLocale,
  newTripLabel = "Новая поездка",
}) => {
  const [isOpen, setIsOpen] = useState(false);
  const [showTripsSubmenu, setShowTripsSubmenu] = useState(false);
  const [avatarLoadError, setAvatarLoadError] = useState(false);
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    setAvatarLoadError(false);
  }, [userAccount?.picture_url]);

  useEffect(() => {
    if (!isOpen) return;
    const handleOutsideClick = (e: MouseEvent) => {
      if (
        containerRef.current &&
        !containerRef.current.contains(e.target as Node)
      ) {
        setIsOpen(false);
        setShowTripsSubmenu(false);
      }
    };
    window.addEventListener("mousedown", handleOutsideClick);
    return () => window.removeEventListener("mousedown", handleOutsideClick);
  }, [isOpen]);

  const showPicture = Boolean(
    userAccount?.picture_url && !avatarLoadError
  );

  return (
    <div ref={containerRef} className="relative inline-block">
      {/* Круглая кнопка аккаунта в правом верхнем углу */}
      <button
        type="button"
        onClick={() => {
          setIsOpen((prev) => !prev);
          setShowTripsSubmenu(false);
        }}
        aria-label="Аккаунт и меню пользователя"
        aria-expanded={isOpen}
        data-testid="user-account-button"
        title={
          userAccount
            ? `${userAccount.name} (${userAccount.email})`
            : "Профиль и настройки"
        }
        className="w-8 h-8 rounded-full bg-surface hover:bg-muted text-foreground border border-border flex items-center justify-center overflow-hidden shadow-sm transition-colors focus:outline-none focus:ring-2 focus:ring-primary/50"
      >
        {userAccount ? (
          showPicture ? (
            <img
              src={userAccount.picture_url!}
              alt={userAccount.name}
              onError={() => setAvatarLoadError(true)}
              data-testid="user-avatar-img"
              className="w-full h-full object-cover"
            />
          ) : (
            <span
              data-testid="user-avatar-initials"
              className="text-xs font-bold text-primary"
            >
              {getUserInitials(userAccount.name, userAccount.email)}
            </span>
          )
        ) : (
          <User className="w-4 h-4 text-primary" />
        )}
      </button>

      {isOpen && (
        <div
          role="menu"
          aria-label="Меню пользователя"
          data-testid="user-menu-popover"
          className="absolute end-0 mt-2 w-60 bg-card text-foreground border border-border rounded-2xl shadow-2xl p-2.5 z-[900] space-y-2 text-xs"
        >
          {/* Информация об аккаунте после входа */}
          {userAccount && (
            <div
              data-testid="user-account-summary"
              className="px-2 py-1.5 rounded-xl bg-surface border border-border"
            >
              <div className="font-bold text-foreground truncate">
                {userAccount.name}
              </div>
              <div className="text-[11px] text-muted-foreground truncate">
                {userAccount.email}
              </div>
            </div>
          )}

          {/* Верхняя строка — 3 небольшие круглые кнопки в один ряд */}
          <div className="flex items-center justify-around gap-2 px-1 py-1 bg-surface rounded-xl border border-border">
            {userAccount ? (
              <button
                type="button"
                onClick={async () => {
                  await onLogout();
                }}
                aria-label="Выйти из аккаунта Google"
                data-testid="google-logout-btn"
                title={`Выйти (${userAccount.email})`}
                className="w-8 h-8 rounded-full bg-card hover:bg-muted text-red-500 border border-border flex items-center justify-center transition-colors"
              >
                <LogOut className="w-4 h-4" />
              </button>
            ) : (
              <button
                type="button"
                onClick={async () => {
                  await onGoogleLogin();
                }}
                aria-label="Войти через Google"
                data-testid="google-login-btn"
                title="Войти через Google"
                className="w-8 h-8 rounded-full bg-card hover:bg-muted border border-border flex items-center justify-center transition-colors"
              >
                <GoogleGIcon className="w-4 h-4" />
              </button>
            )}

            {/* Круглая небольшая кнопка выбора языка (RU / עב) */}
            <button
              type="button"
              onClick={() => onChangeLocale(locale === "ru" ? "he" : "ru")}
              aria-label="Переключить язык и направление текста"
              data-testid="user-menu-locale-btn"
              title="Переключить язык (RU / עב)"
              className="w-8 h-8 rounded-full bg-card hover:bg-muted text-foreground border border-border flex items-center justify-center font-bold text-[11px] transition-colors"
            >
              <span>{locale === "ru" ? "עב" : "RU"}</span>
            </button>

            {/* Круглая небольшая кнопка выбора цветовой темы (Светлая / Темная) */}
            <button
              type="button"
              onClick={onToggleTheme}
              aria-label="Переключить цветовую тему"
              data-testid="user-menu-theme-btn"
              title={theme === "dark" ? "Светлая тема" : "Темная тема"}
              className="w-8 h-8 rounded-full bg-card hover:bg-muted text-foreground border border-border flex items-center justify-center transition-colors"
            >
              {theme === "dark" ? (
                <Sun className="w-4 h-4 text-amber-500" />
              ) : (
                <Moon className="w-4 h-4 text-primary" />
              )}
            </button>
          </div>

          <div className="border-t border-border pt-1 space-y-1">
            {/* Пункт меню «Поездки» с подменю */}
            <div
              className="relative"
              onMouseEnter={() => setShowTripsSubmenu(true)}
            >
              <button
                type="button"
                onClick={() => setShowTripsSubmenu((v) => !v)}
                data-testid="user-menu-trips-item"
                className="w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-foreground font-semibold transition-colors"
              >
                <span className="inline-flex items-center gap-2">
                  <Compass className="w-4 h-4 text-primary shrink-0" />
                  <span>Поездки</span>
                </span>
                <ChevronRight className="w-3.5 h-3.5 text-muted-foreground shrink-0" />
              </button>

              {showTripsSubmenu && (
                <div className="mt-1 sm:mt-0 sm:absolute sm:end-full sm:top-0 sm:me-1.5 z-[900]">
                  <TripsSubmenuList
                    trips={trips}
                    activeTripSlug={activeTripSlug}
                    onSelectTrip={(slug) => {
                      onSelectTrip(slug);
                      setShowTripsSubmenu(false);
                      setIsOpen(false);
                    }}
                    onOpenNewTrip={() => {
                      setShowTripsSubmenu(false);
                      setIsOpen(false);
                      onOpenNewTrip();
                    }}
                    newTripLabel={newTripLabel}
                  />
                </div>
              )}
            </div>

            {/* Пункт меню «Настройка Telegram» */}
            <button
              type="button"
              onClick={() => {
                setIsOpen(false);
                setShowTripsSubmenu(false);
                onOpenTelegramSettings();
              }}
              data-testid="user-menu-telegram-settings-btn"
              className="w-full flex items-center gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-foreground font-semibold transition-colors text-start"
            >
              <Send className="w-4 h-4 text-primary shrink-0" />
              <span>Настройка Telegram</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
