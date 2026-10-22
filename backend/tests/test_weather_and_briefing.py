"""Тесты погодного радара Open-Meteo, утренней сводки, рассылки в Telegram/WhatsApp, таймера парковки и WC+Кофе."""

from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.main import app
from app.models import Place, WeatherCache
from app.services.notifications import (
    _SENT_BRIEFING_DATES,
    run_scheduled_morning_briefing_if_due,
)
from app.services.place_context import build_place_guide_prompt, is_food_or_cafe_place
from app.services.place_metadata import infer_wc_and_coffee
from app.services.weather_service import (
    build_weather_cache_key,
    clear_weather_memory_cache,
    fetch_open_meteo_hourly,
    map_wmo_weather_code,
)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует файловое хранилище поездок во временную директорию для каждого теста."""
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    yield
    _ENGINE_CACHE.clear()


def test_wmo_weather_code_mapping_and_wc_coffee_inference() -> None:
    """Проверяет маппинг кодов погоды WMO и автоопределение индикаторов WC + Кофе."""
    assert map_wmo_weather_code(0) == ("clear", "Ясно")
    assert map_wmo_weather_code(2) == ("cloudy", "Облачно")
    assert map_wmo_weather_code(45) == ("fog", "Туман")
    assert map_wmo_weather_code(61) == ("rain", "Дождь")
    assert map_wmo_weather_code(73) == ("snow", "Снег")

    wc1, cof1 = infer_wc_and_coffee("Сыроварня и колыба Salaš Krajinka", "", "snack")
    assert wc1 is True
    assert cof1 is True

    wc2, cof2 = infer_wc_and_coffee("Бойницкий замок", "", "attraction")
    assert wc2 is True
    assert cof2 is False

    wc3, cof3 = infer_wc_and_coffee("АЗС Slovnaft", "", "waypoint")
    assert wc3 is True
    assert cof3 is True


@pytest.mark.asyncio
async def test_weather_service_caching_and_day_weather_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет 30-минутный кэш погоды по округленным координатам и эндпоинт `/days/{day}/weather`."""
    clear_weather_memory_cache()
    call_count = 0

    class FakeResp:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {
                "hourly": {
                    "temperature_2m": [5.0 + (i * 0.5) for i in range(24)],
                    "precipitation_probability": [75 if 9 <= i <= 14 else 10 for i in range(24)],
                    "weather_code": [61 if 9 <= i <= 14 else 1 for i in range(24)],
                    "wind_speed_10m": [14.0 for _ in range(24)],
                }
            }

    orig_get = httpx.AsyncClient.get

    async def fake_get(self, url: str, **kwargs):
        nonlocal call_count
        if str(url).startswith("/api/") or str(url).startswith("http://test"):
            return await orig_get(self, url, **kwargs)
        if "open-meteo.com/v1/forecast" in str(url):
            call_count += 1
            return FakeResp()
        raise httpx.ConnectError("offline osrm")

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    with create_session_for_trip("slovakia-2026") as db:
        p1 = Place(
            slug="w_stop_1",
            name="Штрбске-Плесо (Открытое озеро)",
            lat=49.1223,
            lng=20.0583,
            day_number=1,
            sort_order=1,
            layer_category="attraction",
            is_active_in_route=True,
            planned_duration_min=90,
            elevation_m=1346.0,
        )
        p2 = Place(
            slug="w_stop_2",
            name="Колыба у озера",
            lat=49.1241,
            lng=20.0612,
            day_number=1,
            sort_order=2,
            layer_category="meal",
            is_active_in_route=True,
            planned_duration_min=60,
            has_wc=True,
            has_coffee=True,
        )
        db.add_all([p1, p2])
        db.commit()

        # Обе точки имеют одинаковые округленные координаты (49.12, 20.06) -> должен быть ровно 1 HTTP-вызов
        k1 = build_weather_cache_key(p1.lat, p1.lng, "2026-10-24")
        k2 = build_weather_cache_key(p2.lat, p2.lng, "2026-10-24")
        assert k1 == k2

        h_data = await fetch_open_meteo_hourly(db, p1.lat, p1.lng, "2026-10-24")
        assert len(h_data["temperature_2m"]) == 24
        assert call_count == 1
        assert db.query(WeatherCache).filter(WeatherCache.cache_key == k1).count() == 1

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        resp = await ac.get("/api/trips/slovakia-2026/days/1/weather")
        assert resp.status_code == 200
        data = resp.json()
        assert data["day_number"] == 1
        assert len(data["stops"]) == 2
        # Повторный запрос берет данные из кэша без новых вызовов Open-Meteo
        assert call_count == 1
        first_stop = data["stops"][0]
        assert first_stop["condition"] == "rain"
        assert first_stop["precip_prob_pct"] == 75
        assert first_stop["rain_warning"] is not None
        # Вторая точка — крытая колыба (meal), поэтому rain_warning = None
        assert data["stops"][1]["rain_warning"] is None


