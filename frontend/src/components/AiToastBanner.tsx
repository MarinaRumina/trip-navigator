/**
 * Глобальный компонент всплывающих уведомлений (`AiToastBanner`) с поддержкой многострочного текста без обрезки:
 * - Свободный перенос длинных сообщений и ошибок (`whitespace-pre-wrap break-words`, `max-w-xl`, `max-h-48 overflow-y-auto`);
 * - Кнопка быстрого копирования текста ошибки в буфер обмена;
 * - 100% непрозрачный семантический фон `bg-card` (Zero Emoji Policy, только SVG `lucide-react`);
 * - Атрибут `popover="manual"`, чтобы уведомление в top-layer не закрывалось случайно при кликах по карте.
 */
import React, { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  BookOpen,
  Check,
  CheckCircle2,
  Copy,
  MessageSquare,
  Navigation,
  Undo2,
  X,
} from "lucide-react";
import { CompletedAiToast } from "../hooks/useAiTasks";
import { ActionToastItem } from "../types";

export interface AiToastBannerProps {
  toasts: CompletedAiToast[];
  onOpenToastTarget: (toast: CompletedAiToast) => void;
  onDismissToast: (id: string) => void;
  actionToasts?: ActionToastItem[];
  onDismissActionToast?: (id: string) => void;
}

/** Определяет, является ли уведомление сообщением об ошибке. */
export function isErrorToastMessage(
  message: string,
  tone?: ActionToastItem["tone"],
  persistent?: boolean
): boolean {
  if (tone === "error") return true;
  if (tone === "success" || tone === "info") return false;
  if (persistent) return true;
  return /^(ошибка|не удалось|сбой|доступ запрещен)/i.test((message || "").trim());
}

