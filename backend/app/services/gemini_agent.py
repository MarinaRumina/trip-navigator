"""Сервис интеграции с ИИ-штурманом Gemini (`AQ....` / Vertex AI Express) и Groq Backup (`gsk_...`).

Поддерживает:
- Автоматическую перезагрузку `.env` из корня проекта и `backend/.env` при каждом вызове.
- Ключи `AQ....` через:
  1) `genai.Client(vertexai=True, api_key=api_key)` (Vertex AI Express Mode),
  2) прямой REST-запрос к Vertex AI с `Authorization: Bearer {api_key}`,
  3) стандартный `genai.Client(api_key=api_key)`.
- Авто-повтор запроса к модели Gemini без `google_search`, если ключ отклоняет Grounding.
- Живое авто-обнаружение активных чат-моделей Groq через `GET /models` с фильтрацией и сортировкой.
- Возврат `AIResponse(text, model_used, is_error)` с диагностической сводкой причины пропуска Gemini.
"""

import base64
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import re
from typing import Any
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
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
]

GROQ_EXCLUDED_TOKENS: tuple[str, ...] = (
    "whisper",
    "tts",
    "guard",
    "vision",
    "embedding",
    "playai",
    "orpheus",
    "allam",
)

GROQ_PRIORITY_PREFIXES: tuple[str, ...] = (
    "llama-3.3-70b",
    "qwen",
    "deepseek",
    "gemma2",
    "llama-3.1",
)

ERROR_PREFIX = "Не удалось получить ответ от ИИ-штурмана."
logger = logging.getLogger(__name__)

# Опциональный переопределяемый клиент для модульных тестов
client: genai.Client | None = None

# Кэш последней успешно ответившей модели Gemini в памяти процесса для мгновенного выбора
_LAST_WORKING_GEMINI_MODEL: str | None = None


@dataclass
class AIResponse:
    """Результат генерации ответа ИИ-штурманом с именем сработавшей модели и диагностикой."""

    text: str
    model_used: str | None = None
    is_error: bool = False


def _clean_env_val(raw: str) -> str:
    """Очищает значение переменной окружения от пробелов и кавычек."""
    return raw.strip().strip('"').strip("'").strip()


def normalize_backup_url(raw_url: str) -> str:
    """Нормализует URL резервного OpenAI-совместимого API (дополняет `/chat/completions`)."""
    cleaned = _clean_env_val(raw_url).rstrip("/")
    if not cleaned:
        return "https://api.groq.com/openai/v1/chat/completions"
    if not cleaned.endswith("/chat/completions"):
        return f"{cleaned}/chat/completions"
    return cleaned


