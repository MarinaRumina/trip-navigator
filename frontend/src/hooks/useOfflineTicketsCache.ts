/**
 * Хук и утилиты офлайн-кэширования входных билетов и QR-кодов (`Ticket Vault`)
 * через браузерный `Cache Storage API` (`trippilot-ticket-vault-v2`).
 *
 * Гарантирует, что загруженные или однажды просмотренные PDF и изображения QR-кодов
 * сохраняются локально на смартфоне и мгновенно открываются в авиарежиме без сети.
 */
import { useCallback, useState } from "react";

export const TICKET_OFFLINE_CACHE_NAME = "trippilot-ticket-vault-v2";

/**
 * Сохраняет HTTP-ответ файла билета (или переданный `File`/`Blob`) в `Cache Storage`.
 *
 * @param fileUrl URL файла билета (`/api/trips/{slug}/tickets/{id}/file`).
 * @param directBlob Опциональный локальный `Blob`/`File` сразу в момент загрузки пользователем.
 * @returns `true`, если билет успешно сохранен в `Cache Storage`.
 */
export async function saveTicketToOfflineCache(
  fileUrl: string,
  directBlob?: Blob | null
): Promise<boolean> {
  if (typeof globalThis === "undefined" || !("caches" in globalThis)) {
    return false;
  }
  try {
    const cache = await globalThis.caches.open(TICKET_OFFLINE_CACHE_NAME);
    if (directBlob) {
      const syntheticResp = new Response(directBlob, {
        status: 200,
        headers: {
          "Content-Type": directBlob.type || "application/octet-stream",
          "X-TripPilot-Offline-Cache": "ticket-vault",
        },
      });
      await cache.put(fileUrl, syntheticResp);
      return true;
    }
    const networkResp = await fetch(fileUrl);
    if (!networkResp.ok) return false;
    await cache.put(fileUrl, networkResp.clone());
    return true;
  } catch {
    return false;
  }
}

/**
 * Проверяет, закэширован ли билет локально в `Cache Storage`.
 *
 * @param fileUrl URL файла билета.
 * @returns `true`, если файл уже лежит в офлайн-кэше браузера.
 */
export async function isTicketCachedOffline(fileUrl: string): Promise<boolean> {
  if (typeof globalThis === "undefined" || !("caches" in globalThis)) {
    return false;
  }
  try {
    const cache = await globalThis.caches.open(TICKET_OFFLINE_CACHE_NAME);
    const match = await cache.match(fileUrl);
    return Boolean(match);
  } catch {
    return false;
  }
}

/**
 * Извлекает `Blob` билета сначала из офлайн `Cache Storage` (работает в авиарежиме!),
 * а при отсутствии в кэше — скачивает по сети и автоматически кладет в `Cache Storage`.
 *
 * @param fileUrl URL файла билета.
 * @returns Объект `{ blob, fromOfflineCache, objectUrl }`.
 */
export async function resolveTicketBlobOfflineFirst(fileUrl: string): Promise<{
  blob: Blob;
  fromOfflineCache: boolean;
  objectUrl: string;
}> {
  if (typeof globalThis !== "undefined" && "caches" in globalThis) {
    const cache = await globalThis.caches.open(TICKET_OFFLINE_CACHE_NAME);
    const cachedResp = await cache.match(fileUrl);
    if (cachedResp) {
      const blob = await cachedResp.blob();
      const objectUrl =
        typeof URL !== "undefined" && typeof URL.createObjectURL === "function"
          ? URL.createObjectURL(blob)
          : fileUrl;
      return { blob, fromOfflineCache: true, objectUrl };
    }
  }

  const netResp = await fetch(fileUrl);
  if (!netResp.ok) {
    throw new Error(`Не удалось загрузить файл билета (${netResp.status})`);
  }
  if (typeof globalThis !== "undefined" && "caches" in globalThis) {
    try {
      const cache = await globalThis.caches.open(TICKET_OFFLINE_CACHE_NAME);
      await cache.put(fileUrl, netResp.clone());
    } catch {
      /* игнорируем переполнение квоты браузера */
    }
  }
  const blob = await netResp.blob();
  const objectUrl =
    typeof URL !== "undefined" && typeof URL.createObjectURL === "function"
      ? URL.createObjectURL(blob)
      : fileUrl;
  return { blob, fromOfflineCache: false, objectUrl };
}

/**
 * React-хук управления офлайн-кэшем билетов `Ticket Vault`.
 */
export function useOfflineTicketsCache() {
  const [cachedUrls, setCachedUrls] = useState<Record<string, boolean>>({});
  const [activeViewerUrl, setActiveViewerUrl] = useState<string | null>(null);
  const [activeViewerMime, setActiveViewerMime] = useState<string>("");

  const checkCached = useCallback(async (fileUrl: string) => {
    const ok = await isTicketCachedOffline(fileUrl);
    setCachedUrls((prev) => ({ ...prev, [fileUrl]: ok }));
    return ok;
  }, []);

  const cacheTicket = useCallback(async (fileUrl: string, blob?: Blob | null) => {
    const ok = await saveTicketToOfflineCache(fileUrl, blob);
    if (ok) {
      setCachedUrls((prev) => ({ ...prev, [fileUrl]: true }));
    }
    return ok;
  }, []);

  const openTicketOfflineFirst = useCallback(async (fileUrl: string) => {
    const { blob, objectUrl } = await resolveTicketBlobOfflineFirst(fileUrl);
    setCachedUrls((prev) => ({ ...prev, [fileUrl]: true }));
    setActiveViewerMime(blob.type || "");
    setActiveViewerUrl(objectUrl);
    return objectUrl;
  }, []);

  const closeViewer = useCallback(() => {
    setActiveViewerUrl(null);
    setActiveViewerMime("");
  }, []);

  return {
    cachedUrls,
    activeViewerUrl,
    activeViewerMime,
    checkCached,
    cacheTicket,
    openTicketOfflineFirst,
    closeViewer,
  };
}
