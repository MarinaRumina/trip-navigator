/**
 * Модальное окно «Утренняя сводка дня» (`MorningBriefingModal`).
 * Отображает прогноз погоды на утро/день/вечер, перепады температур между долинами и горами,
 * время заката, список активных точек маршрута с временами старта, километражем и предупреждениями,
 * а также кнопки шаринга и отправки в WhatsApp и Telegram в 1 клик.
 */
import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Clock,
  CloudSun,
  Loader2,
  MessageCircle,
  Send,
  Sun,
  Sunset,
  X,
} from "lucide-react";
import { fetchMorningBriefing, sendMorningBriefing } from "../api";
import { DayPlan, MorningBriefingResponse, Place } from "../types";
import {
  WeatherBadge,
  WeatherConditionIcon,
  formatSignedTemp,
} from "./WeatherBadge";

export interface MorningBriefingModalProps {
  tripSlug: string;
  dayPlan: DayPlan;
  places: Place[];
  isOpen: boolean;
  onClose: () => void;
  onSelectPlace?: (place: Place) => void;
}

/**
 * Формирует резервный текст утренней сводки на клиенте (без единого эмодзи),
 * если ответ от сервера еще загружается или недоступен офлайн.
 *
 * @param dayPlan План текущего дня.
 * @param places Список точек дня.
 * @returns Чистый текст утренней сводки для отправки в мессенджеры.
 */
export function buildClientFallbackBriefingText(
  dayPlan: DayPlan,
  places: Place[]
): string {
  const active = places
    .filter((p) => p.day_number === dayPlan.day_number && p.status !== "skipped")
    .sort((a, b) => a.sort_order - b.sort_order);

  const lines: string[] = [
    `[Утренняя сводка] День ${dayPlan.day_number} (${dayPlan.date}): ${dayPlan.title}`,
    `Регион: ${dayPlan.region}`,
    `Старт: ${dayPlan.start_time || "09:00"} | Закат: 16:45`,
    "",
    "Маршрут дня:",
  ];

  active.forEach((p, idx) => {
    const gmaps = `https://www.google.com/maps/search/?api=1&query=${p.lat},${p.lng}`;
    lines.push(
      `${idx + 1}. ${dayPlan.start_time || "09:00"} — ${p.name} (${p.planned_duration_min || 60} мин)`
    );
    lines.push(`   Навигация: ${gmaps}`);
  });

  return lines.join("\n");
}

/**
 * Открывает окно отправки сводки в WhatsApp (`https://wa.me/?text=...`).
 *
 * @param shareText Структурированный текст сводки дня.
 */
export function openWhatsAppBriefingShare(shareText: string): void {
  const url = `https://wa.me/?text=${encodeURIComponent(shareText)}`;
  window.open(url, "_blank", "noopener,noreferrer");
}

/**
 * Открывает шаринг сводки в Telegram (`https://t.me/share/url?...`).
 *
 * @param shareText Структурированный текст сводки дня.
 */
export function openTelegramBriefingShare(shareText: string): void {
  const appUrl =
    typeof window !== "undefined" && window.location?.origin
      ? window.location.origin
      : "https://slovakia2026.local";
  const url = `https://t.me/share/url?url=${encodeURIComponent(appUrl)}&text=${encodeURIComponent(shareText)}`;
  window.open(url, "_blank", "noopener,noreferrer");
}

/**
 * Компонент модального окна «Утренняя сводка дня» с поддержкой light-dismiss.
 *
 * @param props Свойства `MorningBriefingModalProps`.
 * @returns JSX-элемент модального окна или `null`, если окно закрыто.
 */
