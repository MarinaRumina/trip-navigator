/**
 * Верхняя навигационная панель `HeaderBar`.
 * Архитектура макета (CSS Flex `order`):
 * - Первая строка слева (`order-1`): Логотип и название `TripPilot`.
 * - Первая строка справа (`order-2 lg:order-3 ms-auto`): Кнопка текущей поездки (`TripActionsMenu`)
 *   и круглая кнопка профиля пользователя (`UserMenuPopover`) — всегда зафиксированы в правом верхнем углу.
 * - Оперативная полоса инструментов (`order-3 lg:order-2 w-full lg:w-auto lg:flex-1 min-w-0`):
 *   горизонтально прокручиваемая и перетаскиваемая (`HorizontalDragScroll`) лента кнопок:
 *   `Где [Car]?`, `Рядом со мной`, `[Кофе + М|Ж по пути]`, сводка бюджета и `ИИ-Штурман`.
 */
import React, { useRef, useState } from "react";
import {
  Bot,
  Car,
  Clock,
  Coffee,
  Compass,
  Loader2,
  MapPin,
  Wallet,
} from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import {
  ParticipantName,
  Place,
  SupportedLocale,
  TripSettings,
  UserAccount,
} from "../types";
import { HorizontalDragScroll } from "./HorizontalDragScroll";
import { WcRestroomIcon } from "./PlaceLayerSelector";
import { TripActionsMenu } from "./TripActionsMenu";
import { UserMenuPopover } from "./UserMenuPopover";

export interface HeaderBarProps {
  trips: TripSettings[];
  activeTripSlug: string;
  onSelectTrip: (slug: string) => void;
  onCreateTrip: (name: string) => Promise<void>;
  onImportKml: (file: File) => Promise<void>;
  onEnrichPlacesAi?: () => Promise<void>;
  activeUser?: ParticipantName;
  onSelectUser?: (user: ParticipantName) => void;
  userAccount?: UserAccount | null;
  onGoogleLogin?: () => Promise<void> | void;
  onLogout?: () => Promise<void> | void;
  onOpenTelegramSettings?: () => void;
  onSaveParking: (note?: string) => Promise<void>;
  onOpenParkingModal?: () => void;
  parkingCountdownLabel?: string | null;
  isParkingWarning?: boolean;
  parkingPlace: Place | null;
  nearMeMode?: boolean;
  onToggleNearMe?: () => void;
  wcCoffeeCorridorMode?: boolean;
  onToggleWcCoffeeCorridor?: () => void;
  totalSpentEur: number;
  onOpenChat: () => void;
  onOpenStats: (dayFilter?: number | null) => void;
  availableDays?: number[];
  theme: "light" | "dark";
  onToggleTheme: () => void;
  locale: SupportedLocale;
  onChangeLocale: (loc: SupportedLocale) => void;
  activeAiTaskLabel?: string | null;
  enrichProgress?: {
    isOpen: boolean;
    stepTitle: string;
    percent: number;
    isFinished?: boolean;
  } | null;
  t: TranslationDictionary;
}

/**
 * Отображает адаптивную верхнюю панель управления поездкой с поддержкой RTL/LTR и семантических токенов.
 *
 * @param props Свойства компонента `HeaderBarProps`.
 * @returns JSX-элемент шапки приложения.
 */
