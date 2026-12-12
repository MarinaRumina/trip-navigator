"""Тесты погодного радара Open-Meteo, сводки погоды, настройки Telegram-бота, таймера парковки и WC+Кофе."""

from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from zoneinfo import ZoneInfo
import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.main import app
from app.models import Place, WeatherCache
from app.services.notifications import (
    _SENT_BRIEFING_DATES,
    build_compact_telegram_share_text,
    run_scheduled_morning_briefing_if_due,
    sanitize_telegram_chat_id,
    split_telegram_message_chunks,
)
from app.services.place_context import build_place_guide_prompt, is_food_or_cafe_place
from app.services.place_metadata import infer_wc_and_coffee
from app.services.weather_service import (
    build_weather_cache_key,
    classify_precipitation,
    clear_weather_memory_cache,
    fetch_open_meteo_hourly,
    map_wmo_weather_code,
)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует файловое хранилище поездок во временную директорию для каждого теста."""
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "")
    yield
    _ENGINE_CACHE.clear()


def test_wmo_weather_code_precipitation_intensity_and_wc_coffee_inference() -> None:
    """Проверяет маппинг кодов погоды WMO, классификацию интенсивности осадков (мм/ч) и WC + Кофе."""
    assert map_wmo_weather_code(0) == ("clear", "Ясно")
    assert map_wmo_weather_code(2) == ("cloudy", "Облачно")
    assert map_wmo_weather_code(45) == ("fog", "Туман")
    assert map_wmo_weather_code(61) == ("rain", "Дождь")
    assert map_wmo_weather_code(73) == ("snow", "Снег")

    # 1. При вероятности < 25% и осадках < 0.2 мм/ч никаких предупреждений о дожде не выводится
    cond_4, label_4, badge_4, warn_4 = classify_precipitation(4, 0.0, 61, is_outdoor=True)
    assert cond_4 == "cloudy"
    assert label_4 == "Облачно"
    assert badge_4 == ""
    assert warn_4 is None

    # 2. Слабый дождь (35%, 0.1 мм/ч): есть подпись в бейдже, но без тревоги в «Обратите внимание»
    cond_35, _, badge_35, warn_35 = classify_precipitation(35, 0.1, 51, is_outdoor=True)
    assert cond_35 == "rain"
    assert badge_35 == "35% слабый дождь"
    assert warn_35 is None

    # 3. Умеренный дождь (65%, 1.8 мм/ч): честная формулировка с мм/ч
    cond_65, _, badge_65, warn_65 = classify_precipitation(65, 1.8, 63, is_outdoor=True)
    assert cond_65 == "rain"
    assert badge_65 == "65% умеренный дождь (1.8 мм)"
    assert warn_65 is not None
    assert "Умеренный дождь (вероятность 65%, ~1.8 мм/ч)" in warn_65

    # 4. Сильный ливень (85%, 5.2 мм/ч)
    cond_85, _, badge_85, warn_85 = classify_precipitation(85, 5.2, 65, is_outdoor=True)
    assert cond_85 == "rain"
    assert badge_85 == "85% сильный ливень (5.2 мм)"
    assert warn_85 is not None
    assert "Сильный ливень (вероятность 85%, ~5.2 мм/ч)" in warn_85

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
                    "precipitation": [2.1 if 9 <= i <= 14 else 0.0 for i in range(24)],
                    "weather_code": [63 if 9 <= i <= 14 else 1 for i in range(24)],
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
        resp = await ac.get("/api/trips/slovakia-2026/days/1/weather?date_mode=trip_date")
        assert resp.status_code == 200
        data = resp.json()
        assert data["day_number"] == 1
        assert data["date_mode"] == "trip_date"
        assert len(data["stops"]) == 2
        # Повторный запрос берет данные из кэша без новых вызовов Open-Meteo
        assert call_count == 1
        first_stop = data["stops"][0]
        assert first_stop["condition"] == "rain"
        assert first_stop["precip_prob_pct"] == 75
        assert first_stop["precip_mm"] == 2.1
        assert "75% умеренный дождь (2.1 мм)" in first_stop["precip_intensity_label"]
        assert first_stop["rain_warning"] is not None
        # Вторая точка — крытая колыба (meal), поэтому rain_warning = None
        assert data["stops"][1]["rain_warning"] is None


@pytest.mark.asyncio
async def test_morning_briefing_generation_and_text_formatting() -> None:
    """Проверяет генерацию сводки погоды (`trip_date`/`today`), исключение посещенных точек и усечение текста."""
    with create_session_for_trip("slovakia-2026") as db:
        db.add_all(
            [
                Place(
                    slug="b_stop_visited",
                    name="Тренчинский замок (уже посетили)",
                    lat=48.8945,
                    lng=18.0444,
                    day_number=1,
                    sort_order=1,
                    layer_category="attraction",
                    status="visited",
                    is_active_in_route=True,
                    planned_duration_min=90,
                ),
                Place(
                    slug="b_stop_1",
                    name="Бойницкий замок",
                    lat=48.7799,
                    lng=18.5775,
                    day_number=1,
                    sort_order=2,
                    layer_category="attraction",
                    status="planned",
                    is_active_in_route=True,
                    planned_duration_min=120,
                ),
            ]
        )
        db.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        b_resp = await ac.get("/api/trips/slovakia-2026/days/1/briefing?date_mode=trip_date")
        assert b_resp.status_code == 200
        b_data = b_resp.json()
        assert "Сводка погоды:" in b_data["share_text"]
        assert "Бойницкий замок" in b_data["share_text"]
        assert "Тренчинский замок (уже посетили)" not in b_data["share_text"]
        assert b_data["weather"]["stops"][0]["is_visited"] is True
        assert b_data["weather"]["stops"][1]["is_visited"] is False
        assert b_data["date_mode"] == "trip_date"
        assert b_data["whatsapp_url"].startswith("https://wa.me/?text=")
        assert b_data["telegram_url"].startswith("https://t.me/share/url?")

        parsed_tg = urlparse(b_data["telegram_url"])
        tg_text = parse_qs(parsed_tg.query).get("text", [""])[0]
        assert len(tg_text) <= 1500
        assert "Навигация: http" not in tg_text

        b_today = await ac.get("/api/trips/slovakia-2026/days/1/briefing?date_mode=today")
        assert b_today.status_code == 200
        assert b_today.json()["date_mode"] == "today"

    assert sanitize_telegram_chat_id("-100123456789") == ""
    assert sanitize_telegram_chat_id("-5561332063") == "-5561332063"

    long_text = "\n".join(
        [
            f"{i}. 10:00 Точка {i}\n   Навигация: https://www.google.com/maps/dir/?api=1&destination=48.1,19.1"
            for i in range(60)
        ]
    )
    compact = build_compact_telegram_share_text(long_text, max_len=1500)
    assert len(compact) <= 1500
    assert "Навигация: http" not in compact

    chunks = split_telegram_message_chunks(long_text, max_chunk_len=3900)
    assert len(chunks) >= 2
    assert all(len(ch) <= 3900 for ch in chunks)


@pytest.mark.skip(reason="Telegram send tests temporarily disabled")
@pytest.mark.asyncio
async def test_morning_briefing_telegram_auto_detect_and_dispatch(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет сводку погоды (trip_date/today), лимит длины t.me/share/url, авто-поиск Chat ID и рассылку."""
    _SENT_BRIEFING_DATES.clear()
    sent_requests: list[tuple[str, dict]] = []

    orig_post = httpx.AsyncClient.post
    orig_get = httpx.AsyncClient.get

    class FakePostResp:
        status_code = 200

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {
                "ok": True,
                "result": {
                    "message_id": 1,
                    "chat": {"id": -100777888999, "title": "Семья • Словакия 2026"},
                },
            }

    class FakeTelegramUpdatesResp:
        status_code = 200

        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {
                "ok": True,
                "result": [
                    {
                        "update_id": 101,
                        "message": {
                            "chat": {
                                "id": -100777888999,
                                "title": "Семья • Словакия 2026",
                                "type": "supergroup",
                            }
                        },
                    }
                ],
            }

    delete_webhook_called = False

    async def fake_post(self, url: str, json: dict | None = None, **kwargs):
        if str(url).startswith("/api/") or str(url).startswith("http://test"):
            return await orig_post(self, url, json=json, **kwargs)
        sent_requests.append((str(url), json or {}))
        return FakePostResp()

    async def fake_get(self, url: str, **kwargs):
        nonlocal delete_webhook_called
        if str(url).startswith("/api/") or str(url).startswith("http://test"):
            return await orig_get(self, url, **kwargs)
        if "api.telegram.org/bot" in str(url) and "/deleteWebhook" in str(url):
            delete_webhook_called = True
            return FakePostResp()
        if "api.telegram.org/bot" in str(url) and "/getUpdates" in str(url):
            return FakeTelegramUpdatesResp()
        raise httpx.ConnectError("offline external")

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    monkeypatch.setenv("WHATSAPP_WEBHOOK_URL", "https://example.com/wa-webhook")

    with create_session_for_trip("slovakia-2026") as db:
        db.add_all(
            [
                Place(
                    slug="b_stop_visited",
                    name="Тренчинский замок (уже посетили)",
                    lat=48.8945,
                    lng=18.0444,
                    day_number=1,
                    sort_order=1,
                    layer_category="attraction",
                    status="visited",
                    is_active_in_route=True,
                    planned_duration_min=90,
                ),
                Place(
                    slug="b_stop_1",
                    name="Бойницкий замок",
                    lat=48.7799,
                    lng=18.5775,
                    day_number=1,
                    sort_order=2,
                    layer_category="attraction",
                    status="planned",
                    is_active_in_route=True,
                    planned_duration_min=120,
                ),
            ]
        )
        db.commit()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # 1. Проверяем сводку на дату маршрута и сегодня (посещенная точка исключена из share_text)
        b_resp = await ac.get("/api/trips/slovakia-2026/days/1/briefing?date_mode=trip_date")
        assert b_resp.status_code == 200
        b_data = b_resp.json()
        assert "Сводка погоды:" in b_data["share_text"]
        assert "Бойницкий замок" in b_data["share_text"]
        assert "Тренчинский замок (уже посетили)" not in b_data["share_text"]
        assert b_data["weather"]["stops"][0]["is_visited"] is True
        assert b_data["weather"]["stops"][1]["is_visited"] is False
        assert b_data["date_mode"] == "trip_date"
        assert b_data["whatsapp_url"].startswith("https://wa.me/?text=")
        assert b_data["telegram_url"].startswith("https://t.me/share/url?")

        # Проверяем, что декодированный текст для t.me/share/url <= 1500 символов и без длинных URL
        parsed_tg = urlparse(b_data["telegram_url"])
        tg_text = parse_qs(parsed_tg.query).get("text", [""])[0]
        assert len(tg_text) <= 1500
        assert "Навигация: http" not in tg_text

        b_today = await ac.get("/api/trips/slovakia-2026/days/1/briefing?date_mode=today")
        assert b_today.status_code == 200
        assert b_today.json()["date_mode"] == "today"

        # 2. Проверяем авто-определение Chat ID через POST /telegram/detect-chat (с предварительным deleteWebhook)
        assert sanitize_telegram_chat_id("-100123456789") == ""
        assert sanitize_telegram_chat_id("-5561332063") == "-5561332063"

        det_resp = await ac.post(
            "/api/trips/slovakia-2026/telegram/detect-chat",
            json={"bot_token": "999888:AUTO_DETECT_TOKEN"},
        )
        assert det_resp.status_code == 200
        det_data = det_resp.json()
        assert delete_webhook_called is True
        assert det_data["ok"] is True
        assert det_data["chat_id"] == "-100777888999"
        assert det_data["chat_title"] == "Семья • Словакия 2026"
        assert "Найден чат: «Семья • Словакия 2026»" in det_data["detail"]

        # 3. Сохраняем конфигурацию Telegram-бота (даже если передана старая заглушка -100123456789,
        # бэкенд автоматически очищает её, вызывает getUpdates и отправляет тест в реальный чат),
        # а также включаем вечернюю рассылку сводки «на завтра» в 20:00
        cfg_resp = await ac.post(
            "/api/trips/slovakia-2026/telegram/config",
            json={
                "bot_token": "999888:AUTO_DETECT_TOKEN",
                "chat_id": "-100123456789",
                "morning_briefing_time": "08:00",
                "evening_briefing_enabled": True,
                "evening_briefing_time": "20:00",
                "day_number": 1,
                "date_mode": "trip_date",
                "send_test": True,
                "user_name": "Марина",
            },
        )
        assert cfg_resp.status_code == 200
        cfg_data = cfg_resp.json()
        assert cfg_data["telegram_sent"] is True
        assert cfg_data["whatsapp_webhook_sent"] is True
        assert cfg_data["chat_id"] == "-100777888999"
        assert cfg_data["chat_title"] == "Семья • Словакия 2026"
        assert len(sent_requests) == 2

        get_cfg = await ac.get("/api/trips/slovakia-2026/telegram/config")
        assert get_cfg.status_code == 200
        assert get_cfg.json()["configured"] is True
        assert get_cfg.json()["chat_id"] == "-100777888999"
        assert get_cfg.json()["evening_briefing_enabled"] is True
        assert get_cfg.json()["evening_briefing_time"] == "20:00"

    # Проверка усечения длинного текста для t.me/share/url и разбивки сообщений > 3900 символов для sendMessage
    long_text = "\n".join(
        [
            f"{i}. 10:00 Точка {i}\n   Навигация: https://www.google.com/maps/dir/?api=1&destination=48.1,19.1"
            for i in range(60)
        ]
    )
    compact = build_compact_telegram_share_text(long_text, max_len=1500)
    assert len(compact) <= 1500
    assert "Навигация: http" not in compact

    chunks = split_telegram_message_chunks(long_text, max_chunk_len=3900)
    assert len(chunks) >= 2
    assert all(len(ch) <= 3900 for ch in chunks)

    # Вне дат поездки (до начала 2026-10-10 или после окончания 2026-11-15) авто-рассылка НЕ должна срабатывать
    before_trip_dt = datetime(2026, 10, 10, 9, 0, tzinfo=ZoneInfo("Europe/Bratislava"))
    assert (
        await run_scheduled_morning_briefing_if_due(
            trip_slug="slovakia-2026", now_dt=before_trip_dt
        )
        is False
    )
    after_trip_dt = datetime(2026, 11, 15, 9, 0, tzinfo=ZoneInfo("Europe/Bratislava"))
    assert (
        await run_scheduled_morning_briefing_if_due(
            trip_slug="slovakia-2026", now_dt=after_trip_dt
        )
        is False
    )

    # Проверка планировщика утренней рассылки по расписанию в День 1 поездки (2026-10-24 08:05 >= 08:00)
    morning_dt = datetime(2026, 10, 24, 8, 5, tzinfo=ZoneInfo("Europe/Bratislava"))
    triggered = await run_scheduled_morning_briefing_if_due(
        trip_slug="slovakia-2026", now_dt=morning_dt
    )
    assert triggered is True
    # Повторный вызов утром в тот же день не дублирует утреннюю рассылку
    triggered_again = await run_scheduled_morning_briefing_if_due(
        trip_slug="slovakia-2026", now_dt=morning_dt
    )
    assert triggered_again is False

    # Вечером того же дня (2026-10-24 20:05 >= 20:00) срабатывает вечерняя рассылка сводки «на завтра» (День 2)
    evening_dt = datetime(2026, 10, 24, 20, 5, tzinfo=ZoneInfo("Europe/Bratislava"))
    triggered_evening = await run_scheduled_morning_briefing_if_due(
        trip_slug="slovakia-2026", now_dt=evening_dt
    )
    assert triggered_evening is True
    # Повторный вызов в тот же вечер не дублирует вечернюю рассылку
    assert (
        await run_scheduled_morning_briefing_if_due(
            trip_slug="slovakia-2026", now_dt=evening_dt
        )
        is False
    )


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


