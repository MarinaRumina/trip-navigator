/**
 * Переиспользуемая горизонтальная карусель с поддержкой Drag-to-Scroll мышью,
 * прокрутки колесиком мыши (`onWheel`), свайпа пальцем и боковых кнопок-стрелок.
 * Используется в оперативной полосе инструментов (`HeaderBar`), полосе дней и полосе слоев (`MapToolbar`).
 */
import React, { useCallback, useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";

export interface HorizontalDragScrollProps {
  /** Дочерние элементы горизонтальной ленты. */
  children: React.ReactNode;
  /** Дополнительные CSS-классы для внешней обертки. */
  className?: string;
  /** Дополнительные CSS-классы для внутреннего прокручиваемого контейнера. */
  contentClassName?: string;
  /** Атрибут `data-testid` для внутреннего прокручиваемого контейнера. */
  dataTestId?: string;
  /** Доступная подпись `aria-label` для области прокрутки. */
  ariaLabel?: string;
  /** Шаг прокрутки в пикселях при нажатии на боковые стрелки (по умолчанию `180`). */
  scrollStepPx?: number;
}

/**
 * Отображает горизонтально прокручиваемую полосу с поддержкой перетаскивания мышью (`Drag-to-Scroll`),
 * прокрутки колесиком мыши и автоматическими кнопками-стрелками по краям, когда контент шире контейнера.
 *
 * @param props Свойства `HorizontalDragScrollProps`.
 * @returns JSX-элемент горизонтальной карусели.
 */
export const HorizontalDragScroll: React.FC<HorizontalDragScrollProps> = ({
  children,
  className = "",
  contentClassName = "",
  dataTestId,
  ariaLabel,
  scrollStepPx = 180,
}) => {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const isMouseDownRef = useRef(false);
  const hasDraggedRef = useRef(false);
  const startXRef = useRef(0);
  const initialScrollLeftRef = useRef(0);

  const [canScrollStart, setCanScrollStart] = useState(false);
  const [canScrollEnd, setCanScrollEnd] = useState(false);

  const updateScrollButtons = useCallback(() => {
    const el = scrollRef.current;
    if (!el) return;
    const maxScroll = el.scrollWidth - el.clientWidth;
    setCanScrollStart(el.scrollLeft > 2);
    setCanScrollEnd(maxScroll > 2 && el.scrollLeft < maxScroll - 2);
  }, []);

  useEffect(() => {
    updateScrollButtons();
    const el = scrollRef.current;
    if (!el) return;

    const handleResize = () => updateScrollButtons();
    window.addEventListener("resize", handleResize);

    let observer: ResizeObserver | null = null;
    if (typeof ResizeObserver !== "undefined") {
      observer = new ResizeObserver(() => updateScrollButtons());
      observer.observe(el);
    }

    return () => {
      window.removeEventListener("resize", handleResize);
      observer?.disconnect();
    };
  }, [updateScrollButtons, children]);

  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    const el = scrollRef.current;
    if (!el || e.button !== 0) return;
    isMouseDownRef.current = true;
    hasDraggedRef.current = false;
    startXRef.current = e.pageX - el.offsetLeft;
    initialScrollLeftRef.current = el.scrollLeft;
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!isMouseDownRef.current) return;
    const el = scrollRef.current;
    if (!el) return;
    const x = e.pageX - el.offsetLeft;
    const deltaX = x - startXRef.current;
    if (Math.abs(deltaX) > 4) {
      hasDraggedRef.current = true;
      el.scrollLeft = initialScrollLeftRef.current - deltaX;
      updateScrollButtons();
    }
  };

  const handleMouseUpOrLeave = () => {
    isMouseDownRef.current = false;
  };

  const handleClickCapture = (e: React.MouseEvent<HTMLDivElement>) => {
    if (hasDraggedRef.current) {
      e.stopPropagation();
      e.preventDefault();
      hasDraggedRef.current = false;
    }
  };

  const handleWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    const el = scrollRef.current;
    if (!el) return;
    if (el.scrollWidth <= el.clientWidth) return;
    if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
      el.scrollLeft += e.deltaY;
      updateScrollButtons();
    }
  };

  const scrollByOffset = (offsetPx: number) => {
    const el = scrollRef.current;
    if (!el) return;
    if (typeof el.scrollBy === "function") {
      try {
        el.scrollBy({ left: offsetPx, behavior: "smooth" });
      } catch {
        el.scrollLeft += offsetPx;
      }
    } else {
      el.scrollLeft += offsetPx;
    }
    window.setTimeout(updateScrollButtons, 180);
  };

  return (
    <div className={`relative flex items-center min-w-0 ${className}`}>
      {canScrollStart && (
        <button
          type="button"
          data-testid="drag-scroll-start-btn"
          aria-label="Прокрутить влево"
          title="Прокрутить влево"
          onClick={() => scrollByOffset(-scrollStepPx)}
          className="absolute start-0 z-10 h-6 w-6 rounded-full bg-card/95 hover:bg-muted text-foreground border border-border shadow-sm flex items-center justify-center shrink-0"
        >
          <ChevronLeft className="w-3.5 h-3.5 shrink-0" />
        </button>
      )}

      <div
        ref={scrollRef}
        data-testid={dataTestId}
        aria-label={ariaLabel}
        onScroll={updateScrollButtons}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUpOrLeave}
        onMouseLeave={handleMouseUpOrLeave}
        onClickCapture={handleClickCapture}
        onWheel={handleWheel}
        className={`flex items-center gap-1 overflow-x-auto no-scrollbar flex-nowrap flex-1 min-w-0 py-0.5 select-none cursor-grab active:cursor-grabbing ${contentClassName}`}
      >
        {children}
      </div>

      {canScrollEnd && (
        <button
          type="button"
          data-testid="drag-scroll-end-btn"
          aria-label="Прокрутить вправо"
          title="Прокрутить вправо"
          onClick={() => scrollByOffset(scrollStepPx)}
          className="absolute end-0 z-10 h-6 w-6 rounded-full bg-card/95 hover:bg-muted text-foreground border border-border shadow-sm flex items-center justify-center shrink-0"
        >
          <ChevronRight className="w-3.5 h-3.5 shrink-0" />
        </button>
      )}
    </div>
  );
};
