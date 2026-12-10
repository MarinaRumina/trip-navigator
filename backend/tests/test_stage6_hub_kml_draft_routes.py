"""Тесты Этапа 6: отсутствие насильного создания `slovakia-2026`, импорт KML/KMZ в `city`-поездку,
черновая автогруппировка по дням и жесткая защита квот `Draft Leg Mode` (`0` вызовов Google при перестановках
+ точный расчет по `POST /calculate-exact-route`).
"""

import io
from pathlib import Path
from typing import Any
import zipfile
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE
from app.main import app
from app.services.elevation_walking import _MEMORY_ELEVATION_CACHE
from app.services.weather_service import clear_weather_memory_cache

CITY_SAMPLE_KML = """<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <name>Неаполь избранное</name>
    <Placemark>
      <name>Капелла Сансеверо</name>
      <description>Купить билет заранее онлайн, смотреть Христос под плащаницей</description>
      <Point><coordinates>14.2548,40.8492,0</coordinates></Point>
    </Placemark>
    <Placemark>
      <name>Кафе Gambrinus</name>
      <description>Взять сфольятеллу и кофе ноччола у стойки</description>
      <Point><coordinates>14.2487,40.8369,0</coordinates></Point>
    </Placemark>
  </Document>
</kml>
""".encode("utf-8")


def _build_kmz_bytes(kml_bytes: bytes) -> bytes:
    """Упаковывает KML XML в валидный `.kmz` ZIP-архив (`doc.kml`)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("doc.kml", kml_bytes)
    return buf.getvalue()


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` для каждого теста Этапа 6."""
    _ENGINE_CACHE.clear()
    _MEMORY_ELEVATION_CACHE.clear()
    clear_weather_memory_cache()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    yield tmp_path / "trips"
    _ENGINE_CACHE.clear()


@pytest.mark.asyncio
async def test_no_forced_slovakia_trip_and_city_presets_lookup(monkeypatch: pytest.MonkeyPatch):
    """Проверяет, что при чистом старте или наличии другой поездки `slovakia-2026` не создается насильно."""
    monkeypatch.setenv("DISABLE_LEGACY_DEFAULT_TRIP", "1")

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Пустая папка поездок -> 0 поездок (для открытия Trip Hub)
        empty_resp = await client.get("/api/trips")
        assert empty_resp.status_code == 200
        assert empty_resp.json() == []

        # 2. Автопоиск базового города для Визарда (0 платных вызовов)
        presets_resp = await client.get("/api/trips/city-presets", params={"q": "Неаполь"})
        assert presets_resp.status_code == 200
        presets = presets_resp.json()
        assert len(presets) >= 1
        assert presets[0]["timezone"] == "Europe/Rome"

        # 3. Создаем новую поездку — в списке только она, slovakia-2026 НЕ появляется насильно
        monkeypatch.delenv("DISABLE_LEGACY_DEFAULT_TRIP", raising=False)
        await client.post(
            "/api/trips",
            json={
                "name": "Рим Весна 2027",
                "slug": "rome-spring-2027",
                "trip_mode": "city",
                "start_date": "2027-04-10",
                "end_date": "2027-04-13",
            },
        )
        trips_after = (await client.get("/api/trips")).json()
        slugs = [t["slug"] for t in trips_after]
        assert slugs == ["rome-spring-2027"]
        assert "slovakia-2026" not in slugs


