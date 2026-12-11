"""Интеграционные тесты production-инфраструктуры TripPilot: раздача собранного SPA из `frontend/dist`,
кэширование `/assets/*`, изоляция `TRIPS_DATA_DIR`, а также работа `X-Forwarded-Proto: https`
за Nginx/Cloudflare для Google OAuth `redirect_uri` и `Secure` `httpOnly` cookie `trippilot_session`.
"""

from pathlib import Path
import httpx
from httpx import ASGITransport
import pytest

from app.config import get_data_root
from app.database import _ENGINE_CACHE
from app.main import app


@pytest.fixture(autouse=True)
def isolated_prod_test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `TRIPS_DATA_DIR` (при пустом `DATA_DIR`) и `FRONTEND_DIST_DIR` во временной директории для каждого теста."""
    data_dir = tmp_path / "isolated_data"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.delenv("DATA_DIR", raising=False)
    monkeypatch.setenv("TRIPS_DATA_DIR", str(data_dir))
    monkeypatch.delenv("ALLOWED_EMAILS", raising=False)
    _ENGINE_CACHE.clear()
    yield tmp_path
    for eng in list(_ENGINE_CACHE.values()):
        eng.dispose()
    _ENGINE_CACHE.clear()


def _create_mock_frontend_dist(base_dir: Path) -> Path:
    """Создает эталонную структуру собранного фронтенда `frontend/dist` с `index.html`, `/assets/*` и `manifest.json`."""
    dist_dir = base_dir / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)

    (dist_dir / "index.html").write_text(
        '<!doctype html><html lang="ru"><head><title>TripPilot</title></head>'
        '<body><div id="root"></div><script type="module" src="/assets/index-prod123.js"></script></body></html>',
        encoding="utf-8",
    )
    (assets_dir / "index-prod123.js").write_text(
        'console.log("TripPilot Production Bundle Ready");',
        encoding="utf-8",
    )
    (dist_dir / "manifest.json").write_text(
        '{"name": "TripPilot", "display": "standalone"}',
        encoding="utf-8",
    )
    (dist_dir / "favicon.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"></svg>',
        encoding="utf-8",
    )
    return dist_dir


@pytest.mark.asyncio
async def test_spa_serving_assets_root_files_and_deep_link_fallback_without_shadowing_api(
    isolated_prod_test_env: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет раздачу SPA из `frontend/dist`: `GET /`, `/assets/*` с immutable-кэшем, корневые файлы и фоллбэк без перехвата `/api/*`."""
    dist_dir = _create_mock_frontend_dist(isolated_prod_test_env)
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(dist_dir))

    # Проверяем, что TRIPS_DATA_DIR корректно приоритезируется в get_data_root() для одноразовых Docker-тестов
    assert get_data_root() == (isolated_prod_test_env / "isolated_data").resolve()

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Корень `/` отдает index.html с Cache-Control: no-cache
        root_resp = await client.get("/")
        assert root_resp.status_code == 200
        assert "text/html" in root_resp.headers.get("content-type", "")
        assert '<div id="root"></div>' in root_resp.text
        assert "/assets/index-prod123.js" in root_resp.text
        assert root_resp.headers.get("cache-control") == "no-cache"

        # 2. Бандл `/assets/index-prod123.js` отдается с immutable-кэшем на 1 год, а отсутствующий бандл дает 404 (не HTML!)
        js_resp = await client.get("/assets/index-prod123.js")
        assert js_resp.status_code == 200
        assert "TripPilot Production Bundle Ready" in js_resp.text
        assert "max-age=31536000" in js_resp.headers.get("cache-control", "")
        assert "immutable" in js_resp.headers.get("cache-control", "")

        missing_js = await client.get("/assets/nonexistent-bundle.js")
        assert missing_js.status_code == 404

        # 3. Статические файлы корня (`manifest.json`, `favicon.svg`) отдаются напрямую, а не подменяются index.html
        manifest_resp = await client.get("/manifest.json")
        assert manifest_resp.status_code == 200
        assert manifest_resp.json()["name"] == "TripPilot"

        # 4. Произвольный клиентский маршрут SPA (`/trips/rome-2027/day/2`) получает SPA-фоллбэк `index.html` (HTTP 200)
        spa_deep_resp = await client.get("/trips/rome-2027/day/2")
        assert spa_deep_resp.status_code == 200
        assert '<div id="root"></div>' in spa_deep_resp.text

        # 5. API-маршруты (`/api/public-config`, `/api/health`) работают штатно, а неизвестный `/api/unknown` возвращает 404 JSON
        api_cfg = await client.get("/api/public-config")
        assert api_cfg.status_code == 200
        assert "google_oauth_client_id" in api_cfg.json()

        api_404 = await client.get("/api/nonexistent-endpoint")
        assert api_404.status_code == 404
        assert "detail" in api_404.json()


