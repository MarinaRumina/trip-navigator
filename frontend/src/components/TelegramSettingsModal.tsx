/**
 * Отдельное модальное окно настройки Telegram-бота и утренней авто-рассылки (`TelegramSettingsModal`).
 * Открывается из меню пользователя («Настройка Telegram») и позволяет один раз настроить
 * токен бота (@BotFather), автоматически определить `Chat ID` семейного чата через `getUpdates`
 * и задать время ежедневной утренней рассылки.
 */
import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Loader2,
  Send,
  Settings,
  Sparkles,
  X,
} from "lucide-react";
import {
  detectTelegramChat,
  fetchTelegramConfig,
  saveTelegramConfig,
} from "../api";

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

export interface TelegramSettingsModalProps {
  tripSlug: string;
  activeDayNumber?: number;
  isOpen: boolean;
  onClose: () => void;
}

/**
 * Отображает модальное окно настройки Telegram-бота и утренней авто-рассылки.
 *
 * @param props Свойства `TelegramSettingsModalProps`.
 * @returns JSX-элемент модального окна или `null`, если оно закрыто.
 */
export const TelegramSettingsModal: React.FC<TelegramSettingsModalProps> = ({
  tripSlug,
  activeDayNumber = 1,
  isOpen,
  onClose,
}) => {
  const [botTokenDraft, setBotTokenDraft] = useState("");
  const [chatIdDraft, setChatIdDraft] = useState("");
  const [chatTitleDraft, setChatTitleDraft] = useState("");
  const [morningTimeDraft, setMorningTimeDraft] = useState("08:00");
  const [eveningEnabledDraft, setEveningEnabledDraft] = useState(false);
  const [eveningTimeDraft, setEveningTimeDraft] = useState("20:00");
  const [detectingChat, setDetectingChat] = useState(false);
  const [savingConfig, setSavingConfig] = useState(false);
  const [statusMessage, setStatusMessage] = useState<string | null>(null);
  const [statusTone, setStatusTone] = useState<
    "success" | "warning" | "error" | "info"
  >("info");

  const cardRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!isOpen) return;
    let cancelled = false;
    setStatusMessage(null);
    fetchTelegramConfig(tripSlug)
      .then((cfg) => {
        if (!cancelled && cfg) {
          setBotTokenDraft((cfg.bot_token || "").trim());
          setChatIdDraft(sanitizeChatIdInput(cfg.chat_id));
          setMorningTimeDraft(cfg.morning_briefing_time || "08:00");
          setEveningEnabledDraft(Boolean(cfg.evening_briefing_enabled));
          setEveningTimeDraft(cfg.evening_briefing_time || "20:00");
        }
      })
      .catch(() => {});

    return () => {
      cancelled = true;
    };
  }, [isOpen, tripSlug]);

  if (!isOpen) return null;

  const handleAutoDetectChatId = async () => {
    if (!botTokenDraft.trim()) {
      setStatusTone("warning");
      setStatusMessage("Сначала вставьте токен бота от @BotFather в поле выше.");
      return;
    }
    setDetectingChat(true);
    setStatusMessage(null);
    try {
      const res = await detectTelegramChat(tripSlug, botTokenDraft.trim());
      if (res.ok && res.chat_id) {
        const cleanId = sanitizeChatIdInput(res.chat_id);
        setChatIdDraft(cleanId);
        setChatTitleDraft(res.chat_title || "");
        setStatusTone("success");
        setStatusMessage(
          `Найден чат: «${res.chat_title || "Семейный чат"}» (ID: ${cleanId})`
        );
      } else {
        setStatusTone("warning");
        setStatusMessage(
          res.detail ||
            "Бот еще не видит сообщений. Откройте вашего бота в Telegram, нажмите /start (или напишите любое сообщение в семейную группу с ботом) и нажмите кнопку еще раз!"
        );
      }
    } catch {
      setStatusTone("error");
      setStatusMessage("Ошибка при запросе getUpdates к Telegram Bot API.");
    } finally {
      setDetectingChat(false);
    }
  };

  const handleSaveAndTestTelegram = async () => {
    const cleanToken = botTokenDraft.trim();
    if (!cleanToken) {
      setStatusTone("warning");
      setStatusMessage("Сначала вставьте токен бота от @BotFather в поле выше.");
      return;
    }

    setSavingConfig(true);
    setStatusMessage(null);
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
        evening_briefing_enabled: eveningEnabledDraft,
        evening_briefing_time: eveningTimeDraft.trim() || "20:00",
        day_number: activeDayNumber,
        date_mode: "trip_date",
        send_test: true,
      });

      const finalChatId = sanitizeChatIdInput(res.chat_id || resolvedChatId);
      const finalTitle = res.chat_title || resolvedTitle;
      if (finalChatId) setChatIdDraft(finalChatId);
      if (finalTitle) setChatTitleDraft(finalTitle);

      if (res.telegram_sent) {
        const chatLabel = finalTitle
          ? `«${finalTitle}», ID: ${finalChatId}`
          : finalChatId;
        setStatusTone("success");
        setStatusMessage(
          `Настройки сохранены, тестовая сводка успешно отправлена в Telegram (чат: ${chatLabel})`
        );
      } else {
        setStatusTone("error");
        setStatusMessage(
          res.detail ||
            "Настройки токена сохранены, но тестовая сводка не отправлена. Откройте вашего бота в Telegram, нажмите /start и повторите попытку!"
        );
      }
    } catch {
      setStatusTone("error");
      setStatusMessage(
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
      aria-label="Настройка Telegram"
      data-testid="telegram-settings-modal"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="fixed inset-0 z-[1100] flex items-center justify-center bg-background/80 backdrop-blur-sm p-3"
    >
      <div
        ref={cardRef}
        data-testid="telegram-config-panel"
        className="w-full max-w-lg bg-card text-foreground border border-border rounded-2xl shadow-2xl overflow-hidden text-xs"
      >
        <div className="flex items-center justify-between px-4 py-3 border-b border-border bg-surface">
          <span className="font-bold text-sm text-foreground flex items-center gap-2">
            <Settings className="w-4 h-4 text-primary shrink-0" />
            <span>Настройка Telegram-рассылки в семейный чат</span>
          </span>
          <button
            type="button"
            onClick={onClose}
            aria-label="Закрыть настройку Telegram"
            className="p-1.5 rounded-lg bg-card hover:bg-muted border border-border"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        <div className="p-4 space-y-3">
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
              className="w-full bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-mono"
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
                className="min-w-[160px] flex-1 bg-surface text-foreground border border-border rounded-lg px-2.5 py-1.5 text-xs font-mono"
              />
              <button
                type="button"
                disabled={detectingChat}
                onClick={handleAutoDetectChatId}
                data-testid="telegram-detect-chat-btn"
                title="Напишите сообщение боту в группе и нажмите, чтобы подставить Chat ID автоматически"
                className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg bg-surface hover:bg-muted text-primary border border-primary/40 font-semibold shrink-0"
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

          <div className="bg-surface border border-border rounded-xl p-3 space-y-2.5">
            <div className="text-[11px] text-muted-foreground">
              Авто-рассылка отправляется строго в календарные дни самой поездки (до начала и после окончания путешествия бот не беспокоит чат).
            </div>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-start">
              <div className="space-y-1">
                <label
                  htmlFor="telegram-morning-time-field"
                  className="text-[11px] text-muted-foreground font-medium block"
                >
                  3. Утренняя сводка «на сегодня»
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

              <div className="space-y-1.5">
                <label
                  htmlFor="telegram-evening-enabled-field"
                  className="flex items-center gap-2 text-[11px] text-foreground font-semibold cursor-pointer"
                >
                  <input
                    id="telegram-evening-enabled-field"
                    name="evening_briefing_enabled"
                    type="checkbox"
                    checked={eveningEnabledDraft}
                    onChange={(e) => setEveningEnabledDraft(e.target.checked)}
                    data-testid="telegram-evening-enabled-checkbox"
                    className="rounded border-border text-primary focus:ring-primary"
                  />
                  <span>4. Вечерняя сводка «на завтра»</span>
                </label>
                <div className="flex items-center gap-2">
                  <input
                    id="telegram-evening-time-field"
                    name="evening_briefing_time"
                    type="time"
                    disabled={!eveningEnabledDraft}
                    value={eveningTimeDraft}
                    onChange={(e) => setEveningTimeDraft(e.target.value)}
                    aria-label="Время вечерней рассылки на завтра"
                    data-testid="telegram-evening-time-input"
                    className={`bg-card text-foreground border border-border rounded-lg px-2.5 py-1 text-xs transition-opacity ${
                      eveningEnabledDraft ? "opacity-100" : "opacity-50"
                    }`}
                  />
                  <span className="text-[10px] text-muted-foreground">
                    Анонс маршрута следующего дня
                  </span>
                </div>
              </div>
            </div>
          </div>

          <div className="flex items-center justify-end pt-1">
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

          {statusMessage && (
            <div
              role="status"
              aria-live="polite"
              data-testid="telegram-status-banner"
              className={`bg-surface rounded-xl px-3 py-2 text-xs font-medium flex items-start gap-2 border ${
                statusTone === "success"
                  ? "border-green-500/60 text-green-500"
                  : statusTone === "warning"
                  ? "border-amber-500/60 text-amber-500"
                  : statusTone === "error"
                  ? "border-red-500/60 text-red-500"
                  : "border-primary/50 text-primary"
              }`}
            >
              {statusTone === "success" ? (
                <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5 text-green-500" />
              ) : (
                <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
              )}
              <span>{statusMessage}</span>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