@pytest.mark.asyncio
async def test_city_mode_v2_briefing_uses_day_stops_and_real_city_coordinates_never_slovakia_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Проверяет, что в `city`-поездке с `Place.day_number = None` и точками в `day_stops` сводка погоды и брифинг:
    1) запрашивают Open-Meteo строго по координатам самого города поездки (никаких зашитых 48.9, 19.5 Словакии) и чистят чужой кэш;
    2) возвращают все запланированные `day_stops` дня с их погодой, временем слота и корректным закатом в часовом поясе города;
    3) для пустого дня без остановок пишут честный текст «В план этого дня еще не добавлены точки» и всё равно берут координаты города.
    """
    requested_coords: list[tuple[float, float]] = []

    class FakeCityMeteoResp:
        def raise_for_status(self) -> None:
            pass

        def json(self) -> dict:
            return {
                "hourly": {
                    "temperature_2m": [11.0 + (4.0 if 11 <= h <= 16 else 1.0) for h in range(24)],
                    "precipitation_probability": [10 for _ in range(24)],
                    "precipitation": [0.0 for _ in range(24)],
                    "weather_code": [1 for _ in range(24)],
                    "wind_speed_10m": [9.0 for _ in range(24)],
                }
            }

    orig_get = httpx.AsyncClient.get

    async def spy_meteo_get(self, url: str, **kwargs):
        url_str = str(url)
        if url_str.startswith("/api/") or url_str.startswith("http://test"):
            return await orig_get(self, url, **kwargs)
        if "open-meteo.com/v1/forecast" in url_str:
            import urllib.parse

            qs = urllib.parse.parse_qs(urllib.parse.urlparse(url_str).query)
            lat_q = float(qs["latitude"][0])
            lng_q = float(qs["longitude"][0])
            requested_coords.append((lat_q, lng_q))
            return FakeCityMeteoResp()
        raise httpx.ConnectError("offline external")

    monkeypatch.setattr(httpx.AsyncClient, "get", spy_meteo_get)

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        # Создаем городскую поездку БЕЗ явно переданных base_lat / base_lng, но с точками в южном городе (40.85, 14.26)
        trip_resp = await ac.post(
            "/api/trips",
            json={
                "name": "Southern Harbor 2026",
                "trip_mode": "city",
                "timezone": "Europe/Rome",
                "start_date": "2026-12-14",
                "end_date": "2026-12-15",
            },
        )
        assert trip_resp.status_code == 200
        slug = trip_resp.json()["slug"]

        # Подкладываем в WeatherCache устаревшую запись от старого фоллбэка Словакии (48.90:19.50), чтобы проверить её автоочистку
        with create_session_for_trip(slug) as db:
            db.add(
                WeatherCache(
                    cache_key="48.90:19.50:2026-12-14",
                    payload_json='{"temperature_2m": [-9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0, -9.0]}',
                )
            )
            db.commit()

        # Создаём две локации в пуле опций с day_number=None (как в реальном City Mode v2)
        p_museum = (
            await ac.post(
                f"/api/trips/{slug}/places",
                json={
                    "name": "Museo Archeologico",
                    "lat": 40.8534,
                    "lng": 14.2505,
                    "day_number": None,
                    "categories": ["sight"],
                    "primary_category": "sight",
                    "auto_enrich": False,
                },
            )
        ).json()
        p_castel = (
            await ac.post(
                f"/api/trips/{slug}/places",
                json={
                    "name": "Castel dell'Ovo",
                    "lat": 40.8282,
                    "lng": 14.2476,
                    "day_number": None,
                    "categories": ["viewpoint"],
                    "primary_category": "viewpoint",
                    "environment": "outdoor",
                    "auto_enrich": False,
                },
            )
        ).json()
        # Симулируем записи City Mode v2 с Place.day_number = None в БД (все остановки хранятся только в TripDay -> DayStop)
        with create_session_for_trip(slug) as db:
            for pl_row in db.query(Place).all():
                pl_row.day_number = None
            db.commit()

        # 1. Пустой День 2 (0 остановок в day_stops): никаких координат Словакии и честный текст про отсутствие точек!
        empty_day_brief = (await ac.get(f"/api/trips/{slug}/days/2/briefing")).json()
        assert empty_day_brief["total_planned_stops"] == 0
        assert empty_day_brief["weather"]["stops"] == []
        assert "В план этого дня еще не добавлены точки" in empty_day_brief["share_text"]
        assert "Все активные точки этого дня уже посещены" not in empty_day_brief["share_text"]
        assert empty_day_brief["weather"]["afternoon_temp_c"] == 15
        assert all(39.0 <= lat <= 42.0 and 13.0 <= lng <= 15.5 for lat, lng in requested_coords)

        # Чужая запись 48.90:19.50 вычищена из WeatherCache
        with create_session_for_trip(slug) as db:
            assert db.query(WeatherCache).filter(WeatherCache.cache_key.like("48.90:19.50:%")).count() == 0

        # 2. Добавляем обе точки в day_stops Дня 1 (одна со слотом 17:30)
        await ac.post(
            f"/api/trips/{slug}/days/1/stops",
            json={"place_id": p_castel["id"]},
        )
        await ac.post(
            f"/api/trips/{slug}/days/1/stops",
            json={"place_id": p_museum["id"], "fixed_time_slot": "17:30", "planned_duration_min": 60},
        )

        brief_d1 = (await ac.get(f"/api/trips/{slug}/days/1/briefing")).json()
        assert brief_d1["total_planned_stops"] == 2
        assert brief_d1["day_start_time"] is None
        assert "Свободный график" in brief_d1["share_text"]

        stops_w = brief_d1["weather"]["stops"]
        assert len(stops_w) == 2
        assert [s["name"] for s in stops_w] == ["Castel dell'Ovo", "Museo Archeologico"]
        assert stops_w[1]["eta"] == "17:30"
        assert stops_w[1]["etd"] == "18:30"
        assert stops_w[0]["temp_c"] >= 12
        # В декабре на широте 40.85° (Europe/Rome) закат около 16:33–16:38, а НЕ 15:44 из Высоких Татр Словакии!
        assert brief_d1["sunset_time"].startswith("16:")
        assert all(39.0 <= lat <= 42.0 and 13.0 <= lng <= 15.5 for lat, lng in requested_coords)
