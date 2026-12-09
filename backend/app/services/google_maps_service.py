"""Экономичный клиент Google Places API (New) с обязательной защитой `Quota Guard` и `X-Goog-FieldMask`.

Правила экономии бесплатной квоты GCP:
1. Каждый сетевой запрос к `places.googleapis.com/v1/...` оборачивается в `execute_with_quota_guard`
   (`api_name="places"`, `ttl_seconds = 30 суток` в таблице `google_api_cache`).
2. Строгая минимальная маска `X-Goog-FieldMask` запрашивает ТОЛЬКО базовые поля логистики и координат:
   - Для Text Search: `places.id,places.displayName,places.formattedAddress,places.location,places.regularOpeningHours,places.websiteUri,places.types`
   - Для Place Details: `id,displayName,formattedAddress,location,regularOpeningHours,websiteUri,types`
   Никогда не запрашиваются дорогие поля SKU Enterprise+Atmosphere (`reviews`, `editorialSummary`, `generativeSummary`, `curbsidePickup` и др.).
3. Конвертер `parse_google_opening_hours` преобразует массив `regularOpeningHours.periods`
   в структуру `PlaceLogistics.weekly_hours` с поддержкой двойных интервалов сиесты (`09:00–13:30` и `16:00–20:00`).
"""

import hashlib
import os
from typing import Any
import httpx
from sqlalchemy.orm import Session

from app.place_logistics_schemas import PlaceLogistics, TimeIntervalWindow
from app.services.quota_guard import execute_with_quota_guard

PLACES_API_BASE_URL = "https://places.googleapis.com/v1"
PLACES_CACHE_TTL_SECONDS = 86400 * 30  # 30 дней кэша в SQLite

# Строгие экономичные маски полей (без дорогих тиров reviews / editorialSummary / atmosphere)
PLACES_SEARCH_FIELD_MASK = (
    "places.id,places.displayName,places.formattedAddress,"
    "places.location,places.regularOpeningHours,places.websiteUri,places.types"
)
PLACE_DETAILS_FIELD_MASK = (
    "id,displayName,formattedAddress,"
    "location,regularOpeningHours,websiteUri,types"
)
PLACES_AUTOCOMPLETE_FIELD_MASK = (
    "suggestions.placePrediction.placeId,"
    "suggestions.placePrediction.text,"
    "suggestions.placePrediction.structuredFormat,"
    "suggestions.placePrediction.types"
)

# В Places API (New) индекс дня недели: 0 = Sunday, 1 = Monday ... 6 = Saturday
_GOOGLE_DAY_INDEX_TO_CODE: dict[int, str] = {
    0: "sun",
    1: "mon",
    2: "tue",
    3: "wed",
    4: "thu",
    5: "fri",
    6: "sat",
}
_ALL_WEEKDAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def get_google_server_api_key() -> str:
    """Читает серверный ключ `GOOGLE_MAPS_SERVER_API_KEY` из окружения при каждом вызове."""
    return os.getenv("GOOGLE_MAPS_SERVER_API_KEY", "").strip()


def _format_hhmm(hour: Any, minute: Any) -> str:
    """Форматирует целочисленные часы и минуты из `regularOpeningHours` в строку `HH:MM`."""
    h = max(0, min(23, int(hour or 0)))
    m = max(0, min(59, int(minute or 0)))
    return f"{h:02d}:{m:02d}"


