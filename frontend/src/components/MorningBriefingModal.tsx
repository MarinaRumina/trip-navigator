/**
 * Модальное окно «Сводка погоды» (`MorningBriefingModal`).
 * Отображает прогноз погоды на утро/день/вечер (с переключателем «На ДД.ММ.ГГГГ» / «Погода сегодня»),
 * скелетонами-плейсхолдерами (`CLS = 0`), перепадами температур между долинами и горами,
 * списком предстоящих активных точек маршрута с единой плашкой погоды (`WeatherBadge`),
 * свернутым по умолчанию аккордеоном «Посещенные места (N)», а также отправкой и 1-клик настройкой Telegram-бота.
 */
import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Calendar,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Clock,
  CloudSun,
  Loader2,
  MessageCircle,
  Send,
  Settings,
  Sparkles,
  Sun,
  Sunset,
  X,
} from "lucide-react";
import {
  detectTelegramChat,
  fetchMorningBriefing,
  fetchTelegramConfig,
  saveTelegramConfig,
  sendMorningBriefing,
} from "../api";
import {
  DayPlan,
  MorningBriefingResponse,
  Place,
  StopWeatherForecast,
} from "../types";
import { WeatherBadge, formatSignedTemp } from "./WeatherBadge";

/** Флаг отображения кнопок шаринга в WhatsApp (скрыто по требованию, функции сохранены). */
export const SHOW_WHATSAPP_SHARE = false;

/** Максимальная длина текста для фолбэк-ссылки `https://t.me/share/url` во избежание 400 Bad Request (nginx). */
export const MAX_TELEGRAM_SHARE_URL_TEXT_LEN = 1500;

/** Запрещенные фейковые значения-заглушки Chat ID, которые никогда не должны подставляться как реальный ID. */
const FAKE_CHAT_ID_PLACEHOLDERS = new Set(["-100123456789", "123456789"]);

/**
 * Очищает значение `Chat ID` от пробелов и отбрасывает фейковые значения-заглушки (`-100123456789`).
 *
 * @param rawChatId Исходная строка `Chat ID` из настроек или поля ввода.
 * @returns Реальный `Chat ID` или пустая строка `""`.
 */
export function sanitizeChatIdInput(
  rawChatId: string | null | undefined
): string {
  const cleaned = (rawChatId || "").trim();
  if (FAKE_CHAT_ID_PLACEHOLDERS.has(cleaned)) {
    return "";
  }
  return cleaned;
}

export interface MorningBriefingModalProps {
  tripSlug: string;
  dayPlan: DayPlan;
  places: Place[];
  isOpen: boolean;
  onClose: () => void;
  onSelectPlace?: (place: Place) => void;
}

/**
 * Возвращает сегодняшнюю календарную дату в формате `YYYY-MM-DD`.
 *
 * @param now Объект `Date` (по умолчанию текущее локальное время).
 * @returns Строка даты `YYYY-MM-DD`.
 */