@pytest.mark.asyncio
async def test_morning_briefing_and_telegram_whatsapp_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет генерацию утренней сводки, отправку через Telegram Bot API / WhatsApp и планировщик."""
    _SENT_BRIEFING_DATES.clear()
    sent_requests: list[tuple[str, dict]] = []

    orig_post = httpx.AsyncClient.post

    class FakePostResp:
        status_code = 200

        def raise_for_status(self) -> None:
            pass

    async def fake_post(self, url: str, json: dict | None = None, **kwargs):
        if str(url).startswith("/api/") or str(url).startswith("http://test"):
            return await orig_post(self, url, json=json, **kwargs)
        sent_requests.append((str(url), json or {}))
        return FakePostResp()

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:TEST_BOT_TOKEN")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100987654321")
    monkeypatch.setenv("WHATSAPP_WEBHOOK_URL", "https://example.com/wa-webhook")
    monkeypatch.setenv("MORNING_BRIEFING_TIME", "08:00")

    with create_session_for_trip("slovakia-2026") as db:
        db.add(
            Place(
                slug="b_stop_1",
                name="Бойницкий замок",
                lat=48.7799,
                lng=18.5775,
                day_number=1,
                sort_order=1,
                layer_category="attraction",
                is_active_in_route=True,
                planned_duration_min=120,
            )
        )
        db.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        b_resp = await ac.get("/api/trips/slovakia-2026/days/1/briefing")
        assert b_resp.status_code == 200
        b_data = b_resp.json()
        assert "Утренняя сводка:" in b_data["share_text"]
        assert "Бойницкий замок" in b_data["share_text"]
        assert b_data["whatsapp_url"].startswith("https://wa.me/?text=")
        assert b_data["telegram_url"].startswith("https://t.me/share/url?")

        s_resp = await ac.post(
            "/api/trips/slovakia-2026/days/1/send-briefing",
            json={"user_name": "Марина"},
        )
        assert s_resp.status_code == 200
        s_data = s_resp.json()
        assert s_data["telegram_sent"] is True
        assert s_data["whatsapp_webhook_sent"] is True
        assert len(sent_requests) == 2

    # Проверка планировщика утренней рассылки по расписанию (08:05 >= 08:00)
    morning_dt = datetime(2026, 10, 24, 8, 5, tzinfo=ZoneInfo("Europe/Bratislava"))
    triggered = await run_scheduled_morning_briefing_if_due(
        trip_slug="slovakia-2026", now_dt=morning_dt
    )
    assert triggered is True
    # Повторный вызов в тот же день не дублирует рассылку
    triggered_again = await run_scheduled_morning_briefing_if_due(
        trip_slug="slovakia-2026", now_dt=morning_dt
    )
    assert triggered_again is False


@pytest.mark.asyncio
async def test_parking_timer_pitstops_and_gastro_prompt() -> None:
    """Проверяет сохранение таймера парковки, поиск пит-стопов WC+Кофе и промпт гастро-шпаргалки."""
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Сохраняем платную парковку на +60 минут
        park_resp = await ac.post(
            "/api/trips/slovakia-2026/parking",
            json={
                "lat": 48.7799,
                "lng": 18.5775,
                "note": "У замка Бойнице",
                "duration_min": 60,
                "user_name": "Дима",
            },
        )
        assert park_resp.status_code == 200
        park_data = park_resp.json()
        assert park_data["departed_at"] is not None
        assert park_data["planned_duration_min"] == 60

        # 2. Создаем точку кафе с WC + Кофе и точку замка
        p_cafe = await ac.post(
            "/api/trips/slovakia-2026/places",
            json={
                "name": "Сыроварня Salaš Krajinka",
                "lat": 49.0928,
                "lng": 19.2456,
                "day_number": 2,
                "layer_category": "snack",
                "is_active_in_route": True,
            },
        )
        assert p_cafe.status_code == 200
        cafe_json = p_cafe.json()
        assert cafe_json["has_wc"] is True
        assert cafe_json["has_coffee"] is True

        # 3. Запрашиваем пит-стопы WC + Кофе в радиусе 5 км
        pit_resp = await ac.get(
            "/api/trips/slovakia-2026/pitstops?day_number=2&lat=49.0920&lng=19.2450&radius_km=5"
        )
        assert pit_resp.status_code == 200
        pits = pit_resp.json()
        assert any(p["name"] == "Сыроварня Salaš Krajinka" for p in pits)

    # 4. Проверяем, что для гастро-точки промпт гида включает раздел «Что заказать здесь (Шпаргалка по меню)»
    with create_session_for_trip("slovakia-2026") as db:
        cafe_orm = db.query(Place).filter(Place.name == "Сыроварня Salaš Krajinka").first()
        assert cafe_orm is not None
        assert is_food_or_cafe_place(cafe_orm.name, cafe_orm.layer_category) is True
        prompt, _ = await build_place_guide_prompt(db, cafe_orm, "", mode="generate")
        assert "Что заказать здесь (Шпаргалка по меню)" in prompt