export const AiToastBanner: React.FC<AiToastBannerProps> = ({
  toasts,
  onOpenToastTarget,
  onDismissToast,
  actionToasts = [],
  onDismissActionToast,
}) => {
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const totalCount = toasts.length + actionToasts.length;

  useEffect(() => {
    const el = popoverRef.current as
      | (HTMLDivElement & { showPopover?: () => void })
      | null;
    if (el && totalCount > 0 && typeof el.showPopover === "function") {
      try {
        el.showPopover();
      } catch {
        /* already open or unsupported in JSDOM */
      }
    }
  }, [totalCount]);

  if (totalCount === 0) return null;

  const handleCopyText = async (id: string, text: string) => {
    try {
      await navigator.clipboard?.writeText(text);
      setCopiedId(id);
      window.setTimeout(() => {
        setCopiedId((cur) => (cur === id ? null : cur));
      }, 2000);
    } catch {
      /* clipboard unavailable */
    }
  };

  return (
    <div
      ref={popoverRef}
      {...({ popover: "manual" } as React.HTMLAttributes<HTMLDivElement>)}
      role="status"
      aria-live="polite"
      data-testid="ai-toast-banner-stack"
      className="fixed bottom-4 end-4 start-4 sm:start-auto z-[1300] flex flex-col gap-2 max-w-xl sm:w-[min(36rem,calc(100vw-2rem))] p-0 bg-transparent border-0 m-0"
    >
      {actionToasts.map((act) => {
        const isErr = isErrorToastMessage(act.message, act.tone, act.persistent);
        const showCopyBtn = isErr || act.message.length > 75;

        return (
          <div
            key={act.id}
            data-testid={`action-toast-${act.id}`}
            data-toast-tone={isErr ? "error" : "info"}
            data-persistent={act.persistent ? "true" : "false"}
            className={`bg-card text-foreground rounded-2xl shadow-2xl px-3.5 py-2.5 flex items-start justify-between gap-2.5 text-xs font-semibold ${
              isErr ? "border-2 border-red-500" : "border border-primary"
            }`}
          >
            <div className="flex items-start gap-2 min-w-0 flex-1">
              {isErr ? (
                <AlertTriangle className="w-4 h-4 text-red-500 shrink-0 mt-0.5" />
              ) : (
                <CheckCircle2 className="w-4 h-4 text-green-500 shrink-0 mt-0.5" />
              )}
              <div
                data-testid="action-toast-message"
                className="min-w-0 flex-1 max-h-48 overflow-y-auto whitespace-pre-wrap break-words leading-relaxed"
              >
                {act.message}
              </div>
            </div>

            <div className="flex items-center gap-1 shrink-0">
              {act.actionUrl && act.actionLabel && (
                <a
                  href={act.actionUrl}
                  target="_blank"
                  rel="noreferrer"
                  className="inline-flex items-center gap-1 bg-accent text-primary-foreground px-2.5 py-1 rounded-lg text-[11px] font-bold hover:opacity-90 transition-opacity"
                >
                  <Navigation className="w-3 h-3 shrink-0" />
                  <span>{act.actionLabel}</span>
                </a>
              )}
              {act.onUndo && (
                <button
                  type="button"
                  onClick={() => {
                    act.onUndo?.();
                    onDismissActionToast?.(act.id);
                  }}
                  className="inline-flex items-center gap-1 bg-accent text-primary-foreground px-2 py-0.5 rounded-lg text-[11px] font-bold hover:opacity-90 transition-opacity"
                >
                  <Undo2 className="w-3 h-3 shrink-0" />
                  <span>Отменить</span>
                </button>
              )}
              {showCopyBtn && (
                <button
                  type="button"
                  data-testid={`copy-toast-btn-${act.id}`}
                  title="Скопировать текст сообщения"
                  aria-label="Скопировать текст сообщения"
                  onClick={() => void handleCopyText(act.id, act.message)}
                  className="p-1 rounded-lg bg-surface hover:bg-muted text-muted-foreground hover:text-foreground border border-border"
                >
                  {copiedId === act.id ? (
                    <Check className="w-3.5 h-3.5 text-green-500" />
                  ) : (
                    <Copy className="w-3.5 h-3.5" />
                  )}
                </button>
              )}
              {onDismissActionToast && (
                <button
                  type="button"
                  onClick={() => onDismissActionToast(act.id)}
                  aria-label="Закрыть уведомление"
                  className="p-1 rounded-lg text-muted-foreground hover:text-foreground shrink-0"
                >
                  <X className="w-3.5 h-3.5" />
                </button>
              )}
            </div>
          </div>
        );
      })}

      {toasts.map((toast) => (
        <div
          key={toast.id}
          data-persistent="true"
          className="bg-card text-foreground border-2 border-primary rounded-2xl shadow-2xl p-3 flex flex-col gap-2"
        >
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-start gap-1.5 text-xs font-bold text-green-500 min-w-0">
              <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5" />
              <span className="whitespace-pre-wrap break-words">
                {toast.kind === "guide"
                  ? `Гид для «${toast.title}» готов!`
                  : `Ответ ИИ-Штурмана готов!`}
              </span>
            </div>
            <button
              type="button"
              onClick={() => onDismissToast(toast.id)}
              aria-label="Скрыть уведомление"
              className="text-muted-foreground hover:text-foreground p-0.5 shrink-0"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] text-muted-foreground">
              Сохранено в базу поездки и .md файл
            </span>
            <button
              type="button"
              onClick={() => {
                onOpenToastTarget(toast);
                onDismissToast(toast.id);
              }}
              className="inline-flex items-center gap-1 bg-accent text-primary-foreground px-3 py-1 rounded-lg text-xs font-semibold hover:opacity-90 transition-opacity shrink-0"
            >
              {toast.kind === "guide" ? (
                <>
                  <BookOpen className="w-3.5 h-3.5 shrink-0" />
                  <span>Открыть гид</span>
                </>
              ) : (
                <>
                  <MessageSquare className="w-3.5 h-3.5 shrink-0" />
                  <span>Открыть чат</span>
                </>
              )}
            </button>
          </div>
        </div>
      ))}
    </div>
  );
};
