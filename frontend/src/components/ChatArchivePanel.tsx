/**
 * Подкомпонент вкладки «🗂️ Архив бесед / Поиск по ответам» (`ChatArchivePanel`) для `GeminiChatDrawer`.
 * Позволяет:
 * - Искать по ключевым словам и дате среди всех прошлых вопросов и ответов ИИ-Штурмана.
 * - Сохранять любой полезный ответ ИИ прямо в `.md` файл выбранного места (`📌 Сохранить ответ в заметки места`).
 * - Удалять отдельные сообщения или очищать текущую сессию чата (с сохранением `chat_history.md`).
 */
import React, { useMemo, useState } from "react";
import {
  BookmarkPlus,
  Bot,
  CheckCircle2,
  Compass,
  Search,
  Trash2,
  User,
} from "lucide-react";
import { savePlaceGuide } from "../api";
import { ChatMessageItem, ParticipantName, Place } from "../types";
import { isLocalDev } from "../utils/env";
import { MarkdownRenderer } from "./MarkdownRenderer";


export interface ChatArchivePanelProps {
  tripSlug: string;
  activeUser: ParticipantName;
  places: Place[];
  messages: ChatMessageItem[];
  onDeleteMessage: (messageId: number) => Promise<void>;
  onClearHistory: () => Promise<void>;
}

/**
 * Отображает панель поиска по архиву бесед с ИИ-Штурманом и прикрепления ответов к точкам маршрута.
 *
 * @param props Свойства `ChatArchivePanelProps`.
 * @returns JSX-элемент архива бесед.
 */
export const ChatArchivePanel: React.FC<ChatArchivePanelProps> = ({
  tripSlug,
  activeUser,
  places,
  messages,
  onDeleteMessage,
  onClearHistory,
}) => {
  const [searchQuery, setSearchQuery] = useState("");
  const [dateFilter, setDateFilter] = useState("");
  const [selectedPlaceByMsg, setSelectedPlaceByMsg] = useState<
    Record<number, number>
  >({});
  const [savedNoticeByMsg, setSavedNoticeByMsg] = useState<
    Record<number, string>
  >({});

  const defaultPlaceId = places[0]?.id || 0;

  const filteredMessages = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const d = dateFilter.trim();
    return messages.filter((m) => {
      const matchQuery =
        !q ||
        m.content.toLowerCase().includes(q) ||
        m.user_name.toLowerCase().includes(q);
      const matchDate = !d || (m.timestamp && m.timestamp.startsWith(d));
      return matchQuery && matchDate;
    });
  }, [messages, searchQuery, dateFilter]);

  const handleSaveToPlace = async (msg: ChatMessageItem) => {
    const targetPlaceId = selectedPlaceByMsg[msg.id] ?? defaultPlaceId;
    if (!targetPlaceId) return;
    await savePlaceGuide(tripSlug, targetPlaceId, msg.content, activeUser, true);
    const targetPlace = places.find((p) => p.id === targetPlaceId);
    setSavedNoticeByMsg((prev) => ({
      ...prev,
      [msg.id]: `Добавлено в «${targetPlace?.name || "заметки"}»`,
    }));
  };

  return (
    <div className="flex-1 flex flex-col overflow-hidden">
      <div className="p-3 bg-surface border-b border-border space-y-2 text-xs">
        <div className="flex items-center gap-2">
          <div className="relative flex-1">
            <Search className="w-3.5 h-3.5 text-muted-foreground absolute start-2.5 top-2" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Поиск по прошлым ответам ИИ..."
              aria-label="Поиск по архиву бесед"
              className="w-full bg-card text-foreground border border-border rounded-lg ps-8 pe-2.5 py-1.5 text-xs"
            />
          </div>
          <input
            type="date"
            value={dateFilter}
            onChange={(e) => setDateFilter(e.target.value)}
            aria-label="Фильтр по дате"
            className="bg-card text-foreground border border-border rounded-lg px-2 py-1.5 text-xs"
          />
        </div>

        <div className="flex items-center justify-between text-[11px] text-muted-foreground">
          <span>Найдено записей: {filteredMessages.length}</span>
          {messages.length > 0 && (
            <button
              type="button"
              onClick={onClearHistory}
              className="flex items-center gap-1 text-red-500 hover:underline font-semibold"
            >
              <Trash2 className="w-3 h-3" />
              <span>Очистить текущий чат</span>
            </button>
          )}
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-3 space-y-2.5 text-xs">
        {filteredMessages.length === 0 ? (
          <div className="text-muted-foreground text-center py-6">
            Сообщений по вашему запросу не найдено.
          </div>
        ) : (
          filteredMessages.map((m) => (
            <div
              key={m.id}
              className="rounded-xl p-2.5 border border-border bg-surface text-foreground space-y-1.5"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-bold text-[11px] text-primary inline-flex items-center gap-1">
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
                  {m.timestamp
                    ? ` • ${m.timestamp.slice(0, 16).replace("T", " ")}`
                    : ""}
                </span>
                <button
                  type="button"
                  onClick={() => onDeleteMessage(m.id)}
                  aria-label={`Удалить сообщение ${m.id}`}
                  className="text-muted-foreground hover:text-red-500 p-0.5"
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </button>
              </div>

              <div className="leading-relaxed">
                <MarkdownRenderer content={m.content} />
              </div>

              {m.role === "assistant" && isLocalDev() && m.model_used && (
                <div className="text-[10px] text-muted-foreground font-medium flex items-center gap-1">
                  <Bot className="w-3 h-3 text-primary" />
                  <span>Модель: {m.model_used}</span>
                </div>
              )}

              {m.role === "assistant" && places.length > 0 && (
                <div className="pt-1.5 border-t border-border flex flex-wrap items-center gap-1.5">
                  <select
                    aria-label="Выбрать место для сохранения заметки"
                    value={selectedPlaceByMsg[m.id] ?? defaultPlaceId}
                    onChange={(e) =>
                      setSelectedPlaceByMsg((prev) => ({
                        ...prev,
                        [m.id]: Number(e.target.value),
                      }))
                    }
                    className="bg-card text-foreground border border-border rounded px-2 py-1 text-[11px] max-w-[190px] truncate"
                  >
                    {places.map((pl) => (
                      <option key={pl.id} value={pl.id}>
                        {pl.name}
                      </option>
                    ))}
                  </select>
                  <button
                    type="button"
                    onClick={() => handleSaveToPlace(m)}
                    className="flex items-center gap-1 bg-accent text-primary-foreground px-2.5 py-1 rounded text-[11px] font-semibold"
                  >
                    <BookmarkPlus className="w-3 h-3" />
                    <span>Сохранить ответ в заметки места</span>
                  </button>

                  {savedNoticeByMsg[m.id] && (
                    <span className="inline-flex items-center gap-1 text-[11px] text-green-500 font-semibold">
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      <span>{savedNoticeByMsg[m.id]}</span>
                    </span>
                  )}
                </div>
              )}
            </div>
          ))
        )}
      </div>
    </div>
  );
};