@pytest.mark.asyncio
async def test_kmz_import_into_city_trip_options_pool_and_local_auto_grouping(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет импорт `.kmz` в пул опций `city`-поездки с `user_notes` и локальную автогруппировку по дням (0 API)."""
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
        await client.post(
            "/api/trips",
            json={
                "name": "Неаполь KMZ 2027",
                "slug": "naples-kmz-2027",
                "trip_mode": "city",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2027-04-12",  # Понедельник ('mon')
                "end_date": "2027-04-13",    # Вторник ('tue')
            },
        )

        kmz_payload = _build_kmz_bytes(CITY_SAMPLE_KML)
        imp_resp = await client.post(
            "/api/trips/naples-kmz-2027/import-kml",
            files={"file": ("naples.kmz", kmz_payload, "application/vnd.google-earth.kmz")},
            data={"updated_by": "Марина"},
        )
        assert imp_resp.status_code == 200
        assert imp_resp.json()["created"] == 2

        places = (await client.get("/api/trips/naples-kmz-2027/places")).json()
        assert len(places) == 2
        by_name = {p["name"]: p for p in places}
        cap = by_name["Капелла Сансеверо"]
        assert cap["day_number"] == 0
        assert cap["is_active_in_route"] is False
        assert cap["source"] == "kml_import"
        assert "Христос под плащаницей" in (cap["user_notes"] or "")
        assert any(c["category"] == "sight" for c in cap["categories"])

        # Делаем понедельник выходным днем для Капеллы и добавляем вторую достопримечательность на запад
        await client.patch(
            f"/api/trips/naples-kmz-2027/places/{cap['id']}",
            json={"logistics": {"closed_weekdays": ["mon"]}},
        )
        await client.post(
            "/api/trips/naples-kmz-2027/places",
            json={
                "name": "Замок Сант-Эльмо",
                "lat": 40.8435,
                "lng": 14.2385,
                "categories": ["viewpoint"],
                "auto_enrich": False,
            },
        )

        # Запускаем черновую автогруппировку по дням (Понедельник = День 1, Вторник = День 2)
        auto_resp = await client.post("/api/trips/naples-kmz-2027/days/auto-group-draft")
        assert auto_resp.status_code == 200
        assert auto_resp.json()["assigned_count"] == 2

        # Капелла закрыта в понедельник ('mon'), поэтому автогруппировка обязана поставить её на День 2 ('tue')!
        d2_ctx = (await client.get("/api/trips/naples-kmz-2027/days/2/context")).json()
        d2_place_ids = [s["place_id"] for s in d2_ctx["stops"]]
        assert cap["id"] in d2_place_ids


@pytest.mark.asyncio
async def test_draft_leg_mode_zero_google_calls_on_mutations_and_exact_route_on_demand(
    monkeypatch: pytest.MonkeyPatch,
):
    """Гарантирует 0 запросов к `routes.googleapis.com` при серии `POST /stops`, `PUT /stops/reorder`
    и `move-to-day`, и точный расчет только по `POST /calculate-exact-route`.
    """
    monkeypatch.setenv("GOOGLE_MAPS_SERVER_API_KEY", "test-server-key-stage6")
    monkeypatch.setenv("GOOGLE_ROUTES_DAILY_LIMIT", "50")

    async def fake_weather(db, lat: float, lng: float, date_str: str, elevation_m=None):
        return {
            "temperature_2m": [22.0] * 24,
            "precipitation_probability": [0] * 24,
            "precipitation": [0.0] * 24,
            "weather_code": [1] * 24,
            "wind_speed_10m": [5.0] * 24,
        }

    monkeypatch.setattr("app.services.city_weather_and_layers.fetch_open_meteo_hourly", fake_weather)

    google_routes_calls: list[dict[str, Any]] = []
    google_elevation_calls: list[str] = []
    orig_post = httpx.AsyncClient.post
    orig_get = httpx.AsyncClient.get

    class FakeRoutesHttpResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "routes": [
                    {
                        "duration": "660s",
                        "distanceMeters": 920,
                        "polyline": {"encodedPolyline": "exact_google_poly_v2"},
                    }
                ]
            }

    class FakeElevHttpResp:
        status_code = 200

        def __init__(self, count: int) -> None:
            self.count = count

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {"results": [{"elevation": 25.0 + i * 10.0} for i in range(self.count)]}

    async def spy_post(self, url: str, headers=None, json=None, **kwargs):
        if "routes.googleapis.com" in str(url):
            google_routes_calls.append(dict(json or {}))
            return FakeRoutesHttpResp()
        return await orig_post(self, url, headers=headers, json=json, **kwargs)

    async def spy_get(self, url: str, params=None, **kwargs):
        if "maps.googleapis.com/maps/api/elevation" in str(url):
            locs = str((params or {}).get("locations") or "")
            google_elevation_calls.append(locs)
            pts_cnt = len(locs.split("|")) if locs else 1
            return FakeElevHttpResp(pts_cnt)
        return await orig_get(self, url, params=params, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", spy_post)
    monkeypatch.setattr(httpx.AsyncClient, "get", spy_get)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/trips",
            json={
                "name": "Неаполь Защита Квот",
                "slug": "naples-draft-quota",
                "trip_mode": "city",
                "start_date": "2027-05-01",
                "end_date": "2027-05-02",
            },
        )

        created_places = []
        for idx, (title, lat, lng) in enumerate(
            [
                ("Пьяцца Плебишито", 40.8358, 14.2486),
                ("Замок Кастель-Нуово", 40.8385, 14.2528),
                ("Собор Святого Януария", 40.8525, 14.2595),
            ]
        ):
            p = (
                await client.post(
                    "/api/trips/naples-draft-quota/places",
                    json={"name": title, "lat": lat, "lng": lng, "categories": ["sight"], "auto_enrich": False},
                )
            ).json()
            created_places.append(p)

        # 1. Серия черновых мутаций: добавление 3 точек + Drag-and-Drop reorder + move-to-day + возврат
        for p in created_places:
            add_r = await client.post(
                "/api/trips/naples-draft-quota/days/1/stops",
                json={"place_id": p["id"], "planned_duration_min": 60},
            )
            assert add_r.status_code == 200

        ctx_draft = (await client.get("/api/trips/naples-draft-quota/days/1/context")).json()
        stop_ids = [s["id"] for s in ctx_draft["stops"]]
        assert len(stop_ids) == 3
        assert ctx_draft["draft_legs_count"] == 2
        assert all(lg["estimation_source"] == "draft_haversine" for lg in ctx_draft["legs"])

        # Меняем порядок точек несколько раз (Drag-and-Drop)
        reord_1 = await client.put(
            "/api/trips/naples-draft-quota/days/1/stops/reorder",
            json={"stop_ids": [stop_ids[2], stop_ids[0], stop_ids[1]]},
        )
        assert reord_1.status_code == 200
        reord_2 = await client.put(
            "/api/trips/naples-draft-quota/days/1/stops/reorder",
            json={"stop_ids": [stop_ids[0], stop_ids[1], stop_ids[2]]},
        )
        assert reord_2.status_code == 200

        # Переносим третью точку в День 2
        move_r = await client.post(
            f"/api/trips/naples-draft-quota/days/1/stops/{stop_ids[2]}/move-to-day",
            json={"target_day_number": 2},
        )
        assert move_r.status_code == 200
        assert len(move_r.json()["stops"]) == 2

        # ЖЕСТКАЯ ПРОВЕРКА: за всю серию планирования сделано СТРОГО 0 вызовов к Google Routes и Elevation!
        assert len(google_routes_calls) == 0
        assert len(google_elevation_calls) == 0

        # 2. Явное нажатие кнопки «Рассчитать точный маршрут дня» -> ровно 1 сегмент в Дне 1 идет в Google Routes!
        exact_r = await client.post("/api/trips/naples-draft-quota/days/1/calculate-exact-route")
        assert exact_r.status_code == 200
        exact_ctx = exact_r.json()
        assert len(google_routes_calls) == 1
        assert exact_ctx["draft_legs_count"] == 0
        assert exact_ctx["legs"][0]["estimation_source"] == "google_routes"
        assert exact_ctx["legs"][0]["encoded_polyline"] == "exact_google_poly_v2"

        # 3. Повторный GET /context в черновом режиме бесплатно берет уже закэшированный точный полилайн (0 новых вызовов!)
        cached_ctx = (await client.get("/api/trips/naples-draft-quota/days/1/context")).json()
        assert cached_ctx["draft_legs_count"] == 0
        assert cached_ctx["legs"][0]["estimation_source"] == "google_routes"
        assert len(google_routes_calls) == 1


@pytest.mark.asyncio
async def test_create_cyrillic_naples_trip_with_owner_duplicate_and_pending_member_oauth_link(
    monkeypatch: pytest.MonkeyPatch,
):
    """Регрессионный тест создания поездки 'Неаполь 12-2026' с кириллическим названием, дубликатом email владельца
    и пред-одобрением еще не логинившегося второго участника с последующим входом через Google OAuth.
    """
    monkeypatch.setenv("ALLOWED_EMAILS", "aniramrum@gmail.com")

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Владелец входит через Google
        owner_login = await client.post(
            "/api/auth/google",
            json={
                "email": "aniramrum@gmail.com",
                "name": "Marina",
                "google_sub": "google-owner-aniramrum",
            },
        )
        assert owner_login.status_code == 200
        owner_id = owner_login.json()["id"]

        # 2. Создаем поездку ровно с параметрами из браузерного Визарда
        create_resp = await client.post(
            "/api/trips",
            headers={"X-User-Id": str(owner_id)},
            json={
                "name": "Неаполь 12-2026",
                "trip_mode": "city",
                "map_provider": "google",
                "base_city_name": "Неаполь",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "timezone": "Europe/Rome",
                "base_currency": "EUR",
                "start_date": "2026-12-12",
                "end_date": "2026-12-17",
                "member_emails": ["aniramrum@gmail.com", "dmitry.treyvus@gmail.com"],
            },
        )
        assert create_resp.status_code == 200
        trip_data = create_resp.json()
        assert trip_data["slug"] == "neapol-12-2026"
        assert trip_data["trip_mode"] == "city"

        # Чисто кириллическое название без цифр также транслитерируется без HTTP 500
        pure_cyr_resp = await client.post(
            "/api/trips",
            headers={"X-User-Id": str(owner_id)},
            json={
                "name": "Неаполь",
                "trip_mode": "city",
                "start_date": "2026-12-12",
                "end_date": "2026-12-13",
            },
        )
        assert pure_cyr_resp.status_code == 200
        assert pure_cyr_resp.json()["slug"] == "neapol"

        # 3. Проверяем автогенерацию 6 дней (12..17 декабря) и состав участников поездки
        days = (await client.get("/api/trips/neapol-12-2026/days")).json()
        assert len(days) == 6
        assert days[0]["trip_date"] == "2026-12-12"
        assert days[-1]["trip_date"] == "2026-12-17"

        members_before = (await client.get("/api/trips/neapol-12-2026/members")).json()
        assert len(members_before) == 2
        by_email_before = {m["email"]: m for m in members_before}
        assert by_email_before["aniramrum@gmail.com"]["role"] == "owner"
        assert by_email_before["dmitry.treyvus@gmail.com"]["role"] == "editor"
        pending_dmitry_user_id = by_email_before["dmitry.treyvus@gmail.com"]["user_id"]

        # 4. Второй участник впервые заходит через Google OAuth -> привязывается к существующему user_id и trip_members
        dmitry_login = await client.post(
            "/api/auth/google",
            json={
                "email": "Dmitry.Treyvus@gmail.com",
                "name": "Dmitry Treyvus",
                "google_sub": "google-real-sub-dmitry-777",
                "picture_url": "https://lh3.googleusercontent.com/a/dmitry",
            },
        )
        assert dmitry_login.status_code == 200
        dmitry_acc = dmitry_login.json()
        assert dmitry_acc["id"] == pending_dmitry_user_id
        assert dmitry_acc["google_sub"] == "google-real-sub-dmitry-777"
        assert dmitry_acc["name"] == "Dmitry Treyvus"

        members_after = (await client.get("/api/trips/neapol-12-2026/members")).json()
        by_email_after = {m["email"]: m for m in members_after}
        assert by_email_after["dmitry.treyvus@gmail.com"]["user_id"] == pending_dmitry_user_id
        assert by_email_after["dmitry.treyvus@gmail.com"]["name"] == "Dmitry Treyvus"
        assert by_email_after["dmitry.treyvus@gmail.com"]["role"] == "editor"