export function getTodayIso(now: Date = new Date()): string {
  const year = now.getFullYear();
  const month = String(now.getMonth() + 1).padStart(2, "0");
  const day = String(now.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

/** Форматирует дату `YYYY-MM-DD` в русский формат `ДД.ММ.ГГГГ` (например, `24.10.2026`). */
export function formatDateRu(isoDate: string): string {
  const parts = (isoDate || "").trim().split("-");
  if (parts.length === 3) {
    return `${parts[2]}.${parts[1]}.${parts[0]}`;
  }
  return isoDate;
}

/**
 * Проверяет, была ли точка маршрута уже посещена группой
 * (`status === "visited"`, либо есть отметка чек-ина `arrived_at` / `actual_arrival` / `visited_at`).
 *
 * @param place Объект точки маршрута (`Place`).
 * @returns `true`, если точка уже посещена.
 */
export function isPlaceVisited(place: Place | undefined | null): boolean {
  if (!place) return false;
  const extended = place as Place & {
    actual_arrival?: string | null;
    visited_at?: string | null;
  };
  return Boolean(
    place.status === "visited" ||
      place.arrived_at ||
      extended.actual_arrival ||
      extended.visited_at
  );
}

/**
 * Удаляет упоминания уже посещенных точек дня из готового текста сводки `share_text`,
 * чтобы в Telegram / WhatsApp отправлялся только актуальный оставшийся маршрут.
 *
 * @param shareText Исходный текст сводки погоды и маршрута.
 * @param visitedPlaces Список уже посещенных точек текущего дня.
 * @returns Очищенный текст сводки без посещенных точек.
 */
export function filterVisitedPlacesFromShareText(
  shareText: string,
  visitedPlaces: Place[]
): string {
  if (!shareText || visitedPlaces.length === 0) {
    return shareText;
  }
  const visitedNames = visitedPlaces
    .map((p) => (p.name || "").trim())
    .filter(Boolean);
  if (visitedNames.length === 0) {
    return shareText;
  }

  const rawLines = shareText.split("\n");
  const filtered: string[] = [];
  let skipNextNavLine = false;

  for (const line of rawLines) {
    const trimmed = line.trim();
    if (skipNextNavLine && trimmed.startsWith("Навигация: http")) {
      skipNextNavLine = false;
      continue;
    }
    skipNextNavLine = false;

    const isStopLine = /^\d+\.\s+/.test(trimmed);
    const isWarnLine = trimmed.startsWith("! ");
    if (
      (isStopLine || isWarnLine) &&
      visitedNames.some((vName) => trimmed.includes(vName))
    ) {
      if (isStopLine) {
        skipNextNavLine = true;
      }
      continue;
    }
    filtered.push(line);
  }

  return filtered.join("\n");
}

/**
 * Сокращает и очищает текст сводки до `<= 1500` символов (убирая дублирующиеся длинные URL Google Maps
 * в каждой строке), чтобы ссылка `https://t.me/share/url` не вызывала ошибку `400 Bad Request (nginx)`.
 *
 * @param shareText Полный текст сводки погоды и маршрута дня.
 * @param maxLen Максимальная длина текста (по умолчанию 1500 символов).
 * @returns Компактный текст для параметра `text` в `t.me/share/url`.
 */
export function compactTextForTelegramShare(
  shareText: string,
  maxLen: number = MAX_TELEGRAM_SHARE_URL_TEXT_LEN
): string {
  const lines = (shareText || "")
    .split("\n")
    .filter((line) => !line.trim().startsWith("Навигация: http"));
  const joined = lines.join("\n").trim();
  if (joined.length <= maxLen) {
    return joined;
  }
  return `${joined.slice(0, Math.max(0, maxLen - 4)).trimEnd()}\n...`;
}

/**
 * Формирует резервный текст сводки погоды и маршрута на клиенте (без единого эмодзи),
 * исключая уже посещенные точки дня (`status === "visited"` или с чек-ином).
 *
 * @param dayPlan План текущего дня.
 * @param places Список точек дня.
 * @returns Чистый текст сводки по предстоящим точкам для отправки в мессенджеры.
 */
export function buildClientFallbackBriefingText(
  dayPlan: DayPlan,
  places: Place[]
): string {
  const upcoming = places
    .filter(
      (p) =>
        p.day_number === dayPlan.day_number &&
        p.status !== "skipped" &&
        p.is_active_in_route !== false &&
        !isPlaceVisited(p)
    )
    .sort((a, b) => a.sort_order - b.sort_order);

  const lines: string[] = [
    `[Сводка погоды] День ${dayPlan.day_number} (${dayPlan.date}): ${dayPlan.title}`,
    `Регион: ${dayPlan.region}`,
    `Старт: ${dayPlan.start_time || "09:00"} | Закат: 16:45`,
    "",
    "Маршрут дня:",
  ];

  upcoming.forEach((p, idx) => {
    lines.push(
      `${idx + 1}. ${dayPlan.start_time || "09:00"} — ${p.name} (${p.planned_duration_min || 60} мин)`
    );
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
 * Открывает шаринг сводки в Telegram (`https://t.me/share/url?...`) с гарантированным
 * ограничением длины текста до 1500 символов во избежание ошибки `400 Bad Request (nginx)`.
 *
 * @param shareText Структурированный текст сводки дня.
 */
export function openTelegramBriefingShare(shareText: string): void {
  const appUrl =
    typeof window !== "undefined" && window.location?.origin
      ? window.location.origin
      : "https://slovakia2026.local";
  const compactText = compactTextForTelegramShare(
    shareText,
    MAX_TELEGRAM_SHARE_URL_TEXT_LEN
  );
  const url = `https://t.me/share/url?url=${encodeURIComponent(appUrl)}&text=${encodeURIComponent(compactText)}`;
  window.open(url, "_blank", "noopener,noreferrer");
}

/**
 * Компонент модального окна «Сводка погоды» с неподвижным каркасом (`CLS = 0`),
 * скелетонами-плейсхолдерами при загрузке и переключении даты, разделением точек
 * на предстоящие и посещенные (в свернутом аккордеоне) и 1-клик настройкой Telegram-бота.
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
  const [dateMode, setDateMode] = useState<"trip_date" | "today">("trip_date");
  const [briefing, setBriefing] = useState<MorningBriefingResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [showVisitedPlaces, setShowVisitedPlaces] = useState(false);
  const [sendingChannel, setSendingChannel] = useState<
    "whatsapp" | "telegram" | null
  >(null);
  const [sendStatusMessage, setSendStatusMessage] = useState<string | null>(
    null
  );
  const [sendStatusTone, setSendStatusTone] = useState<
    "success" | "warning" | "error" | "info"
  >("info");

  const [showTelegramConfig, setShowTelegramConfig] = useState(false);
  const [botTokenDraft, setBotTokenDraft] = useState("");
  const [chatIdDraft, setChatIdDraft] = useState("");
  const [chatTitleDraft, setChatTitleDraft] = useState("");
  const [morningTimeDraft, setMorningTimeDraft] = useState("08:00");
  const [detectingChat, setDetectingChat] = useState(false);
  const [savingConfig, setSavingConfig] = useState(false);

  const dialogCardRef = useRef<HTMLDivElement | null>(null);

  const todayIso = getTodayIso();
  const routeDateIso = dayPlan.date || briefing?.trip_date_str || todayIso;
  const isSameAsToday = routeDateIso === todayIso;
  const effectiveDateMode = isSameAsToday ? "trip_date" : dateMode;

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setLoading(true);
    fetchMorningBriefing(
      tripSlug,
      dayPlan.day_number,
      dayPlan.start_time || "09:00",
      effectiveDateMode
    )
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
  }, [
    isOpen,
    tripSlug,
    dayPlan.day_number,
    dayPlan.start_time,
    effectiveDateMode,
  ]);

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setSendStatusMessage(null);
    fetchTelegramConfig(tripSlug)
      .then((cfg) => {
        if (!cancelled && cfg) {
          setBotTokenDraft((cfg.bot_token || "").trim());
          setChatIdDraft(sanitizeChatIdInput(cfg.chat_id));
          setMorningTimeDraft(cfg.morning_briefing_time || "08:00");
        }
      })
      .catch(() => {});

    return () => {
      cancelled = true;
    };
  }, [isOpen, tripSlug]);

  const dayActivePlaces = useMemo(
    () =>
      places
        .filter(
          (p) =>
            p.day_number === dayPlan.day_number &&
            p.status !== "skipped" &&
            p.is_active_in_route !== false
        )
        .sort((a, b) => a.sort_order - b.sort_order),
    [places, dayPlan.day_number]
  );

  const visitedPlacesForDay = useMemo(
    () => dayActivePlaces.filter((p) => isPlaceVisited(p)),
    [dayActivePlaces]
  );

  const upcomingPlacesForDay = useMemo(
    () => dayActivePlaces.filter((p) => !isPlaceVisited(p)),
    [dayActivePlaces]
  );

  const { upcomingStops, visitedStops } = useMemo(() => {
    const rawStops = briefing?.weather?.stops || [];
    const upcoming: StopWeatherForecast[] = [];
    const visited: StopWeatherForecast[] = [];
    const seenVisitedIds = new Set<number>();

    for (const stop of rawStops) {
      const matched = places.find((p) => p.id === stop.place_id);
      if (isPlaceVisited(matched) || stop.is_visited) {
        visited.push(stop);
        seenVisitedIds.add(stop.place_id);
      } else {
        upcoming.push(stop);
      }
    }

    for (const vp of visitedPlacesForDay) {
      if (!seenVisitedIds.has(vp.id)) {
        visited.push({
          place_id: vp.id,
          name: vp.name,
          lat: vp.lat,
          lng: vp.lng,
          eta: vp.open_time || dayPlan.start_time || "09:00",
          etd: vp.close_time || "10:00",
          hour: 9,
          temp_c: briefing?.weather?.morning_temp_c ?? 12,
          precip_prob_pct: 0,
          wind_speed_kmh: 10,
          condition: "cloudy",
          condition_label: "Облачно",
          is_outdoor: true,
          is_visited: true,
        });
      }
    }

    return { upcomingStops: upcoming, visitedStops: visited };
  }, [
    briefing?.weather?.stops,
    briefing?.weather?.morning_temp_c,
    places,
    visitedPlacesForDay,
    dayPlan.start_time,
  ]);

  if (!isOpen) return null;

  const rawShareText =
    briefing?.share_text || buildClientFallbackBriefingText(dayPlan, places);
  const effectiveShareText = filterVisitedPlacesFromShareText(
    rawShareText,
    visitedPlacesForDay
  );
  const weather = briefing?.weather;
  const routeDateFormatted = formatDateRu(routeDateIso);
  const activeForecastDateFormatted = formatDateRu(
    briefing?.date_str ||
      (effectiveDateMode === "today" ? todayIso : routeDateIso)
  );
  const skeletonStopRowsCount = Math.max(
    1,
    upcomingPlacesForDay.length || upcomingStops.length || 3
  );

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
      const res = await sendMorningBriefing(
        tripSlug,
        dayPlan.day_number,
        "Марина",
        dayPlan.start_time || "09:00",
        effectiveDateMode
      );
      if (res.whatsapp_webhook_sent) {
        setSendStatusMessage(
          "Сводка отправлена через WhatsApp Webhook и открыта в окне чата."
        );
      } else {
        setSendStatusMessage("Открыто окно отправки сводки в WhatsApp.");
      }
    } catch {
      setSendStatusMessage("Открыто окно отправки сводки в WhatsApp.");
    } finally {
      setSendingChannel(null);
    }
  };

  const handleShareTelegram = async () => {
    setSendingChannel("telegram");
    setSendStatusMessage(null);
    try {
      const res = await sendMorningBriefing(
        tripSlug,
        dayPlan.day_number,
        "Марина",
        dayPlan.start_time || "09:00",
        effectiveDateMode
      );
      if (res.telegram_sent) {
        if (res.chat_id) {
          setChatIdDraft(sanitizeChatIdInput(res.chat_id));
        }
        if (res.chat_title) {
          setChatTitleDraft(res.chat_title);
        }
        setSendStatusTone("success");
        setSendStatusMessage(
          "Сводка погоды и маршрута напрямую отправлена ботом в семейный чат Telegram!"
        );
      } else {
        const cleanFallbackText = filterVisitedPlacesFromShareText(
          res.share_text || effectiveShareText,
          visitedPlacesForDay
        );
        openTelegramBriefingShare(cleanFallbackText);
        setSendStatusTone("info");
        setSendStatusMessage(
          res.detail && res.detail.includes("Ошибка")
            ? `${res.detail} (открыто окно ручной отправки в Telegram).`
            : "Открыто окно отправки в Telegram (для прямой отправки в 1 клик нажмите шестеренку «Настроить Telegram-рассылку»)."
        );
      }
    } catch {
      openTelegramBriefingShare(effectiveShareText);
      setSendStatusTone("info");
      setSendStatusMessage("Открыто окно отправки сводки в Telegram.");
    } finally {
      setSendingChannel(null);
    }
  };

  const handleAutoDetectChatId = async () => {
    if (!botTokenDraft.trim()) {
      setSendStatusTone("warning");
      setSendStatusMessage(
        "Сначала вставьте токен бота от @BotFather в поле выше."
      );
      return;
    }
    setDetectingChat(true);
    setSendStatusMessage(null);
    try {
      const res = await detectTelegramChat(tripSlug, botTokenDraft.trim());
      if (res.ok && res.chat_id) {
        const cleanId = sanitizeChatIdInput(res.chat_id);
        setChatIdDraft(cleanId);
        setChatTitleDraft(res.chat_title || "");
        setSendStatusTone("success");
        setSendStatusMessage(
          `Найден чат: «${res.chat_title || "Семейный чат"}» (ID: ${cleanId})`
        );
      } else {
        setSendStatusTone("warning");
        setSendStatusMessage(
          res.detail ||
            "Бот еще не видит сообщений. Откройте вашего бота в Telegram, нажмите /start (или напишите любое сообщение в семейную группу с ботом) и нажмите кнопку еще раз!"
        );
      }
    } catch {
      setSendStatusTone("error");
      setSendStatusMessage("Ошибка при запросе getUpdates к Telegram Bot API.");
    } finally {
      setDetectingChat(false);
    }
  };

  const handleSaveAndTestTelegram = async () => {
    const cleanToken = botTokenDraft.trim();
    if (!cleanToken) {
      setSendStatusTone("warning");
      setSendStatusMessage(
        "Сначала вставьте токен бота от @BotFather в поле выше."
      );
      return;
    }

    setSavingConfig(true);
    setSendStatusMessage(null);
    try {
      let resolvedChatId = sanitizeChatIdInput(chatIdDraft);
      let resolvedTitle = chatTitleDraft;

      if (!resolvedChatId) {
        setChatIdDraft("");
        const detRes = await detectTelegramChat(tripSlug, cleanToken);
        if (detRes.ok && detRes.chat_id) {
          resolvedChatId = sanitizeChatIdInput(detRes.chat_id);
          resolvedTitle = detRes.chat_title || "";
          setChatIdDraft(resolvedChatId);
          setChatTitleDraft(resolvedTitle);
        }
      }

      const res = await saveTelegramConfig(tripSlug, {
        bot_token: cleanToken,
        chat_id: resolvedChatId,
        morning_briefing_time: morningTimeDraft.trim() || "08:00",
        day_number: dayPlan.day_number,
        date_mode: effectiveDateMode,
        send_test: true,
      });

      const finalChatId = sanitizeChatIdInput(res.chat_id || resolvedChatId);
      const finalTitle = res.chat_title || resolvedTitle;
      if (finalChatId) {
        setChatIdDraft(finalChatId);
      }
      if (finalTitle) {
        setChatTitleDraft(finalTitle);
      }

      if (res.telegram_sent) {
        const chatLabel = finalTitle
          ? `«${finalTitle}», ID: ${finalChatId}`
          : finalChatId;
        setSendStatusTone("success");
        setSendStatusMessage(
          `Настройки сохранены, тестовая сводка успешно отправлена в Telegram (чат: ${chatLabel})`
        );
      } else {
        setSendStatusTone("error");
        setSendStatusMessage(
          res.detail ||
            "Настройки токена сохранены, но тестовая сводка не отправлена. Откройте вашего бота в Telegram, нажмите /start (или напишите сообщение в семейную группу) и повторите попытку!"
        );
      }
    } catch {
      setSendStatusTone("error");
      setSendStatusMessage(
        "Не удалось сохранить настройки или связаться с сервером Telegram Bot API."
      );
    } finally {
      setSavingConfig(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label="Сводка погоды"
      data-testid="morning-briefing-modal"
      onClick={handleBackdropClick}
      className="fixed inset-0 z-50 flex items-center justify-center bg-background/80 backdrop-blur-sm p-3"
    >
      <div
        ref={dialogCardRef}
        className="w-full max-w-2xl bg-card text-foreground border border-border rounded-2xl shadow-2xl flex flex-col h-[560px] max-h-[90vh] overflow-hidden"
      >
        {/* Неподвижная шапка модального окна */}
        <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-surface shrink-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-9 h-9 rounded-xl bg-primary/15 border border-primary/40 flex items-center justify-center text-primary shrink-0">
              <CloudSun className="w-5 h-5" />
            </div>
            <div className="min-w-0">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="font-bold text-base text-foreground">
                  Сводка погоды
                </h3>
                <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-card border border-border text-primary">
                  День {dayPlan.day_number} • {routeDateIso}
                </span>
              </div>
              <p className="text-xs text-muted-foreground truncate">
                {dayPlan.title} ({dayPlan.region})
              </p>
            </div>
          </div>

          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть сводку погоды"
            className="p-1.5 rounded-lg bg-card hover:bg-muted border border-border shrink-0"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {/* Стабильный переключатель даты прогноза (скрывается, если routeDateIso === todayIso) */}
        {!isSameAsToday && (
          <div
            data-testid="weather-date-switcher-bar"
            className="px-4 h-11 min-h-[44px] bg-surface/60 border-b border-border flex items-center justify-between gap-2 text-xs shrink-0"
          >
            <div className="flex items-center gap-1.5 text-muted-foreground min-w-0 truncate">
              <Calendar className="w-3.5 h-3.5 text-primary shrink-0" />
              <span className="truncate">
                Показан прогноз на:{" "}
                <strong className="text-foreground">
                  {effectiveDateMode === "today"
                    ? `сегодня (${activeForecastDateFormatted})`
                    : `${routeDateFormatted}`}
                </strong>
              </span>
            </div>

            <div
              role="group"
              aria-label="Режим даты прогноза погоды"
              className="inline-flex items-center rounded-xl bg-card border border-border p-0.5 gap-0.5 shrink-0"
            >
              <button
                type="button"
                data-testid="weather-mode-trip-date-btn"
                onClick={() => setDateMode("trip_date")}
                className={`h-7 px-2.5 rounded-lg text-[11px] font-semibold whitespace-nowrap transition-colors ${
                  effectiveDateMode === "trip_date"
                    ? "bg-accent text-primary-foreground"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                На {routeDateFormatted}
              </button>
              <button
                type="button"
                data-testid="weather-mode-today-btn"
                onClick={() => setDateMode("today")}
                className={`h-7 px-2.5 rounded-lg text-[11px] font-semibold whitespace-nowrap transition-colors ${
                  effectiveDateMode === "today"
                    ? "bg-accent text-primary-foreground"
                    : "text-muted-foreground hover:text-foreground"
                }`}
              >
                Погода сегодня
              </button>
            </div>
          </div>
        )}

        <div className="p-4 overflow-y-auto flex-1 space-y-3 text-sm">
          {/* Карточки сводки погоды: скелетоны точно такой же высоты h-[62px] при загрузке */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-2">
            {loading ? (
              <>
                {[0, 1, 2, 3].map((idx) => (
                  <div
                    key={idx}
                    data-testid="weather-card-skeleton"
                    className="h-[62px] animate-pulse bg-surface-muted rounded-lg border border-border p-2.5"
                  />
                ))}
              </>
            ) : (
              <>
                <div className="h-[62px] bg-surface border border-border rounded-xl p-2.5 flex flex-col justify-between">
                  <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                    <Sun className="w-3.5 h-3.5 text-primary shrink-0" />
                    <span className="truncate">Утро (старт)</span>
                  </div>
                  <div className="font-bold text-sm text-foreground">
                    {weather
                      ? formatSignedTemp(weather.morning_temp_c)
                      : "+12°C"}
                  </div>
                </div>

                <div className="h-[62px] bg-surface border border-border rounded-xl p-2.5 flex flex-col justify-between">
                  <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                    <CloudSun className="w-3.5 h-3.5 text-primary shrink-0" />
                    <span className="truncate">День (пик)</span>
                  </div>
                  <div className="font-bold text-sm text-foreground">
                    {weather
                      ? formatSignedTemp(weather.afternoon_temp_c)
                      : "+16°C"}
                  </div>
                </div>

                <div className="h-[62px] bg-surface border border-border rounded-xl p-2.5 flex flex-col justify-between">
                  <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                    <Clock className="w-3.5 h-3.5 text-primary shrink-0" />
                    <span className="truncate">Вечер</span>
                  </div>
                  <div className="font-bold text-sm text-foreground">
                    {weather
                      ? formatSignedTemp(weather.evening_temp_c)
                      : "+10°C"}
                  </div>
                </div>

                <div className="h-[62px] bg-surface border border-border rounded-xl p-2.5 flex flex-col justify-between">
                  <div className="text-[11px] text-muted-foreground flex items-center gap-1">
                    <Sunset className="w-3.5 h-3.5 text-primary shrink-0" />
                    <span className="truncate">Закат и пробег</span>
                  </div>
                  <div className="font-bold text-xs text-foreground truncate">
                    {briefing?.sunset_time || "16:45"} •{" "}
                    {briefing?.total_distance_km ?? 0} км
                  </div>
                </div>
              </>
            )}
          </div>

          {/* Плашка перепада высот / дневной амплитуды температур со скелетоном фиксированной высоты */}
          {loading ? (
            <div
              data-testid="weather-elevation-skeleton"
              className="h-[38px] animate-pulse bg-surface-muted rounded-lg border border-border px-3 py-2"
            />
          ) : (
            weather?.elevation_delta_note && (
              <div className="min-h-[38px] bg-surface border border-border rounded-xl px-3 py-2 text-xs text-foreground flex items-center gap-2">
                <CloudSun className="w-4 h-4 text-primary shrink-0" />
                <span>{weather.elevation_delta_note}</span>
              </div>
            )
          )}

          {!loading && briefing?.warnings && briefing.warnings.length > 0 && (
            <div className="bg-surface border border-red-500/40 rounded-xl p-3 space-y-1.5">
              <div className="text-xs font-bold text-red-500 flex items-center gap-1.5">
                <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                <span>Обратите внимание (осадки и тайминг)</span>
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

          {/* Основной список: только предстоящие (еще не посещенные) точки дня */}
          <div className="space-y-2">
            <div className="min-h-[20px] flex items-center justify-between text-xs font-bold text-foreground">
              <span>Активные точки дня по часам прибытия (ETA)</span>
              <span className="text-muted-foreground font-normal">
                Старт в {dayPlan.start_time || "09:00"} • В пути{" "}
                {briefing?.total_drive_min ?? 0} мин
              </span>
            </div>

            <div className="space-y-1.5" data-testid="upcoming-stops-list">
              {loading ? (
                Array.from({ length: skeletonStopRowsCount }).map((_, idx) => (
                  <div
                    key={idx}
                    data-testid="weather-stop-skeleton"
                    className="h-[52px] animate-pulse bg-surface-muted rounded-lg border border-border px-3 py-2"
                  />
                ))
              ) : upcomingStops.length === 0 ? (
                <div className="min-h-[52px] flex items-center justify-center bg-surface border border-border rounded-xl px-3 py-2 text-xs text-muted-foreground">
                  Все активные точки этого дня уже посещены.
                </div>
              ) : (
                upcomingStops.map((stop, idx) => {
                  const matchedPlace = places.find(
                    (p) => p.id === stop.place_id
                  );
                  return (
                    <div
                      key={stop.place_id}
                      data-testid={`upcoming-stop-row-${stop.place_id}`}
                      className="min-h-[52px] flex flex-wrap items-center justify-between gap-2 bg-surface border border-border rounded-xl px-3 py-2 text-xs"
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

                      <div className="flex items-center shrink-0">
                        <WeatherBadge
                          weather={stop}
                          showRainAdvisory={false}
                        />
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>

          {/* Свернутый по умолчанию аккордеон уже посещенных точек дня */}
          {visitedStops.length > 0 && (
            <div
              data-testid="visited-places-accordion"
              className="border border-border rounded-xl bg-surface/60 overflow-hidden text-xs"
            >
              <button
                type="button"
                data-testid="visited-places-accordion-btn"
                aria-expanded={showVisitedPlaces}
                onClick={() => setShowVisitedPlaces((prev) => !prev)}
                className="w-full px-3 py-2 flex items-center justify-between gap-2 font-semibold text-muted-foreground hover:text-foreground hover:bg-muted/50 transition-colors"
              >
                <span className="inline-flex items-center gap-1.5">
                  <CheckCircle2 className="w-3.5 h-3.5 text-green-500 shrink-0" />
                  <span>Посещенные места ({visitedStops.length})</span>
                </span>
                {showVisitedPlaces ? (
                  <ChevronUp className="w-4 h-4 shrink-0" />
                ) : (
                  <ChevronDown className="w-4 h-4 shrink-0" />
                )}
              </button>

              {showVisitedPlaces && (
                <div
                  data-testid="visited-places-accordion-list"
                  className="px-3 pb-2.5 pt-1 space-y-1.5 border-t border-border"
                >
                  {visitedStops.map((stop, idx) => {
                    const matchedPlace = places.find(
                      (p) => p.id === stop.place_id
                    );
                    return (
                      <div
                        key={stop.place_id}
                        data-testid={`visited-stop-row-${stop.place_id}`}
                        className="min-h-[46px] flex flex-wrap items-center justify-between gap-2 bg-card border border-border rounded-lg px-2.5 py-1.5 text-xs opacity-85"
                      >
                        <div className="flex items-center gap-2 min-w-0 flex-1">
                          <span className="w-5 h-5 rounded-full bg-surface border border-border font-semibold text-[10px] text-muted-foreground flex items-center justify-center shrink-0">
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
                              className="font-semibold text-foreground hover:text-primary text-start truncate block w-full line-through decoration-muted-foreground/60"
                            >
                              {stop.name}
                            </button>
                            <div className="text-[11px] text-muted-foreground">
                              <span>
                                {stop.eta} — {stop.etd}
                              </span>
                            </div>
                          </div>
                        </div>

                        <div className="flex items-center shrink-0">
                          <WeatherBadge
                            weather={stop}
                            showRainAdvisory={false}
                          />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          )}

          {showTelegramConfig && (
            <div
              data-testid="telegram-config-panel"
              className="bg-surface border border-primary/40 rounded-xl p-3 space-y-2.5 text-xs"
            >
              <div className="flex items-center justify-between">
                <span className="font-bold text-foreground flex items-center gap-1.5">
                  <Settings className="w-3.5 h-3.5 text-primary" />
                  <span>Настройка Telegram-рассылки в семейный чат</span>
                </span>
                <button
                  type="button"
                  onClick={() => setShowTelegramConfig(false)}
                  className="text-muted-foreground hover:text-foreground"
                >
                  Скрыть
                </button>
              </div>

              <div className="space-y-2.5">
                <div className="space-y-1">
                  <label
                    htmlFor="telegram-bot-token-field"
                    className="text-[11px] text-muted-foreground font-medium block"
                  >
                    1. Токен бота (@BotFather)
                  </label>
                  <input
                    id="telegram-bot-token-field"
                    name="telegram_bot_token"
                    type="text"
                    value={botTokenDraft}
                    onChange={(e) => setBotTokenDraft(e.target.value)}
                    placeholder="123456789:AAH..."
                    data-testid="telegram-bot-token-input"
                    className="w-full bg-card text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-mono"
                  />
                </div>

                <div className="space-y-1">
                  <label
                    htmlFor="telegram-chat-id-field"
                    className="text-[11px] text-muted-foreground font-medium block"
                  >
                    2. Chat ID семейной группы / чата
                  </label>
                  <div className="flex flex-wrap items-center gap-2">
                    <input
                      id="telegram-chat-id-field"
                      name="telegram_chat_id"
                      type="text"
                      value={chatIdDraft}
                      onChange={(e) => setChatIdDraft(e.target.value)}
                      placeholder="Определится автоматически"
                      data-testid="telegram-chat-id-input"
                      className="min-w-[160px] flex-1 bg-card text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-mono"
                    />
                    <button
                      type="button"
                      disabled={detectingChat}
                      onClick={handleAutoDetectChatId}
                      data-testid="telegram-detect-chat-btn"
                      title="Напишите сообщение боту в группе и нажмите, чтобы подставить Chat ID автоматически"
                      className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-card hover:bg-muted text-primary border border-primary/40 font-semibold shrink-0"
                    >
                      {detectingChat ? (
                        <Loader2 className="w-3.5 h-3.5 animate-spin" />
                      ) : (
                        <Sparkles className="w-3.5 h-3.5" />
                      )}
                      <span>Определить Chat ID автоматически</span>
                    </button>
                  </div>
                </div>
              </div>

              <div className="flex flex-wrap items-end justify-between gap-2 pt-1">
                <div className="space-y-1">
                  <label
                    htmlFor="telegram-morning-time-field"
                    className="text-[11px] text-muted-foreground font-medium block"
                  >
                    3. Время утренней авто-рассылки
                  </label>
                  <input
                    id="telegram-morning-time-field"
                    name="morning_briefing_time"
                    type="time"
                    value={morningTimeDraft}
                    onChange={(e) => setMorningTimeDraft(e.target.value)}
                    data-testid="telegram-morning-time-input"
                    className="bg-card text-foreground border border-border rounded-lg px-2.5 py-1 text-xs"
                  />
                </div>

                <button
                  type="button"
                  disabled={savingConfig}
                  onClick={handleSaveAndTestTelegram}
                  data-testid="telegram-save-test-btn"
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-accent text-primary-foreground text-xs font-semibold shadow-sm"
                >
                  {savingConfig ? (
                    <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  ) : (
                    <Send className="w-3.5 h-3.5" />
                  )}
                  <span>Сохранить и отправить тест</span>
                </button>
              </div>
            </div>
          )}

          {sendStatusMessage && (
            <div
              role="status"
              aria-live="polite"
              data-testid="telegram-status-banner"
              className={`bg-surface rounded-xl px-3 py-2 text-xs font-medium flex items-start gap-2 border ${
                sendStatusTone === "success"
                  ? "border-green-500/60 text-green-500"
                  : sendStatusTone === "warning"
                  ? "border-amber-500/60 text-amber-500"
                  : sendStatusTone === "error"
                  ? "border-red-500/60 text-red-500"
                  : "border-primary/50 text-primary"
              }`}
            >
              {sendStatusTone === "success" ? (
                <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5 text-green-500" />
              ) : sendStatusTone === "warning" || sendStatusTone === "error" ? (
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              ) : null}
              <span>{sendStatusMessage}</span>
            </div>
          )}
        </div>

        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 border-t border-border bg-surface shrink-0">
          <div className="flex flex-wrap items-center gap-2">
            {SHOW_WHATSAPP_SHARE && (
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
            )}

            <button
              type="button"
              disabled={sendingChannel !== null}
              onClick={handleShareTelegram}
              data-testid="briefing-telegram-btn"
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-xl bg-accent text-primary-foreground text-xs font-semibold shadow-sm"
            >
              {sendingChannel === "telegram" ? (
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
              ) : (
                <Send className="w-3.5 h-3.5" />
              )}
              <span>В Telegram</span>
            </button>

            <button
              type="button"
              onClick={() => setShowTelegramConfig((v) => !v)}
              data-testid="briefing-telegram-settings-btn"
              title="Настроить Telegram-рассылку (токен бота и авто-поиск Chat ID)"
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-xl bg-card hover:bg-muted text-foreground border border-border text-xs font-semibold"
            >
              <Settings className="w-3.5 h-3.5 text-primary shrink-0" />
              <span>Настроить Telegram-рассылку</span>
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
