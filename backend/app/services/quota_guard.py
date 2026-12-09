"""Сервис-предохранитель дневных бесплатных квот Google Cloud Platform (`Quota Guard` + `SQLite Cache`).

Поскольку триальные аккаунты GCP не позволяют выставить жесткие дневные Hard Caps в консоли,
модуль обеспечивает двухуровневую защиту на стороне бэкенда перед любым сетевым вызовом к Google API:
1. **Проверка кэша `google_api_cache` в `trip.db`:** если свежий ответ уже сохранен в БД поездки
   (и `expires_at` не истек), данные возвращаются мгновенно без расхода дневной квоты.
2. **Атомарный счетчик `google_api_usage` в `users.db`:** в рамках транзакции `BEGIN IMMEDIATE`
   проверяется текущий дневной расход `calls_count` для `api_name` (`places`, `routes`, `elevation`)
   за текущую UTC-дату. Если лимит достигнут (`calls_count >= limit`), выбрасывается
   контролируемое исключение `QuotaExceededError` (конвертируемое в `HTTP 429 Too Many Requests`),
   и сетевой запрос к серверам Google гарантированно НЕ выполняется.
"""

from datetime import datetime, timedelta, timezone
import inspect
import json
from typing import Any, Awaitable, Callable
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from app.config import get_google_daily_limits
from app.database import get_global_engine
from app.models_v2 import GoogleApiCache


class QuotaExceededError(HTTPException):
    """Контролируемое исключение превышения дневного лимита бесплатной квоты Google API (`HTTP 429`).

    Наследуется от `fastapi.HTTPException(status_code=429)`, поэтому при пробросе из роутера
    автоматически формирует корректный JSON-ответ `429 Too Many Requests`.

    Attributes:
        api_name (str): Имя защищаемого API (`places` | `routes` | `elevation`).
        usage_date (str): Дата учета квоты в формате `YYYY-MM-DD` (UTC).
        limit (int): Установленный дневной лимит запросов.
        calls_count (int): Текущее зафиксированное количество вызовов за день.
    """

    def __init__(self, api_name: str, usage_date: str, limit: int, calls_count: int) -> None:
        self.api_name = api_name
        self.usage_date = usage_date
        self.limit = limit
        self.calls_count = calls_count
        detail = (
            f"Дневной лимит бесплатной квоты Google API '{api_name}' исчерпан "
            f"({calls_count}/{limit} за {usage_date}). Внешний вызов заблокирован Quota Guard."
        )
        super().__init__(status_code=429, detail=detail)


