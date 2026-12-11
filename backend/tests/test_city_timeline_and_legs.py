"""Тесты попарных переходов `route_legs`, каскадного таймлайна, 5 конфликтов, `suggested_fixes`, слоев Дня N и `nearby-now`."""

from pathlib import Path
from typing import Any
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.main import app
from app.services.elevation_walking import _MEMORY_ELEVATION_CACHE, save_cached_elevation
from app.services.google_routes_service import (
    ROUTES_BASIC_FIELD_MASK,
    ROUTES_TRANSIT_FIELD_MASK,
    bucket_transit_departure_window,
    build_route_leg_cache_key,
    compute_city_route_leg,
)
from app.services.weather_service import clear_weather_memory_cache


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR`, очищает in-memory кэши высот и погоды и отключает реальные ключи GCP."""
    _ENGINE_CACHE.clear()
    _MEMORY_ELEVATION_CACHE.clear()
    clear_weather_memory_cache()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    monkeypatch.delenv("GOOGLE_MAPS_SERVER_API_KEY", raising=False)
    yield tmp_path / "trips"
    _ENGINE_CACHE.clear()


@pytest.mark.asyncio
async def test_google_routes_modes_time_bucketing_via_pause_steep_climb_and_quota_fallback(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет `walk`/`transit`/`taxi`, бакетирование кэша, паузы `via`, подъем `> 60 м` (`steep_climb`) и фоллбэк `QuotaExceededError`."""
    # 1. Проверка стабильности ключей кэша при сдвиге времени
    k_walk_1 = build_route_leg_cache_key("walk", (40.851812, 14.268119), (40.847201, 14.245804), departure_hhmm="09:30")
    k_walk_2 = build_route_leg_cache_key("walk", (40.851814, 14.268116), (40.847204, 14.245801), departure_hhmm="15:45")
    assert k_walk_1 == k_walk_2  # walk не зависит от сдвига ETA!

    # Сдвиг времени внутри утреннего окна (09:15 -> 10:45) попадает в один бакет weekday:morning
    assert bucket_transit_departure_window("2027-04-12", "09:15") == "weekday:morning"
    assert bucket_transit_departure_window("2027-04-12", "10:45") == "weekday:morning"
    assert bucket_transit_departure_window("2027-04-11", "18:20") == "sunday:evening"

    monkeypatch.setenv("GOOGLE_MAPS_SERVER_API_KEY", "test-routes-key")
    monkeypatch.setenv("GOOGLE_ROUTES_DAILY_LIMIT", "3")

    routes_calls: list[tuple[dict[str, str], dict[str, Any]]] = []
    orig_post = httpx.AsyncClient.post

    class FakeRoutesResp:
        status_code = 200

        def __init__(self, mode: str) -> None:
            self.mode = mode

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            base_route: dict[str, Any] = {
                "duration": "900s" if self.mode == "WALK" else "420s",
                "distanceMeters": 1100,
                "polyline": {"encodedPolyline": "mock_encoded_poly_123"},
            }
            if self.mode == "TRANSIT":
                base_route["legs"] = [
                    {
                        "steps": [
                            {
                                "transitDetails": {
                                    "transitLine": {"nameShort": "L1", "vehicle": {"type": "SUBWAY"}},
                                    "stopDetails": {
                                        "departureStop": {"name": "Toledo"},
                                        "arrivalStop": {"name": "Museo"},
                                    },
                                    "stopCount": 2,
                                }
                            }
                        ]
                    }
                ]
            return {"routes": [base_route]}

    async def fake_routes_post(self, url: str, headers=None, json=None, **kwargs):
        if "routes.googleapis.com" in str(url):
            hdr = dict(headers or {})
            bdy = dict(json or {})
            routes_calls.append((hdr, bdy))
            return FakeRoutesResp(str(bdy.get("travelMode") or "WALK"))
        return await orig_post(self, url, headers=headers, json=json, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_routes_post)

    with create_session_for_trip("routes-unit-trip") as db:
        # Предзаполняем elevation_cache (внизу 20 м, наверху на Вомеро 165 м -> подъем +145 м > 60 м!)
        save_cached_elevation(db, 40.8472, 14.2458, 20.0)
        save_cached_elevation(db, 40.8450, 14.2430, 85.0)
        save_cached_elevation(db, 40.8435, 14.2415, 165.0)

        # Вызов 1 (WALK с via-точкой и паузой 10 мин на смотровой лестнице, точный режим allow_external_routes_api=True)
        walk_leg = await compute_city_route_leg(
            trip_db=db,
            transport_mode="walk",
            origin=(40.8472, 14.2458, None),
            destination=(40.8435, 14.2415, None),
            via_points=[{"lat": 40.8450, "lng": 14.2430, "elevation_m": None, "pause_duration_min": 10}],
            trip_date_str="2027-04-12",
            departure_hhmm="09:30",
            allow_external_routes_api=True,
        )
        assert walk_leg["estimation_source"] == "google_routes"
        assert walk_leg["via_pause_min"] == 10
        assert walk_leg["duration_min"] > walk_leg["travel_duration_min"]
        assert walk_leg["elevation_gain_m"] == 145
        assert any(w["code"] == "steep_climb" for w in walk_leg["leg_warnings"])
        assert routes_calls[0][0]["X-Goog-FieldMask"] == ROUTES_BASIC_FIELD_MASK

        # Вызов 2 (TAXI -> DRIVE со строгим TRAFFIC_UNAWARE)
        taxi_leg = await compute_city_route_leg(
            trip_db=db,
            transport_mode="taxi",
            origin=(40.8472, 14.2458, 20.0),
            destination=(40.8435, 14.2415, 165.0),
            allow_external_routes_api=True,
        )
        assert taxi_leg["estimation_source"] == "google_routes"
        assert routes_calls[1][1]["travelMode"] == "DRIVE"
        assert routes_calls[1][1]["routingPreference"] == "TRAFFIC_UNAWARE"

        # Вызов 3 (TRANSIT в 09:20 -> бакет weekday:morning)
        tr_leg_1 = await compute_city_route_leg(
            trip_db=db,
            transport_mode="transit",
            origin=(40.8472, 14.2458, 20.0),
            destination=(40.8534, 14.2505, 35.0),
            trip_date_str="2027-04-12",
            departure_hhmm="09:20",
            allow_external_routes_api=True,
        )
        assert routes_calls[2][0]["X-Goog-FieldMask"] == ROUTES_TRANSIT_FIELD_MASK
        assert tr_leg_1["transit_details"]["lines"][0]["line"] == "L1"
        assert len(routes_calls) == 3

        # Сдвиг ETA на 10:35 (в том же бакете weekday:morning) -> попадает в кэш даже при allow_external_routes_api=False, 0 сетевых запросов!
        tr_leg_shifted = await compute_city_route_leg(
            trip_db=db,
            transport_mode="transit",
            origin=(40.8472, 14.2458, 20.0),
            destination=(40.8534, 14.2505, 35.0),
            trip_date_str="2027-04-12",
            departure_hhmm="10:35",
            allow_external_routes_api=False,
        )
        assert tr_leg_shifted["duration_min"] == tr_leg_1["duration_min"]
        assert len(routes_calls) == 3

        # Вызов 4 (новые координаты сверх GOOGLE_ROUTES_DAILY_LIMIT=3 при allow_external_routes_api=True) -> мягкий фоллбэк Haversine!
        fallback_leg = await compute_city_route_leg(
            trip_db=db,
            transport_mode="walk",
            origin=(40.8360, 14.2480, 10.0),
            destination=(40.8410, 14.2520, 25.0),
            allow_external_routes_api=True,
        )
        assert fallback_leg["estimation_source"] == "haversine_fallback"
        assert fallback_leg["duration_min"] >= 1
        assert len(routes_calls) == 3  # Заблокировано Quota Guard до похода в сеть!


@pytest.mark.asyncio
async def test_cascade_timeline_siesta_last_entry_last_train_cross_day_visited_and_suggested_fixes(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет день переезда, сиесту, опоздание к `last_entry`, последний поезд, кросс-дневной `visited` и 3 типа `suggested_fixes`."""
    async def fake_sunny_weather(db, lat: float, lng: float, date_str: str, elevation_m=None):
        return {
            "temperature_2m": [21.0] * 24,
            "precipitation_probability": [5] * 24,
            "precipitation": [0.0] * 24,
            "weather_code": [1] * 24,
            "wind_speed_kmh": [8.0] * 24,
            "wind_speed_10m": [8.0] * 24,
        }

    monkeypatch.setattr("app.services.city_weather_and_layers.fetch_open_meteo_hourly", fake_sunny_weather)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/trips",
            json={
                "name": "Неаполь Таймлайн 2027",
                "slug": "naples-timeline",
                "base_city_name": "Napoli",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2027-04-12",  # Понедельник ('mon')
                "end_date": "2027-04-14",    # Среда ('wed')
            },
        )

        # Создаем две подтвержденные квартиры с переездом в День 2 (2027-04-13)
        await client.post(
            "/api/trips/naples-timeline/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Apt 1 Centro",
                "lat": 40.8510,
                "lng": 14.2580,
                "start_datetime": "2027-04-12T15:00",
                "end_datetime": "2027-04-13T10:00",
            },
        )
        await client.post(
            "/api/trips/naples-timeline/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Apt 2 Chiaia",
                "lat": 40.8350,
                "lng": 14.2400,
                "start_datetime": "2027-04-13T14:00",
                "end_datetime": "2027-04-14T11:00",
            },
        )

        days_list = (await client.get("/api/trips/naples-timeline/days")).json()
        assert days_list[1]["trip_date"] == "2027-04-13"
        assert days_list[1]["is_accommodation_change_day"] is True  # День смены апартаментов!

        # Точка A (открыта допоздна 09:00–21:00), Точка B (Музей с ранним закрытием 17:00 и last_entry_offset_min=60 -> last_entry 16:00!),
        # Точка C (Ресторан с сиестой 12:00–14:00 и 19:00–23:00), Опция D (открыта весь день рядом с B для replace_with_option)
        pl_a = (
            await client.post(
                "/api/trips/naples-timeline/places",
                json={
                    "name": "Набережная Караччоло (открыта до 21:00)",
                    "lat": 40.8325,
                    "lng": 14.2360,
                    "categories": ["viewpoint"],
                    "planned_duration_min": 90,
                    "logistics": {"weekly_hours": {"mon": [{"open_time": "09:00", "close_time": "21:00"}]}},
                    "auto_enrich": False,
                },
            )
        ).json()

        pl_b = (
            await client.post(
                "/api/trips/naples-timeline/places",
                json={
                    "name": "Королевский музей (последний вход 16:00)",
                    "lat": 40.8534,
                    "lng": 14.2505,
                    "categories": ["sight"],
                    "planned_duration_min": 60,
                    "logistics": {
                        "weekly_hours": {"mon": [{"open_time": "09:00", "close_time": "17:00"}]},
                        "last_entry_offset_min": 60,
                    },
                    "auto_enrich": False,
                },
            )
        ).json()

        pl_option = (
            await client.post(
                "/api/trips/naples-timeline/places",
                json={
                    "name": "Галерея Умберто I (актуальная опция до 22:00)",
                    "lat": 40.8384,
                    "lng": 14.2494,
                    "categories": ["sight"],
                    "environment": "indoor",
                    "planned_duration_min": 60,
                    "logistics": {"weekly_hours": {"mon": [{"open_time": "08:00", "close_time": "22:00"}]}},
                    "auto_enrich": False,
                },
            )
        ).json()

        pl_siesta = (
            await client.post(
                "/api/trips/naples-timeline/places",
                json={
                    "name": "Траттория с сиестой (14:00–19:00 закрыто)",
                    "lat": 40.8540,
                    "lng": 14.2515,
                    "categories": ["food_meal"],
                    "planned_duration_min": 60,
                    "logistics": {
                        "weekly_hours": {
                            "mon": [
                                {"open_time": "12:00", "close_time": "14:00"},
                                {"open_time": "19:00", "close_time": "23:00"},
                            ]
                        }
                    },
                    "auto_enrich": False,
                },
            )
        ).json()

        # Настраиваем старт Дня 1 на 13:13:
        # Apt 1 (13:13) -> пешком 62 мин -> Набережная (14:15 -> 15:45, 90 мин) -> пешком 58 мин -> Музей (прибытие 16:43 > last_entry 16:00, на такси 12 мин -> 15:57 <= 16:00!)
        await client.patch("/api/trips/naples-timeline/days/1", json={"day_start_time": "13:13"})
        await client.post(
            "/api/trips/naples-timeline/days/1/stops",
            json={"place_id": pl_a["id"], "planned_duration_min": 90},
        )
        tl_resp = await client.post(
            "/api/trips/naples-timeline/days/1/stops",
            json={"place_id": pl_b["id"], "planned_duration_min": 60},
        )
        assert tl_resp.status_code == 200
        tl = tl_resp.json()
        # С учетом автоматических якорей жилья Дня 1 (Apt 1 старт -> Набережная -> Королевский музей -> Apt 1 ночевка):
        # Набережная — stops[1], Королевский музей — stops[2]
        assert tl["stops"][0]["stop_role"] == "anchor_start"
        assert tl["stops"][-1]["stop_role"] == "anchor_end"
        stop_b = next(s for s in tl["stops"] if s["place_id"] == pl_b["id"])
        warn_codes_b = {w["code"] for w in stop_b["validation_warnings"]}
        assert "missed_last_entry" in warn_codes_b

        # Проверяем все 3 типа точечных решений suggested_fixes у проблемной точки B!
        fix_types_b = {f["fix_type"] for f in stop_b["suggested_fixes"]}
        assert "switch_leg_mode" in fix_types_b   # Смена пешего перехода 45 мин на Такси (~10 мин) успевает к ~15:55 <= 16:00!
        assert "swap_stops" in fix_types_b        # Рокировка с Набережной (которая открыта до 21:00) тоже решает конфликт!
        assert "replace_with_option" in fix_types_b
        assert any(
            f.get("replacement_place_id") == pl_option["id"]
            for f in stop_b["suggested_fixes"]
        )

        # Проверяем ссылку живой навигации Google Maps от текущего GPS смартфона через via-точку
        stop_a_id = next(s["id"] for s in tl["stops"] if s["place_id"] == pl_a["id"])
        leg0_id = next(l["id"] for l in tl["legs"] if l["from_stop_id"] == stop_a_id)
        await client.patch(
            f"/api/trips/naples-timeline/legs/{leg0_id}",
            json={
                "transport_mode": "walk",
                "via_points": [{"place_id": pl_option["id"], "order_index": 0, "pause_duration_min": 5}],
            },
        )
        nav_resp = await client.get(
            f"/api/trips/naples-timeline/legs/{leg0_id}/navigation-link",
            params={"current_lat": 40.8330, "current_lng": 14.2370},
        )
        assert nav_resp.status_code == 200
        nav_url = nav_resp.json()["navigation_url"]
        assert "origin=40.833000%2C14.237000" in nav_url
        assert "waypoints=40.838400%2C14.249400" in nav_url
        assert "travelmode=walking" in nav_url

        # Проверяем конфликт сиесты и выход позже последнего поезда (after_last_transit)
        tl_with_c = (
            await client.post(
                "/api/trips/naples-timeline/days/1/stops",
                json={"place_id": pl_siesta["id"], "planned_duration_min": 60},
            )
        ).json()
        stop_c = next(s for s in tl_with_c["stops"] if s["place_id"] == pl_siesta["id"])
        assert any(w["code"] == "siesta_overlap" for w in stop_c["validation_warnings"])

        leg1_id = next(l["id"] for l in tl_with_c["legs"] if l["to_stop_id"] == stop_c["id"])
        tl_after_train = (
            await client.patch(
                f"/api/trips/naples-timeline/legs/{leg1_id}",
                json={"transport_mode": "transit", "last_departure_time": "16:00"},
            )
        ).json()
        updated_leg1 = next(l for l in tl_after_train["legs"] if l["id"] == leg1_id)
        assert any(
            w["code"] == "after_last_transit"
            for w in updated_leg1["leg_warnings"]
        )

        # Кросс-дневной статус: ставим pl_a также в план Дня 3, а затем отмечаем её посещенной в День 1!
        await client.post(
            "/api/trips/naples-timeline/days/3/stops",
            json={"place_id": pl_a["id"], "planned_duration_min": 60},
        )
        stop_a_day1_id = next(s["id"] for s in tl_after_train["stops"] if s["place_id"] == pl_a["id"])
        await client.patch(
            f"/api/trips/naples-timeline/days/1/stops/{stop_a_day1_id}",
            json={"visit_status": "visited"},
        )

        day3_ctx = (await client.get("/api/trips/naples-timeline/days/3/context")).json()
        stop_a_day3 = next(s for s in day3_ctx["stops"] if s["place_id"] == pl_a["id"])
        day3_warns = stop_a_day3["validation_warnings"]
        assert any(
            w["code"] == "already_visited_other_day" and w["visited_day_number"] == 1
            for w in day3_warns
        )


@pytest.mark.asyncio
async def test_day_context_layers_remote_excursion_weather_nearby_now_and_roadtrip_compat(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет `DayContextMapLayers` (`active_options` vs `muted_places`), погоду выезда `>10 км`, радар `nearby-now` и совместимость с `slovakia-2026`."""
    weather_queries: list[tuple[float, float]] = []

    async def fake_regional_weather(db, lat: float, lng: float, date_str: str, elevation_m=None):
        weather_queries.append((round(lat, 2), round(lng, 2)))
        # На Везувии (> 10 км от центра Неаполя) идет дождь 75%, в самом Неаполе — солнечно 10%
        is_vesuvius = lng > 14.38
        return {
            "temperature_2m": [11.0 if is_vesuvius else 22.0] * 24,
            "precipitation_probability": [75 if is_vesuvius else 10] * 24,
            "precipitation": [2.4 if is_vesuvius else 0.0] * 24,
            "weather_code": [63 if is_vesuvius else 1] * 24,
            "wind_speed_10m": [25.0 if is_vesuvius else 9.0] * 24,
        }

    monkeypatch.setattr("app.services.city_weather_and_layers.fetch_open_meteo_hourly", fake_regional_weather)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/trips",
            json={
                "name": "Неаполь Слои и Везувий",
                "slug": "naples-layers",
                "base_city_name": "Napoli",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2027-04-13",  # Вторник ('tue')
                "end_date": "2027-04-14",
            },
        )

        # 1. Выездная точка > 10 км от базы: Кратер Везувия (40.8224, 14.4289 -> ~14 км от базы, outdoor)
        vesuvius = (
            await client.post(
                "/api/trips/naples-layers/places",
                json={
                    "name": "Кратер Везувия",
                    "lat": 40.8224,
                    "lng": 14.4289,
                    "environment": "outdoor",
                    "categories": ["viewpoint", "sight"],
                    "auto_enrich": False,
                },
            )
        ).json()

        # 2. Закрытый во вторник музей -> должен попасть в muted_places (closed_on_day)
        closed_tue = (
            await client.post(
                "/api/trips/naples-layers/places",
                json={
                    "name": "Музей Каподимонте (выходной вторник)",
                    "lat": 40.8670,
                    "lng": 14.2505,
                    "categories": ["sight"],
                    "logistics": {"closed_weekdays": ["tue"]},
                    "auto_enrich": False,
                },
            )
        ).json()

        # 3. Открытая во вторник крытая опция + мультикатегорийное кафе ["food_snack", "sight"]
        open_opt = (
            await client.post(
                "/api/trips/naples-layers/places",
                json={
                    "name": "Подземный Неаполь (Napoli Sotterranea)",
                    "lat": 40.8512,
                    "lng": 14.2568,
                    "environment": "indoor",
                    "categories": ["sight"],
                    "logistics": {
                        "weekly_hours": {"tue": [{"open_time": "09:00", "close_time": "19:00"}]},
                        "last_entry_offset_min": 30,
                    },
                    "auto_enrich": False,
                },
            )
        ).json()

        siesta_cafe = (
            await client.post(
                "/api/trips/naples-layers/places",
                json={
                    "name": "Кондитерская Scaturchio",
                    "lat": 40.8490,
                    "lng": 14.2545,
                    "categories": ["food_snack", "sight"],
                    "logistics": {
                        "weekly_hours": {
                            "tue": [
                                {"open_time": "08:00", "close_time": "13:30"},
                                {"open_time": "16:30", "close_time": "21:00"},
                            ]
                        }
                    },
                    "auto_enrich": False,
                },
            )
        ).json()

        # Добавляем Везувий в план Дня 1 (вторник 2027-04-13)
        await client.post(
            "/api/trips/naples-layers/days/1/stops",
            json={"place_id": vesuvius["id"], "planned_duration_min": 90},
        )

        ctx = (await client.get("/api/trips/naples-layers/days/1/context")).json()
        assert "sunset_time" in ctx["weather_and_daylight"]
        assert len(ctx["weather_and_daylight"]["hourly_strip"]) == 5

        # Для Везувия (> 10 км от базы) автоматически подтянулся local_weather и сработал rain_on_outdoor + крытая замена!
        v_stop = ctx["stops"][0]
        assert v_stop["local_weather"] is not None
        assert v_stop["local_weather"]["is_remote_excursion"] is True
        assert v_stop["local_weather"]["distance_from_base_km"] > 10.0
        assert any(w["code"] == "rain_on_outdoor" for w in v_stop["validation_warnings"])
        assert any(
            f["fix_type"] == "replace_with_option" and f["replacement_place_id"] == open_opt["id"]
            for f in v_stop["suggested_fixes"]
        )

        # Разделение слоев карты Дня 1:
        active_opt_ids = {p["id"] for p in ctx["active_options"]}
        muted_by_id = {m["place"]["id"]: m["reason_code"] for m in ctx["muted_places"]}
        assert open_opt["id"] in active_opt_ids
        assert siesta_cafe["id"] in active_opt_ids  # Мультикатегорийное кафе имеет категорию sight!
        assert closed_tue["id"] in muted_by_id and muted_by_id[closed_tue["id"]] == "closed_on_day"
        # И одновременно присутствует в категорийном слое food_snack
        assert any(p["id"] == siesta_cafe["id"] for p in ctx["category_layers"]["food_snack"])

        # Радар «Свободный час / Что открыто рядом сейчас» в 14:30 во вторник (во время сиесты кафе Scaturchio!):
        # Scaturchio закрыто на сиесту (13:30–16:30), Каподимонте выходной, Везувий далеко (> 15 мин пешком),
        # а Подземный Неаполь в 3 мин пешком и открыт!
        radar_siesta = (
            await client.get(
                "/api/trips/naples-layers/nearby-now",
                params={
                    "lat": 40.8505,
                    "lng": 14.2555,
                    "at_datetime": "2027-04-13T14:30",
                    "max_walk_min": 15,
                },
            )
        ).json()
        radar_ids_1430 = {item["place"]["id"] for item in radar_siesta["items"]}
        assert open_opt["id"] in radar_ids_1430
        assert siesta_cafe["id"] not in radar_ids_1430  # Скрыто радаром во время сиесты!
        assert closed_tue["id"] not in radar_ids_1430

        # А в 17:30 (после окончания сиесты, но за час до last_entry 18:30 музея) оба места открыты рядом!
        radar_evening = (
            await client.get(
                "/api/trips/naples-layers/nearby-now",
                params={
                    "lat": 40.8505,
                    "lng": 14.2555,
                    "at_datetime": "2027-04-13T17:30",
                    "max_walk_min": 15,
                },
            )
        ).json()
        radar_ids_1730 = {item["place"]["id"] for item in radar_evening["items"]}
        assert open_opt["id"] in radar_ids_1730
        assert siesta_cafe["id"] in radar_ids_1730

        # 4. Отсутствие регрессий на существующем роутере roadtrip (slovakia-2026)
        roadtrip_resp = await client.post(
            "/api/trips/slovakia-2026/calculate-route",
            json={"day_number": 1, "start_time": "09:00"},
        )
        assert roadtrip_resp.status_code == 200
        assert "sunset_time" in roadtrip_resp.json()
