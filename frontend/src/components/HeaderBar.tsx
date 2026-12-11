/**
 * Верхняя навигационная панель `HeaderBar`.
 * Архитектура макета (строго в одну строку `flex items-center justify-between flex-nowrap h-14` на всех экранах):
 * - Слева (`header-logo-group`): только логотип и название `TripPilot`.
 * - Справа: единый ряд `[Инструменты (ms-auto flex items-center gap-1.5)] -> [Поездка ▾] -> [Профиль]`.
 * - Адаптивность инструментов:
 *   - На широких экранах (`xl:`): иконки с коротким текстом (`hidden xl:inline`);
 *   - На средних и планшетных экранах (`< xl`): только компактные кнопки с SVG-иконками и `title`;
 *   - На узких мобильных экранах (`< sm`): на виду самые частые кнопки (`Где [Car]?`, `ИИ-Штурман`),
 *     а остальные (`Рядом со мной`, `Кофе+WC по пути`, `Бюджет`) доступны в компактном выпадающем меню `[MoreHorizontal]` с `z-[900]`.
 */
import React, { useEffect, useRef, useState } from "react";
import {
  Bot,
  Car,
  Clock,
  Coffee,
  Compass,
  Loader2,
  MapPin,
  MoreHorizontal,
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
import { WcRestroomIcon } from "./PlaceLayerSelector";
import { TripActionsMenu } from "./TripActionsMenu";
import { UserMenuPopover } from "./UserMenuPopover";
import {
  DayHotelQuickPopover,
  HeaderHotelQuickContext,
} from "./itinerary/DayHotelQuickPopover";

export interface HeaderBarProps {
  trips: TripSettings[];
  activeTripSlug: string;
  onSelectTrip: (slug: string) => void;
  onCreateTrip: (name: string) => Promise<void>;
  onOpenCreateTripWizard?: () => void;
  onOpenTripHub?: () => void;
  onOpenCityImportsModal?: () => void;
  onOpenEditTripSettings?: () => void;
  onImportKml: (file: File) => Promise<void>;
  onEnrichPlacesAi?: () => Promise<void>;
  activeUser?: ParticipantName;
  onSelectUser?: (user: ParticipantName) => void;
  userAccount?: UserAccount | null;
  onGoogleLogin?: () => Promise<void> | void;
  onLogout?: () => Promise<void> | void;
  onOpenTelegramSettings?: () => void;
  hotelNavContext?: HeaderHotelQuickContext | null;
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
  onOpenCreateTripWizard,
  onOpenTripHub,
  onOpenCityImportsModal,
  onOpenEditTripSettings,
  onImportKml,
  onEnrichPlacesAi,
  userAccount = null,
  onGoogleLogin = () => {},
  onLogout = () => {},
  onOpenTelegramSettings = () => {},
  hotelNavContext = null,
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
  const mobileToolsRef = useRef<HTMLDivElement | null>(null);
  const [showNewTripPrompt, setShowNewTripPrompt] = useState(false);
  const [newTripName, setNewTripName] = useState("");
  const [isMobileToolsOpen, setIsMobileToolsOpen] = useState(false);

  useEffect(() => {
    if (!isMobileToolsOpen) return;
    const handleOutsideClick = (e: MouseEvent) => {
      if (
        mobileToolsRef.current &&
        !mobileToolsRef.current.contains(e.target as Node)
      ) {
        setIsMobileToolsOpen(false);
      }
    };
    window.addEventListener("mousedown", handleOutsideClick);
    return () => window.removeEventListener("mousedown", handleOutsideClick);
  }, [isMobileToolsOpen]);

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
    <header
      data-testid="header-bar"
      className="sticky top-0 z-[700] w-full h-14 bg-card border-b border-border px-3 shadow-sm relative"
    >
      <div
        data-testid="header-bar-row"
        className="flex items-center justify-between flex-nowrap h-14 gap-2"
      >
        {/* 1. Слева — логотип TripPilot (клик открывает Trip Hub, если подключен) */}
        <div
          data-testid="header-logo-group"
          className="flex items-center gap-2 shrink-0"
        >
          {onOpenTripHub ? (
            <button
              type="button"
              data-testid="header-open-hub-btn"
              onClick={onOpenTripHub}
              title="Открыть Trip Hub и Архив поездок"
              className="inline-flex items-center gap-1.5 font-bold text-base text-primary hover:opacity-85 tracking-tight whitespace-nowrap"
            >
              <Compass className="w-4 h-4 shrink-0" />
              <span>{t.appTitle}</span>
            </button>
          ) : (
            <span className="inline-flex items-center gap-1.5 font-bold text-base text-primary tracking-tight whitespace-nowrap">
              <Compass className="w-4 h-4 shrink-0" />
              <span>{t.appTitle}</span>
            </span>
          )}

          <input
            ref={fileInputRef}
            type="file"
            accept=".kml,.kmz"
            data-testid="kml-file-input"
            onChange={handleFileChange}
            className="hidden"
          />
        </div>

        {/* 2. Блок инструментов прижат вправо (ms-auto flex items-center gap-1.5) вплотную перед выбором поездки и профилем */}
        <div
          data-testid="header-tools-group"
          className="ms-auto flex items-center gap-1.5 flex-nowrap shrink-0"
        >
          {/* Быстрая навигация к жилью активного дня: непосредственно ПЕРЕД кнопкой «Где машина?» */}
          {hotelNavContext && (
            <DayHotelQuickPopover
              activeDay={hotelNavContext.activeDay}
              bookings={hotelNavContext.bookings}
              places={hotelNavContext.places}
              locale={locale}
              onFocusHotelOnMapAndDetails={
                hotelNavContext.onFocusHotelOnMapAndDetails
              }
              onAddHotelToCurrentDay={hotelNavContext.onAddHotelToCurrentDay}
            />
          )}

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
            <span className="hidden xl:inline">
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

          {/* Рядом со мной (на < sm прячется в выпадающее меню [•••]) */}
          <button
            type="button"
            data-testid="header-near-me-btn"
            onClick={() => onToggleNearMe?.()}
            title={t.nearMe}
            aria-label={t.nearMe}
            aria-pressed={nearMeMode}
            className={`hidden sm:inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold shrink-0 border transition-colors ${
              nearMeMode
                ? "bg-accent text-primary-foreground border-primary"
                : "bg-surface hover:bg-muted text-primary border-border"
            }`}
          >
            <MapPin className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden xl:inline">{t.nearMe}</span>
          </button>

          {/* Санитарные остановки: Кофе + М|Ж по пути (на < sm прячется в выпадающее меню [•••]) */}
          <button
            type="button"
            onClick={() => onToggleWcCoffeeCorridor?.()}
            data-testid="wc-coffee-filter-btn"
            aria-label="Санитарные остановки по пути"
            aria-pressed={wcCoffeeCorridorMode}
            title="Найти ближайшие по курсу движения кафе, заправки или салаши с туалетом и кофе в радиусе 5 км"
            className={`hidden sm:inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold shrink-0 border transition-colors ${
              wcCoffeeCorridorMode
                ? "bg-accent text-primary-foreground border-primary"
                : "bg-surface hover:bg-muted text-primary border-border"
            }`}
          >
            <Coffee className="w-3.5 h-3.5 shrink-0" />
            <span>+</span>
            <WcRestroomIcon className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden xl:inline">по пути</span>
          </button>

          {/* Бюджет (на < sm прячется в выпадающее меню [•••]) */}
          <button
            type="button"
            data-testid="header-budget-btn"
            onClick={() => onOpenStats(null)}
            title={`Бюджет и статистика расходов (${totalSpentEur.toFixed(2)} €)`}
            aria-label="Бюджет и статистика расходов"
            className="hidden sm:inline-flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold shrink-0 transition-colors"
          >
            <Wallet className="w-3.5 h-3.5 text-green-500 shrink-0" />
            <span className="hidden xl:inline">{totalSpentEur.toFixed(2)} €</span>
          </button>

          {activeAiTaskLabel && (
            <div
              role="status"
              aria-live="polite"
              className="inline-flex items-center gap-1.5 bg-surface text-primary border border-primary rounded-lg px-2 py-1 text-xs font-semibold animate-pulse shrink-0"
            >
              <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
              <span className="hidden xl:inline truncate max-w-[160px]">
                {activeAiTaskLabel}
              </span>
            </div>
          )}

          {/* ИИ-штурман Gemini (всегда на виду) */}
          <button
            type="button"
            data-testid="header-ai-copilot-btn"
            onClick={onOpenChat}
            title={t.aiCoPilot}
            aria-label={t.aiCoPilot}
            className="inline-flex items-center gap-1 bg-accent text-primary-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold shadow-sm shrink-0 transition-colors"
          >
            <Bot className="w-3.5 h-3.5 shrink-0" />
            <span className="hidden xl:inline">{t.aiCoPilot}</span>
          </button>

          {/* На узких мобильных экранах (< sm): компактная кнопка [•••] для остальных инструментов */}
          <div ref={mobileToolsRef} className="relative inline-block sm:hidden">
            <button
              type="button"
              data-testid="header-mobile-tools-btn"
              aria-label="Дополнительные инструменты"
              aria-expanded={isMobileToolsOpen}
              title="Инструменты (Рядом со мной, Кофе+WC, Бюджет)"
              onClick={() => setIsMobileToolsOpen((prev) => !prev)}
              className={`inline-flex items-center justify-center border rounded-lg px-2 py-1.5 text-xs font-semibold shrink-0 transition-colors ${
                isMobileToolsOpen || nearMeMode || wcCoffeeCorridorMode
                  ? "bg-accent text-primary-foreground border-primary"
                  : "bg-surface hover:bg-muted text-foreground border-border"
              }`}
            >
              <MoreHorizontal className="w-4 h-4 shrink-0" />
            </button>

            {isMobileToolsOpen && (
              <div
                role="menu"
                aria-label="Мобильное меню инструментов"
                data-testid="header-mobile-tools-menu"
                className="absolute end-0 top-full mt-2 z-[900] w-56 bg-card text-foreground border border-border rounded-2xl shadow-2xl p-2 space-y-1 text-xs"
              >
                <button
                  type="button"
                  data-testid="mobile-menu-near-me-btn"
                  onClick={() => {
                    onToggleNearMe?.();
                    setIsMobileToolsOpen(false);
                  }}
                  className={`w-full flex items-center gap-2 px-2.5 py-2 rounded-xl font-semibold transition-colors text-start ${
                    nearMeMode
                      ? "bg-accent text-primary-foreground"
                      : "hover:bg-muted text-foreground"
                  }`}
                >
                  <MapPin className="w-4 h-4 shrink-0" />
                  <span>{t.nearMe}</span>
                </button>

                <button
                  type="button"
                  data-testid="mobile-menu-wc-coffee-btn"
                  onClick={() => {
                    onToggleWcCoffeeCorridor?.();
                    setIsMobileToolsOpen(false);
                  }}
                  className={`w-full flex items-center gap-2 px-2.5 py-2 rounded-xl font-semibold transition-colors text-start ${
                    wcCoffeeCorridorMode
                      ? "bg-accent text-primary-foreground"
                      : "hover:bg-muted text-foreground"
                  }`}
                >
                  <Coffee className="w-4 h-4 shrink-0" />
                  <span>+</span>
                  <WcRestroomIcon className="w-4 h-4 shrink-0" />
                  <span>Кофе + WC по пути</span>
                </button>

                <button
                  type="button"
                  data-testid="mobile-menu-budget-btn"
                  onClick={() => {
                    onOpenStats(null);
                    setIsMobileToolsOpen(false);
                  }}
                  className="w-full flex items-center justify-between gap-2 px-2.5 py-2 rounded-xl hover:bg-muted text-foreground font-semibold transition-colors text-start"
                >
                  <span className="inline-flex items-center gap-2">
                    <Wallet className="w-4 h-4 text-green-500 shrink-0" />
                    <span>Бюджет</span>
                  </span>
                  <span className="font-bold">{totalSpentEur.toFixed(2)} €</span>
                </button>
              </div>
            )}
          </div>
        </div>

        {/* 3. Справа вплотную к инструментам: [Активная поездка ▾] -> [Профиль] */}
        <div
          data-testid="header-right-group"
          className="flex items-center gap-1.5 flex-nowrap shrink-0"
        >
          <TripActionsMenu
            trips={trips}
            activeTripSlug={activeTripSlug}
            onSelectTrip={onSelectTrip}
            onOpenNewTrip={() => {
              if (onOpenCreateTripWizard) {
                onOpenCreateTripWizard();
              } else {
                setShowNewTripPrompt((v) => !v);
              }
            }}
            onOpenTripHub={onOpenTripHub}
            onOpenCityImportsModal={onOpenCityImportsModal}
            onOpenEditTripSettings={onOpenEditTripSettings}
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
            onOpenNewTrip={() => {
              if (onOpenCreateTripWizard) {
                onOpenCreateTripWizard();
              } else {
                setShowNewTripPrompt(true);
              }
            }}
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
          className="absolute end-3 top-full mt-1.5 z-[900] w-80 sm:w-96 flex items-center gap-2 bg-card p-2.5 rounded-xl border border-border shadow-2xl"
        >
          <input
            type="text"
            value={newTripName}
            onChange={(e) => setNewTripName(e.target.value)}
            placeholder="Название новой поездки..."
            data-testid="new-trip-name-input"
            className="flex-1 bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs"
          />
          <button
            type="submit"
            className="bg-accent text-primary-foreground px-3 py-1.5 rounded-lg text-xs font-semibold shrink-0"
          >
            Создать
          </button>
        </form>
      )}
    </header>
  );
};
