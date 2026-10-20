/**
 * Глобальный компонент всплывающих уведомлений о готовности фоновых ИИ-задач (`AiToastBanner`).
 * Реализован в соответствии с Modern Web Guidance (`persistent-toast-notifications`):
 * использует атрибут `popover="manual"`, чтобы уведомление в top-layer не закрывалось случайно
 * при кликах пользователя по карте Leaflet или расписанию дня.
 */
import React, { useEffect, useRef } from "react";
import { BookOpen, CheckCircle2, X } from "lucide-react";
import { CompletedAiToast } from "../hooks/useAiTasks";

export interface AiToastBannerProps {
  toasts: CompletedAiToast[];
  onOpenToastTarget: (toast: CompletedAiToast) => void;
  onDismissToast: (id: string) => void;
}

/**
 * Отображает стек готовых уведомлений от фонового менеджера ИИ с кнопкой «Открыть и прочитать».
 *
 * @param props Свойства `AiToastBannerProps`.
 * @returns JSX-элемент контейнера уведомлений или `null`, если очередь пуста.
 */
export const AiToastBanner: React.FC<AiToastBannerProps> = ({
  toasts,
  onOpenToastTarget,
  onDismissToast,
}) => {
  const popoverRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    const el = popoverRef.current as
      | (HTMLDivElement & { showPopover?: () => void })
      | null;
    if (el && toasts.length > 0 && typeof el.showPopover === "function") {
      try {
        el.showPopover();
      } catch {
        /* already open or unsupported in JSDOM */
      }
    }
  }, [toasts.length]);

  if (toasts.length === 0) return null;

  return (
    <div
      ref={popoverRef}
      {...({ popover: "manual" } as React.HTMLAttributes<HTMLDivElement>)}
      role="status"
      aria-live="polite"
      className="fixed bottom-4 end-4 z-50 flex flex-col gap-2 max-w-sm w-full p-0 bg-transparent border-0 m-0"
    >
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
