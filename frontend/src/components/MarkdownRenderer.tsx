/**
 * Чистый безопасный компонент рендеринга Markdown (`MarkdownRenderer`).
 * Преобразует заголовки (`#`, `##`, `###`), списки (`-`, `*`, `1.`), цитаты (`>`),
 * жирный шрифт (`**текст**`), курсив (`*текст*`), код и ссылки в аккуратные семантические
 * элементы без сырых символов `**` и `###`.
 */
import React from "react";

export interface MarkdownRendererProps {
  content: string;
  className?: string;
}

/**
 * Разбирает строковый фрагмент на инлайн-узлы (жирный текст, код, ссылки, курсив).
 *
 * @param text Исходная строка абзаца или пункта списка.
 * @returns Массив React-узлов без сырых символов `**`.
 */
export function renderInlineMarkdown(text: string): React.ReactNode[] {
  if (!text) return [];
  const tokenRegex =
    /(\*\*([^*]+)\*\*|__([^_]+)__|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|\*([^*]+)\*)/g;
  const nodes: React.ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let keyCounter = 0;

  while ((match = tokenRegex.exec(text)) !== null) {
    if (match.index > lastIndex) {
      const plain = text.slice(lastIndex, match.index).replace(/\*\*/g, "");
      nodes.push(plain);
    }
    keyCounter += 1;
    if (match[2] !== undefined || match[3] !== undefined) {
      const boldText = match[2] ?? match[3];
      nodes.push(
        <strong key={`b-${keyCounter}`} className="font-semibold text-foreground">
          {boldText}
        </strong>
      );
    } else if (match[4] !== undefined) {
      nodes.push(
        <code
          key={`c-${keyCounter}`}
          className="bg-muted text-foreground px-1 py-0.5 rounded font-mono text-[11px]"
        >
          {match[4]}
        </code>
      );
    } else if (match[5] !== undefined && match[6] !== undefined) {
      nodes.push(
        <a
          key={`a-${keyCounter}`}
          href={match[6]}
          target="_blank"
          rel="noreferrer"
          className="text-primary underline font-medium"
        >
          {match[5]}
        </a>
      );
    } else if (match[7] !== undefined) {
      nodes.push(
        <em key={`i-${keyCounter}`} className="italic">
          {match[7]}
        </em>
      );
    }
    lastIndex = tokenRegex.lastIndex;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex).replace(/\*\*/g, ""));
  }
  return nodes;
}

/**
 * Отображает отформатированный Markdown-текст в гидах локаций и чате ИИ-штурмана.
 *
 * @param props Свойства `MarkdownRendererProps`.
 * @returns JSX-дерево отформатированного текста.
 */
export const MarkdownRenderer: React.FC<MarkdownRendererProps> = ({
  content,
  className = "",
}) => {
  if (!content || !content.trim()) return null;

  const lines = content.split(/\r?\n/);
  const blocks: React.ReactNode[] = [];
  let currentList: { ordered: boolean; items: string[] } | null = null;

  const flushList = (keyPrefix: string) => {
    if (!currentList) return;
    if (currentList.ordered) {
      blocks.push(
        <ol
          key={`${keyPrefix}-ol`}
          className="list-decimal ps-4 space-y-1 my-1 text-foreground"
        >
          {currentList.items.map((item, idx) => (
            <li key={idx}>{renderInlineMarkdown(item)}</li>
          ))}
        </ol>
      );
    } else {
      blocks.push(
        <ul
          key={`${keyPrefix}-ul`}
          className="list-disc ps-4 space-y-1 my-1 text-foreground"
        >
          {currentList.items.map((item, idx) => (
            <li key={idx}>{renderInlineMarkdown(item)}</li>
          ))}
        </ul>
      );
    }
    currentList = null;
  };

  lines.forEach((rawLine, idx) => {
    const line = rawLine.trim();
    if (!line) {
      flushList(`empty-${idx}`);
      return;
    }

    if (/^---+$/.test(line)) {
      flushList(`hr-${idx}`);
      blocks.push(<hr key={`hr-${idx}`} className="border-border my-2" />);
      return;
    }

    const headingMatch = /^(#{1,6})\s+(.+)$/.exec(line);
    if (headingMatch) {
      flushList(`h-${idx}`);
      const level = headingMatch[1].length;
      const headingText = headingMatch[2].replace(/^#+\s*/, "");
      const sizeClass =
        level === 1
          ? "text-sm font-bold text-foreground mt-2 mb-1"
          : level === 2
          ? "text-xs font-bold text-primary mt-2 mb-1"
          : "text-xs font-semibold text-foreground mt-1.5 mb-0.5";
      blocks.push(
        <div key={`h-${idx}`} role="heading" aria-level={level} className={sizeClass}>
          {renderInlineMarkdown(headingText)}
        </div>
      );
      return;
    }

    const bulletMatch = /^[-*•]\s+(.+)$/.exec(line);
    if (bulletMatch) {
      if (!currentList || currentList.ordered) {
        flushList(`ul-switch-${idx}`);
        currentList = { ordered: false, items: [] };
      }
      currentList.items.push(bulletMatch[1]);
      return;
    }

    const numMatch = /^\d+[.)]\s+(.+)$/.exec(line);
    if (numMatch) {
      if (!currentList || !currentList.ordered) {
        flushList(`ol-switch-${idx}`);
        currentList = { ordered: true, items: [] };
      }
      currentList.items.push(numMatch[1]);
      return;
    }

    flushList(`p-${idx}`);

    if (line.startsWith(">")) {
      const quoteText = line.replace(/^>\s*/, "");
      blocks.push(
        <blockquote
          key={`q-${idx}`}
          className="border-s-2 border-primary ps-2.5 italic text-muted-foreground my-1"
        >
          {renderInlineMarkdown(quoteText)}
        </blockquote>
      );
      return;
    }

    blocks.push(
      <p key={`p-${idx}`} className="leading-relaxed my-1 text-foreground">
        {renderInlineMarkdown(line)}
      </p>
    );
  });

  flushList("final");

  return <div className={`space-y-1 ${className}`}>{blocks}</div>;
};
