"""Глобальные фикстуры изоляции тестового окружения `pytest` для TripPilot Backend.

Гарантирует 100% детерминизм и мгновенное выполнение всех модульных и интеграционных тестов
как в изолированной песочнице без интернета, так и на машинах с живой сетью
(локальный Mac разработчика и одноразовый Docker-контейнер на VPS при `docker run ... pytest`):

1. Перехватывает реальные исходящие сетевые HTTP-запросы (`httpx.AsyncClient._send_single_request`,
   `httpx.Client._send_single_request`, `urllib.request.urlopen`) к внешним API (`OSRM`, `Open-Meteo`,
   `Nominatim`, `Overpass`, `Google Places / Routes / Elevation`, `Gemini / Vertex AI`, `Groq`),
   мгновенно выбрасывая `httpx.ConnectError` без ожидания сетевых таймаутов, но беспрепятственно
   пропуская все in-process запросы через `ASGITransport` / `MockTransport` к тестовому FastAPI-приложению.
2. Очищает в окружении процесса боевые ключи из `backend/.env` (`GEMINI_API_KEY`, `BACKUP_API_KEY`,
   `GOOGLE_MAPS_SERVER_API_KEY`, `TELEGRAM_BOT_TOKEN`, `WHATSAPP_WEBHOOK_URL`) и сбрасывает in-memory
   кэши погоды, высот и моделей Gemini перед каждым тестом (тесты, которым нужны ключи или кастомные
   HTTP-стабы, явно выставляют их через `monkeypatch.setenv` / `monkeypatch.setattr` внутри самого теста).
"""

import urllib.error
import urllib.request
import httpx
from httpx import ASGITransport, MockTransport
import pytest

from app.services import gemini_agent
from app.services.elevation_walking import _MEMORY_ELEVATION_CACHE
from app.services.weather_service import clear_weather_memory_cache


@pytest.fixture(autouse=True)
def isolate_external_network_and_secrets(monkeypatch: pytest.MonkeyPatch):
    """Блокирует живые внешние HTTP-соединения в тестах, сохраняя работу `ASGITransport` и локальных моков."""
    # 1. Очищаем in-memory кэши между тестами, чтобы ответы одного теста не влияли на соседние
    _MEMORY_ELEVATION_CACHE.clear()
    clear_weather_memory_cache()
    gemini_agent._LAST_WORKING_GEMINI_MODEL = None

    # 2. Изолируем внешние API-ключи, которые могли подгрузиться из локального backend/.env при импорте модулей.
    # Любой тест, проверяющий работу с ключами, задает свои тестовые значения через monkeypatch.setenv(...).
    for secret_var in (
        "GEMINI_API_KEY",
        "BACKUP_API_KEY",
        "GOOGLE_MAPS_SERVER_API_KEY",
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_CHAT_ID",
        "WHATSAPP_WEBHOOK_URL",
    ):
        monkeypatch.setenv(secret_var, "")

    # 3. Перехватываем только реальные сокетные транспорты httpx (AsyncHTTPTransport / HTTPTransport),
    # оставляя ASGITransport (FastAPI app) и любые пользовательские monkeypatch на AsyncClient.get/post нетронутыми.
    def _blocked_url_message(request: httpx.Request) -> str:
        return (
            f"External network call blocked by pytest conftest for deterministic offline/online parity: "
            f"{request.method} {request.url}"
        )

    async def _guarded_async_send_single_request(
        self: httpx.AsyncClient,
        request: httpx.Request,
    ) -> httpx.Response:
        transport = self._transport_for_url(request.url)
        if isinstance(transport, (ASGITransport, MockTransport)):
            return await orig_async_send_single(self, request)
        raise httpx.ConnectError(_blocked_url_message(request), request=request)

    def _guarded_sync_send_single_request(
        self: httpx.Client,
        request: httpx.Request,
    ) -> httpx.Response:
        transport = self._transport_for_url(request.url)
        if isinstance(transport, MockTransport):
            return orig_sync_send_single(self, request)
        raise httpx.ConnectError(_blocked_url_message(request), request=request)

    def _guarded_urlopen(url, *args, **kwargs):  # type: ignore[no-untyped-def]
        raise urllib.error.URLError(f"External urlopen blocked in pytest: {url}")

    orig_async_send_single = httpx.AsyncClient._send_single_request
    orig_sync_send_single = httpx.Client._send_single_request

    monkeypatch.setattr(
        httpx.AsyncClient,
        "_send_single_request",
        _guarded_async_send_single_request,
    )
    monkeypatch.setattr(
        httpx.Client,
        "_send_single_request",
        _guarded_sync_send_single_request,
    )
    monkeypatch.setattr(urllib.request, "urlopen", _guarded_urlopen)

    yield

    _MEMORY_ELEVATION_CACHE.clear()
    clear_weather_memory_cache()
    gemini_agent._LAST_WORKING_GEMINI_MODEL = None
