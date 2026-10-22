/**
 * Глобальный компонент всплывающих уведомлений (`AiToastBanner`) двух типов:
 * - Тип А (Постоянные, `persistent: true` — не исчезают по таймеру, висят до действия пользователя или нажатия `X`):
 *   завершение работы ИИ-Штурмана (`[Открыть чат]`) и завершение генерации/дополнения рассказа ИИ-Гида (`[Открыть гид]`).
 * - Тип Б (Быстрые информационные, `persistent: false` — плавно исчезают через 4 секунды + кнопка `X`):
 *   добавление точки, удаление, переименование, Drag-and-Drop и переключение чекбокса в маршруте.
 * Реализован в соответствии с Modern Web Guidance (`persistent-toast-notifications`):
 * использует атрибут `popover="manual"`, чтобы уведомление в top-layer не закрывалось случайно
 * при кликах по карте Leaflet и не сдвигало верстку (CLS = 0).
 */
import React, { useEffect, useRef } from "react";
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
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

/**
 * Отображает стек постоянных ИИ-уведомлений (Тип А) и 4-секундных информационных Toast-уведомлений (Тип Б).
 *
 * @param props Свойства `AiToastBannerProps`.
 * @returns JSX-элемент контейнера уведомлений или `null`, если очередь пуста.
 */
export const AiToastBanner: React.FC<AiToastBannerProps> = ({
  toasts,
  onOpenToastTarget,
  onDismissToast,
  actionToasts = [],
  onDismissActionToast,
}) => {
  const popoverRef = useRef<HTMLDivElement | null>(null);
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

  return (
    <div
      ref={popoverRef}
      {...({ popover: "manual" } as React.HTMLAttributes<HTMLDivElement>)}
      role="status"
      aria-live="polite"
      className="fixed bottom-4 end-4 z-[1100] flex flex-col gap-2 max-w-sm w-full p-0 bg-transparent border-0 m-0"
    >
      {/* Тип Б: Быстрые информационные Toast-уведомления (4 сек) и постоянные статусные уведомления */}
      {actionToasts.map((act) => (
        <div
          key={act.id}
          data-persistent={act.persistent ? "true" : "false"}
          className={`bg-card/95 backdrop-blur-md text-foreground rounded-2xl shadow-xl px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2 text-xs font-semibold ${
            act.persistent
              ? "border-2 border-red-500"
              : "border border-primary"
          }`}
        >
          <div className="flex items-center gap-2 min-w-0 flex-1">
            {act.persistent ? (
              <AlertTriangle className="w-4 h-4 text-red-500 shrink-0" />
            ) : (
              <CheckCircle2 className="w-4 h-4 text-green-500 shrink-0" />
            )}
            <span className={act.persistent ? "leading-snug" : "truncate"}>
              {act.message}
            </span>
          </div>
          <div className="flex items-center gap-1.5 shrink-0">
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
            {onDismissActionToast && (
              <button
                type="button"
                onClick={() => onDismissActionToast(act.id)}
                aria-label="Закрыть уведомление"
                className="text-muted-foreground hover:text-foreground p-0.5 shrink-0"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>
        </div>
      ))}

      {/* Тип А: Постоянные уведомления о готовности ИИ-Гида или ИИ-Штурмана (не исчезают по таймеру) */}
      {toasts.map((toast) => (
        <div
          key={toast.id}
          data-persistent="true"
          className="bg-card text-foreground border-2 border-primary rounded-2xl shadow-2xl p-3 flex flex-col gap-2"
        >
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-bold text-green-500">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>
                {toast.kind === "guide"
                  ? `Гид для «${toast.title}» готов!`
                  : `Ответ ИИ-Штурмана готов!`}
              </span>
            </div>
            <button
              type="button"
              onClick={() => onDismissToast(toast.id)}
              aria-label="Скрыть уведомление"
              className="text-muted-foreground hover:text-foreground p-0.5"
            >
              <X className="w-3.5 h-3.5" />
            </button>
          </div>

          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] text-muted-foreground truncate">
              Сохранено в базу поездки и .md файл
            </span>
            <button
              type="button"
              onClick={() => {
                onOpenToastTarget(toast);
                onDismissToast(toast.id);
              }}
              className="flex items-center gap-1 bg-accent text-primary-foreground px-3 py-1 rounded-lg text-xs font-semibold shrink-0 shadow-sm"
            >
              {toast.kind === "guide" ? (
                <>
                  <BookOpen className="w-3.5 h-3.5" />
                  <span>Открыть гид</span>
                </>
              ) : (
                <>
                  <MessageSquare className="w-3.5 h-3.5" />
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