def parse_google_opening_hours(regular_opening_hours: dict[str, Any] | None) -> PlaceLogistics:
    """Преобразует `regularOpeningHours` из Google Places API (New) в `PlaceLogistics` с поддержкой сиесты.

    Если в один день недели объект имеет два `period` (например, утренний и вечерний с перерывом на сиесту),
    оба окна сохраняются в отсортированном списке `weekly_hours[day_code]`. Дни без открытых периодов
    помечаются в `closed_weekdays`.

    Args:
        regular_opening_hours (dict[str, Any] | None): Объект `regularOpeningHours` из ответа Google Places.

    Returns:
        PlaceLogistics: Заполненная модель расписания по дням недели.
    """
    if not isinstance(regular_opening_hours, dict):
        return PlaceLogistics()

    periods = regular_opening_hours.get("periods")
    if not isinstance(periods, list) or not periods:
        return PlaceLogistics()

    weekly_raw: dict[str, list[TimeIntervalWindow]] = {d: [] for d in _ALL_WEEKDAYS}

    for period in periods:
        if not isinstance(period, dict):
            continue
        open_obj = period.get("open")
        if not isinstance(open_obj, dict):
            continue
        open_day = open_obj.get("day")
        if open_day is None:
            continue

        # Круглосуточный объект (open day=0, hour=0, minute=0 без блока close)
        close_obj = period.get("close")
        if close_obj is None and int(open_obj.get("hour", 0)) == 0 and int(open_obj.get("minute", 0)) == 0:
            full_day_win = TimeIntervalWindow(open_time="00:00", close_time="23:59")
            for d_code in _ALL_WEEKDAYS:
                weekly_raw[d_code] = [full_day_win]
            return PlaceLogistics(weekly_hours=weekly_raw, closed_weekdays=[])

        day_code = _GOOGLE_DAY_INDEX_TO_CODE.get(int(open_day))
        if not day_code:
            continue

        open_str = _format_hhmm(open_obj.get("hour", 0), open_obj.get("minute", 0))
        if isinstance(close_obj, dict):
            close_day = int(close_obj.get("day", open_day))
            if close_day != int(open_day):
                # Работа за полночь — в рамках текущего дня фиксируем до 23:59
                close_str = "23:59"
            else:
                close_str = _format_hhmm(close_obj.get("hour", 23), close_obj.get("minute", 59))
        else:
            close_str = "23:59"

        weekly_raw[day_code].append(
            TimeIntervalWindow(open_time=open_str, close_time=close_str)
        )

    for d_code in _ALL_WEEKDAYS:
        weekly_raw[d_code].sort(key=lambda w: (w.open_time, w.close_time))

    closed_days = [d for d in _ALL_WEEKDAYS if not weekly_raw[d]]
    return PlaceLogistics(
        weekly_hours=weekly_raw,
        closed_weekdays=closed_days,
    )


def normalize_google_place_payload(raw_place: dict[str, Any]) -> dict[str, Any]:
    """Нормализует сырой объект `Place` из Google Places API (New) в компактный словарь для нашего сервиса.

    Args:
        raw_place (dict[str, Any]): Элемент ответа Places API (New).

    Returns:
        dict[str, Any]: Словарь с `google_place_id`, `name`, `address`, `lat`, `lng`, `official_website`, `types`, `logistics`.
    """
    display_obj = raw_place.get("displayName") or {}
    name = (
        display_obj.get("text")
        if isinstance(display_obj, dict)
        else str(display_obj or "")
    )
    loc = raw_place.get("location") or {}
    logistics = parse_google_opening_hours(raw_place.get("regularOpeningHours"))
    if raw_place.get("websiteUri") and not logistics.official_ticket_url:
        logistics.official_ticket_url = str(raw_place["websiteUri"])

    return {
        "google_place_id": str(raw_place.get("id") or ""),
        "name": str(name or "").strip(),
        "address": str(raw_place.get("formattedAddress") or "").strip() or None,
        "lat": float(loc["latitude"]) if "latitude" in loc and loc["latitude"] is not None else None,
        "lng": float(loc["longitude"]) if "longitude" in loc and loc["longitude"] is not None else None,
        "official_website": str(raw_place.get("websiteUri") or "").strip() or None,
        "types": list(raw_place.get("types") or []),
        "logistics": logistics.model_dump(),
    }


