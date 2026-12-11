"""Тесты Этапа 10: время фиксированных слотов (`17:30 – 18:15`), отсутствие спама дедлайнов, автоякоря отелей, дублирование точки и мягкое удаление `is_deleted`."""

from pathlib import Path
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE
from app.main import app


@pytest.fixture(autouse=True)
def isolated_stage10_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолированная директория поездок и `users.db` без платных сетевых запросов к Google / Open-Meteo."""
    data_dir = tmp_path / "trips"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("DISABLE_LEGACY_DEFAULT_TRIP", "1")
    monkeypatch.delenv("GOOGLE_MAPS_SERVER_API_KEY", raising=False)

    async def fake_sunny_weather(db, lat: float, lng: float, date_str: str, elevation_m=None):
        _ = (db, lat, lng, date_str, elevation_m)
        return {
            "temperature_2m": [16.0] * 24,
            "precipitation_probability": [5] * 24,
            "precipitation": [0.0] * 24,
            "weather_code": [1] * 24,
            "wind_speed_10m": [8.0] * 24,
        }

    monkeypatch.setattr(
        "app.services.city_weather_and_layers.fetch_open_meteo_hourly",
        fake_sunny_weather,
    )
    _ENGINE_CACHE.clear()
    yield data_dir
    for eng in list(_ENGINE_CACHE.values()):
        eng.dispose()
    _ENGINE_CACHE.clear()


@pytest.mark.asyncio
async def test_slotted_stop_displays_slot_interval_zero_null_ranges_and_single_predecessor_deadline_hint():
    """Проверяет:
    1) точка с `fixed_time_slot = '17:30'` и `planned_duration_min = 45` при раннем старте дня `09:30`
       отображает ровно `17:30 – 18:15` (`calculated_eta == '17:30'`, `calculated_etd == '18:15'`), а НЕ `raw_eta – 18:15`;
    2) точки «Без часов» (`planned_duration_min is None`) НЕ получают нулевые интервалы `09:30 – 09:30` / `09:42 – 09:42`
       (`calculated_eta is None`, `calculated_etd is None`);
    3) подсказка выхода `deadline_hint` показывается ТОЛЬКО на одной точке, стоящей непосредственно перед слотом `17:30`
       (а не на всех предыдущих карточках дня подряд!), а красный конфликт `missed_last_entry` возникает при реальном опоздании `raw_eta > 17:30`.
    """
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_trip = await client.post(
            "/api/trips",
            json={
                "name": "Slot Timing Test",
                "trip_mode": "city",
                "base_lat": 40.8450,
                "base_lng": 14.2520,
                "start_date": "2027-05-10",
                "end_date": "2027-05-11",
            },
        )
        slug = r_trip.json()["slug"]

        p1 = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "Morning Walk Square", "lat": 40.8450, "lng": 14.2520, "categories": ["sight"], "auto_enrich": False},
            )
        ).json()
        p2 = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "Old Arcade", "lat": 40.8470, "lng": 14.2540, "categories": ["sight"], "auto_enrich": False},
            )
        ).json()
        p3_slot = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "Chapel Museum", "lat": 40.8492, "lng": 14.2548, "categories": ["sight"], "auto_enrich": False},
            )
        ).json()

        # Включаем явное время старта дня 09:30
        await client.patch(f"/api/trips/{slug}/days/1", json={"day_start_time": "09:30"})
        await client.post(f"/api/trips/{slug}/days/1/stops", json={"place_id": p1["id"]})
        await client.post(f"/api/trips/{slug}/days/1/stops", json={"place_id": p2["id"]})
        ctx = (
            await client.post(
                f"/api/trips/{slug}/days/1/stops",
                json={
                    "place_id": p3_slot["id"],
                    "fixed_time_slot": "17:30",
                    "planned_duration_min": 45,
                },
            )
        ).json()

        stops = ctx["stops"]
        assert len(stops) == 3

        # Точки #1 и #2 стоят в режиме «Без часов» (planned_duration_min is None) -> никаких нулевых 09:30 – 09:30!
        assert stops[0]["planned_duration_min"] is None
        assert stops[0]["calculated_eta"] is None
        assert stops[0]["calculated_etd"] is None
        assert stops[1]["planned_duration_min"] is None
        assert stops[1]["calculated_eta"] is None
        assert stops[1]["calculated_etd"] is None

        # Точка #3 со слотом 17:30 и визитом 45 мин показывает строго 17:30 – 18:15 (НЕ 09:42 – 18:15!)
        assert stops[2]["calculated_eta"] == "17:30"
        assert stops[2]["calculated_etd"] == "18:15"
        assert stops[2]["validation_warnings"] == []

        # Подсказка выхода показана ТОЛЬКО на точке #2 (непосредственно перед слотом #3), на точке #1 спама нет!
        assert stops[0]["deadline_hint"] is None
        assert stops[1]["deadline_hint"] is not None
        assert "Chapel Museum" in stops[1]["deadline_hint"]
        assert "17:30" in stops[1]["deadline_hint"]

        # При реальном опоздании (старт в 16:30 + 90 мин на точке #2 -> выход в 18:00 > 17:30) появляется красный конфликт
        await client.patch(f"/api/trips/{slug}/days/1", json={"day_start_time": "16:30"})
        late_ctx = (
            await client.patch(
                f"/api/trips/{slug}/days/1/stops/{stops[1]['id']}",
                json={"planned_duration_min": 90},
            )
        ).json()
        late_slot_stop = late_ctx["stops"][2]
        assert late_slot_stop["calculated_eta"] == "17:30"
        assert late_slot_stop["calculated_etd"] == "18:15"
        assert any(w["code"] == "missed_last_entry" for w in late_slot_stop["validation_warnings"])


@pytest.mark.asyncio
async def test_auto_accommodation_anchors_insert_before_end_anchor_and_duplicate_stop():
    """Проверяет:
    1) автоподстановку утреннего (`anchor_start`) и вечернего (`anchor_end`) жилья первым и последним пунктом дня
       (включая день смены отеля `Hotel A -> ... -> Hotel B` и отсутствие вечернего отеля в финальный день вылета);
    2) вставку новых точек строго ПЕРЕД вечерним отелем (`anchor_end`);
    3) уважение ручного удаления якоря и его восстановление при `Очистить день`;
    4) дублирование остановки (`POST /stops/{id}/duplicate`) сразу ниже текущей (`order_index + 1`) и в конец дня.
    """
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_trip = await client.post(
            "/api/trips",
            json={
                "name": "Hotel Anchors & Duplicate",
                "trip_mode": "city",
                "base_lat": 41.9028,
                "base_lng": 12.4964,
                "start_date": "2027-07-01",
                "end_date": "2027-07-03",
            },
        )
        slug = r_trip.json()["slug"]

        # Отель 1 (ночь 01..02 июля), Отель 2 (ночь 02..03 июля) и обратный рейс утром 03 июля
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Harbor Flat One",
                "lat": 41.9000,
                "lng": 12.4900,
                "start_datetime": "2027-07-01T15:00",
                "end_datetime": "2027-07-02T11:00",
            },
        )
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Airport Loft Two",
                "lat": 41.9150,
                "lng": 12.5100,
                "start_datetime": "2027-07-02T15:00",
                "end_datetime": "2027-07-03T10:00",
            },
        )
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "flight",
                "status": "confirmed",
                "title": "Flight AZ 770",
                "start_datetime": "2027-07-03T12:30",
            },
        )

        # День 1 (01.07): Harbor Flat One утром и вечером
        d1 = (await client.get(f"/api/trips/{slug}/days/1/context")).json()
        assert [s["stop_role"] for s in d1["stops"]] == ["anchor_start", "anchor_end"]
        assert "Harbor Flat One" in d1["stops"][0]["title"]
        assert "Harbor Flat One" in d1["stops"][-1]["title"]

        # День 2 (02.07 — день переезда): утром Harbor Flat One, вечером Airport Loft Two!
        d2 = (await client.get(f"/api/trips/{slug}/days/2/context")).json()
        assert [s["stop_role"] for s in d2["stops"]] == ["anchor_start", "anchor_end"]
        assert "Harbor Flat One" in d2["stops"][0]["title"]
        assert "Airport Loft Two" in d2["stops"][-1]["title"]

        # День 3 (03.07 — день вылета домой): утром Airport Loft Two (anchor_start), вечерней ночевки НЕТ, а финальным anchor_end стоит Аэропорт вылета (Flight AZ 770)!
        d3 = (await client.get(f"/api/trips/{slug}/days/3/context")).json()
        assert [s["stop_role"] for s in d3["stops"]] == ["anchor_start", "anchor_end"]
        assert "Airport Loft Two" in d3["stops"][0]["title"]
        assert "AZ 770" in d3["stops"][-1]["title"]
        assert "Airport Loft Two" not in d3["stops"][-1]["title"]

        # Добавляем Станцию и Музей в День 1 -> оба автоматически встают ПЕРЕД вечерним отелем anchor_end!
        station = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "Central Train Station", "lat": 41.9010, "lng": 12.5010, "categories": ["transport"], "auto_enrich": False},
            )
        ).json()
        museum = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "Ancient Forum", "lat": 41.8925, "lng": 12.4853, "categories": ["sight"], "auto_enrich": False},
            )
        ).json()

        await client.post(f"/api/trips/{slug}/days/1/stops", json={"place_id": station["id"]})
        d1_after_add = (
            await client.post(f"/api/trips/{slug}/days/1/stops", json={"place_id": museum["id"]})
        ).json()
        assert [s["title"] for s in d1_after_add["stops"]] == [
            "Harbor Flat One",
            "Central Train Station",
            "Ancient Forum",
            "Harbor Flat One",
        ]
        assert d1_after_add["stops"][-1]["stop_role"] == "anchor_end"

        # Дублирование точки Станции:
        # 1) position='after' -> сразу ниже (order_index + 1);
        # 2) position='end' -> в конец дня строго перед вечерним отелем!
        station_stop_id = d1_after_add["stops"][1]["id"]
        d1_dup_after = (
            await client.post(
                f"/api/trips/{slug}/days/1/stops/{station_stop_id}/duplicate?position=after"
            )
        ).json()
        assert [s["title"] for s in d1_dup_after["stops"]] == [
            "Harbor Flat One",
            "Central Train Station",
            "Central Train Station",
            "Ancient Forum",
            "Harbor Flat One",
        ]

        d1_dup_end = (
            await client.post(
                f"/api/trips/{slug}/days/1/stops/{station_stop_id}/duplicate?position=end"
            )
        ).json()
        assert [s["title"] for s in d1_dup_end["stops"]] == [
            "Harbor Flat One",
            "Central Train Station",
            "Central Train Station",
            "Ancient Forum",
            "Central Train Station",
            "Harbor Flat One",
        ]

        # Ручное удаление вечернего якоря не навязывает его обратно при следующем GET, но Очистить день восстанавливает якоря!
        end_anchor_id = d1_dup_end["stops"][-1]["id"]
        d1_removed_end = (
            await client.delete(f"/api/trips/{slug}/days/1/stops/{end_anchor_id}")
        ).json()
        assert all(s["stop_role"] != "anchor_end" for s in d1_removed_end["stops"])

        cleared = (await client.delete(f"/api/trips/{slug}/days/1/stops")).json()["context"]
        assert [s["stop_role"] for s in cleared["stops"]] == ["anchor_start", "anchor_end"]


@pytest.mark.asyncio
async def test_soft_delete_place_prevents_google_list_resurrection_and_supports_restore():
    """Проверяет мягкое удаление `is_deleted = True`:
    - точка исчезает из `GET /places`, слоев карты, пула опций, автогруппировки и удаляется из `day_stops`;
    - повторный `POST /places/sync-google-list` с тем же списком НЕ воскрешает удаленную точку (`skipped_deleted_count == 1`, `created_count == 0`);
    - восстановление (`is_deleted = False`) возвращает точку обратно в пул опций.
    """
    raw_google_list = """
    {
      "items": [
        {
          "name": "Wanted Botanical Garden",
          "lat": 40.8615,
          "lng": 14.2630,
          "google_place_id": "ChIJ_GARDEN_KEEP"
        },
        {
          "name": "Unwanted Tourist Trap Cafe",
          "lat": 40.8401,
          "lng": 14.2512,
          "google_place_id": "ChIJ_TRAP_DELETE"
        }
      ]
    }
    """
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_trip = await client.post(
            "/api/trips",
            json={
                "name": "Soft Delete Protection",
                "trip_mode": "city",
                "base_lat": 40.85,
                "base_lng": 14.25,
                "start_date": "2027-08-10",
                "end_date": "2027-08-11",
            },
        )
        slug = r_trip.json()["slug"]

        sync1 = await client.post(
            f"/api/trips/{slug}/places/sync-google-list",
            json={
                "url": "https://maps.app.goo.gl/mockList1",
                "raw_payload": raw_google_list,
            },
        )
        assert sync1.status_code == 200
        assert sync1.json()["created_count"] == 2

        places1 = (await client.get(f"/api/trips/{slug}/places")).json()
        trap = next(p for p in places1 if p["name"] == "Unwanted Tourist Trap Cafe")

        # Добавим точку в День 1, а затем мягко удалим её из поездки
        await client.post(f"/api/trips/{slug}/days/1/stops", json={"place_id": trap["id"]})
        del_res = await client.patch(
            f"/api/trips/{slug}/places/{trap['id']}",
            json={"is_deleted": True},
        )
        assert del_res.status_code == 200
        assert del_res.json()["is_deleted"] is True

        # Точка исчезла из списка мест, слоев карты и маршрута Дня 1
        active_places = (await client.get(f"/api/trips/{slug}/places")).json()
        assert all(p["id"] != trap["id"] for p in active_places)

        day1_ctx = (await client.get(f"/api/trips/{slug}/days/1/context")).json()
        assert all(s["place_id"] != trap["id"] for s in day1_ctx["stops"])
        assert all(p["id"] != trap["id"] for p in day1_ctx["active_options"])

        # Повторная синхронизация того же списка Google Maps НЕ возвращает удаленную точку!
        sync2 = await client.post(
            f"/api/trips/{slug}/places/sync-google-list",
            json={
                "url": "https://maps.app.goo.gl/mockList1",
                "raw_payload": raw_google_list,
            },
        )
        assert sync2.status_code == 200
        assert sync2.json()["created_count"] == 0
        assert sync2.json()["skipped_deleted_count"] == 1

        # Список с include_deleted=true возвращает удаленную точку, и её можно восстановить
        with_deleted = (
            await client.get(f"/api/trips/{slug}/places?include_deleted=true")
        ).json()
        deleted_only = [p for p in with_deleted if p["is_deleted"]]
        assert len(deleted_only) == 1
        assert deleted_only[0]["id"] == trap["id"]

        await client.patch(
            f"/api/trips/{slug}/places/{trap['id']}",
            json={"is_deleted": False},
        )
        restored_list = (await client.get(f"/api/trips/{slug}/places")).json()
        assert any(p["id"] == trap["id"] for p in restored_list)
