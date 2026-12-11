"""Модуль глобальной конфигурации бэкенда TripPilot.

Отвечает за чтение переменных окружения, настройку путей к файловому хранилищу
поездок (`data/trips/{trip_slug}/`), базовых курсов валют и констант по умолчанию.
"""

import os
import re
import time
import unicodedata
from pathlib import Path
from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).resolve().parent.parent
BASE_PROJECT_DIR = BACKEND_DIR.parent
BACKEND_ENV_FILE = BACKEND_DIR / ".env"
ROOT_ENV_FILE = BASE_PROJECT_DIR / ".env"


def load_deterministic_env_files(
    backend_env_path: Path = BACKEND_ENV_FILE,
    root_env_path: Path = ROOT_ENV_FILE,
) -> None:
    """Детерминированно загружает переменные окружения независимо от текущей рабочей директории запуска.

    Порядок приоритета:
    1. Локальные секреты бэкенда `backend/.env` загружаются первыми с `override=True`.
    2. Корневой `.env` загружается вторым как фоллбэк с `override=False` (не перезаписывая ключи из `backend/.env`).

    Args:
        backend_env_path (Path): Путь к файлу `backend/.env`.
        root_env_path (Path): Путь к корневому файлу `.env`.
    """
    if backend_env_path.exists():
        load_dotenv(dotenv_path=backend_env_path, override=True)
    if root_env_path.exists():
        load_dotenv(dotenv_path=root_env_path, override=False)


load_deterministic_env_files()

DEFAULT_DATA_DIR = BASE_PROJECT_DIR / "data" / "trips"

# Legacy-константы обратной совместимости (используются только мигратором v1->v2
# и изолированным фоллбэком старых pytest-тестов; не создают поездку насильно в проде)
DEFAULT_TRIP_SLUG = os.getenv("DEFAULT_TRIP_SLUG", "slovakia-2026")
DEFAULT_TRIP_NAME = "Словакия 2026"
DEFAULT_BASE_CURRENCY = "EUR"
DEFAULT_START_DATE = "2026-10-24"
DEFAULT_END_DATE = "2026-10-31"

# Курсы валют по отношению к 1 EUR (сколько единиц исходной валюты в 1 EUR):
# 1 EUR = 1.0 EUR, 1 EUR = 1.08 USD, 1 EUR = 4.00 ILS.
# Формула конвертации в базовую валюту (EUR): amount_base = amount_original / rate_to_eur
DEFAULT_FX_RATES: dict[str, float] = {
    "EUR": 1.0,
    "USD": 1.08,
    "ILS": 4.00,
}

PRE_SEEDED_EXPENSE_CATEGORIES: list[str] = [
    "Еда",
    "Перекусы",
    "Билеты",
    "Покупки",
    "Парковка",
    "Топливо",
    "Сувениры",
    "Ночлег",
]

PARTICIPANTS: list[str] = ["Марина", "Дима", "Вика", "Светлана"]

OSRM_BASE_URL = os.getenv("OSRM_BASE_URL", "https://router.project-osrm.org")
NOMINATIM_BASE_URL = os.getenv("NOMINATIM_BASE_URL", "https://nominatim.openstreetmap.org")
OPEN_METEO_FORECAST_URL = os.getenv(
    "OPEN_METEO_FORECAST_URL", "https://api.open-meteo.com/v1/forecast"
)
MORNING_BRIEFING_TIME = os.getenv("MORNING_BRIEFING_TIME", "08:00")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")
WHATSAPP_WEBHOOK_URL = os.getenv("WHATSAPP_WEBHOOK_URL", "")

# Два раздельных ключа и идентификатор карты Google Cloud Platform (v2 City Mode):
# - GOOGLE_MAPS_SERVER_API_KEY: серверный ключ бэкенда (IP-restricted) для Places / Routes / Elevation.
# - GOOGLE_MAPS_FRONTEND_API_KEY и GOOGLE_MAPS_MAP_ID: публичные параметры клиента (HTTP Referrer-restricted).
GOOGLE_MAPS_SERVER_API_KEY = os.getenv("GOOGLE_MAPS_SERVER_API_KEY", "")
GOOGLE_MAPS_FRONTEND_API_KEY = os.getenv("GOOGLE_MAPS_FRONTEND_API_KEY", "")
GOOGLE_MAPS_MAP_ID = os.getenv("GOOGLE_MAPS_MAP_ID", "")

# Параметры Google OAuth 2.0 (Sign in with Google + offline доступ к Gmail/Calendar) и фильтра ALLOWED_EMAILS
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
GOOGLE_OAUTH_REDIRECT_URI = os.getenv(
    "GOOGLE_OAUTH_REDIRECT_URI",
    "http://localhost:8000/api/auth/google/callback",
)
TOKEN_ENCRYPTION_SECRET = os.getenv(
    "TOKEN_ENCRYPTION_SECRET",
    "trippilot-local-dev-secret-change-in-prod",
)
ALLOWED_EMAILS = os.getenv("ALLOWED_EMAILS", "")