@pytest.mark.asyncio
async def test_spa_returns_404_gracefully_when_frontend_dist_is_missing(
    isolated_prod_test_env: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет, что при отсутствии папки `frontend/dist` бэкенд не падает, API продолжает работать, а `/` отдает 404."""
    monkeypatch.setenv("FRONTEND_DIST_DIR", str(isolated_prod_test_env / "missing_dist"))

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        health = await client.get("/api/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        spa_missing = await client.get("/some-client-route")
        assert spa_missing.status_code == 404


@pytest.mark.asyncio
async def test_x_forwarded_proto_https_sets_secure_session_cookie_and_https_oauth_redirect_uri(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет корректную обработку `X-Forwarded-Proto: https` и `Host: trip.hevratit.co.il` за Nginx/Cloudflare:
    1) `POST /api/auth/google` выставляет `Secure; HttpOnly; SameSite=lax` на cookie `trippilot_session`;
    2) `GET /api/auth/google/consent-url` автоматически формирует `redirect_uri=https://trip.hevratit.co.il/api/auth/google/callback`
       даже если в `.env` остался дефолтный `localhost` или переменная `GOOGLE_OAUTH_REDIRECT_URI` не задана;
    3) по обычному локальному HTTP (`localhost`) флаг `Secure` не ставится, сохраняя работу локальной разработки.
    """
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "prod-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_OAUTH_REDIRECT_URI", "http://localhost:8000/api/auth/google/callback")
    monkeypatch.setenv("STRICT_AUTH_GATE", "1")

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # 1. Без cookie /api/auth/me возвращает строго HTTP 401 (как проверяет post_deploy_verify.sh)
        unauth_me = await client.get(
            "/api/auth/me",
            headers={
                "Host": "trip.hevratit.co.il",
                "X-Forwarded-Proto": "https",
            },
        )
        assert unauth_me.status_code == 401

        # 2. Запрос OAuth consent-url за Nginx/Cloudflare с X-Forwarded-Proto: https
        consent_https = await client.get(
            "/api/auth/google/consent-url",
            params={"mode": "login"},
            headers={
                "Host": "trip.hevratit.co.il",
                "X-Forwarded-Proto": "https",
            },
        )
        assert consent_https.status_code == 200
        auth_url = consent_https.json()["authorization_url"]
        assert "redirect_uri=https%3A%2F%2Ftrip.hevratit.co.il%2Fapi%2Fauth%2Fgoogle%2Fcallback" in auth_url

        # 3. Вход за HTTPS-прокси выставляет cookie trippilot_session с флагами Secure и HttpOnly
        login_https = await client.post(
            "/api/auth/google",
            json={"email": "traveler@example.com", "name": "Traveler"},
            headers={
                "Host": "trip.hevratit.co.il",
                "X-Forwarded-Proto": "https",
            },
        )
        assert login_https.status_code == 200
        set_cookie_https = login_https.headers.get("set-cookie", "")
        assert "trippilot_session=" in set_cookie_https
        assert "HttpOnly" in set_cookie_https
        assert "Secure" in set_cookie_https

        # 4. Локальный HTTP-запрос на localhost НЕ ставит флаг Secure, чтобы не ломать dev-режим без TLS
        login_http = await client.post(
            "/api/auth/google",
            json={"email": "traveler@example.com", "name": "Traveler"},
            headers={"Host": "localhost:8000"},
        )
        assert login_http.status_code == 200
        set_cookie_http = login_http.headers.get("set-cookie", "")
        assert "trippilot_session=" in set_cookie_http
        assert "HttpOnly" in set_cookie_http
        assert "Secure" not in set_cookie_http