export const MorningBriefingModal: React.FC<MorningBriefingModalProps> = ({
  tripSlug,
  dayPlan,
  places,
  isOpen,
  onClose,
  onSelectPlace,
}) => {
  const [briefing, setBriefing] = useState<MorningBriefingResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [sendingChannel, setSendingChannel] = useState<
    "whatsapp" | "telegram" | null
  >(null);
  const [sendStatusMessage, setSendStatusMessage] = useState<string | null>(
    null
  );
  const dialogCardRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setLoading(true);
    setSendStatusMessage(null);
    fetchMorningBriefing(tripSlug, dayPlan.day_number)
      .then((res) => {
        if (!cancelled) setBriefing(res);
      })
      .catch(() => {
        if (!cancelled) setBriefing(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [isOpen, tripSlug, dayPlan.day_number]);

  if (!isOpen) return null;

  const effectiveShareText =
    briefing?.share_text || buildClientFallbackBriefingText(dayPlan, places);
  const weather = briefing?.weather;

  /**
   * Обработчик закрытия по клику вне границ модальной карточки (light-dismiss fallback).
   */
  const handleBackdropClick = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!dialogCardRef.current) return;
    const rect = dialogCardRef.current.getBoundingClientRect();
    if (rect.width > 0 && rect.height > 0) {
      const clickedInDialog =
        rect.top <= e.clientY &&
        e.clientY <= rect.top + rect.height &&
        rect.left <= e.clientX &&
        e.clientX <= rect.left + rect.width;
      if (!clickedInDialog) {
        onClose();
      }
    } else if (e.target === e.currentTarget) {
      onClose();
    }
  };

  const handleShareWhatsApp = async () => {
    setSendingChannel("whatsapp");
    setSendStatusMessage(null);
    openWhatsAppBriefingShare(effectiveShareText);
    try {
      const res = await sendMorningBriefing(tripSlug, dayPlan.day_number);
      if (res.whatsapp_webhook_sent) {
        setSendStatusMessage(
          "Сводка отправлена через WhatsApp Webhook и открыта в окне чата."
        );
      } else {
        setSendStatusMessage("Открыто окно отправки утренней сводки в WhatsApp.");
      }
    } catch {
      setSendStatusMessage("Открыто окно отправки утренней сводки в WhatsApp.");
    } finally {
      setSendingChannel(null);
    }
  };

  const handleShareTelegram = async () => {
    setSendingChannel("telegram");
    setSendStatusMessage(null);
    try {
      const res = await sendMorningBriefing(tripSlug, dayPlan.day_number);
      if (res.telegram_sent) {
        setSendStatusMessage(
          "Утренняя сводка напрямую отправлена ботом в семейный чат Telegram!"
        );
      } else {
        openTelegramBriefingShare(res.share_text || effectiveShareText);
        setSendStatusMessage(
          "Открыто окно отправки сводки в Telegram (для авто-отправки ботом задайте TELEGRAM_BOT_TOKEN в .env)."
        );
      }
    } catch {
      openTelegramBriefingShare(effectiveShareText);
      setSendStatusMessage("Открыто окно отправки утренней сводки в Telegram.");
    } finally {
      setSendingChannel(null);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Утренняя сводка дня"
      data-testid="morning-briefing-modal"
      onClick={handleBackdropClick}
      className="fixed inset-0 z-50 flex items-center justify-center bg-background/80 backdrop-blur-sm p-3"
    >
      <div
        ref={dialogCardRef}
        className="w-full max-w-2xl bg-card text-foreground border border-border rounded-2xl shadow-2xl flex flex-col max-h-[90vh] overflow-hidden"
      >
        <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-surface">
          <div className="flex items-center gap-2.5">
            <div className="w-9 h-9 rounded-xl bg-primary/15 border border-primary/40 flex items-center justify-center text-primary shrink-0">
              <CloudSun className="w-5 h-5" />
            </div>
            <div>
              <div className="flex items-center gap-2">
                <h3 className="font-bold text-base text-foreground">
                  Утренняя сводка дня
                </h3>
                <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-card border border-border text-primary">
                  День {dayPlan.day_number} •{" "}
                  {briefing?.date_str || dayPlan.date}
                </span>
              </div>
              <p className="text-xs text-muted-foreground">
                {dayPlan.title} ({dayPlan.region})
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть утреннюю сводку"
            className="p-1.5 rounded-lg bg-card hover:bg-muted border border-border"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 overflow-y-auto flex-1 space-y-3 text-sm">
          {loading ? (
            <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
              <Loader2 className="w-4 h-4 animate-spin text-primary" />
              <span>Загружаем живой почасовой радар погоды Open-Meteo...</span>
            </div>
          ) : (
            <>
              <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
                <div className="bg-surface border border-border rounded-xl p-2.5">
                  <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                    <Sun className="w-3.5 h-3.5 text-primary" />
                    <span>Утро (старт)</span>
                  </div>
                  <div className="font-bold text-sm text-foreground mt-0.5">
                    {weather
                      ? formatSignedTemp(weather.morning_temp_c)
                      : "+12°C"}
                  </div>
                </div>

                <div className="bg-surface border border-border rounded-xl p-2.5">
                  <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                    <CloudSun className="w-3.5 h-3.5 text-primary" />
                    <span>День (пик)</span>
                  </div>
                  <div className="font-bold text-sm text-foreground mt-0.5">
                    {weather
                      ? formatSignedTemp(weather.afternoon_temp_c)
                      : "+16°C"}
                  </div>
                </div>

                <div className="bg-surface border border-border rounded-xl p-2.5">
                  <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                    <Clock className="w-3.5 h-3.5 text-primary" />
                    <span>Вечер</span>
                  </div>
                  <div className="font-bold text-sm text-foreground mt-0.5">
                    {weather
                      ? formatSignedTemp(weather.evening_temp_c)
                      : "+10°C"}
                  </div>
                </div>

                <div className="bg-surface border border-border rounded-xl p-2.5">
                  <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                    <Sunset className="w-3.5 h-3.5 text-primary" />
                    <span>Закат и пробег</span>
                  </div>
                  <div className="font-bold text-xs text-foreground mt-0.5">
                    {briefing?.sunset_time || "16:45"} •{" "}
                    {briefing?.total_distance_km ?? 0} км
                  </div>
                </div>
              </div>

              {weather?.elevation_delta_note && (
                <div className="bg-surface border border-border rounded-xl px-3 py-2 text-xs text-foreground flex items-start gap-2">
                  <CloudSun className="w-4 h-4 text-primary shrink-0 mt-0.5" />
                  <span>{weather.elevation_delta_note}</span>
                </div>
              )}

              {briefing?.warnings && briefing.warnings.length > 0 && (
                <div className="bg-surface border border-red-500/40 rounded-xl p-3 space-y-1.5">
                  <div className="text-xs font-bold text-red-500 flex items-center gap-1.5">
                    <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                    <span>Погодные и дорожные предупреждения на сегодня</span>
                  </div>
                  <ul className="space-y-1 text-xs text-foreground">
                    {briefing.warnings.map((w, idx) => (
                      <li key={idx} className="leading-snug">
                        • {w}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              <div className="space-y-2">
                <div className="flex items-center justify-between text-xs font-bold text-foreground">
                  <span>Активные точки дня по часам прибытия (ETA)</span>
                  <span className="text-muted-foreground font-normal">
                    Старт в {dayPlan.start_time || "09:00"} • В пути{" "}
                    {briefing?.total_drive_min ?? 0} мин
                  </span>
                </div>

                <div className="space-y-1.5">
                  {(weather?.stops || []).map((stop, idx) => {
                    const matchedPlace = places.find(
                      (p) => p.id === stop.place_id
                    );
                    return (
                      <div
                        key={stop.place_id}
                        className="flex flex-wrap items-center justify-between gap-2 bg-surface border border-border rounded-xl px-3 py-2 text-xs"
                      >
                        <div className="flex items-center gap-2 min-w-0 flex-1">
                          <span className="w-5 h-5 rounded-full bg-card border border-border font-bold text-[11px] flex items-center justify-center shrink-0">
                            {idx + 1}
                          </span>
                          <div className="min-w-0 flex-1">
                            <button
                              type="button"
                              onClick={() => {
                                if (matchedPlace && onSelectPlace) {
                                  onSelectPlace(matchedPlace);
                                }
                              }}
                              className="font-bold text-foreground hover:text-primary text-start truncate block w-full"
                            >
                              {stop.name}
                            </button>
                            <div className="flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                              <span>
                                {stop.eta} — {stop.etd}
                              </span>
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center gap-1.5 shrink-0">
                          <WeatherBadge
                            weather={stop}
                            showRainAdvisory={false}
                          />
                          <WeatherConditionIcon
                            condition={stop.condition}
                            className="w-3.5 h-3.5 hidden sm:inline-block"
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            </>
          )}

          {sendStatusMessage && (
            <div
              role="status"
              className="bg-surface border border-primary/50 rounded-xl px-3 py-2 text-xs font-medium text-primary"
            >
              {sendStatusMessage}
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-t border-border bg-surface">
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              disabled={sendingChannel !== null}
              onClick={handleShareWhatsApp}
              data-testid="briefing-whatsapp-btn"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-accent text-primary-foreground text-xs font-semibold shadow-sm"
            >
              {sendingChannel === "whatsapp" ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <MessageCircle className="w-3.5 h-3.5" />
              )}
              <span>В WhatsApp</span>
            </button>

            <button
              type="button"
              disabled={sendingChannel !== null}
              onClick={handleShareTelegram}
              data-testid="briefing-telegram-btn"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-card hover:bg-muted text-primary border border-primary/40 text-xs font-semibold"
            >
              {sendingChannel === "telegram" ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Send className="w-3.5 h-3.5" />
              )}
              <span>В Telegram</span>
            </button>
          </div>

          <button
            type="button"
            onClick={onClose}
            className="px-3 py-1.5 rounded-xl bg-card hover:bg-muted border border-border text-xs font-medium text-foreground"
          >
            Закрыть
          </button>
        </div>
      </div>
    </div>
  );
};
