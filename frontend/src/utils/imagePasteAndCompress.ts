/**
 * Утилиты работы с изображениями/скриншотами из буфера обмена (`Cmd+V` / `Ctrl+V` / `navigator.clipboard.read()`),
 * Drag-and-Drop и клиентского сжатия через `<canvas>` (до `1800px` по длинной стороне, качество `0.85`).
 */

const IMAGE_MIME_TYPES = new Set([
  "image/png",
  "image/jpeg",
  "image/jpg",
  "image/webp",
  "image/gif",
]);

/** Проверяет, является ли файл поддерживаемым изображением (`PNG`, `JPEG`, `WEBP`, `GIF`). */
export function isSupportedImageFile(file: File | null | undefined): boolean {
  if (!file) return false;
  if (file.type && IMAGE_MIME_TYPES.has(file.type.toLowerCase())) {
    return true;
  }
  const lowerName = (file.name || "").toLowerCase();
  return /\.(png|jpe?g|webp|gif)$/.test(lowerName);
}

/** Форматирует размер файла в человекочитаемый вид (`КБ` / `МБ`). */
export function formatFileSizeLabel(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 КБ";
  if (bytes < 1024 * 1024) {
    return `${Math.max(1, Math.round(bytes / 1024))} КБ`;
  }
  return `${(bytes / (1024 * 1024)).toFixed(1)} МБ`;
}

/** Извлекает первое изображение из события `onPaste` (`ClipboardEvent`). */
export function extractImageFromClipboardEvent(
  event: Pick<ClipboardEvent, "clipboardData">
): File | null {
  const data = event.clipboardData;
  if (!data) return null;

  if (data.items && data.items.length > 0) {
    for (let i = 0; i < data.items.length; i += 1) {
      const item = data.items[i];
      if (item.kind === "file" || item.type.startsWith("image/")) {
        const f = item.getAsFile();
        if (f && isSupportedImageFile(f)) {
          return ensureNamedImageFile(f);
        }
      }
    }
  }

  if (data.files && data.files.length > 0) {
    for (let i = 0; i < data.files.length; i += 1) {
      const f = data.files[i];
      if (isSupportedImageFile(f)) {
        return ensureNamedImageFile(f);
      }
    }
  }
  return null;
}

/** Извлекает первый подходящий файл из события Drag-and-Drop (`DataTransfer`). */
export function extractFileFromDragData(
  dataTransfer: DataTransfer | null | undefined,
  allowedExtraExtensions: string[] = []
): File | null {
  if (!dataTransfer || !dataTransfer.files || dataTransfer.files.length === 0) {
    return null;
  }
  for (let i = 0; i < dataTransfer.files.length; i += 1) {
    const file = dataTransfer.files[i];
    if (isSupportedImageFile(file)) {
      return ensureNamedImageFile(file);
    }
    const ext = (file.name.split(".").pop() || "").toLowerCase();
    if (allowedExtraExtensions.includes(ext)) {
      return file;
    }
  }
  return null;
}

/** Читает изображение из системного буфера обмена через `navigator.clipboard.read()`. */
export async function readImageFromNavigatorClipboard(): Promise<{
  file: File | null;
  hint?: string;
}> {
  if (
    typeof navigator === "undefined" ||
    !navigator.clipboard ||
    typeof navigator.clipboard.read !== "function"
  ) {
    return {
      file: null,
      hint: "Нажмите Cmd+V (Mac) или Ctrl+V (Windows/Linux) в поле ввода выше — браузер не поддерживает кнопку чтения буфера.",
    };
  }
  try {
    const items = await navigator.clipboard.read();
    for (const item of items) {
      const imgType = item.types.find((t) => IMAGE_MIME_TYPES.has(t.toLowerCase()));
      if (imgType) {
        const blob = await item.getType(imgType);
        const ext = imgType.split("/")[1]?.replace("jpeg", "jpg") || "png";
        const file = new File([blob], `screenshot_${Date.now()}.${ext}`, {
          type: imgType,
        });
        return { file };
      }
    }
    return {
      file: null,
      hint: "В буфере обмена сейчас нет изображения. Сделайте скриншот или скопируйте картинку и нажмите Cmd+V / Ctrl+V.",
    };
  } catch {
    return {
      file: null,
      hint: "Браузер ограничил доступ к буферу по кнопке — кликните в поле ввода и нажмите Cmd+V / Ctrl+V.",
    };
  }
}

function ensureNamedImageFile(file: File): File {
  if (file.name && file.name.trim() && file.name !== "image.png") {
    return file;
  }
  const mime = file.type || "image/png";
  const ext = mime.split("/")[1]?.replace("jpeg", "jpg") || "png";
  return new File([file], `screenshot_${Date.now()}.${ext}`, { type: mime });
}

/**
 * Сжимает изображение на клиенте через `<canvas>` (максимум `1800px` по длинной стороне, качество `0.85`).
 * В окружениях без Canvas (`jsdom` в тестах) или для маленьких файлов/GIF безопасно возвращает исходный файл.
 */
export async function compressImageForUpload(
  file: File,
  maxDimension = 1800,
  quality = 0.85
): Promise<File> {
  if (!isSupportedImageFile(file)) {
    return file;
  }
  // Не перекодируем GIF и небольшие скриншоты (< 180 КБ), чтобы не терять четкость мелких QR-кодов
  if (file.type === "image/gif" || file.size < 180 * 1024) {
    return ensureNamedImageFile(file);
  }
  if (typeof document === "undefined" || typeof URL === "undefined" || !URL.createObjectURL) {
    return ensureNamedImageFile(file);
  }

  return new Promise<File>((resolve) => {
    const objectUrl = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      try {
        URL.revokeObjectURL(objectUrl);
        const srcW = img.naturalWidth || img.width;
        const srcH = img.naturalHeight || img.height;
        if (!srcW || !srcH) {
          resolve(ensureNamedImageFile(file));
          return;
        }
        const longest = Math.max(srcW, srcH);
        const scale = longest > maxDimension ? maxDimension / longest : 1;
        const targetW = Math.max(1, Math.round(srcW * scale));
        const targetH = Math.max(1, Math.round(srcH * scale));

        const canvas = document.createElement("canvas");
        canvas.width = targetW;
        canvas.height = targetH;
        const ctx = canvas.getContext("2d");
        if (!ctx) {
          resolve(ensureNamedImageFile(file));
          return;
        }
        ctx.drawImage(img, 0, 0, targetW, targetH);

        const tryEncode = (targetMime: string, ext: string, onFail?: () => void) => {
          canvas.toBlob(
            (blob) => {
              if (!blob) {
                if (onFail) onFail();
                else resolve(ensureNamedImageFile(file));
                return;
              }
              if (blob.size >= file.size && scale === 1) {
                resolve(ensureNamedImageFile(file));
                return;
              }
              const baseName = (file.name || "screenshot").replace(/\.[^.]+$/, "");
              resolve(
                new File([blob], `${baseName}.${ext}`, {
                  type: targetMime,
                })
              );
            },
            targetMime,
            quality
          );
        };

        tryEncode("image/webp", "webp", () => {
          tryEncode("image/jpeg", "jpg");
        });
      } catch {
        resolve(ensureNamedImageFile(file));
      }
    };
    img.onerror = () => {
      URL.revokeObjectURL(objectUrl);
      resolve(ensureNamedImageFile(file));
    };
    img.src = objectUrl;
  });
}