def _utc_now_naive() -> datetime:
    """Возвращает текущее UTC-время без tzinfo для сравнения с `expires_at` в SQLite."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _today_utc_str() -> str:
    """Возвращает сегодняшнюю дату в UTC (`YYYY-MM-DD`) для ключа дневной квоты."""
    return datetime.now(timezone.utc).date().isoformat()


def get_cached_google_response(trip_db: Session, cache_key: str) -> Any | None:
    """Читает кэшированный JSON-ответ Google API из таблицы `google_api_cache` поездки.

    Если запись найдена и её срок годности `expires_at` еще не истек (или равен `None` — бессрочный кэш),
    возвращает десериализованный объект Python без обращения к счетчику квот.

    Args:
        trip_db (Session): Сессия базы данных конкретной поездки (`trip.db`).
        cache_key (str): Детерминированный ключ запроса (например, `places:ChIJ...` или `routes:walk:lat1,lng1->lat2,lng2`).

    Returns:
        Any | None: Распарсенный JSON-ответ из кэша либо `None`, если кэш отсутствует или устарел.
    """
    entry = (
        trip_db.query(GoogleApiCache)
        .filter(GoogleApiCache.cache_key == cache_key)
        .first()
    )
    if entry is None:
        return None

    now = _utc_now_naive()
    if entry.expires_at is not None and entry.expires_at <= now:
        return None

    try:
        return json.loads(entry.response_json)
    except Exception:
        return None


def save_cached_google_response(
    trip_db: Session,
    cache_key: str,
    api_name: str,
    payload: Any,
    ttl_seconds: int | None = 86400 * 14,
) -> None:
    """Сохраняет или обновляет ответ Google API в таблице `google_api_cache` БД поездки.

    Args:
        trip_db (Session): Сессия базы данных поездки (`trip.db`).
        cache_key (str): Уникальный строковый ключ запроса.
        api_name (str): Имя API (`places` | `routes` | `elevation`).
        payload (Any): JSON-сериализуемый ответ от Google API.
        ttl_seconds (int | None): Время жизни кэша в секундах (по умолчанию 14 суток; `None` — бессрочно).
    """
    now = _utc_now_naive()
    expires_at = (
        now + timedelta(seconds=ttl_seconds)
        if ttl_seconds is not None and ttl_seconds > 0
        else None
    )
    serialized = json.dumps(payload, ensure_ascii=False)

    existing = (
        trip_db.query(GoogleApiCache)
        .filter(GoogleApiCache.cache_key == cache_key)
        .first()
    )
    if existing:
        existing.api_name = api_name
        existing.response_json = serialized
        existing.expires_at = expires_at
        existing.created_at = now
    else:
        trip_db.add(
            GoogleApiCache(
                cache_key=cache_key,
                api_name=api_name,
                response_json=serialized,
                expires_at=expires_at,
                created_at=now,
            )
        )
    trip_db.commit()


def check_and_increment_daily_quota(
    api_name: str,
    usage_date: str | None = None,
    global_engine: Engine | None = None,
) -> int:
    """Атомарно проверяет дневной лимит для `api_name` и увеличивает `calls_count` на 1 в `users.db`.

    Выполняется внутри эксклюзивной пишущей транзакции SQLite (`BEGIN IMMEDIATE`), что исключает
    гонку потоков (Race Condition) при параллельных запросах.

    Args:
        api_name (str): Код API (`places`, `routes`, `elevation`).
        usage_date (str | None): Дата учета в формате `YYYY-MM-DD` (по умолчанию сегодня в UTC).
        global_engine (Engine | None): Опциональный движок `users.db` (по умолчанию `get_global_engine()`).

    Returns:
        int: Новое значение счетчика `calls_count` после успешного инкремента.

    Raises:
        ValueError: Если передан неизвестный `api_name`.
        QuotaExceededError: Если дневной лимит `<= 0` или уже достигнут (`calls_count >= limit`).
    """
    normalized_api = api_name.strip().lower()
    limits = get_google_daily_limits()
    if normalized_api not in limits:
        raise ValueError(
            f"Неизвестный тип Google API для контроля квот: '{api_name}'. "
            f"Ожидается один из {sorted(limits.keys())}."
        )

    daily_limit = limits[normalized_api]
    date_key = usage_date or _today_utc_str()
    engine = global_engine or get_global_engine()

    raw_conn = engine.raw_connection()
    try:
        cur = raw_conn.cursor()
        cur.execute("BEGIN IMMEDIATE;")
        row = cur.execute(
            "SELECT calls_count FROM google_api_usage WHERE api_name = ? AND usage_date = ?;",
            (normalized_api, date_key),
        ).fetchone()
        current_calls = int(row[0]) if row is not None else 0

        if daily_limit <= 0 or current_calls >= daily_limit:
            raw_conn.rollback()
            raise QuotaExceededError(
                api_name=normalized_api,
                usage_date=date_key,
                limit=daily_limit,
                calls_count=current_calls,
            )

        new_calls = current_calls + 1
        now_iso = _utc_now_naive().isoformat(sep=" ")
        cur.execute(
            "INSERT INTO google_api_usage (api_name, usage_date, calls_count, updated_at) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT(api_name, usage_date) DO UPDATE SET "
            "calls_count = excluded.calls_count, updated_at = excluded.updated_at;",
            (normalized_api, date_key, new_calls, now_iso),
        )
        raw_conn.commit()
        return new_calls
    except QuotaExceededError:
        raise
    except Exception:
        raw_conn.rollback()
        raise
    finally:
        raw_conn.close()


def get_daily_quota_snapshot(
    usage_date: str | None = None,
    global_engine: Engine | None = None,
) -> dict[str, dict[str, int]]:
    """Возвращает текущую сводку расхода и остатка дневных квот по всем Google API за дату.

    Args:
        usage_date (str | None): Дата `YYYY-MM-DD` (по умолчанию сегодня в UTC).
        global_engine (Engine | None): Опциональный движок `users.db`.

    Returns:
        dict[str, dict[str, int]]: Словарь `{api_name: {"used": X, "limit": Y, "remaining": Z}}`.
    """
    date_key = usage_date or _today_utc_str()
    limits = get_google_daily_limits()
    engine = global_engine or get_global_engine()

    used_map: dict[str, int] = {}
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT api_name, calls_count FROM google_api_usage WHERE usage_date = :udate;"
            ),
            {"udate": date_key},
        ).fetchall()
        for r_api, r_count in rows:
            used_map[str(r_api)] = int(r_count)

    snapshot: dict[str, dict[str, int]] = {}
    for api_key, max_calls in limits.items():
        used = used_map.get(api_key, 0)
        snapshot[api_key] = {
            "used": used,
            "limit": max_calls,
            "remaining": max(0, max_calls - used),
        }
    return snapshot


async def execute_with_quota_guard(
    trip_db: Session,
    api_name: str,
    cache_key: str,
    fetcher: Callable[[], Awaitable[Any] | Any],
    ttl_seconds: int | None = 86400 * 14,
    usage_date: str | None = None,
    global_engine: Engine | None = None,
    force_refresh: bool = False,
) -> tuple[Any, bool]:
    """Единая точка вызова любого платного Google API с проверкой кэша и защитой дневного лимита.

    Алгоритм:
    1. Если `force_refresh == False`, проверяет наличие валидного ответа в `google_api_cache`.
       При попадании в кэш возвращает `(cached_data, True)` БЕЗ списания дневной квоты.
    2. Если в кэше пусто (или запрошен `force_refresh`), атомарно списывает 1 единицу дневной квоты
       через `check_and_increment_daily_quota`. При превышении лимита выбрасывает `QuotaExceededError` (HTTP 429)
       до вызова `fetcher()`.
    3. Вызывает `fetcher()` (поддерживаются как `async`, так и синхронные функции), сохраняет
       непустой результат в `google_api_cache` и возвращает `(fresh_data, False)`.

    Args:
        trip_db (Session): Сессия БД поездки (`trip.db`) для чтения/записи `google_api_cache`.
        api_name (str): Код API (`places` | `routes` | `elevation`).
        cache_key (str): Уникальный ключ кэширования запроса.
        fetcher (Callable): Функция реального обращения к Google API (вызывается только после проверки квоты).
        ttl_seconds (int | None): Срок хранения ответа в кэше в секундах.
        usage_date (str | None): Опциональная дата учета квоты `YYYY-MM-DD` (для тестов).
        global_engine (Engine | None): Опциональный движок `users.db`.
        force_refresh (bool): Игнорировать ли существующий кэш.

    Returns:
        tuple[Any, bool]: Кортеж `(response_data, from_cache)`.

    Raises:
        QuotaExceededError: Если дневной лимит для `api_name` исчерпан.
    """
    if not force_refresh:
        cached = get_cached_google_response(trip_db, cache_key)
        if cached is not None:
            return cached, True

    check_and_increment_daily_quota(
        api_name=api_name,
        usage_date=usage_date,
        global_engine=global_engine,
    )

    result = fetcher()
    if inspect.isawaitable(result):
        result = await result

    if result is not None:
        save_cached_google_response(
            trip_db=trip_db,
            cache_key=cache_key,
            api_name=api_name.strip().lower(),
            payload=result,
            ttl_seconds=ttl_seconds,
        )

    return result, False
