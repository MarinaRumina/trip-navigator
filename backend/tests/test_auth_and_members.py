"""Тесты Google OAuth (`ALLOWED_EMAILS`, offline refresh token), ролей `trip_members` и деления расходов."""

from pathlib import Path
from typing import Any
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE, create_global_session
from app.main import app
from app.models import UserAccount
from app.services.oauth_crypto import decrypt_refresh_token


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует хранилище `DATA_DIR` для каждого теста в `tmp_path`."""
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    monkeypatch.delenv("ALLOWED_EMAILS", raising=False)
    yield tmp_path / "trips"
    _ENGINE_CACHE.clear()


@pytest.mark.asyncio
async def test_allowed_emails_filter_and_is_approved_flag(monkeypatch: pytest.MonkeyPatch):
    """Проверяет блокировку посторонних аккаунтов через `ALLOWED_EMAILS` и `is_approved=False` (HTTP 403)."""
    monkeypatch.setenv("ALLOWED_EMAILS", "marina@example.com, dima@example.com")

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Посторонний email блокируется со статусом 403
        blocked_resp = await client.post(
            "/api/auth/google",
            json={"email": "stranger@hacker.org", "name": "Stranger"},
        )
        assert blocked_resp.status_code == 403

        # 2. Разрешенный email успешно проходит вход
        ok_resp = await client.post(
            "/api/auth/google",
            json={"email": "Marina@Example.com", "name": "Марина"},
        )
        assert ok_resp.status_code == 200
        user_id = ok_resp.json()["id"]
        assert ok_resp.json()["is_approved"] is True

        # 3. Если администратор вручную выставил is_approved=False в БД — доступ закрывается даже в белом списке
        with create_global_session() as g_db:
            acc = g_db.query(UserAccount).filter(UserAccount.id == user_id).one()
            acc.is_approved = False
            g_db.commit()

        disabled_me = await client.get("/api/auth/me", headers={"X-User-Id": str(user_id)})
        assert disabled_me.status_code == 403


@pytest.mark.asyncio
async def test_google_offline_oauth_consent_and_encrypted_refresh_token(monkeypatch: pytest.MonkeyPatch):
    """Проверяет выдачу consent URL (`offline` + `calendar.readonly` + `gmail.readonly`) и шифрование `refresh_token`."""
    monkeypatch.setenv("TOKEN_ENCRYPTION_SECRET", "unit-test-strong-secret-key-2027")

    async def fake_exchange_code(code: str, redirect_uri: str | None = None, **kwargs) -> dict[str, Any]:
        assert code == "4/0AeanS0_mock_auth_code"
        return {
            "access_token": "ya29.mock_access",
            "refresh_token": "1//09_mock_offline_refresh_token_secret",
            "scope": "openid email https://www.googleapis.com/auth/gmail.readonly",
        }

    monkeypatch.setattr("app.routers.auth.exchange_google_auth_code", fake_exchange_code)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login_resp = await client.post(
            "/api/auth/google",
            json={"email": "marina@example.com", "name": "Марина"},
        )
        assert login_resp.status_code == 200
        assert login_resp.json()["has_google_sync_token"] is False
        uid = login_resp.json()["id"]

        url_resp = await client.get(
            "/api/auth/google/consent-url",
            params={"state": "naples_sync", "login_hint": "marina@example.com"},
        )
        assert url_resp.status_code == 200
        auth_url = url_resp.json()["authorization_url"]
        assert "access_type=offline" in auth_url
        assert "prompt=consent" in auth_url
        assert "calendar.readonly" in auth_url
        assert "gmail.readonly" in auth_url

        exch_resp = await client.post(
            "/api/auth/google/exchange-code",
            headers={"X-User-Id": str(uid)},
            json={"code": "4/0AeanS0_mock_auth_code"},
        )
        assert exch_resp.status_code == 200
        assert exch_resp.json()["has_google_sync_token"] is True
        assert "refresh_token" not in exch_resp.text

    # В БД токен лежит в зашифрованном виде v1.<b64> и корректно расшифровывается ключом приложения
    with create_global_session() as g_db:
        acc = g_db.query(UserAccount).filter(UserAccount.id == uid).one()
        assert acc.google_refresh_token_enc is not None
        assert acc.google_refresh_token_enc.startswith("v1.")
        assert "1//09_mock" not in acc.google_refresh_token_enc
        decrypted = decrypt_refresh_token(acc.google_refresh_token_enc)
        assert decrypted == "1//09_mock_offline_refresh_token_secret"


@pytest.mark.asyncio
async def test_trip_members_roles_invites_and_expense_splitting():
    """Проверяет авто-роль `owner` при создании поездки, `invite_token`, роли `trip_members` и баланс расходов."""
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Регистрируем трех пользователей (Марина, Дима и посторонний Борис)
        u_marina = (
            await client.post("/api/auth/google", json={"email": "marina@example.com", "name": "Марина"})
        ).json()
        u_dima = (
            await client.post("/api/auth/google", json={"email": "dima@example.com", "name": "Дима"})
        ).json()
        u_vika = (
            await client.post("/api/auth/google", json={"email": "vika@example.com", "name": "Вика"})
        ).json()
        u_outsider = (
            await client.post("/api/auth/google", json={"email": "boris@example.com", "name": "Борис"})
        ).json()

        # 1. Марина создает новую поездку -> автоматически становится owner
        trip_resp = await client.post(
            "/api/trips",
            headers={"X-User-Id": str(u_marina["id"])},
            json={
                "name": "Рим и Неаполь 2027",
                "slug": "rome-naples-2027",
                "start_date": "2027-05-10",
                "end_date": "2027-05-14",
            },
        )
        assert trip_resp.status_code == 200

        members_initial = (await client.get("/api/trips/rome-naples-2027/members")).json()
        assert len(members_initial) == 1
        assert members_initial[0]["user_id"] == u_marina["id"]
        assert members_initial[0]["role"] == "owner"

        # 2. Не-участник не может добавить людей в чужую поездку (403)
        forbid_add = await client.post(
            "/api/trips/rome-naples-2027/members",
            headers={"X-User-Id": str(u_outsider["id"])},
            json={"email": "dima@example.com", "role": "editor"},
        )
        assert forbid_add.status_code == 403

        # 3. Владелец (Марина) добавляет Диму по email как editor
        add_dima = await client.post(
            "/api/trips/rome-naples-2027/members",
            headers={"X-User-Id": str(u_marina["id"])},
            json={"email": "dima@example.com", "role": "editor", "display_name_alias": "Дима"},
        )
        assert add_dima.status_code == 200
        assert add_dima.json()["role"] == "editor"

        # 4. Марина генерирует invite_token для роли viewer, и Вика вступает по токену
        inv_resp = await client.post(
            "/api/trips/rome-naples-2027/members/invite-token",
            headers={"X-User-Id": str(u_marina["id"])},
            json={"role": "viewer"},
        )
        assert inv_resp.status_code == 200
        invite_token = inv_resp.json()["invite_token"]

        accept_resp = await client.post(
            "/api/trips/rome-naples-2027/members/accept-invite",
            headers={"X-User-Id": str(u_vika["id"])},
            json={"invite_token": invite_token, "display_name_alias": "Вика"},
        )
        assert accept_resp.status_code == 200
        assert accept_resp.json()["role"] == "viewer"

        # Нельзя удалить единственного owner поездки
        del_owner = await client.delete(
            f"/api/trips/rome-naples-2027/members/{u_marina['id']}",
            headers={"X-User-Id": str(u_marina["id"])},
        )
        assert del_owner.status_code == 400

        # 5. Расходы: попытка разделить трату на Бориса (не участника поездки) отклоняется с HTTP 400
        bad_exp = await client.post(
            "/api/trips/rome-naples-2027/expenses",
            json={
                "title": "Чужой расход",
                "category": "Еда",
                "amount_original": 30.0,
                "currency_original": "EUR",
                "paid_by_user_id": u_marina["id"],
                "split_member_ids": [u_marina["id"], u_outsider["id"]],
            },
        )
        assert bad_exp.status_code == 400

        # Марина платит 100 EUR за всех троих участников (100.00 / 3 -> 33.34 + 33.33 + 33.33 = 100.00 без потери цента!)
        exp1 = await client.post(
            "/api/trips/rome-naples-2027/expenses",
            json={
                "title": "Пиццерия Da Michele",
                "category": "Еда",
                "amount_original": 400.0,
                "currency_original": "ILS",  # 400 ILS / 4.0 = 100.00 EUR
                "paid_by_user_id": u_marina["id"],
            },
        )
        assert exp1.status_code == 200
        assert exp1.json()["amount_base"] == 100.0
        assert sorted(exp1.json()["split_member_ids"]) == sorted([u_marina["id"], u_dima["id"], u_vika["id"]])

        # Дима платит 20 EUR только за себя и Вику (по 10 EUR каждому)
        exp2 = await client.post(
            "/api/trips/rome-naples-2027/expenses",
            json={
                "title": "Фуникулер и джелато",
                "category": "Перекусы",
                "amount_original": 20.0,
                "currency_original": "EUR",
                "paid_by_user_id": u_dima["id"],
                "split_member_ids": [u_dima["id"], u_vika["id"]],
            },
        )
        assert exp2.status_code == 200

        summary = (await client.get("/api/trips/rome-naples-2027/expenses")).json()
        assert summary["total_base_eur"] == 120.0
        balances = {b["user_id"]: b for b in summary["member_balances"]}
        # Сумма всех чистых балансов группы строго равна 0.00 EUR
        assert round(sum(b["net_balance_base"] for b in balances.values()), 2) == 0.0
        assert balances[u_marina["id"]]["paid_base"] == 100.0
        assert balances[u_dima["id"]]["paid_base"] == 20.0
        assert balances[u_vika["id"]]["paid_base"] == 0.0
        assert balances[u_vika["id"]]["net_balance_base"] < 0
        assert len(summary["settlements"]) >= 1

        # Удаление участника владельцем работает корректно
        rem_vika = await client.delete(
            f"/api/trips/rome-naples-2027/members/{u_vika['id']}",
            headers={"X-User-Id": str(u_marina["id"])},
        )
        assert rem_vika.status_code == 200


@pytest.mark.asyncio
async def test_public_config_exposes_only_frontend_keys_never_server_secrets(
    isolated_env, monkeypatch
):
    """Проверяет, что GET /api/public-config отдает только публичные фронтенд-ключи без утечки серверного ключа."""
    monkeypatch.setenv("GOOGLE_MAPS_FRONTEND_API_KEY", "AIza_public_front_key")
    monkeypatch.setenv("GOOGLE_MAPS_MAP_ID", "map_id_city_v2")
    monkeypatch.setenv("GOOGLE_MAPS_SERVER_API_KEY", "AIza_TOP_SECRET_SERVER_KEY")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "GOCSPX_SECRET_OAUTH")

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/public-config")
        assert resp.status_code == 200
        body = resp.json()
        assert body["google_maps_frontend_api_key"] == "AIza_public_front_key"
        assert body["google_maps_map_id"] == "map_id_city_v2"
        assert "google_oauth_client_id" in body
        raw_json = resp.text
        assert "AIza_TOP_SECRET_SERVER_KEY" not in raw_json
        assert "GOCSPX_SECRET_OAUTH" not in raw_json
        assert "google_maps_server_api_key" not in body

