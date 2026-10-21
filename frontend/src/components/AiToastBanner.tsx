/**
 * Глобальный компонент всплывающих уведомлений о готовности фоновых ИИ-задач
 * и действиях пользователя с маршрутом (`AiToastBanner`).
 * Реализован в соответствии с Modern Web Guidance (`persistent-toast-notifications`):
 * использует атрибут `popover="manual"`, чтобы уведомление в top-layer не закрывалось случайно
 * при кликах пользователя по карте Leaflet или расписанию дня и не сдвигало верстку (CLS = 0).
 */
import React, { useEffect, useRef } from "react";
import { BookOpen, CheckCircle2, X } from "lucide-react";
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
 * Отображает стек готовых уведомлений от фонового менеджера ИИ и 3.5-секундных Toast-уведомлений действий.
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
      {actionToasts.map((act) => (
        <div
          key={act.id}
          className="bg-card/95 backdrop-blur-md text-foreground border border-primary rounded-2xl shadow-xl px-3.5 py-2.5 flex items-center justify-between gap-2 text-xs font-semibold"
        >
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-green-500 shrink-0" />
            <span>{act.message}</span>
          </div>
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
      ))}

      {toasts.map((toast) => (

        <div
          key={toast.id}
          className="bg-card text-foreground border-2 border-primary rounded-2xl shadow-2xl p-3 flex flex-col gap-2"
        >
          <div className="flex items-start justify-between gap-2">
            <div className="flex items-center gap-1.5 text-xs font-bold text-green-500">
              <CheckCircle2 className="w-4 h-4 shrink-0" />
              <span>
                {toast.kind === "guide"
                  ? `✅ Гид для «${toast.title}» готов!`
                  : `✅ Ответ ИИ-Штурмана готов!`}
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
              <BookOpen className="w-3.5 h-3.5" />
              <span>Открыть и прочитать</span>
            </button>
          </div>
        </div>
      ))}
    </div>
  );
};