async def search_google_places_text(
    trip_db: Session,
    text_query: str,
    lat_bias: float | None = None,
    lng_bias: float | None = None,
    radius_m: float = 15000.0,
    language_code: str = "ru",
    max_results: int = 5,
    force_refresh: bool = False,
) -> list[dict[str, Any]]:
    """Выполняет экономичный текстовый поиск `places:searchText` через `Quota Guard` со строгой `X-Goog-FieldMask`.

    Если `GOOGLE_MAPS_SERVER_API_KEY` не задан (локальная разработка без ключа GCP), возвращает пустой список,
    не расходуя счетчик `google_api_usage`.

    Args:
        trip_db (Session): Сессия БД поездки (`trip.db`) для `google_api_cache`.
        text_query (str): Поисковый запрос (название музея, кафе или адрес).
        lat_bias (float | None): Опциональная широта центра притяжения поиска.
        lng_bias (float | None): Опциональная долгота центра притяжения поиска.
        radius_m (float): Радиус `locationBias` в метрах.
        language_code (str): Язык ответа (`ru` | `he` | `en` | `it`).
        max_results (int): Максимальное количество кандидатов (`1..10`).
        force_refresh (bool): Принудительно обновить кэш.

    Returns:
        list[dict[str, Any]]: Список нормализованных карточек мест из Google Places.
    """
    clean_query = (text_query or "").strip()
    if not clean_query:
        return []

    bias_sig = (
        f"{round(lat_bias, 2)},{round(lng_bias, 2)}:{int(radius_m)}"
        if lat_bias is not None and lng_bias is not None
        else "global"
    )
    query_hash = hashlib.sha256(
        f"{clean_query.lower()}|{bias_sig}|{language_code}|{max_results}".encode("utf-8")
    ).hexdigest()[:20]
    cache_key = f"places:search:{query_hash}"

    api_key = get_google_server_api_key()
    if not api_key:
        # Даже без ключа можем вернуть ранее закэшированный результат в БД, если он есть
        from app.services.quota_guard import get_cached_google_response

        cached_only = get_cached_google_response(trip_db, cache_key)
        return cached_only if isinstance(cached_only, list) else []

    async def _do_request() -> list[dict[str, Any]]:
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": PLACES_SEARCH_FIELD_MASK,
        }
        body: dict[str, Any] = {
            "textQuery": clean_query,
            "languageCode": language_code,
            "maxResultCount": max(1, min(10, int(max_results))),
        }
        if lat_bias is not None and lng_bias is not None:
            body["locationBias"] = {
                "circle": {
                    "center": {"latitude": float(lat_bias), "longitude": float(lng_bias)},
                    "radius": float(radius_m),
                }
            }
        async with httpx.AsyncClient(timeout=8.0) as http_client:
            resp = await http_client.post(
                f"{PLACES_API_BASE_URL}/places:searchText",
                headers=headers,
                json=body,
            )
            resp.raise_for_status()
            payload = resp.json()
            raw_list = payload.get("places") if isinstance(payload, dict) else []
            if not isinstance(raw_list, list):
                return []
            return [
                normalize_google_place_payload(item)
                for item in raw_list
                if isinstance(item, dict)
            ]

    data, _from_cache = await execute_with_quota_guard(
        trip_db=trip_db,
        api_name="places",
        cache_key=cache_key,
        fetcher=_do_request,
        ttl_seconds=PLACES_CACHE_TTL_SECONDS,
        force_refresh=force_refresh,
    )
    return data if isinstance(data, list) else []


async def fetch_google_place_details(
    trip_db: Session,
    google_place_id: str,
    language_code: str = "ru",
    force_refresh: bool = False,
) -> dict[str, Any] | None:
    """Запрашивает детали конкретного объекта `GET /v1/places/{place_id}` с минимальной маской и кэшем 30 дней.

    Args:
        trip_db (Session): Сессия БД поездки (`trip.db`).
        google_place_id (str): Идентификатор места Google (`ChIJ...`).
        language_code (str): Код языка ответа.
        force_refresh (bool): Игнорировать существующий кэш.

    Returns:
        dict[str, Any] | None: Нормализованные данные места или `None`, если ключ не задан / объект не найден.
    """
    clean_id = (google_place_id or "").strip()
    if not clean_id:
        return None

    cache_key = f"places:details:{clean_id}:{language_code}"
    api_key = get_google_server_api_key()
    if not api_key:
        from app.services.quota_guard import get_cached_google_response

        cached_only = get_cached_google_response(trip_db, cache_key)
        return cached_only if isinstance(cached_only, dict) else None

    async def _do_request() -> dict[str, Any]:
        headers = {
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": PLACE_DETAILS_FIELD_MASK,
        }
        async with httpx.AsyncClient(timeout=8.0) as http_client:
            resp = await http_client.get(
                f"{PLACES_API_BASE_URL}/places/{clean_id}",
                headers=headers,
                params={"languageCode": language_code},
            )
            resp.raise_for_status()
            raw_obj = resp.json()
            if not isinstance(raw_obj, dict):
                return {}
            return normalize_google_place_payload(raw_obj)

    data, _from_cache = await execute_with_quota_guard(
        trip_db=trip_db,
        api_name="places",
        cache_key=cache_key,
        fetcher=_do_request,
        ttl_seconds=PLACES_CACHE_TTL_SECONDS,
        force_refresh=force_refresh,
    )
    return data if isinstance(data, dict) and data else None