def reload_env_variables(
    force_override: bool = False,
) -> tuple[str, str, str, str, str]:
    """Динамически подгружает переменные из `.env` корня проекта и `backend/.env`."""
    if force_override or not bool(os.getenv("PYTEST_CURRENT_TEST")):
        load_dotenv(ROOT_ENV_PATH, override=True)
        load_dotenv(BACKEND_ENV_PATH, override=True)

    api_key = _clean_env_val(os.getenv("GEMINI_API_KEY", ""))
    preferred_model = _clean_env_val(os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
    backup_key = _clean_env_val(os.getenv("BACKUP_API_KEY", ""))
    backup_url = normalize_backup_url(
        os.getenv("BACKUP_BASE_URL", "https://api.groq.com/openai/v1/chat/completions")
    )
    backup_model = _clean_env_val(
        os.getenv("BACKUP_MODEL", "llama-3.3-70b-versatile")
    )
    return api_key, preferred_model, backup_key, backup_url, backup_model


def load_trip_context(trip_dir: Path) -> str:
    """Загружает глобальный контекст поездки из файла `context.md`."""
    context_file = trip_dir / "context.md"
    if context_file.exists():
        return context_file.read_text(encoding="utf-8")
    return (
        "Ты — умный штурман и гид путешествия в любой точке мира. "
        "Пиши обезличенно и естественно: никогда не упоминай имена участников "
        "и не выдумывай факты или города, не соответствующие координатам локации."
    )


def summarize_gemini_skip_reason(errors_log: list[str], api_key: str) -> str:
    """Формирует краткую и точную диагностическую сводку причины отказа Google Gemini API."""
    gemini_errs = [e for e in errors_log if e.startswith("[Gemini")]
    if not gemini_errs:
        return "GEMINI_API_KEY не задан" if not api_key else "неизвестная ошибка Gemini"

    reasons: list[str] = []
    for err in gemini_errs:
        reason_match = re.search(r"'reason':\s*'([^']+)'|\"reason\":\s*\"([^\"]+)\"", err)
        code_match = re.search(r"\b(400|401|403|404|429|500|503)\b", err)
        r_str = (reason_match.group(1) or reason_match.group(2)) if reason_match else ""
        c_str = code_match.group(1) if code_match else ""
        if c_str and r_str:
            tag = f"HTTP {c_str} ({r_str})"
        elif r_str:
            tag = r_str
        else:
            short = re.sub(r"\s+", " ", err).strip()
            tag = short[:140]
        if tag not in reasons:
            reasons.append(tag)

    return "; ".join(reasons[:2])


def resolve_candidate_models(
    active_client: object,
    preferred_model: str,
    errors_log: list[str] | None = None,
) -> list[str]:
    """Формирует упорядоченный список моделей Gemini с учетом `_LAST_WORKING_GEMINI_MODEL` и `client.models.list()`."""
    base_chain: list[str] = []
    seed_models = (
        [_LAST_WORKING_GEMINI_MODEL, preferred_model, *GEMINI_FALLBACK_CHAIN]
        if _LAST_WORKING_GEMINI_MODEL
        else [preferred_model, *GEMINI_FALLBACK_CHAIN]
    )
    for m in seed_models:
        if m and m not in base_chain:
            base_chain.append(m)

    try:
        models_api = getattr(active_client, "models", None)
        list_fn = getattr(models_api, "list", None)
        if callable(list_fn):
            available = [
                (getattr(item, "name", "") or "").replace("models/", "").strip()
                for item in list_fn()
            ]
            available = [m for m in available if m]
            if available:
                avail_set = set(available)
                prioritized = [m for m in base_chain if m in avail_set]
                extra = [
                    m
                    for m in available
                    if ("flash" in m.lower() or "gemini" in m.lower())
                    and m not in prioritized
                ]
                rest = [
                    m for m in base_chain if m not in prioritized and m not in extra
                ]
                return prioritized + extra + rest
    except Exception as list_err:
        if errors_log is not None:
            errors_log.append(
                f"[Gemini models.list] {type(list_err).__name__}: {list_err}"
            )
    return base_chain


def _run_sdk_client_chain(
    active_client: Any,
    client_label: str,
    preferred_model: str,
    prompt: str,
    system_context: str,
    use_google_search: bool,
    expect_json: bool,
    errors_log: list[str],
    inline_document: tuple[str, bytes] | None = None,
) -> AIResponse | None:
    """Пробует сгенерировать ответ через переданный экземпляр `genai.Client` (с поддержкой inline PDF/изображений)."""
    global _LAST_WORKING_GEMINI_MODEL
    candidates = resolve_candidate_models(active_client, preferred_model, errors_log)
    search_modes = [True, False] if (use_google_search and not expect_json) else [False]

    sdk_contents: Any = prompt
    if inline_document is not None:
        doc_mime, doc_bytes = inline_document
        try:
            sdk_contents = [
                types.Part.from_bytes(data=doc_bytes, mime_type=doc_mime),
                prompt,
            ]
        except Exception:
            sdk_contents = prompt

    for model_name in candidates:
        for idx_mode, with_search in enumerate(search_modes):
            try:
                config = types.GenerateContentConfig(
                    system_instruction=system_context,
                    temperature=0.3 if expect_json else 0.7,
                    max_output_tokens=4096 if (expect_json or inline_document) else 1200,
                    thinking_config=types.ThinkingConfig(thinking_budget=0),
                )
                if with_search:
                    config.tools = [{"google_search": {}}]
                elif expect_json:
                    config.response_mime_type = "application/json"

                try:
                    response = active_client.models.generate_content(
                        model=model_name,
                        contents=sdk_contents,
                        config=config,
                    )
                except Exception as inner_err:
                    if "thinking" in str(inner_err).lower():
                        config.thinking_config = None
                        response = active_client.models.generate_content(
                            model=model_name,
                            contents=sdk_contents,
                            config=config,
                        )
                    else:
                        raise inner_err

                if response and response.text:
                    _LAST_WORKING_GEMINI_MODEL = model_name
                    return AIResponse(
                        text=response.text,
                        model_used=f"gemini: {model_name}",
                        is_error=False,
                    )
            except Exception as e:
                err_text = str(e)
                mode_tag = "+search" if with_search else "no-search"
                errors_log.append(
                    f"[{client_label} {model_name} ({mode_tag})] {type(e).__name__}: {err_text}"
                )
                upper_err = err_text.upper()
                if (
                    "401" in err_text
                    or "UNAUTHENTICATED" in upper_err
                    or "ACCESS_TOKEN_TYPE_UNSUPPORTED" in upper_err
                    or "API_KEY_INVALID" in upper_err
                ):
                    return None
                if ("403" in err_text or "PERMISSION_DENIED" in upper_err) and not with_search:
                    return None
                if idx_mode == 0 and ("404" in err_text or "NOT_FOUND" in upper_err):
                    break
    return None


async def _try_vertex_rest_with_aq_key(
    api_key: str,
    preferred_model: str,
    prompt: str,
    system_context: str,
    expect_json: bool,
    errors_log: list[str],
    inline_document: tuple[str, bytes] | None = None,
) -> AIResponse | None:
    """Прямой REST-запрос к Vertex AI с `Authorization: Bearer` для ключей `AQ....` (с поддержкой `inlineData`)."""
    global _LAST_WORKING_GEMINI_MODEL
    unique_models = list(
        dict.fromkeys(
            m
            for m in [_LAST_WORKING_GEMINI_MODEL, preferred_model, "gemini-2.5-flash", "gemini-2.0-flash"]
            if m
        )
    )
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    user_parts: list[dict[str, Any]] = []
    if inline_document is not None:
        doc_mime, doc_bytes = inline_document
        user_parts.append(
            {
                "inlineData": {
                    "mimeType": doc_mime,
                    "data": base64.b64encode(doc_bytes).decode("ascii"),
                }
            }
        )
    user_parts.append({"text": prompt})

    async with httpx.AsyncClient(timeout=20.0) as http_client:
        for m in unique_models:
            url = f"https://aiplatform.googleapis.com/v1/publishers/google/models/{m}:generateContent"
            payload: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": system_context}]},
                "contents": [{"role": "user", "parts": user_parts}],
                "generationConfig": {
                    "temperature": 0.3 if expect_json else 0.7,
                    "maxOutputTokens": 4096 if (expect_json or inline_document) else 1200,
                },
            }
            if expect_json:
                payload["generationConfig"]["responseMimeType"] = "application/json"
            try:
                resp = await http_client.post(url, headers=headers, json=payload)
                if resp.status_code >= 400:
                    errors_log.append(
                        f"[Gemini REST {m}] HTTP {resp.status_code}: {resp.text[:300]}"
                    )
                    if resp.status_code in (401, 403):
                        break
                    continue
                data = resp.json()
                parts = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [])
                )
                text = "".join(p.get("text", "") for p in parts).strip()
                if text:
                    _LAST_WORKING_GEMINI_MODEL = m
                    return AIResponse(
                        text=text, model_used=f"gemini: {m}", is_error=False
                    )
            except Exception as e:
                err_str = str(e)
                errors_log.append(f"[Gemini REST {m}] {type(e).__name__}: {err_str}")
                if "401" in err_str or "403" in err_str:
                    break
    return None


