/**
 * Боковая панель ИИ-штурмана `GeminiChatDrawer`.
 * Поддерживает 2 вкладки:
 * - «💬 Текущий чат» (живой диалог с переключателем «🌐 Искать в интернете» и секундомером генерации).
 * - «🗂️ Архив бесед / Поиск по ответам» (`ChatArchivePanel` с поиском по ключевым словам, дате,
 *   удалением и сохранением ответа прямо в `.md` заметки выбранного места).
 */
import React, { useEffect, useState } from "react";
import {
  Archive,
  Bot,
  Compass,
  Globe,
  Loader2,
  MessageSquare,
  Send,
  Sparkles,
  User,
  X,
} from "lucide-react";
import {
  clearChatHistory,
  deleteChatMessage,
  fetchChatHistory,
  sendChatMessage,
} from "../api";
import { formatAiProgressStage } from "../hooks/useAiTasks";
import { TranslationDictionary } from "../i18n/translations";
import {
  ChatMessageItem,
  ConsensusLocation,
  ParticipantName,
  Place,
} from "../types";
import { isLocalDev } from "../utils/env";
import { ChatArchivePanel } from "./ChatArchivePanel";
import { MarkdownRenderer } from "./MarkdownRenderer";


export interface GeminiChatDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  tripSlug: string;
  activeUser: ParticipantName;
  consensus: ConsensusLocation | null;
  activeDay: number | null;
  places?: Place[];
  isGlobalChatLoading?: boolean;
  globalChatProgressText?: string | null;
  lastGlobalChatReply?: ChatMessageItem | null;
  onSendBackgroundQuestion?: (payload: {
    user_name: ParticipantName;
    message: string;
    current_lat?: number;
    current_lng?: number;
    active_day?: number;
    use_google_search?: boolean;
  }) => Promise<ChatMessageItem | null>;
  t: TranslationDictionary;
}

/**
 * Отображает выдвижную панель чата и архива ИИ-штурмана с поддержкой RTL (`end-0`).
 *
 * @param props Свойства `GeminiChatDrawerProps`.
 * @returns JSX-элемент шторки чата или `null`, если шторка закрыта.
 */
