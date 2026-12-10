/**
 * Единый модуль человекочитаемого разбора HTTP-ошибок FastAPI / Pydantic и разрешения часового пояса браузера.
 *
 * Гарантирует соблюдение стандарта `Human-Readable Errors` из `.antigravityrules`:
 * ни один тост или баннер НИКОГДА не выводит сырой JSON вида `{"detail":"..."}`.
 */

/**
 * Структурированная ошибка HTTP-запроса к бэкенду с сохранением кода статуса и распарсенного `detail`.
 */
export class ApiHttpError extends Error {
  public readonly status: number;
  public readonly detail: unknown;

  constructor(message: string, status: number, detail?: unknown) {
    super(message);
    this.name = "ApiHttpError";
    this.status = status;
    this.detail = detail;
  }
}

/**
 * Извлекает понятное человеку сообщение об ошибке из текста ответа бэкенда, JSON-объекта `{"detail": ...}`
 * (включая массив ошибок валидации Pydantic и `409 Conflict` с `detail.message`) или экземпляра `Error`.
 *
 * @param errOrText Сырой текст ответа, объект ошибки или строка.
 * @param status Опциональный HTTP-статус ответа.
 * @returns Чистая человекочитаемая строка без сырой JSON-обертки.
 */
export function extractApiErrorMessage(
  errOrText: unknown,
  status?: number
): string {
  const parsed = parseDetailPayload(errOrText);
  if (parsed) return parsed;
  if (status) return `Ошибка запроса (HTTP ${status})`;
  return "Произошла ошибка при обращении к серверу";
}

function parseDetailPayload(input: unknown): string | null {
  if (input == null) return null;

  if (input instanceof ApiHttpError) {
    return input.message;
  }

  if (input instanceof Error) {
    return parseDetailPayload(input.message) || input.message;
  }

  if (typeof input === "string") {
    const trimmed = input.trim();
    if (!trimmed) return null;
    if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
      try {
        const jsonObj = JSON.parse(trimmed);
        return parseDetailPayload(jsonObj) || null;
      } catch {
        return trimmed;
      }
    }
    return trimmed;
  }

  if (Array.isArray(input)) {
    const parts = input
      .map((item) => {
        if (typeof item === "string") return item;
        if (item && typeof item === "object") {
          const rec = item as Record<string, unknown>;
          const msg = typeof rec.msg === "string" ? rec.msg : "";
          const loc = Array.isArray(rec.loc)
            ? rec.loc.filter((x) => x !== "body").join(".")
            : "";
          if (msg && loc) return `${loc}: ${msg}`;
          if (msg) return msg;
        }
        return "";
      })
      .filter(Boolean);
    return parts.length > 0 ? parts.join("; ") : null;
  }

  if (typeof input === "object") {
    const rec = input as Record<string, unknown>;
    if ("detail" in rec && rec.detail !== undefined) {
      return parseDetailPayload(rec.detail);
    }
    if (typeof rec.message === "string" && rec.message.trim()) {
      return rec.message.trim();
    }
    if (typeof rec.error === "string" && rec.error.trim()) {
      return rec.error.trim();
    }
  }

  return null;
}

/**
 * Читает тело неуспешного `Response` и выбрасывает типизированный `ApiHttpError` с чистым сообщением.
 *
 * @param res Объект `Response` от `fetch` с `!res.ok`.
 */
export async function throwApiHttpError(res: Response): Promise<never> {
  const errText = await res.text();
  let detailObj: unknown = undefined;
  const trimmed = errText.trim();
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    try {
      const parsed = JSON.parse(trimmed) as Record<string, unknown>;
      detailObj =
        parsed && typeof parsed === "object" && "detail" in parsed
          ? parsed.detail
          : parsed;
    } catch {
      detailObj = trimmed;
    }
  }
  const cleanMessage = extractApiErrorMessage(errText, res.status);
  throw new ApiHttpError(cleanMessage, res.status, detailObj);
}

/**
 * Возвращает IANA часовой пояс текущего браузера пользователя (с нейтральным фоллбэком `"UTC"`).
 */
export function resolveBrowserTimezone(): string {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return tz && tz.trim() ? tz.trim() : "UTC";
  } catch {
    return "UTC";
  }
}
