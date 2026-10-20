/**
 * Боковая панель ИИ-штурмана `GeminiChatDrawer`.
 * Отображает историю переписки с Gemini 3.8 Flash + Google Search Grounding,
 * автоматически передает в промпт текущие GPS-координаты группы, активный день
 * и ближайшие точки маршрута из `context.md`.
 */
import React, { useEffect, useState } from "react";
import { Bot, Send, Sparkles, X } from "lucide-react";
import { fetchChatHistory, sendChatMessage } from "../api";
import { TranslationDictionary } from "../i18n/translations";
import {
  ChatMessageItem,
  ConsensusLocation,
  ParticipantName,
} from "../types";
import { isLocalDev } from "../utils/env";

export interface GeminiChatDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  tripSlug: string;
  activeUser: ParticipantName;
  consensus: ConsensusLocation | null;
  activeDay: number | null;
  t: TranslationDictionary;
}

/**
 * Отображает выдвижную панель чата с ИИ-штурманом с поддержкой RTL (`end-0`).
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
  t,
}) => {
  const [messages, setMessages] = useState<ChatMessageItem[]>([]);
  const [input, setInput] = useState("");
  const [sending, setSending] = useState(false);

  useEffect(() => {
    if (!isOpen) return;
    fetchChatHistory(tripSlug)
      .then(setMessages)
      .catch(() => setMessages([]));
  }, [isOpen, tripSlug]);

  if (!isOpen) return null;

  const handleSend = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim() || sending) return;
    const text = input.trim();
    setInput("");
    setSending(true);

    const optimisticUser: ChatMessageItem = {
      id: Date.now(),
      user_name: activeUser,
      role: "user",
      content: text,
      timestamp: new Date().toISOString(),
    };
    setMessages((prev) => [...prev, optimisticUser]);

    try {
      const resp = await sendChatMessage(tripSlug, {
        user_name: activeUser,
        message: text,
        current_lat: consensus?.lat,
        current_lng: consensus?.lng,
        active_day: activeDay || undefined,
      });
      const assistantMessage: ChatMessageItem = {
        ...resp.message,
        model_used: resp.model_used ?? resp.message.model_used ?? null,
      };
      setMessages((prev) => [...prev, assistantMessage]);
    } finally {
      setSending(false);
    }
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
              Gemini 3.8 Flash • Google Search Grounding • Контекст поездки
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
            <div className="font-bold text-[11px] text-primary mb-1">
              {m.role === "assistant" ? "🧭 Gemini Штурман" : `👤 ${m.user_name}`}
            </div>
            <div className="whitespace-pre-wrap leading-relaxed">{m.content}</div>
            {m.role === "assistant" && isLocalDev() && m.model_used && (
              <div className="mt-1.5 pt-1 border-t border-border text-[10px] text-muted-foreground font-medium">
                🤖 Модель: {m.model_used}
              </div>
            )}
          </div>
        ))}
      </div>

      {/* Форма ввода */}
      <form
        onSubmit={handleSend}
        className="p-3 border-t border-border bg-surface flex items-center gap-2"
      >
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder="Спросить штурмана о маршруте, еде или погоде..."
          className="flex-1 bg-card text-foreground border border-border rounded-xl px-3 py-2 text-xs"
        />
        <button
          type="submit"
          disabled={sending}
          aria-label="Отправить сообщение"
          className="bg-accent text-foreground px-3 py-2 rounded-xl text-xs font-semibold flex items-center gap-1"
        >
          <Send className="w-3.5 h-3.5" />
          <span>{sending ? "..." : "Отправить"}</span>
        </button>
      </form>
    </div>
  );
};