async def discover_live_groq_models(
    http_client: httpx.AsyncClient,
    backup_url: str,
    headers: dict[str, str],
    preferred_backup_model: str,
    errors_log: list[str],
) -> list[str]:
    """Запрашивает `GET /models` у Groq и сортирует активные текстовые модели по качеству."""
    models_url = (
        backup_url[: -len("/chat/completions")] + "/models"
        if backup_url.endswith("/chat/completions")
        else f"{backup_url.rstrip('/')}/models"
    )
    fallback_models = list(
        dict.fromkeys([preferred_backup_model, "llama-3.3-70b-versatile", "llama-3.1-8b-instant"])
    )
    try:
        resp = await http_client.get(models_url, headers=headers)
        resp.raise_for_status()
        payload = resp.json()
        raw_items = payload.get("data", []) if isinstance(payload, dict) else []
        active_chat_models: list[str] = []
        for item in raw_items:
            if not isinstance(item, dict) or item.get("active") is False:
                continue
            mid = str(item.get("id", "")).strip()
            low = mid.lower()
            if not mid or any(bad in low for bad in GROQ_EXCLUDED_TOKENS):
                continue
            active_chat_models.append(mid)

        if not active_chat_models:
            return fallback_models

        def _priority_key(model_id: str) -> tuple[int, str]:
            low = model_id.lower()
            if model_id == preferred_backup_model:
                return (-1, model_id)
            for idx, prefix in enumerate(GROQ_PRIORITY_PREFIXES):
                if prefix in low:
                    return (idx, model_id)
            return (len(GROQ_PRIORITY_PREFIXES), model_id)

        return sorted(list(dict.fromkeys(active_chat_models)), key=_priority_key)
    except Exception as e:
        errors_log.append(f"[Groq GET /models] {type(e).__name__}: {e}")
        return fallback_models