export const HeaderBar: React.FC<HeaderBarProps> = ({
  trips,
  activeTripSlug,
  onSelectTrip,
  onCreateTrip,
  onImportKml,
  onEnrichPlacesAi,
  userAccount = null,
  onGoogleLogin = () => {},
  onLogout = () => {},
  onOpenTelegramSettings = () => {},
  onSaveParking,
  onOpenParkingModal,
  parkingCountdownLabel,
  isParkingWarning = false,
  parkingPlace,
  nearMeMode = false,
  onToggleNearMe,
  wcCoffeeCorridorMode = false,
  onToggleWcCoffeeCorridor,
  totalSpentEur,
  onOpenChat,
  onOpenStats,
  availableDays,
  theme,
  onToggleTheme,
  locale,
  onChangeLocale,
  activeAiTaskLabel,
  enrichProgress,
  t,
}) => {
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [showNewTripPrompt, setShowNewTripPrompt] = useState(false);
  const [newTripName, setNewTripName] = useState("");

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (file) {
      await onImportKml(file);
      e.target.value = "";
    }
  };

  const handleCreateSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newTripName.trim()) return;
    await onCreateTrip(newTripName.trim());
    setNewTripName("");
    setShowNewTripPrompt(false);
  };

  return (
    <header className="sticky top-0 z-30 w-full bg-card border-b border-border px-3 py-1.5 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1.5">
        {/* 1. Всегда слева вверху (order-1): логотип и название TripPilot */}
        <div
          data-testid="header-logo-group"
          className="order-1 flex items-center gap-2 shrink-0"
        >
          <span className="inline-flex items-center gap-1.5 font-bold text-base text-primary tracking-tight">
            <Compass className="w-4 h-4 shrink-0" />
            <span>{t.appTitle}</span>
          </span>

          <input
            ref={fileInputRef}
            type="file"
            accept=".kml"
            data-testid="kml-file-input"
            onChange={handleFileChange}
            className="hidden"
          />
        </div>

        {/* 2. Оперативная полоса инструментов: на больших экранах в центре 1-й строки (lg:order-2), на малых и средних — строкой ниже (order-3 w-full) с Drag-to-Scroll */}
        <div
          data-testid="header-tools-group"
          className="order-3 lg:order-2 w-full lg:w-auto lg:flex-1 min-w-0 pt-1 lg:pt-0 border-t lg:border-t-0 border-border"
        >
          <HorizontalDragScroll
            dataTestId="header-tools-scroll"
            ariaLabel="Оперативная панель инструментов"
            contentClassName="lg:justify-center gap-1.5"
          >
            {/* Единая компактная кнопка парковки: Где [Car]? + живой таймер */}
            <button
              type="button"
              data-testid="header-parking-btn"
              aria-label={t.saveParking}
              title={
                parkingPlace
                  ? `${t.saveParking} / ${t.walkToCar}`
                  : t.saveParking
              }
              onClick={() => {
                if (onOpenParkingModal) {
                  onOpenParkingModal();
                } else {
                  void onSaveParking("Парковка группы");
                }
              }}
              className={`inline-flex items-center gap-1 border rounded-lg px-2.5 py-1.5 text-xs font-semibold shrink-0 transition-colors ${
                isParkingWarning
                  ? "bg-surface text-red-500 border-red-500 animate-pulse"
                  : parkingPlace || parkingCountdownLabel
                  ? "bg-surface hover:bg-muted text-primary border-primary/50"
                  : "bg-surface hover:bg-muted text-foreground border-border"
              }`}
            >
              <span className="hidden sm:inline">
                {locale === "he" ? "איפה" : "Где"}
              </span>
              <Car className="w-3.5 h-3.5 text-primary shrink-0" />
              <span>?</span>
              {parkingCountdownLabel && (
                <span
                  data-testid="parking-countdown-badge"
                  className="inline-flex items-center gap-1 ms-1 ps-1.5 border-s border-border font-bold"
                >
                  <Clock className="w-3 h-3 shrink-0" />
                  <span>{parkingCountdownLabel}</span>
                </span>
              )}
            </button>

            {/* Рядом со мной */}
            <button
              type="button"
              data-testid="header-near-me-btn"
              onClick={() => onToggleNearMe?.()}
              title={t.nearMe}
              aria-label={t.nearMe}
              aria-pressed={nearMeMode}
              className={`inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold shrink-0 border transition-colors ${
                nearMeMode
                  ? "bg-accent text-primary-foreground border-primary"
                  : "bg-surface hover:bg-muted text-primary border-border"
              }`}
            >
              <MapPin className="w-3.5 h-3.5 shrink-0" />
              <span>{t.nearMe}</span>
            </button>

            {/* Санитарные остановки: Кофе + М|Ж по пути */}
            <button
              type="button"
              onClick={() => onToggleWcCoffeeCorridor?.()}
              data-testid="wc-coffee-filter-btn"
              aria-label="Санитарные остановки по пути"
              aria-pressed={wcCoffeeCorridorMode}
              title="Найти ближайшие по курсу движения кафе, заправки или салаши с туалетом и кофе в радиусе 5 км"
              className={`inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold shrink-0 border transition-colors ${
                wcCoffeeCorridorMode
                  ? "bg-accent text-primary-foreground border-primary"
                  : "bg-surface hover:bg-muted text-primary border-border"
              }`}
            >
              <Coffee className="w-3.5 h-3.5 shrink-0" />
              <span>+</span>
              <WcRestroomIcon className="w-3.5 h-3.5 shrink-0" />
              <span>по пути</span>
            </button>

            {/* Бюджет */}
            <button
              type="button"
              onClick={() => onOpenStats(null)}
              title="Бюджет и статистика расходов"
              aria-label="Бюджет и статистика расходов"
              className="inline-flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold shrink-0"
            >
              <Wallet className="w-3.5 h-3.5 text-green-500 shrink-0" />
              <span>{totalSpentEur.toFixed(2)} €</span>
            </button>

            {activeAiTaskLabel && (
              <div
                role="status"
                aria-live="polite"
                className="inline-flex items-center gap-1.5 bg-surface text-primary border border-primary rounded-lg px-2 py-1 text-xs font-semibold animate-pulse shrink-0"
              >
                <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
                <span className="truncate max-w-[180px] sm:max-w-none">
                  {activeAiTaskLabel}
                </span>
              </div>
            )}

            {/* ИИ-штурман Gemini */}
            <button
              type="button"
              onClick={onOpenChat}
              title={t.aiCoPilot}
              aria-label={t.aiCoPilot}
              className="inline-flex items-center gap-1 bg-accent text-primary-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold shadow-sm shrink-0"
            >
              <Bot className="w-3.5 h-3.5 shrink-0" />
              <span className="hidden sm:inline">{t.aiCoPilot}</span>
            </button>
          </HorizontalDragScroll>
        </div>

        {/* 3. Всегда справа вверху (order-2 lg:order-3 ms-auto): Поездка + Круглый профиль пользователя */}
        <div
          data-testid="header-right-group"
          className="order-2 lg:order-3 ms-auto flex items-center gap-1.5 shrink-0"
        >
          <TripActionsMenu
            trips={trips}
            activeTripSlug={activeTripSlug}
            onSelectTrip={onSelectTrip}
            onOpenNewTrip={() => setShowNewTripPrompt((v) => !v)}
            onTriggerKmlUpload={() => fileInputRef.current?.click()}
            onEnrichPlacesAi={onEnrichPlacesAi}
            enrichProgress={enrichProgress}
            onOpenStats={onOpenStats}
            availableDays={availableDays}
            t={t}
          />

          <UserMenuPopover
            userAccount={userAccount}
            onGoogleLogin={onGoogleLogin}
            onLogout={onLogout}
            trips={trips}
            activeTripSlug={activeTripSlug}
            onSelectTrip={onSelectTrip}
            onOpenNewTrip={() => setShowNewTripPrompt(true)}
            onOpenTelegramSettings={onOpenTelegramSettings}
            theme={theme}
            onToggleTheme={onToggleTheme}
            locale={locale}
            onChangeLocale={onChangeLocale}
            newTripLabel={t.newTrip}
          />
        </div>
      </div>

      {showNewTripPrompt && (
        <form
          onSubmit={handleCreateSubmit}
          data-testid="new-trip-form"
          className="mt-2 flex items-center gap-2 bg-surface p-2 rounded-lg border border-border"
        >
          <input
            type="text"
            value={newTripName}
            onChange={(e) => setNewTripName(e.target.value)}
            placeholder="Название новой поездки (например, Татры Весна 2027)"
            data-testid="new-trip-name-input"
            className="flex-1 bg-card text-foreground border border-border rounded px-2.5 py-1 text-xs"
          />
          <button
            type="submit"
            className="bg-accent text-primary-foreground px-3 py-1 rounded text-xs font-semibold"
          >
            Создать
          </button>
        </form>
      )}
    </header>
  );
};
