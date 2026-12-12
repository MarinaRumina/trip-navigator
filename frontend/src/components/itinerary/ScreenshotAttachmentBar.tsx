/**
 * Переиспользуемая компактная панель прикрепления скриншота/файла (`ScreenshotAttachmentBar`):
 * - стилизованная кнопка «Выбрать файл» (`Paperclip`, поверх скрытого `<input type="file" className="hidden" />`)
 *   в одной строке с кнопкой «Вставить скриншот» (`ClipboardPaste` через `navigator.clipboard.read()`);
 * - компактное превью прикрепленного файла или изображения (миниатюра, имя, размер, кнопка удаления `X`);
 * - человекочитаемая подсказка на случай ограничений разрешений браузера.
 */
import React, { useEffect, useRef, useState } from "react";
import { ClipboardPaste, FileText, Image as ImageIcon, Paperclip, X } from "lucide-react";
import {
  formatFileSizeLabel,
  isSupportedImageFile,
  readImageFromNavigatorClipboard,
} from "../../utils/imagePasteAndCompress";

export interface ScreenshotAttachmentBarProps {
  file: File | null;
  accept?: string;
  disabled?: boolean;
  testIdPrefix?: string;
  onSelectFile: (file: File | null) => void;
}

/**
 * Рендерит единую строку кнопок «Выбрать файл» и «Вставить скриншот» с превью выбранного файла.
 */
export const ScreenshotAttachmentBar: React.FC<ScreenshotAttachmentBarProps> = ({
  file,
  accept = ".pdf,.txt,.png,.jpg,.jpeg,.webp,.gif",
  disabled = false,
  testIdPrefix = "attachment",
  onSelectFile,
}) => {
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [clipboardHint, setClipboardHint] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const isImg = isSupportedImageFile(file);

  useEffect(() => {
    if (!file || !isImg || typeof URL === "undefined" || !URL.createObjectURL) {
      setPreviewUrl(null);
      return;
    }
    const url = URL.createObjectURL(file);
    setPreviewUrl(url);
    return () => {
      URL.revokeObjectURL(url);
    };
  }, [file, isImg]);

  const handlePasteButtonClick = async () => {
    setClipboardHint(null);
    const res = await readImageFromNavigatorClipboard();
    if (res.file) {
      onSelectFile(res.file);
    } else if (res.hint) {
      setClipboardHint(res.hint);
    }
  };

  return (
    <div className="space-y-1.5">
      <div className="flex flex-wrap items-center gap-2">
        <input
          ref={fileInputRef}
          type="file"
          data-testid={`${testIdPrefix}-file-input`}
          accept={accept}
          onChange={(e) => {
            onSelectFile(e.target.files?.[0] || null);
            e.target.value = "";
          }}
          className="hidden"
        />
        <button
          type="button"
          data-testid={`${testIdPrefix}-pick-file-btn`}
          disabled={disabled}
          onClick={() => fileInputRef.current?.click()}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-foreground border border-border text-[11px] font-semibold disabled:opacity-50"
        >
          <Paperclip className="w-3.5 h-3.5 text-primary shrink-0" />
          <span>Выбрать файл</span>
        </button>
        <button
          type="button"
          data-testid={`${testIdPrefix}-paste-screenshot-btn`}
          disabled={disabled}
          onClick={() => void handlePasteButtonClick()}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-card hover:bg-muted text-foreground border border-border text-[11px] font-semibold disabled:opacity-50"
        >
          <ClipboardPaste className="w-3.5 h-3.5 text-primary shrink-0" />
          <span>Вставить скриншот</span>
        </button>
        <span className="text-[11px] text-muted-foreground">
          Cmd+V / Ctrl+V или перетащите сюда
        </span>
      </div>

      {clipboardHint && (
        <div
          data-testid={`${testIdPrefix}-clipboard-hint`}
          className="text-[11px] text-muted-foreground bg-card border border-border rounded-lg px-2.5 py-1.5"
        >
          {clipboardHint}
        </div>
      )}

      {file && (
        <div
          data-testid={`${testIdPrefix}-preview-chip`}
          className="flex items-center justify-between gap-2 p-1.5 rounded-lg bg-card border border-primary/40"
        >
          <div className="flex items-center gap-2 min-w-0">
            {previewUrl ? (
              <img
                src={previewUrl}
                alt={file.name}
                className="w-10 h-10 rounded-md object-cover border border-border shrink-0"
              />
            ) : isImg ? (
              <div className="w-8 h-8 rounded-md bg-surface border border-border flex items-center justify-center shrink-0">
                <ImageIcon className="w-4 h-4 text-primary" />
              </div>
            ) : (
              <div className="w-8 h-8 rounded-md bg-surface border border-border flex items-center justify-center shrink-0">
                <FileText className="w-4 h-4 text-primary" />
              </div>
            )}
            <div className="min-w-0">
              <div className="text-[11px] font-semibold text-foreground break-all leading-tight">
                {file.name}
              </div>
              <div className="text-[10px] text-muted-foreground">
                {formatFileSizeLabel(file.size)}
              </div>
            </div>
          </div>
          <button
            type="button"
            aria-label="Удалить прикрепленный файл"
            data-testid={`${testIdPrefix}-remove-file-btn`}
            disabled={disabled}
            onClick={() => {
              setClipboardHint(null);
              onSelectFile(null);
            }}
            className="p-1 rounded-md text-muted-foreground hover:text-foreground hover:bg-muted shrink-0"
          >
            <X className="w-3.5 h-3.5" />
          </button>
        </div>
      )}
    </div>
  );
};
