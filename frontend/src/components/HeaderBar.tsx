/**
 * Верхняя навигационная панель `HeaderBar`.
 * Включает: логотип TripPilot, кнопку 1-клик сохранения парковки («Где мы припарковались»)
 * с таймером паркомата и маршрутом «Пешком к машине», сводку бюджета в EUR, кнопку ИИ-штурмана,
 * единую кнопку и контекстное меню текущей поездки (`TripActionsMenu`) слева от профиля
 * и круглую кнопку аккаунта Google с меню пользователя (`UserMenuPopover`) в правом верхнем углу.
 */
import React, { useRef, useState } from "react";
import {
  Bot,
  Car,
  Clock,
  Compass,
  Loader2,
  Navigation,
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
import { buildNavigationLinks } from "../utils/navigationLinks";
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

  const parkingWalkUrl = parkingPlace
    ? buildNavigationLinks(parkingPlace.lat, parkingPlace.lng).googleWalking
    : null;

  return (
    <header className="sticky top-0 z-30 w-full bg-card border-b border-border px-3 py-2 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {/* Левая группа: логотип TripPilot */}
        <div className="flex items-center gap-2">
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

        {/* Правая группа: парковка, бюджет, ИИ-штурман, меню текущей поездки и круглая кнопка аккаунта */}
        <div className="flex flex-wrap items-center gap-1.5">
          {/* 1-клик сохранение парковки + таймер паркомата + Пешком к машине */}
          <button
            type="button"
            onClick={() => {
              if (onOpenParkingModal) {
                onOpenParkingModal();
              } else {
                void onSaveParking("Парковка группы");
              }
            }}
            className="flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-medium"
          >
            <Car className="w-3.5 h-3.5 text-primary" />
            <span>{t.saveParking}</span>
          </button>

          {parkingCountdownLabel && (
            <button
              type="button"
              onClick={() => onOpenParkingModal?.()}
              data-testid="parking-countdown-badge"
              title="Нажмите для изменения таймера парковки"
              className={`flex items-center gap-1 border rounded-lg px-2 py-1.5 text-xs font-bold transition-colors ${
                isParkingWarning
                  ? "bg-surface text-red-500 border-red-500 animate-pulse"
                  : "bg-surface text-primary border-primary/50"
              }`}
            >
              <Clock className="w-3.5 h-3.5 shrink-0" />
              <span>{parkingCountdownLabel}</span>
            </button>
          )}

          {parkingWalkUrl && (
            <a
              href={parkingWalkUrl}
              target="_blank"
              rel="noreferrer"
              className="flex items-center gap-1 bg-muted hover:bg-surface text-primary border border-border rounded-lg px-2 py-1.5 text-xs font-semibold"
            >
              <Navigation className="w-3.5 h-3.5" />
              <span>{t.walkToCar}</span>
            </a>
          )}

          {/* Бюджет */}
          <button
            type="button"
            onClick={() => onOpenStats(null)}
            className="flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold"
          >
            <Wallet className="w-3.5 h-3.5 text-green-500" />
            <span>{totalSpentEur.toFixed(2)} €</span>
          </button>

          {activeAiTaskLabel && (
            <div
              role="status"
              aria-live="polite"
              className="flex items-center gap-1.5 bg-surface text-primary border border-primary rounded-lg px-2.5 py-1 text-xs font-semibold animate-pulse"
            >
              <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
              <span>{activeAiTaskLabel}</span>
            </div>
          )}

          {/* ИИ-штурман Gemini */}
          <button
            type="button"
            onClick={onOpenChat}
            className="flex items-center gap-1 bg-accent text-primary-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold shadow-sm"
          >
            <Bot className="w-3.5 h-3.5" />
            <span>{t.aiCoPilot}</span>
          </button>

          {/* Единая кнопка и контекстное меню Текущей Поездки (слева от кружка пользователя) */}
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

          {/* Круглая кнопка аккаунта в правом верхнем углу */}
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
