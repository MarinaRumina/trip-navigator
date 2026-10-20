/**
 * Глобальный хук управления фоновыми ИИ-задачами (`useAiTasks`).
 * Позволяет запускать генерацию/дополнение гидов (`places/{slug}.md`) и вопросы в `GeminiChatDrawer`
 * в фоновом режиме на уровне `App`, чтобы закрытие модального окна или шторки чата не прерывало запрос.
 * Отслеживает секундомер выполнения (`elapsedSec`), пошаговый статус и очередь готовых Toast-уведомлений.
 */
import { useCallback, useEffect, useState } from "react";
import { generateAiPlaceGuide, sendChatMessage } from "../api";
import { ChatMessageItem, ParticipantName, Place } from "../types";

export interface ActiveAiTask {
  id: string;
  kind: "guide" | "chat";
  title: string;
  placeId?: number;
  startedAtMs: number;
}

export interface CompletedAiToast {
  id: string;
  kind: "guide" | "chat";
  title: string;
  placeId?: number;
  markdownContent?: string;
  modelUsed?: string | null;
  chatMessage?: ChatMessageItem;
}

export interface PlaceAiResult {
  markdownContent: string;
  modelUsed: string | null;
  error: string | null;
}

/**
 * Формирует живой пошаговый текст статуса генерации ИИ в зависимости от прошедших секунд.
 *
 * @param elapsedSec Количество прошедших секунд с момента старта запроса.
 * @returns Строка текущего этапа генерации с секундомером.
 */
export function formatAiProgressStage(elapsedSec: number): string {
  if (elapsedSec < 2) {
    return `🔍 Определяем локацию... (${elapsedSec} с)`;
  }
  if (elapsedSec < 5) {
    return `🌐 Собираем легенды и факты в Gemini... (${elapsedSec} с)`;
  }
  return `✍️ Оформляем рассказ... (${elapsedSec} сек)`;
}

/**
 * Воспроизводит мягкий звуковой сигнал готовности ответа через Web Audio API (если поддерживается браузером).
 */
function playCompletionBeep(): void {
  try {
    const AudioCtx =
      window.AudioContext ||
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(660, ctx.currentTime);
    gain.gain.setValueAtTime(0.05, ctx.currentTime);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.12);
  } catch {
    /* ignore in JSDOM or restricted autoplay */
  }
}

/**
 * Хук глобального очереди фоновых запросов к Gemini / Groq.
 *
 * @returns Состояние активных задач, секундомера, результатов по точкам и готовых уведомлений.
 */
export function useAiTasks() {
  const [activeTasks, setActiveTasks] = useState<ActiveAiTask[]>([]);
  const [completedToasts, setCompletedToasts] = useState<CompletedAiToast[]>([]);
  const [placeResults, setPlaceResults] = useState<
    Record<number, PlaceAiResult>
  >({});
  const [lastChatReply, setLastChatReply] = useState<ChatMessageItem | null>(
    null
  );
  const [nowMs, setNowMs] = useState<number>(() => Date.now());

  useEffect(() => {
    if (activeTasks.length === 0) return;
    const timer = window.setInterval(() => {
      setNowMs(Date.now());
    }, 1000);
    return () => window.clearInterval(timer);
  }, [activeTasks.length]);

  const startPlaceGuideTask = useCallback(
    async (
      tripSlug: string,
      place: Place,
      mode: "generate" | "append",
      userName: ParticipantName
    ): Promise<PlaceAiResult | null> => {
      const taskId = `guide-${place.id}-${Date.now()}`;
      const startedAtMs = Date.now();
      setNowMs(startedAtMs);
      setActiveTasks((prev) => [
        ...prev,
        {
          id: taskId,
          kind: "guide",
          title: place.name,
          placeId: place.id,
          startedAtMs,
        },
      ]);
      setPlaceResults((prev) => ({
        ...prev,
        [place.id]: {
          markdownContent: prev[place.id]?.markdownContent || "",
          modelUsed: null,
          error: null,
        },
      }));

      try {
        const res = await generateAiPlaceGuide(
          tripSlug,
          place.id,
          mode,
          userName
        );
        const resultObj: PlaceAiResult = {
          markdownContent: res.markdown_content,
          modelUsed: res.model_used || null,
          error: null,
        };
        setPlaceResults((prev) => ({ ...prev, [place.id]: resultObj }));
        setCompletedToasts((prev) => [
          ...prev,
          {
            id: taskId,
            kind: "guide",
            title: place.name,
            placeId: place.id,
            markdownContent: res.markdown_content,
            modelUsed: res.model_used || null,
          },
        ]);
        playCompletionBeep();
        return resultObj;
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        const errObj: PlaceAiResult = {
          markdownContent: "",
          modelUsed: null,
          error: msg,
        };
        setPlaceResults((prev) => ({ ...prev, [place.id]: errObj }));
        return errObj;
      } finally {
        setActiveTasks((prev) => prev.filter((t) => t.id !== taskId));
      }
    },
    []
  );

  const startChatQuestionTask = useCallback(
    async (
      tripSlug: string,
      payload: {
        user_name: ParticipantName;
        message: string;
        current_lat?: number;
        current_lng?: number;
        active_day?: number;
        use_google_search?: boolean;
      }
    ): Promise<ChatMessageItem | null> => {
      const taskId = `chat-${Date.now()}`;
      const startedAtMs = Date.now();
      setNowMs(startedAtMs);
      const shortTitle =
        payload.message.length > 36
          ? `${payload.message.slice(0, 36)}...`
          : payload.message;

      setActiveTasks((prev) => [
        ...prev,
        { id: taskId, kind: "chat", title: shortTitle, startedAtMs },
      ]);

      try {
        const resp = await sendChatMessage(tripSlug, payload);
        const assistantMessage: ChatMessageItem = {
          ...resp.message,
          model_used: resp.model_used ?? resp.message.model_used ?? null,
        };
        setLastChatReply(assistantMessage);
        setCompletedToasts((prev) => [
          ...prev,
          {
            id: taskId,
            kind: "chat",
            title: shortTitle,
            chatMessage: assistantMessage,
            modelUsed: assistantMessage.model_used,
          },
        ]);
        playCompletionBeep();
        return assistantMessage;
      } finally {
        setActiveTasks((prev) => prev.filter((t) => t.id !== taskId));
      }
    },
    []
  );

  const dismissToast = useCallback((toastId: string) => {
    setCompletedToasts((prev) => prev.filter((t) => t.id !== toastId));
  }, []);

  const getElapsedSec = useCallback(
    (startedAtMs: number) =>
      Math.max(0, Math.floor((nowMs - startedAtMs) / 1000)),
    [nowMs]
  );

  return {
    activeTasks,
    completedToasts,
    placeResults,
    lastChatReply,
    startPlaceGuideTask,
    startChatQuestionTask,
    dismissToast,
    getElapsedSec,
  };
}