export const GeminiChatDrawer: React.FC<GeminiChatDrawerProps> = ({
  isOpen,
  onClose,
  tripSlug,
  activeUser,
  consensus,
  activeDay,
  places = [],
  isGlobalChatLoading = false,
  globalChatProgressText = null,
  lastGlobalChatReply = null,
  onSendBackgroundQuestion,
  t,
}) => {
  const [activeTab, setActiveTab] = useState<"chat" | "archive">("chat");
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [input, setInput] = useState("");
  const [useGoogleSearch, setUseGoogleSearch] = useState(false);
  const [sending, setSending] = useState(false);
  const [localElapsedSec, setLocalElapsedSec] = useState(0);

  useEffect(() => {
    if (!isOpen) return;
    fetchChatHistory(tripSlug)
      .then(setMessages)
      .catch(() => setMessages([]));
  }, [isOpen, tripSlug]);

  useEffect(() => {
    if (!lastGlobalChatReply) return;
    setMessages((prev) =>
      prev.some((m) => m.id === lastGlobalChatReply.id)
        ? prev
        : [...prev, lastGlobalChatReply]
    );
  }, [lastGlobalChatReply]);

  useEffect(() => {
    if (!sending) {
      setLocalElapsedSec(0);
      return;
    }
    const timer = window.setInterval(() => {
      setLocalElapsedSec((s) => s + 1);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [sending]);

  if (!isOpen) return null;

  const effectiveLoading = sending || isGlobalChatLoading;
  const effectiveProgressText =
    globalChatProgressText ||
    (effectiveLoading ? formatAiProgressStage(localElapsedSec) : null);

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || effectiveLoading) return;
    const text = input.trim();
    setInput("");

    const optimisticUser: ChatMessageItem = {
      id: Date.now(),
      user_name: activeUser,
      role: "user",
      content: text,
      timestamp: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticUser]);

    const reqPayload = {
      user_name: activeUser,
      message: text,
      current_lat: consensus?.lat,
      current_lng: consensus?.lng,
      active_day: activeDay || undefined,
      use_google_search: useGoogleSearch,
    };

    if (onSendBackgroundQuestion) {
      const assistantMsg = await onSendBackgroundQuestion(reqPayload);
      if (assistantMsg) {
        setMessages((prev) =>
          prev.some((m) => m.id === assistantMsg.id)
            ? prev
            : [...prev, assistantMsg]
        );
      }
      return;
    }

    setSending(true);
    try {
      const resp = await sendChatMessage(tripSlug, reqPayload);
      const assistantMessage: ChatMessageItem = {
        ...resp.message,
        model_used: resp.model_used ?? resp.message.model_used ?? null,
      };
      setMessages((prev) => [...prev, assistantMessage]);
    } finally {
      setSending(false);
    }
  };

  const handleDeleteMessage = async (messageId: number) => {
    await deleteChatMessage(tripSlug, messageId);
    setMessages((prev) => prev.filter((m) => m.id !== messageId));
  };

  const handleClearHistory = async () => {
    await clearChatHistory(tripSlug);
    setMessages([]);
  };

  return (
    <div
      role="dialog"
      aria-label={t.aiCoPilot}
      className="fixed inset-y-0 end-0 z-50 w-full max-w-md bg-card text-foreground border-s border-border shadow-2xl flex flex-col"
    >
      {/* Шапка ИИ-штурмана */}
      <div className="flex items-center justify-between px-4 py-3 bg-surface border-b border-border">
        <div className="flex items-center gap-2">
          <Bot className="w-5 h-5 text-primary" />
          <div>
            <h3 className="font-bold text-sm text-foreground">{t.aiCoPilot}</h3>
            <p className="text-[11px] text-muted-foreground">
              Gemini 3.8 Flash • Контекст поездки • Архив бесед
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Закрыть чат"
          className="p-1.5 rounded-lg bg-card hover:bg-muted border border-border"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      {/* Переключатель вкладок: Текущий чат vs Архив бесед */}
      <div className="flex bg-surface border-b border-border px-3 pt-2 gap-1.5 text-xs">
        <button
          type="button"
          onClick={() => setActiveTab("chat")}
          className={`flex items-center gap-1 px-3 py-1.5 rounded-t-lg font-semibold border-b-2 ${
            activeTab === "chat"
              ? "bg-accent text-primary-foreground border-primary"
              : "text-muted-foreground border-transparent hover:text-foreground"
          }`}
        >
          <MessageSquare className="w-3.5 h-3.5" />
          <span>Текущий чат</span>
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("archive")}
          className={`flex items-center gap-1 px-3 py-1.5 rounded-t-lg font-semibold border-b-2 ${
            activeTab === "archive"
              ? "bg-accent text-primary-foreground border-primary"
              : "text-muted-foreground border-transparent hover:text-foreground"
          }`}
        >
          <Archive className="w-3.5 h-3.5" />
          <span>Архив бесед ({messages.length})</span>
        </button>
      </div>


      {activeTab === "archive" ? (
        <ChatArchivePanel
          tripSlug={tripSlug}
          activeUser={activeUser}
          places={places}
          messages={messages}
          onDeleteMessage={handleDeleteMessage}
          onClearHistory={handleClearHistory}
        />
      ) : (
        <>
          {/* Быстрые подсказки */}
          <div className="px-3 py-2 bg-surface border-b border-border flex flex-wrap gap-1.5 text-[11px]">
            {[
              "Где поесть галушки рядом?",
              "Успеем ли мы до заката?",
              "Что посмотреть с семьей если пойдет дождь?",
            ].map((q) => (
              <button
                key={q}
                type="button"
                onClick={() => setInput(q)}
                className="bg-card hover:bg-muted text-foreground border border-border rounded-full px-2.5 py-1 flex items-center gap-1"
              >
                <Sparkles className="w-3 h-3 text-primary" />
                <span>{q}</span>
              </button>
            ))}
          </div>

          {/* Лента сообщений */}
          <div className="flex-1 overflow-y-auto p-3 space-y-2.5 text-xs">
            {messages.length === 0 && (
              <div className="text-muted-foreground text-center py-6">
                Задайте вопрос ИИ-штурману: он знает ваш контекст `context.md`, текущие GPS-координаты и точки маршрута!
              </div>
            )}
            {messages.map((m) => (
              <div
                key={m.id}
                className={`rounded-xl p-2.5 border border-border ${
                  m.role === "assistant"
                    ? "bg-surface text-foreground me-6"
                    : "bg-muted text-foreground ms-6"
                }`}
              >
                <div className="font-bold text-[11px] text-primary mb-1 flex items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1">
                    {m.role === "assistant" ? (
                      <>
                        <Compass className="w-3.5 h-3.5" />
                        <span>Gemini Штурман</span>
                      </>
                    ) : (
                      <>
                        <User className="w-3.5 h-3.5" />
                        <span>{m.user_name}</span>
                      </>
                    )}
                  </span>
                  {m.timestamp && (
                    <span className="text-[10px] text-muted-foreground font-normal">
                      {m.timestamp.slice(0, 16).replace("T", " ")}
                    </span>
                  )}
                </div>
                <div className="leading-relaxed">
                  <MarkdownRenderer content={m.content} />
                </div>
                {m.role === "assistant" && isLocalDev() && m.model_used && (
                  <div className="mt-1.5 pt-1 border-t border-border text-[10px] text-muted-foreground font-medium flex items-center gap-1">
                    <Bot className="w-3 h-3 text-primary" />
                    <span>Модель: {m.model_used}</span>
                  </div>
                )}
              </div>
            ))}

            {effectiveLoading && (
              <div
                role="status"
                aria-live="polite"
                className="rounded-xl p-2.5 border border-primary bg-surface text-primary font-semibold animate-pulse flex items-center gap-1.5"
              >
                <Loader2 className="w-3.5 h-3.5 animate-spin shrink-0" />
                <span>{effectiveProgressText || "Определяем локацию... (0 с)"}</span>
              </div>
            )}
          </div>

          {/* Переключатель Google Search + Форма ввода */}
          <form
            onSubmit={handleSend}
            className="p-3 border-t border-border bg-surface space-y-2"
          >
            <label className="flex items-center gap-1.5 text-[11px] text-muted-foreground cursor-pointer select-none">
              <input
                type="checkbox"
                checked={useGoogleSearch}
                onChange={(e) => setUseGoogleSearch(e.target.checked)}
                className="rounded border-border"
              />
              <Globe className="w-3.5 h-3.5 text-primary" />
              <span>
                Искать в интернете (включите для поиска новых кафе/часов работы)
              </span>
            </label>

            <div className="flex items-center gap-2">
              <input
                type="text"
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Спросить штурмана о маршруте, еде или погоде..."
                className="flex-1 bg-card text-foreground border border-border rounded-xl px-3 py-2 text-xs"
              />
              <button
                type="submit"
                disabled={effectiveLoading}
                aria-label="Отправить сообщение"
                className="bg-accent text-primary-foreground px-3 py-2 rounded-xl text-xs font-semibold flex items-center gap-1"
              >
                <Send className="w-3.5 h-3.5" />
                <span>{effectiveLoading ? "..." : "Отправить"}</span>
              </button>
            </div>
          </form>
        </>
      )}
    </div>
  );
};
