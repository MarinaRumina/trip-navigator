"""Модульные тесты для ИИ-сервиса `gemini_agent.py` (AQ.-ключи, повтор без google_search, Groq fallback и полный лог ошибок)."""

from pathlib import Path
from types import SimpleNamespace
import pytest

from app.services import gemini_agent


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
    """Проверяет автоматический повтор к той же модели Gemini БЕЗ google_search, если ключ AQ. отклонил tools."""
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

    reply = await gemini_agent.ask_ai_navigator(
        prompt="Расскажи про Бойницкий замок",
        system_context="Контекст",
        use_google_search=True,
    )
    assert reply == "Успешный ответ от gemini-2.5-flash без search"
    assert attempts == [("gemini-2.5-flash", True), ("gemini-2.5-flash", False)]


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
        lambda api_key: SimpleNamespace(models=FailingModels()),
    )
    monkeypatch.setattr(gemini_agent.httpx, "AsyncClient", FailingHttpClient)

    reply = await gemini_agent.ask_ai_navigator("Тест", "Контекст")
    assert "Полный журнал ошибок SDK" in reply
    assert "API_KEY_INVALID: Key AQ.invalid rejected by Google" in reply
    assert "Groq 404 on llama-3.3-70b-versatile" in reply


@pytest.mark.asyncio
async def test_ask_ai_navigator_backup_fallback_models_and_user_agent(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет перебор резервных моделей Groq при 404 на первой модели и передачу User-Agent."""
    monkeypatch.setattr(gemini_agent, "client", None)
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("BACKUP_API_KEY", "test-backup-key")
    monkeypatch.setenv("BACKUP_BASE_URL", "https://api.groq.com/openai/v1")
    monkeypatch.setenv("BACKUP_MODEL", "bad-groq-model")

    called_backup_models: list[str] = []

    class DummyResponse:
        def __init__(self, model_used: str):
            self.model_used = model_used

        def raise_for_status(self):
            if self.model_used == "bad-groq-model":
                raise RuntimeError("404 Model not found")
            return None

        def json(self):
            return {
                "choices": [
                    {"message": {"content": f"Ответ от Groq ({self.model_used})"}}
                ]
            }

    class DummyAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def post(self, url, headers=None, json=None):
            assert url == "https://api.groq.com/openai/v1/chat/completions"
            assert headers.get("User-Agent") == "TripPilot/1.0"
            m = json["model"]
            called_backup_models.append(m)
            return DummyResponse(m)

    monkeypatch.setattr(gemini_agent.httpx, "AsyncClient", DummyAsyncClient)
    backup_reply = await gemini_agent.ask_ai_navigator(
        "Привет", "Контекст", expect_json=True
    )
    assert backup_reply == "Ответ от Groq (llama-3.3-70b-versatile)"
    assert called_backup_models == ["bad-groq-model", "llama-3.3-70b-versatile"]
