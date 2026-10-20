"""Сервис интеграции с ИИ-штурманом Gemini и резервным OpenAI-совместимым API (Groq / OpenRouter).

Поддерживает:
- Автоматическую перезагрузку `.env` из корня проекта и `backend/.env` при каждом вызове.
- Любые форматы ключей Google Gemini API, включая ключи `AQ....` (Authorization Key).
- Автоматический повтор запроса к той же модели Gemini БЕЗ `google_search` (`tools`),
  если ключ `AQ.` или модель отклоняет Grounding.
- Динамическое обнаружение доступных моделей через `client.models.list()` при `404 NOT_FOUND`.
- Нормализацию `BACKUP_BASE_URL` (авто-дополнение `/chat/completions`), заголовок
  `"User-Agent": "TripPilot/1.0"` и цепочку резервных моделей Groq при `404`/`400`.
- Полное логирование всех попыток в `errors_log` (и Gemini, и Backup) для прозрачной диагностики.
"""

import os
from pathlib import Path
import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import types

ROOT_ENV_PATH = Path(__file__).resolve().parents[3] / ".env"
BACKEND_ENV_PATH = Path(__file__).resolve().parents[2] / ".env"

load_dotenv(ROOT_ENV_PATH, override=True)
load_dotenv(BACKEND_ENV_PATH, override=True)

GEMINI_FALLBACK_CHAIN: list[str] = [
    "gemini-3.8-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
]

GROQ_BACKUP_MODELS: list[str] = [
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
    "qwen/qwen3-32b",
    "deepseek-r1-distill-llama-70b",
]

# Опциональный переопределяемый клиент для модульных тестов
client: genai.Client | None = None


def _clean_env_val(raw: str) -> str:
    """Очищает значение переменной окружения от пробелов и случайных кавычек."""
    return raw.strip().strip('"').strip("'").strip()


def normalize_backup_url(raw_url: str) -> str:
    """Нормализует URL резервного OpenAI-совместимого API (Groq / OpenRouter).

    Если указан базовый путь без `/chat/completions` (например, `https://api.groq.com/openai/v1`),
    автоматически дописывает `/chat/completions`.

    Args:
        raw_url (str): Исходный URL из `BACKUP_BASE_URL`.

    Returns:
        str: Полный URL эндпоинта `/chat/completions`.
    """
    cleaned = _clean_env_val(raw_url).rstrip("/")
    if not cleaned:
        return "https://api.groq.com/openai/v1/chat/completions"
    if not cleaned.endswith("/chat/completions"):
        return f"{cleaned}/chat/completions"
    return cleaned


def reload_env_variables(
    force_override: bool = False,
) -> tuple[str, str, str, str, str]:
    """Динамически подгружает переменные из `.env` корня проекта и `backend/.env`.

    Args:
        force_override (bool): Принудительно перезаписать `os.environ` поверх тестового окружения.

    Returns:
        tuple[str, str, str, str, str]:
            `(gemini_api_key, preferred_model, backup_api_key, backup_base_url, backup_model)`.
    """
    should_override = force_override or not bool(os.getenv("PYTEST_CURRENT_TEST"))
    if should_override:
        load_dotenv(Path(__file__).resolve().parents[3] / ".env", override=True)
        load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=True)

    api_key = _clean_env_val(os.getenv("GEMINI_API_KEY", ""))
    preferred_model = _clean_env_val(
        os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    )
    backup_key = _clean_env_val(os.getenv("BACKUP_API_KEY", ""))
    backup_url = normalize_backup_url(
        os.getenv(
            "BACKUP_BASE_URL", "https://api.groq.com/openai/v1/chat/completions"
        )
    )
    backup_model = _clean_env_val(
        os.getenv("BACKUP_MODEL", "llama-3.3-70b-versatile")
    )
    return api_key, preferred_model, backup_key, backup_url, backup_model


def resolve_candidate_models(
    active_client: object,
    preferred_model: str,
    errors_log: list[str] | None = None,
) -> list[str]:
    """Формирует упорядоченный список моделей для вызова с учетом `client.models.list()`.

    Args:
        active_client (object): Экземпляр `genai.Client`.
        preferred_model (str): Предпочитаемая модель из `GEMINI_MODEL`.
        errors_log (list[str] | None): Лог ошибок для записи сбоя `models.list()`, если он произойдет.

    Returns:
        list[str]: Список имен моделей без дубликатов.
    """
    base_chain: list[str] = []
    for m in [preferred_model, *GEMINI_FALLBACK_CHAIN]:
        if m and m not in base_chain:
            base_chain.append(m)

    try:
        models_api = getattr(active_client, "models", None)
        list_fn = getattr(models_api, "list", None)
        if callable(list_fn):
            available: list[str] = []
            for item in list_fn():
                raw_name = getattr(item, "name", "") or ""
                clean_name = raw_name.replace("models/", "").strip()
                if clean_name:
                    available.append(clean_name)

            if available:
                available_set = set(available)
                prioritized = [m for m in base_chain if m in available_set]
                extra_discovered = [
                    m
                    for m in available
                    if ("flash" in m.lower() or "gemini" in m.lower())
                    and m not in prioritized
                ]
                remaining = [
                    m
                    for m in base_chain
                    if m not in prioritized and m not in extra_discovered
                ]
                return prioritized + extra_discovered + remaining
    except Exception as list_err:
        if errors_log is not None:
            errors_log.append(
                f"[Gemini models.list] {type(list_err).__name__}: {list_err}"
            )

    return base_chain


