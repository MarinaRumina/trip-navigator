/**
 * Утилиты декодирования Google Encoded Polyline для `route_legs`
 * и строгого управления единым `session_token` для экономии квоты `Places Autocomplete`.
 */

/**
 * Декодирует строку Google Encoded Polyline в массив координат `[lat, lng]`.
 *
 * @param encoded Сжатая строка полилайна из `route_legs.encoded_polyline`.
 * @returns Массив пар `[lat, lng]`.
 */
export function decodeGooglePolyline(encoded: string | null | undefined): [number, number][] {
  if (!encoded || !encoded.trim()) {
    return [];
  }
  const coords: [number, number][] = [];
  let index = 0;
  let lat = 0;
  let lng = 0;
  const len = encoded.length;

  while (index < len) {
    let shift = 0;
    let result = 0;
    let byte: number;
    do {
      if (index >= len) return coords;
      byte = encoded.charCodeAt(index++) - 63;
      result |= (byte & 0x1f) << shift;
      shift += 5;
    } while (byte >= 0x20);
    const dLat = (result & 1) !== 0 ? ~(result >> 1) : result >> 1;
    lat += dLat;

    shift = 0;
    result = 0;
    do {
      if (index >= len) return coords;
      byte = encoded.charCodeAt(index++) - 63;
      result |= (byte & 0x1f) << shift;
      shift += 5;
    } while (byte >= 0x20);
    const dLng = (result & 1) !== 0 ? ~(result >> 1) : result >> 1;
    lng += dLng;

    coords.push([lat / 1e5, lng / 1e5]);
  }
  return coords;
}

/**
 * Генерирует криптостойкий UUID-совместимый идентификатор сессии для `Places Autocomplete`.
 *
 * @returns Уникальная строка `session_token`.
 */
export function createAutocompleteSessionToken(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `sess-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/**
 * Менеджер сессии ввода `Autocomplete`: удерживает СТРОГО ОДИН `session_token`
 * на протяжении всей серии нажатий клавиш пользователя и сбрасывает его только
 * при явном выборе подсказки (`consumeAndReset`).
 */
export class AutocompleteSessionManager {
  private currentToken: string | null = null;

  /** Возвращает активный токен текущей сессии ввода (создает его при первом символе). */
  public getOrCreateToken(): string {
    if (!this.currentToken) {
      this.currentToken = createAutocompleteSessionToken();
    }
    return this.currentToken;
  }

  /** Завершает сессию после выбора подсказки и очищает токен для следующего поиска. */
  public consumeAndReset(): string {
    const used = this.getOrCreateToken();
    this.currentToken = null;
    return used;
  }
}
