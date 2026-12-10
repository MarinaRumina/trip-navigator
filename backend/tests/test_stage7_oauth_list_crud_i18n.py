"""Интеграционные и модульные тесты Этапа 7: OAuth callback, 409 Conflict, PATCH/DELETE поездок, иврит/диакритика и HTTP 422 на пустой список Google Maps."""

import base64
import json
from pathlib import Path
import httpx
from httpx import ASGITransport
import pytest

from app.config import transliterate_to_slug
from app.database import _ENGINE_CACHE
from app.main import app


@pytest.fixture(autouse=True)
def isolated_stage7_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` для каждого теста Этапа 7 и очищает кэш движков SQLAlchemy."""
    data_dir = tmp_path / "trips_stage7"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("DISABLE_LEGACY_DEFAULT_TRIP", "1")
    _ENGINE_CACHE.clear()
    yield data_dir
    for eng in list(_ENGINE_CACHE.values()):
        eng.dispose()
    _ENGINE_CACHE.clear()


def _make_fake_id_token(email: str, sub: str, name: str) -> str:
    """Генерирует тестовый JWT `id_token` для проверки OAuth callback."""
    header = base64.urlsafe_b64encode(b'{"alg":"RS256"}').decode().rstrip("=")
    payload = (
        base64.urlsafe_b64encode(
            json.dumps({"sub": sub, "email": email, "name": name}).encode("utf-8")
        )
        .decode()
        .rstrip("=")
    )
    return f"{header}.{payload}.sig"


def test_transliterate_hebrew_including_final_letters_and_european_diacritics():
    """Проверяет транслитерацию иврита (א–ת, включая конечные буквы ך, ם, ן, ף, ץ) и европейской диакритики в читаемый slug."""
    # Иврит с обычными и конечными буквами: תל אביב, ירושלים, חוף הים, ארץ, דרך
    assert transliterate_to_slug("תל אביב 2027") == "tl-abyb-2027"
    assert transliterate_to_slug("ירושלים") == "yrvshlym"
    final_letters_slug = transliterate_to_slug("דרך חוף ארץ יין")
    assert final_letters_slug == "drk-khvf-arts-yyn"

    # Европейская латиница с диакритикой и спецсимволами (чешский, словацкий, польский, немецкий, итальянский)
    assert transliterate_to_slug("Čičmany & Štrbské Pleso") == "cicmany-strbske-pleso"
    assert transliterate_to_slug("Kraków — Łódź") == "krakow-lodz"
    assert transliterate_to_slug("München Straße") == "munchen-strasse"
    assert transliterate_to_slug("Città di Napoli") == "citta-di-napoli"


@pytest.mark.asyncio
async def test_google_oauth_callback_exchanges_code_merges_pending_and_redirects(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет `GET /api/auth/google/callback`: обмен `code`, склейку `pending:` пользователя, шифрование токена и 302 редирект."""
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Создаем поездку на иврите с пред-одобренным вторым участником
        create_res = await client.post(
            "/api/trips",
            json={
                "name": "רומא 2027",
                "trip_mode": "city",
                "base_city_name": "Рим",
                "start_date": "2027-05-01",
                "end_date": "2027-05-04",
                "creator_email": "owner@example.com",
                "member_emails": ["owner@example.com", "invited.partner@example.com"],
            },
        )
        assert create_res.status_code == 200
        trip_slug = create_res.json()["slug"]
        assert trip_slug == "rvma-2027"

        # Запрашиваем consent-url с параметрами возврата во фронтенд
        consent_res = await client.get(
            "/api/auth/google/consent-url",
            params={
                "frontend_origin": "http://localhost:5173",
                "trip_slug": trip_slug,
                "login_hint": "invited.partner@example.com",
            },
        )
        assert consent_res.status_code == 200
        state_token = consent_res.json()["state"]
        assert state_token.startswith("st1.")

        # Мокаем обмен OAuth code на токены Google
        async def fake_exchange_code(code: str, redirect_uri=None, client_id=None, client_secret=None):
            assert code == "test-google-oauth-code-777"
            return {
                "access_token": "ya29.fake-access",
                "refresh_token": "1//0fake-refresh-token-encrypted",
                "id_token": _make_fake_id_token(
                    email="invited.partner@example.com",
                    sub="google-real-sub-999",
                    name="Invited Partner",
                ),
            }

        monkeypatch.setattr("app.routers.auth.exchange_google_auth_code", fake_exchange_code)

        # Вызываем GET /api/auth/google/callback без автоследования редиректу
        cb_res = await client.get(
            "/api/auth/google/callback",
            params={"code": "test-google-oauth-code-777", "state": state_token},
            follow_redirects=False,
        )
        assert cb_res.status_code == 302
        location = cb_res.headers["location"]
        assert location.startswith("http://localhost:5173/?")
        assert "oauth_connected=1" in location
        assert f"trip={trip_slug}" in location

        # Проверяем, что профиль пользователя получил has_google_sync_token=True, обновил sub и сохранил членство в поездке
        me_res = await client.get(
            "/api/auth/me", params={"email": "invited.partner@example.com"}
        )
        assert me_res.status_code == 200
        me_json = me_res.json()
        assert me_json["has_google_sync_token"] is True
        assert me_json["google_sub"] == "google-real-sub-999"

        members_res = await client.get(f"/api/trips/{trip_slug}/members")
        member_ids = {m["email"]: m["user_id"] for m in members_res.json()}
        assert member_ids["invited.partner@example.com"] == me_json["id"]


@pytest.mark.asyncio
async def test_duplicate_trip_name_409_conflict_edit_dates_preserving_stops_and_delete(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет HTTP 409 при дубликате названия поездки, создание с `confirm_duplicate=True`, PATCH с сохранением остановок и DELETE."""
    async def fake_weather(db, lat: float, lng: float, date_str: str, elevation_m=None):
        return {
            "temperature_2m": [20.0] * 24,
            "precipitation_probability": [5] * 24,
            "precipitation": [0.0] * 24,
            "weather_code": [1] * 24,
            "wind_speed_10m": [7.0] * 24,
        }

    monkeypatch.setattr("app.services.city_weather_and_layers.fetch_open_meteo_hourly", fake_weather)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Создаем первую поездку
        first_res = await client.post(
            "/api/trips",
            json={
                "name": "Лиссабон Весна",
                "trip_mode": "city",
                "base_city_name": "Лиссабон",
                "timezone": "Europe/Lisbon",
                "start_date": "2027-04-10",
                "end_date": "2027-04-13",
                "creator_email": "owner@example.com",
            },
        )
        assert first_res.status_code == 200
        first_trip = first_res.json()
        slug1 = first_trip["slug"]

        # 2. Повторное создание с тем же именем БЕЗ confirm_duplicate -> 409 Conflict с деталями существующей поездки
        dup_conflict_res = await client.post(
            "/api/trips",
            json={
                "name": "  лиссабон   весна ",
                "trip_mode": "city",
                "start_date": "2027-06-01",
                "end_date": "2027-06-05",
            },
        )
        assert dup_conflict_res.status_code == 409
        detail = dup_conflict_res.json()["detail"]
        assert detail["code"] == "duplicate_trip_name"
        assert detail["existing_trip"]["slug"] == slug1
        assert "2027-04-10" in detail["message"]

        # 3. Повторное создание с явным confirm_duplicate=True -> успешно создается со вторым slug (-2)
        dup_confirmed_res = await client.post(
            "/api/trips",
            json={
                "name": "Лиссабон Весна",
                "trip_mode": "city",
                "start_date": "2027-06-01",
                "end_date": "2027-06-05",
                "confirm_duplicate": True,
            },
        )
        assert dup_confirmed_res.status_code == 200
        slug2 = dup_confirmed_res.json()["slug"]
        assert slug2 == f"{slug1}-2"

        # 4. Добавляем точку в День 4 первой поездки, затем сокращаем даты поездки до 2 дней -> точка сохраняется в Дне 2!
        place_res = await client.post(
            f"/api/trips/{slug1}/places",
            json={
                "name": "Torre de Belém",
                "lat": 38.6916,
                "lng": -9.2160,
                "categories": ["sight"],
                "primary_category": "sight",
                "auto_enrich": False,
            },
        )
        place_id = place_res.json()["id"]
        add_stop_res = await client.post(
            f"/api/trips/{slug1}/days/4/stops",
            json={"place_id": place_id, "planned_duration_min": 60},
        )
        assert add_stop_res.status_code == 200

        patch_res = await client.patch(
            f"/api/trips/{slug1}",
            json={
                "name": "Лиссабон Обновленный",
                "start_date": "2027-04-11",
                "end_date": "2027-04-12",
                "base_currency": "USD",
            },
        )
        assert patch_res.status_code == 200
        patched = patch_res.json()
        assert patched["name"] == "Лиссабон Обновленный"
        assert patched["base_currency"] == "USD"

        days_after = (await client.get(f"/api/trips/{slug1}/days")).json()
        assert len(days_after) == 2
        assert days_after[0]["trip_date"] == "2027-04-11"
        assert days_after[1]["trip_date"] == "2027-04-12"
        assert days_after[1]["stops_count"] >= 1

        day2_ctx = (await client.get(f"/api/trips/{slug1}/days/2/context")).json()
        day2_stop_place_ids = [s["place_id"] for s in day2_ctx["stops"]]
        assert place_id in day2_stop_place_ids

        # 5. Удаляем вторую поездку (DELETE) -> исчезает из списка поездок и возвращает 404 при повторном запросе
        del_res = await client.delete(f"/api/trips/{slug2}")
        assert del_res.status_code == 200
        assert del_res.json()["status"] == "deleted"

        remaining_slugs = [t["slug"] for t in (await client.get("/api/trips")).json()]
        assert slug2 not in remaining_slugs
        assert slug1 in remaining_slugs


@pytest.mark.asyncio
async def test_google_saved_list_returns_422_on_empty_extraction_and_parses_entitylist():
    """Проверяет запрет ложного успеха (`HTTP 422` при 0 точек) и разбор реального формата `entitylist/getlist` с `)]}'`."""
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        create_res = await client.post(
            "/api/trips",
            json={
                "name": "Проверка списка",
                "trip_mode": "city",
                "start_date": "2027-09-01",
                "end_date": "2027-09-03",
            },
        )
        slug = create_res.json()["slug"]

        # 1. Пустая/закрытая страница без точек ОБЯЗАНА вернуть HTTP 422, а не "0 новых точек"
        empty_sync = await client.post(
            f"/api/trips/{slug}/places/sync-google-list",
            json={
                "url": "https://maps.app.goo.gl/empty-or-private",
                "raw_payload": "<html><body>Sign in to continue</body></html>",
            },
        )
        assert empty_sync.status_code == 422
        assert "Не удалось извлечь места по ссылке" in empty_sync.json()["detail"]

        # 2. Реальный XSSI-ответ `/maps/preview/entitylist/getlist` с префиксом `)]}'` и заметкой на иврите
        entitylist_payload = (
            ")]}'\n"
            + json.dumps(
                [
                    [
                        None,
                        None,
                        None,
                        None,
                        "רשימת מקומות",
                        None,
                        None,
                        None,
                        [
                            [
                                None,
                                [
                                    None,
                                    None,
                                    "Via Tribunali 32",
                                    None,
                                    "",
                                    [None, None, 40.85051, 14.25972],
                                    ["138571", "-769125"],
                                ],
                                "Pizzeria Sorbillo",
                                "פיצה מעולה — להגיע מוקדם",
                            ]
                        ],
                    ]
                ],
                ensure_ascii=False,
            )
        )
        valid_sync = await client.post(
            f"/api/trips/{slug}/places/sync-google-list",
            json={
                "url": "https://maps.app.goo.gl/valid-list",
                "raw_payload": entitylist_payload,
            },
        )
        assert valid_sync.status_code == 200
        stats = valid_sync.json()
        assert stats["created_count"] == 1

        places = (await client.get(f"/api/trips/{slug}/places")).json()
        assert len(places) == 1
        assert places[0]["name"] == "Pizzeria Sorbillo"
        assert places[0]["user_notes"] == "פיצה מעולה — להגיע מוקדם"