def load_trip_context(trip_dir: Path) -> str:
    """Загружает глобальный контекст поездки из файла `context.md`.

    Args:
        trip_dir (Path): Путь к директории поездки `data/trips/{trip_slug}`.

    Returns:
        str: Содержимое `context.md` или системная инструкция по умолчанию.
    """
    context_file = trip_dir / "context.md"
    if context_file.exists():
        return context_file.read_text(encoding="utf-8")
    return "Ты — умный штурман и гид семейной поездки по Словакии."


async def ask_ai_navigator(
    prompt: str,
    system_context: str,
    use_google_search: bool = True,
    expect_json: bool = False,
) -> str:
    """Вызывает цепочку моделей Gemini (с авто-повтором без `google_search`) и резервный API Groq.

    Собирает все ошибки в `errors_log` (и по каждой попытке Gemini, и по каждой резервной модели
    Backup API). Если все попытки завершились неудачей, возвращает полный список `errors_log`.

    Args:
        prompt (str): Пользовательский запрос или задание на генерацию гида.
        system_context (str): Системный контекст поездки (`context.md` + координаты/маршрут).
        use_google_search (bool): Включать ли инструмент Google Search Grounding при первой попытке.
        expect_json (bool): Ожидается ли строго структурированный JSON-ответ.

    Returns:
        str: Текст ответа ИИ-штурмана или полный отчет всех ошибок `errors_log`.
    """
    api_key, preferred_model, backup_key, backup_url, backup_model = (
        reload_env_variables()
    )
    errors_log: list[str] = []

    active_client = client
    if active_client is None and api_key:
        try:
            active_client = genai.Client(api_key=api_key)
        except Exception as init_err:
            errors_log.append(
                f"[Gemini Client Init] {type(init_err).__name__}: {init_err}"
            )
            active_client = None

    if active_client is not None:
        candidate_models = resolve_candidate_models(
            active_client, preferred_model, errors_log
        )
        for model_name in candidate_models:
            # Если включен google_search, пробуем сначала с ним, а при ошибке — сразу без него на той же модели
            search_modes = (
                [True, False] if (use_google_search and not expect_json) else [False]
            )
            for idx_mode, with_search in enumerate(search_modes):
                try:
                    config = types.GenerateContentConfig(
                        system_instruction=system_context,
                        temperature=0.3 if expect_json else 0.7,
                    )
                    if with_search:
                        config.tools = [{"google_search": {}}]
                    elif expect_json:
                        config.response_mime_type = "application/json"

                    response = active_client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=config,
                    )
                    if response and response.text:
                        return response.text
                except Exception as e:
                    err_text = str(e)
                    mode_tag = "+search" if with_search else "no-search"
                    errors_log.append(
                        f"[Gemini {model_name} ({mode_tag})] {type(e).__name__}: {err_text}"
                    )
                    # Если сама модель не найдена (404 NOT_FOUND), нет смысла повторять её же без search
                    if idx_mode == 0 and (
                        "404" in err_text or "NOT_FOUND" in err_text.upper()
                    ):
                        break

    if backup_key:
        backup_candidates: list[str] = []
        for bm in [backup_model, *GROQ_BACKUP_MODELS]:
            if bm and bm not in backup_candidates:
                backup_candidates.append(bm)

        headers = {
            "Authorization": f"Bearer {backup_key}",
            "Content-Type": "application/json",
            "User-Agent": "TripPilot/1.0",
        }

        async with httpx.AsyncClient(timeout=30.0) as http_client:
            for bm in backup_candidates:
                try:
                    payload: dict = {
                        "model": bm,
                        "messages": [
                            {"role": "system", "content": system_context},
                            {"role": "user", "content": prompt},
                        ],
                        "temperature": 0.5,
                    }
                    if expect_json:
                        payload["response_format"] = {"type": "json_object"}

                    resp = await http_client.post(
                        backup_url, headers=headers, json=payload
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    return data["choices"][0]["message"]["content"]
                except Exception as e:
                    errors_log.append(
                        f"[Backup {bm} @ {backup_url}] {type(e).__name__}: {e}"
                    )

    if errors_log:
        joined_errors = " | ".join(errors_log)
        return (
            "Не удалось получить ответ от ИИ-штурмана. "
            f"Полный журнал ошибок SDK ({len(errors_log)} попыток): {joined_errors}"
        )

    return "Не удалось получить ответ от ИИ-штурмана. Проверьте подключение к интернету или ключ GEMINI_API_KEY в файле .env."
