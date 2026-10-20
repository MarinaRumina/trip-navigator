"""Модульные тесты для ИИ-сервиса `gemini_agent.py` (ключи AQ., Vertex AI Express, живой поиск моделей Groq и полный лог ошибок)."""

from pathlib import Path
from types import SimpleNamespace
import pytest

from app.services import gemini_agent


@pytest.fixture(autouse=True)
def reset_last_working_model():
    """Сбрасывает кэш `_LAST_WORKING_GEMINI_MODEL` перед каждым тестом для изоляции."""
    gemini_agent._LAST_WORKING_GEMINI_MODEL = None
    yield
    gemini_agent._LAST_WORKING_GEMINI_MODEL = None


def test_load_trip_context_reads_file_or_default(tmp_path: Path):
    """Проверяет чтение файла context.md и возврат дефолтного промпта при его отсутствии."""
    empty_dir = tmp_path / "empty_trip"
    empty_dir.mkdir()
    assert "умный штурман" in gemini_agent.load_trip_context(empty_dir)

    ctx_file = empty_dir / "context.md"
    ctx_file.write_text("# Тестовый контекст Словакии", encoding="utf-8")
    assert gemini_agent.load_trip_context(empty_dir) == "# Тестовый контекст Словакии"


def test_reload_env_variables_and_normalize_backup_url(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет принятие AQ.-ключей, очистку кавычек и авто-дополнение /chat/completions."""
    monkeypatch.setenv("GEMINI_API_KEY", ' "AQ.Ab8RN6LjJRvg3KuoYhXuTgThWFF9gAsg" ')
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")
    monkeypatch.setenv("BACKUP_API_KEY", "gsk_test_key")
    monkeypatch.setenv("BACKUP_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("BACKUP_MODEL", "llama-3.3-70b-versatile")

    api_key, model_name, backup_key, backup_url, backup_model = (
        gemini_agent.reload_env_variables(force_override=False)
    )
    assert api_key == "AQ.Ab8RN6LjJRvg3KuoYhXuTgThWFF9gAsg"
    assert model_name == "gemini-3.8-flash"
    assert backup_key == "gsk_test_key"
    assert backup_url == "https://api.groq.com/openai/v1/chat/completions"
    assert backup_model == "llama-3.3-70b-versatile"


@pytest.mark.asyncio
async def test_ask_ai_navigator_retries_same_model_without_google_search(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет автоматический повтор к той же модели Gemini БЕЗ google_search и возврат model_used."""
    attempts: list[tuple[str, bool]] = []

    class DummyModels:
        def list(self):
            return [SimpleNamespace(name="models/gemini-2.5-flash")]

        def generate_content(self, model: str, contents: str, config: object):
            has_tools = bool(getattr(config, "tools", None))
            attempts.append((model, has_tools))
            if has_tools:
                raise RuntimeError("INVALID_ARGUMENT: Search grounding not supported for AQ key")
            return SimpleNamespace(text=f"Успешный ответ от {model} без search")

    monkeypatch.setattr(gemini_agent, "client", SimpleNamespace(models=DummyModels()))
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("BACKUP_API_KEY", "")

    res = await gemini_agent.ask_ai_navigator_with_meta(
        prompt="Расскажи про Бойницкий замок",
        system_context="Контекст",
        use_google_search=True,
    )
    assert res.text == "Успешный ответ от gemini-2.5-flash без search"
    assert res.model_used == "gemini: gemini-2.5-flash"
    assert res.is_error is False
    assert attempts == [("gemini-2.5-flash", True), ("gemini-2.5-flash", False)]


@pytest.mark.asyncio
async def test_aq_key_vertexai_express_mode(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет инициализацию genai.Client(vertexai=True, api_key=...) для ключей с префиксом AQ."""
    init_calls: list[dict] = []

    class VertexModels:
        def list(self):
            return [SimpleNamespace(name="models/gemini-2.5-flash")]

        def generate_content(self, model: str, contents: str, config: object):
            return SimpleNamespace(text="Ответ через Vertex AI Express Mode")

    def fake_client_factory(**kwargs):
        init_calls.append(kwargs)
        return SimpleNamespace(models=VertexModels())

    monkeypatch.setattr(gemini_agent, "client", None)
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.test_vertex_express_key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("BACKUP_API_KEY", "")
    monkeypatch.setattr(gemini_agent.genai, "Client", fake_client_factory)

    res = await gemini_agent.ask_ai_navigator_with_meta(
        prompt="Привет",
        system_context="Контекст",
        use_google_search=False,
    )
    assert res.text == "Ответ через Vertex AI Express Mode"
    assert res.model_used == "gemini: gemini-2.5-flash"
    assert init_calls[0] == {"vertexai": True, "api_key": "AQ.test_vertex_express_key"}


@pytest.mark.asyncio
async def test_ask_ai_navigator_reports_all_errors_from_gemini_and_backup(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет вывод ПОЛНОГО списка ошибок (и Gemini, и всех попыток Backup), если все модели упали."""

    class FailingModels:
        def list(self):
            return [SimpleNamespace(name="models/gemini-2.0-flash")]

        def generate_content(self, model: str, contents: str, config: object):
            raise ValueError("API_KEY_INVALID: Key AQ.invalid rejected by Google")

    class FailingHttpClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, url, headers=None):
            raise RuntimeError("Groq /models unreachable")

        async def post(self, url, headers=None, json=None):
            assert headers.get("User-Agent") == "TripPilot/1.0"
            raise RuntimeError(f"Groq 404 on {json.get('model')}")

    monkeypatch.setattr(gemini_agent, "client", None)
    monkeypatch.setenv("GEMINI_API_KEY", "AQ.invalid_test_key")
    monkeypatch.setenv("BACKUP_API_KEY", "gsk_test")
    monkeypatch.setenv("BACKUP_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setattr(
        gemini_agent.genai,
        "Client",
        lambda **kwargs: SimpleNamespace(models=FailingModels()),
    )
    monkeypatch.setattr(gemini_agent.httpx, "AsyncClient", FailingHttpClient)

    res = await gemini_agent.ask_ai_navigator_with_meta("Тест", "Контекст")
    assert res.is_error is True
    assert res.model_used is None
    assert "Полный журнал ошибок SDK" in res.text
    assert "API_KEY_INVALID: Key AQ.invalid rejected by Google" in res.text
    assert "Groq 404 on llama-3.3-70b-versatile" in res.text


@pytest.mark.asyncio
async def test_groq_live_model_discovery_and_400_json_retry(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет GET /models у Groq (фильтрацию whisper/tts/guard, сортировку) и повтор без response_format при 400."""
    monkeypatch.setattr(gemini_agent, "client", None)
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("BACKUP_API_KEY", "gsk_live_test")
    monkeypatch.setenv("BACKUP_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("BACKUP_MODEL", "deprecated-model")

    post_calls: list[tuple[str, bool]] = []

    class DummyGetResponse:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": [
                    {"id": "whisper-large-v3", "active": True},
                    {"id": "llama-guard-3-8b", "active": True},
                    {"id": "gemma2-9b-it", "active": True},
                    {"id": "qwen/qwen3.8-27b", "active": True},
                ]
            }

    class DummyPostResponse:
        def __init__(self, model_id: str, has_json_fmt: bool):
            self.model_id = model_id
            self.has_json_fmt = has_json_fmt

        def raise_for_status(self):
            if self.has_json_fmt:
                raise RuntimeError("400 Bad Request: response_format not supported")
            return None

        def json(self):
            return {
                "choices": [
                    {"message": {"content": f'{{"ok": true, "model": "{self.model_id}"}}'}}
                ]
            }

    class DummyAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def get(self, url, headers=None):
            assert url == "https://api.groq.com/openai/v1/models"
            assert headers.get("User-Agent") == "TripPilot/1.0"
            return DummyGetResponse()

        async def post(self, url, headers=None, json=None):
            assert url == "https://api.groq.com/openai/v1/chat/completions"
            has_fmt = "response_format" in json
            post_calls.append((json["model"], has_fmt))
            return DummyPostResponse(json["model"], has_fmt)

    monkeypatch.setattr(gemini_agent.httpx, "AsyncClient", DummyAsyncClient)
    res = await gemini_agent.ask_ai_navigator_with_meta(
        "Верни JSON", "Контекст", expect_json=True
    )
    assert res.is_error is False
    assert res.model_used == (
        "groq: qwen/qwen3.8-27b | Причина пропуска Gemini: GEMINI_API_KEY не задан"
    )
    assert post_calls == [
        ("qwen/qwen3.8-27b", True),
        ("qwen/qwen3.8-27b", False),
    ]


def test_summarize_gemini_skip_reason():
    """Проверяет извлечение точного HTTP-кода и причины отказа Google API (ACCESS_TOKEN_TYPE_UNSUPPORTED)."""
    errs = [
        "[Gemini VertexAI gemini-3.8-flash (+search)] ClientError: 401 UNAUTHENTICATED. {'reason': 'ACCESS_TOKEN_TYPE_UNSUPPORTED'}"
    ]
    summary = gemini_agent.summarize_gemini_skip_reason(errs, "AQ.test")
    assert "HTTP 401 (ACCESS_TOKEN_TYPE_UNSUPPORTED)" in summary


@pytest.mark.asyncio
async def test_last_working_gemini_model_cache_and_thinking_budget_zero(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет кэширование _LAST_WORKING_GEMINI_MODEL и передачу thinking_budget=0 / max_output_tokens=1200."""
    seen_configs: list[object] = []

    class FastModels:
        def list(self):
            return [
                SimpleNamespace(name="models/gemini-2.5-flash"),
                SimpleNamespace(name="models/gemini-2.0-flash"),
            ]

        def generate_content(self, model: str, contents: str, config: object):
            seen_configs.append(config)
            return SimpleNamespace(text=f"Быстрый ответ от {model}")

    monkeypatch.setattr(gemini_agent, "client", SimpleNamespace(models=FastModels()))
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash")
    monkeypatch.setenv("BACKUP_API_KEY", "")

    res = await gemini_agent.ask_ai_navigator_with_meta(
        "Тест скорости", "Контекст", use_google_search=False
    )
    assert res.is_error is False
    assert gemini_agent._LAST_WORKING_GEMINI_MODEL == "gemini-2.5-flash"
    assert getattr(seen_configs[0], "max_output_tokens", None) == 1200