async def autocomplete_google_places(
    trip_db: Session,
    input_text: str,
    session_token: str | None = None,
    lat_bias: float | None = None,
    lng_bias: float | None = None,
    radius_m: float = 15000.0,
    language_code: str = "ru",
) -> list[dict[str, Any]]:
    """Экономичный живой поиск `places:autocomplete` с передачей `sessionToken` и минимальной `X-Goog-FieldMask`.

    Передача одного и того же `session_token` на серию нажатий клавиш пользователя позволяет Google Places API (New)
    тарифицировать сессию ввода экономно, а локальный кэш `google_api_cache` исключает повторные запросы одинаковых префиксов.

    Args:
        trip_db (Session): Сессия БД поездки (`trip.db`).
        input_text (str): Введенный пользователем префикс названия или адреса.
        session_token (str | None): Клиентский UUID сессии Autocomplete (`sessionToken`).
        lat_bias (float | None): Широта центра притяжения поиска.
        lng_bias (float | None): Долгота центра притяжения поиска.
        radius_m (float): Радиус поиска в метрах.
        language_code (str): Язык подсказок (`ru` | `he` | `en`).

    Returns:
        list[dict[str, Any]]: Список подсказок `{google_place_id, main_text, secondary_text, full_text, types}`.
    """
    clean_input = (input_text or "").strip()
    if not clean_input:
        return []

    bias_sig = (
        f"{round(lat_bias, 2)},{round(lng_bias, 2)}"
        if lat_bias is not None and lng_bias is not None
        else "global"
    )
    key_hash = hashlib.sha256(
        f"{clean_input.lower()}|{bias_sig}|{language_code}".encode("utf-8")
    ).hexdigest()[:20]
    cache_key = f"places:autocomplete:{key_hash}"

    api_key = get_google_server_api_key()
    if not api_key:
        from app.services.quota_guard import get_cached_google_response

        cached_only = get_cached_google_response(trip_db, cache_key)
        return cached_only if isinstance(cached_only, list) else []

    async def _do_request() -> list[dict[str, Any]]:
        headers = {
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": PLACES_AUTOCOMPLETE_FIELD_MASK,
        }
        body: dict[str, Any] = {
            "input": clean_input,
            "languageCode": language_code,
        }
        if session_token and session_token.strip():
            body["sessionToken"] = session_token.strip()
        if lat_bias is not None and lng_bias is not None:
            body["locationBias"] = {
                "circle": {
                    "center": {"latitude": float(lat_bias), "longitude": float(lng_bias)},
                    "radius": float(radius_m),
                }
            }
        async with httpx.AsyncClient(timeout=6.0) as http_client:
            resp = await http_client.post(
                f"{PLACES_API_BASE_URL}/places:autocomplete",
                headers=headers,
                json=body,
            )
            resp.raise_for_status()
            raw_suggestions = (resp.json() or {}).get("suggestions") or []
            suggestions: list[dict[str, Any]] = []
            for item in raw_suggestions:
                pred = (item or {}).get("placePrediction") if isinstance(item, dict) else None
                if not isinstance(pred, dict):
                    continue
                struct_fmt = pred.get("structuredFormat") or {}
                main_t = ((struct_fmt.get("mainText") or {}).get("text") or "").strip()
                sec_t = ((struct_fmt.get("secondaryText") or {}).get("text") or "").strip()
                full_t = ((pred.get("text") or {}).get("text") or main_t).strip()
                place_id = str(pred.get("placeId") or "").strip()
                if not place_id:
                    continue
                suggestions.append(
                    {
                        "google_place_id": place_id,
                        "main_text": main_t or full_t,
                        "secondary_text": sec_t,
                        "full_text": full_t,
                        "types": list(pred.get("types") or []),
                    }
                )
            return suggestions

    data, _from_cache = await execute_with_quota_guard(
        trip_db=trip_db,
        api_name="places",
        cache_key=cache_key,
        fetcher=_do_request,
        ttl_seconds=86400 * 7,
    )
    return data if isinstance(data, list) else []