async def ask_ai_navigator_with_meta(
    prompt: str,
    system_context: str,
    use_google_search: bool = True,
    expect_json: bool = False,
    inline_document: tuple[str, bytes] | None = None,
) -> AIResponse:
    """Вызывает Gemini (`AQ....` Vertex AI Express / Standard, опционально с PDF/изображением `inline_document`) или модели Groq."""
    api_key, preferred_model, backup_key, backup_url, backup_model = (
        reload_env_variables()
    )
    errors_log: list[str] = []

    if client is not None:
        res = _run_sdk_client_chain(
            client,
            "Gemini",
            preferred_model,
            prompt,
            system_context,
            use_google_search,
            expect_json,
            errors_log,
            inline_document=inline_document,
        )
        if res is not None:
            return res
    elif api_key:
        if api_key.startswith("AQ."):
            try:
                vertex_client = genai.Client(vertexai=True, api_key=api_key)
                res = _run_sdk_client_chain(
                    vertex_client,
                    "Gemini VertexAI",
                    preferred_model,
                    prompt,
                    system_context,
                    use_google_search,
                    expect_json,
                    errors_log,
                    inline_document=inline_document,
                )
                if res is not None:
                    return res
            except Exception as ve:
                errors_log.append(f"[Gemini VertexAI Init] {type(ve).__name__}: {ve}")

            res_rest = await _try_vertex_rest_with_aq_key(
                api_key,
                preferred_model,
                prompt,
                system_context,
                expect_json,
                errors_log,
                inline_document=inline_document,
            )
            if res_rest is not None:
                return res_rest

        try:
            std_client = genai.Client(api_key=api_key)
            res = _run_sdk_client_chain(
                std_client,
                "Gemini Standard",
                preferred_model,
                prompt,
                system_context,
                use_google_search,
                expect_json,
                errors_log,
                inline_document=inline_document,
            )
            if res is not None:
                return res
        except Exception as se:
            errors_log.append(f"[Gemini Standard Init] {type(se).__name__}: {se}")

    if inline_document is not None and inline_document[0].startswith("image/") and not prompt.strip():
        return AIResponse(
            text=f"{ERROR_PREFIX} Для распознавания изображений требуется активный ключ GEMINI_API_KEY.",
            model_used=None,
            is_error=True,
        )

    if backup_key and not (inline_document is not None and inline_document[0].startswith("image/")):
        headers = {
            "Authorization": f"Bearer {backup_key}",
            "Content-Type": "application/json",
            "User-Agent": "TripPilot/1.0",
        }
        async with httpx.AsyncClient(timeout=30.0) as http_client:
            live_models = await discover_live_groq_models(
                http_client, backup_url, headers, backup_model, errors_log
            )
            for bm in live_models:
                json_modes = [True, False] if expect_json else [False]
                for use_json_fmt in json_modes:
                    try:
                        user_prompt = (
                            f"{prompt}\n\nВерни ответ СТРОГО в формате валидного JSON объекта."
                            if (expect_json and not use_json_fmt)
                            else prompt
                        )
                        payload: dict[str, Any] = {
                            "model": bm,
                            "messages": [
                                {"role": "system", "content": system_context},
                                {"role": "user", "content": user_prompt},
                            ],
                            "temperature": 0.5,
                        }
                        if use_json_fmt:
                            payload["response_format"] = {"type": "json_object"}

                        resp = await http_client.post(
                            backup_url, headers=headers, json=payload
                        )
                        resp.raise_for_status()
                        data = resp.json()
                        text = data["choices"][0]["message"]["content"]
                        skip_reason = summarize_gemini_skip_reason(errors_log, api_key)
                        return AIResponse(
                            text=text,
                            model_used=f"groq: {bm} | Причина пропуска Gemini: {skip_reason}",
                            is_error=False,
                        )
                    except Exception as e:
                        err_str = str(e)
                        errors_log.append(
                            f"[Backup {bm} @ {backup_url}] {type(e).__name__}: {err_str}"
                        )
                        if use_json_fmt and "400" in err_str:
                            continue
                        break

    if errors_log:
        joined = " | ".join(errors_log)
        if inline_document is not None:
            logger.warning("Gemini multimodal (%s) error: %s", inline_document[0], joined[:500])
        return AIResponse(
            text=f"{ERROR_PREFIX} Полный журнал ошибок SDK ({len(errors_log)} попыток): {joined}",
            model_used=None,
            is_error=True,
        )

    return AIResponse(
        text=f"{ERROR_PREFIX} Проверьте подключение к интернету или ключ GEMINI_API_KEY в файле .env.",
        model_used=None,
        is_error=True,
    )


async def ask_ai_navigator(
    prompt: str,
    system_context: str,
    use_google_search: bool = True,
    expect_json: bool = False,
) -> str:
    """Обёртка над `ask_ai_navigator_with_meta`, возвращающая строковый ответ ИИ-штурмана."""
    result = await ask_ai_navigator_with_meta(
        prompt=prompt,
        system_context=system_context,
        use_google_search=use_google_search,
        expect_json=expect_json,
    )
    return result.text