def get_allowed_emails() -> set[str]:
    """Возвращает множество разрешенных email-адресов в нижнем регистре из переменной окружения `ALLOWED_EMAILS`.

    Если `ALLOWED_EMAILS` не задана или пуста (dev/test-режим по умолчанию), возвращает пустое множество,
    что означает отсутствие глобальной блокировки по списку адресов (сохранение обратной совместимости с тестами).

    Returns:
        set[str]: Множество email-адресов, допущенных к авторизации.
    """
    raw = os.getenv("ALLOWED_EMAILS", ALLOWED_EMAILS).strip()
    if not raw:
        return set()
    return {item.strip().lower() for item in raw.split(",") if item.strip()}

# Жесткие дневные лимиты бесплатных квот Google Maps Platform на уровне приложения (Quota Guard)
GOOGLE_PLACES_DAILY_LIMIT = int(os.getenv("GOOGLE_PLACES_DAILY_LIMIT", "150"))
GOOGLE_ROUTES_DAILY_LIMIT = int(os.getenv("GOOGLE_ROUTES_DAILY_LIMIT", "150"))
GOOGLE_ELEVATION_DAILY_LIMIT = int(os.getenv("GOOGLE_ELEVATION_DAILY_LIMIT", "100"))


def get_google_daily_limits() -> dict[str, int]:
    """Возвращает актуальные дневные лимиты вызовов платных API Google Cloud с учетом переменных окружения.

    Чтение через `os.getenv` при вызове позволяет гибко переопределять лимиты в модульных тестах
    через `monkeypatch.setenv(...)`.

    Returns:
        dict[str, int]: Словарь `{api_name: max_daily_calls}` для `places`, `routes` и `elevation`.
    """
    return {
        "places": int(os.getenv("GOOGLE_PLACES_DAILY_LIMIT", str(GOOGLE_PLACES_DAILY_LIMIT))),
        "routes": int(os.getenv("GOOGLE_ROUTES_DAILY_LIMIT", str(GOOGLE_ROUTES_DAILY_LIMIT))),
        "elevation": int(os.getenv("GOOGLE_ELEVATION_DAILY_LIMIT", str(GOOGLE_ELEVATION_DAILY_LIMIT))),
    }


def get_data_root() -> Path:
    """Возвращает корневую директорию хранения всех поездок.

    Порядок приоритета:
    1. `DATA_DIR` — основной параметр приложения и всех существующих модульных фикстур `pytest`
       (`monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))`).
    2. `TRIPS_DATA_DIR` — альтернативный параметр для одноразовых изолированных контейнеров
       (`docker run --rm -e TRIPS_DATA_DIR=/tmp/test_data ...`), когда `DATA_DIR` не переопределена тестом.
    3. `DEFAULT_DATA_DIR` (`<project_root>/data/trips`).
    Относительные пути (`./data/trips`) разрешаются относительно `BASE_PROJECT_DIR`.

    Returns:
        Path: Абсолютный путь к папке хранения поездок (`data/trips`).
    """
    env_dir = (os.getenv("DATA_DIR") or "").strip() or (os.getenv("TRIPS_DATA_DIR") or "").strip()
    if env_dir:
        candidate = Path(env_dir)
        root = (
            candidate.resolve()
            if candidate.is_absolute()
            else (BASE_PROJECT_DIR / candidate).resolve()
        )
    else:
        root = DEFAULT_DATA_DIR
    root.mkdir(parents=True, exist_ok=True)
    return root


_CYRILLIC_TO_LATIN_MAP: dict[str, str] = {
    "а": "a",
    "б": "b",
    "в": "v",
    "г": "g",
    "д": "d",
    "е": "e",
    "ё": "yo",
    "ж": "zh",
    "з": "z",
    "и": "i",
    "й": "y",
    "к": "k",
    "л": "l",
    "м": "m",
    "н": "n",
    "о": "o",
    "п": "p",
    "р": "r",
    "с": "s",
    "т": "t",
    "у": "u",
    "ф": "f",
    "х": "kh",
    "ц": "ts",
    "ч": "ch",
    "ш": "sh",
    "щ": "shch",
    "ъ": "",
    "ы": "y",
    "ь": "",
    "э": "e",
    "ю": "yu",
    "я": "ya",
}

