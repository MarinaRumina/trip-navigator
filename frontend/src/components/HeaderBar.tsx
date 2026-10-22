/**
 * Верхняя навигационная панель `HeaderBar`.
 * Включает: выбор поездки («Словакия 2026» + создание новой), импорт KML,
 * переключатель активного участника («Марина», «Дима», «Вика», «Светлана»),
 * кнопку 1-клик сохранения парковки («Где мы припарковались») с маршрутом «Пешком к машине»,
 * сводку бюджета в EUR, кнопки ИИ-штурмана и отчета, а также переключатели темы (Light/Dark) и языка (RU/HE RTL).
 */
import React, { useRef, useState } from "react";
import {
  BarChart3,
  Bot,
  Car,
  Clock,
  Compass,
  FolderPlus,
  Globe,
  Loader2,
  Moon,
  Navigation,
  Sparkles,
  Sun,
  Upload,
  UserCheck,
  Wallet,
} from "lucide-react";
import { TranslationDictionary } from "../i18n/translations";
import {
  ParticipantName,
  Place,
  SupportedLocale,
  TripSettings,
} from "../types";
import { buildNavigationLinks } from "../utils/navigationLinks";

const PARTICIPANTS: ParticipantName[] = ["Марина", "Дима", "Вика", "Светлана"];

export interface HeaderBarProps {
  trips: TripSettings[];
  activeTripSlug: string;
  onSelectTrip: (slug: string) => void;
  onCreateTrip: (name: string) => Promise<void>;
  onImportKml: (file: File) => Promise<void>;
  onEnrichPlacesAi?: () => Promise<void>;
  activeUser: ParticipantName;
  onSelectUser: (user: ParticipantName) => void;
  onSaveParking: (note?: string) => Promise<void>;
  onOpenParkingModal?: () => void;
  parkingCountdownLabel?: string | null;
  isParkingWarning?: boolean;
  parkingPlace: Place | null;
  totalSpentEur: number;
  onOpenChat: () => void;
  onOpenStats: () => void;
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
  activeUser,
  onSelectUser,
  onSaveParking,
  onOpenParkingModal,
  parkingCountdownLabel,
  isParkingWarning = false,
  parkingPlace,
  totalSpentEur,
  onOpenChat,
  onOpenStats,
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
        {/* Выбор поездки и создание новой */}
        <div className="flex items-center gap-2">
          <span className="inline-flex items-center gap-1.5 font-bold text-base text-primary tracking-tight">
            <Compass className="w-4 h-4 shrink-0" />
            <span>{t.appTitle}</span>
          </span>
          <select
            aria-label="Выбор поездки"
            value={activeTripSlug}
            onChange={(e) => onSelectTrip(e.target.value)}
            className="bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-medium"
          >
            {trips.map((tr) => (
              <option key={tr.slug} value={tr.slug}>
                {tr.name}
              </option>
            ))}
          </select>

          <button
            type="button"
            onClick={() => setShowNewTripPrompt((v) => !v)}
            title={t.newTrip}
            className="flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2 py-1.5 text-xs"
          >
            <FolderPlus className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">{t.newTrip}</span>
          </button>

          <input
            ref={fileInputRef}
            type="file"
            accept=".kml"
            onChange={handleFileChange}
            className="hidden"
          />
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            className="flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2 py-1.5 text-xs"
          >
            <Upload className="w-3.5 h-3.5" />
            <span className="hidden md:inline">{t.importKml}</span>
          </button>

          {onEnrichPlacesAi && (
            <button
              type="button"
              onClick={() => onEnrichPlacesAi()}
              disabled={Boolean(enrichProgress?.isOpen && !enrichProgress.isFinished)}
              title="Пакетная проверка типов мест, входных билетов (на 1 чел.) и рейтингов Google Maps через ИИ"
              className="relative overflow-hidden flex items-center gap-1.5 bg-surface hover:bg-muted text-primary border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold disabled:opacity-90"
            >
              {enrichProgress?.isOpen && !enrichProgress.isFinished ? (
                <>
                  <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
                  <span className="truncate max-w-[240px]">
                    {enrichProgress.stepTitle} ({Math.round(enrichProgress.percent)}%)
                  </span>
                  <span
                    className="absolute bottom-0 start-0 h-0.5 bg-accent transition-all duration-300"
                    style={{ width: `${Math.min(100, Math.max(5, Math.round(enrichProgress.percent)))}%` }}
                  />
                </>
              ) : (
                <>
                  <Sparkles className="w-3.5 h-3.5 shrink-0" />
                  <span className="hidden xl:inline">
                    Обновить данные точек через ИИ
                  </span>
                  <span className="xl:hidden">ИИ-данные</span>
                </>
              )}
            </button>
          )}
        </div>

        {/* Участник, парковка, бюджет, ИИ, отчет, тема и язык */}
        <div className="flex flex-wrap items-center gap-1.5">
          {/* Переключатель участника */}
          <div className="flex items-center bg-surface border border-border rounded-lg px-2 py-1 text-xs">
            <UserCheck className="w-3.5 h-3.5 me-1 text-primary" />
            <select
              aria-label="Активный участник"
              value={activeUser}
              onChange={(e) => onSelectUser(e.target.value as ParticipantName)}
              className="bg-transparent text-foreground font-semibold focus:outline-none"
            >
              {PARTICIPANTS.map((u) => (
                <option key={u} value={u} className="bg-card text-foreground">
                  {u}
                </option>
              ))}
            </select>
          </div>

          {/* 1-клик сохранение парковки + таймер паркомата + Пешком к машине */}
          <button
            type="button"
            onClick={() => {
              if (onOpenParkingModal) {
                onOpenParkingModal();
              } else {
                onSaveParking("Парковка группы");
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
            onClick={onOpenStats}
            className="flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-semibold"
          >
            <Wallet className="w-3.5 h-3.5 text-green-500" />
            <span>{totalSpentEur.toFixed(2)} €</span>
          </button>

          {/* Статистика и экспорт */}
          <button
            type="button"
            onClick={onOpenStats}
            className="flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2 py-1.5 text-xs"
          >
            <BarChart3 className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">{t.statsReport}</span>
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

          {/* Переключатель языка RU (LTR) / HE (RTL) */}
          <button
            type="button"
            onClick={() => onChangeLocale(locale === "ru" ? "he" : "ru")}
            aria-label="Переключить язык и направление текста"
            className="flex items-center gap-1 bg-surface hover:bg-muted text-foreground border border-border rounded-lg px-2 py-1.5 text-xs font-bold"
          >
            <Globe className="w-3.5 h-3.5" />
            <span>{locale === "ru" ? "עב" : "RU"}</span>
          </button>

          {/* Переключатель темы Light / Dark */}
          <button
            type="button"
            onClick={onToggleTheme}
            aria-label="Переключить цветовую тему"
            className="flex items-center justify-center bg-surface hover:bg-muted text-foreground border border-border rounded-lg p-1.5 text-xs"
          >
            {theme === "dark" ? (
              <Sun className="w-4 h-4 text-amber-500" />
            ) : (
              <Moon className="w-4 h-4 text-primary" />
            )}
          </button>
        </div>
      </div>

      {showNewTripPrompt && (
        <form
          onSubmit={handleCreateSubmit}
          className="mt-2 flex items-center gap-2 bg-surface p-2 rounded-lg border border-border"
        >
          <input
            type="text"
            value={newTripName}
            onChange={(e) => setNewTripName(e.target.value)}
            placeholder="Название новой поездки (например, Татры Весна 2027)"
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