_HEBREW_TO_LATIN_MAP: dict[str, str] = {
    "א": "a",
    "ב": "b",
    "ג": "g",
    "ד": "d",
    "ה": "h",
    "ו": "v",
    "ז": "z",
    "ח": "kh",
    "ט": "t",
    "י": "y",
    "כ": "k",
    "ך": "k",
    "ל": "l",
    "מ": "m",
    "ם": "m",
    "נ": "n",
    "ן": "n",
    "ס": "s",
    "ע": "a",
    "פ": "p",
    "ף": "f",
    "צ": "ts",
    "ץ": "ts",
    "ק": "k",
    "ר": "r",
    "ש": "sh",
    "ת": "t",
}

_SPECIAL_LATIN_TO_ASCII_MAP: dict[str, str] = {
    "ß": "ss",
    "ł": "l",
    "đ": "d",
    "ø": "o",
    "æ": "ae",
    "œ": "oe",
    "þ": "th",
    "ð": "d",
    "ı": "i",
}


def transliterate_to_slug(raw_text: str) -> str:
    """Транслитерирует название на любом языке (иврит א–ת с конечными ך/ם/ן/ף/ץ, кириллица, европейская диакритика) в ASCII-slug.

    Примеры:
    - `'תל אביב 2027'` -> `'tl-abyb-2027'` / `'ירושלים'` -> `'yrvshlym'`
    - `'Čičmany & Kraków'` -> `'cicmany-krakow'`
    - `'München Straße'` -> `'munchen-strasse'`

    Если строка не содержит букв или цифр, возвращает резервный `trip-<timestamp>`,
    чтобы генерация идентификатора поездки никогда не завершалась ошибкой `ValueError`.
    """
    normalized = unicodedata.normalize("NFKC", (raw_text or "").strip().lower())
    pieces: list[str] = []
    for ch in normalized:
        if "\u0591" <= ch <= "\u05c7":
            # Пропускаем диакритические огласовки (никур/кантилляция) иврита
            continue
        if ch in _CYRILLIC_TO_LATIN_MAP:
            pieces.append(_CYRILLIC_TO_LATIN_MAP[ch])
        elif ch in _HEBREW_TO_LATIN_MAP:
            pieces.append(_HEBREW_TO_LATIN_MAP[ch])
        elif ch in _SPECIAL_LATIN_TO_ASCII_MAP:
            pieces.append(_SPECIAL_LATIN_TO_ASCII_MAP[ch])
        elif ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            pieces.append(ch)
        elif ch in (" ", "-", "_", ".", "/", "\\", "&", "+", ":", ","):
            pieces.append("-")
        else:
            # Снимаем диакритические знаки европейских латинских алфавитов (č->c, ó->o, ü->u, ñ->n и т.д.)
            decomposed = unicodedata.normalize("NFKD", ch)
            ascii_base = "".join(
                sub for sub in decomposed if not unicodedata.combining(sub) and "a" <= sub <= "z"
            )
            if ascii_base:
                pieces.append(ascii_base)
    candidate = re.sub(r"-{2,}", "-", "".join(pieces)).strip("-_")[:64]
    if not candidate:
        candidate = f"trip-{int(time.time())}"
    return sanitize_trip_slug(candidate)


def sanitize_trip_slug(trip_slug: str) -> str:
    """Очищает и валидирует идентификатор поездки (slug) для защиты от Path Traversal.

    Args:
        trip_slug (str): Исходный строковый идентификатор поездки.

    Returns:
        str: Безопасный идентификатор, содержащий только буквы, цифры, дефис и подчеркивание.

    Raises:
        ValueError: Если после очистки идентификатор оказался пустым.
    """
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "", trip_slug.strip().lower())
    if not cleaned:
        raise ValueError(f"Некорректный идентификатор поездки: '{trip_slug}'")
    return cleaned


def get_trip_dir(trip_slug: str, create_if_missing: bool = True) -> Path:
    """Возвращает путь к изолированной папке конкретной поездки и создает подпапки.

    Каждая поездка хранит внутри своей папки базу `trip.db`, контекст `context.md`,
    папку заметок `places/` и папку фотографий `uploads/`.

    Args:
        trip_slug (str): Уникальный идентификатор поездки (например, `'slovakia-2026'`).
        create_if_missing (bool): Создавать ли структуру папок, если она еще не существует.

    Returns:
        Path: Путь к директории поездки `data/trips/{trip_slug}`.
    """
    safe_slug = sanitize_trip_slug(trip_slug)
    trip_dir = get_data_root() / safe_slug
    if create_if_missing:
        trip_dir.mkdir(parents=True, exist_ok=True)
        (trip_dir / "places").mkdir(parents=True, exist_ok=True)
        (trip_dir / "uploads").mkdir(parents=True, exist_ok=True)
        (trip_dir / "tickets").mkdir(parents=True, exist_ok=True)
    return trip_dir
