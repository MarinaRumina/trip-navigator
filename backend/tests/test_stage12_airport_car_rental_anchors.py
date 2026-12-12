"""Интеграционные тесты Этапа 12: автоматические якоря Аэропорта/Вокзала (с терминалом) и аренды автомобиля (`car_rental`).

Проверяет:
1. Полную цепочку с арендой автомобиля (`car_rental`) и авиарейсами с терминалами:
   - День 1 (прилет): `#1 Аэропорт (Прилет ... • Терминал 1)` (`anchor_start`) -> `#2 Получение авто` -> `[пользовательские точки]` -> `#last Отель заселения` (`anchor_end`);
   - День 3 (вылет): `#1 Отель выезда` (`anchor_start`) -> `[пользовательские точки]` -> `Возврат авто` -> `#last Аэропорт (Вылет ... • Терминал 2)` (`anchor_end`);
   - Добавление новых точек в финальный день вставляет их строго ПЕРЕД `Возврат авто -> Аэропорт`;
   - Ручное удаление остановки аренды авто или аэропорта уважается (не навязывается обратно при следующем `GET`), а кнопка «Очистить день» восстанавливает цепочку.
2. Сценарий без аренды авто (`car_rental` отсутствует):
   - День 1: `#1 Аэропорт прилета` -> `[прогулка]` -> `#last Отель`;
   - Финальный день: `#1 Отель` -> `[прогулка]` -> `#last Аэропорт вылета`;
   - Флаг `is_accommodation_change_day` равен `False` в дни прилета и вылета (равен `True` только в реальный день смены двух разных отелей).
"""

from pathlib import Path
import httpx
import pytest

from app.database import _ENGINE_CACHE
from app.main import app


@pytest.fixture(autouse=True)
def _isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует тестовые БД поездок во временной директории без сетевых вызовов."""
    data_dir = tmp_path / "trips"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("DISABLE_LEGACY_DEFAULT_TRIP", "1")
    monkeypatch.delenv("GOOGLE_MAPS_SERVER_API_KEY", raising=False)

    async def fake_sunny_weather(db, lat: float, lng: float, date_str: str, elevation_m=None):
        _ = (db, lat, lng, date_str, elevation_m)
        return {
            "temperature_2m": [17.0] * 24,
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
    yield
    _ENGINE_CACHE.clear()


@pytest.mark.asyncio
async def test_airport_terminal_and_car_rental_pickup_dropoff_chain():
    """Проверяет цепочку `Аэропорт (Терминал) -> Получение авто -> Прогулка -> Отель` в День 1 и `Отель -> Прогулка -> Возврат авто -> Аэропорт (Терминал)` в финальный день."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        created_trip = (
            await client.post(
                "/api/trips",
                json={
                    "name": "Coastal Drive & City 2027",
                    "trip_mode": "city",
                    "base_city_name": "Lisbon",
                    "base_lat": 38.7223,
                    "base_lng": -9.1393,
                    "start_date": "2027-05-10",
                    "end_date": "2027-05-12",
                },
            )
        ).json()
        slug = created_trip["slug"]

        # 1. Подтвержденный рейс прилета с Терминалом 1
        r_arr = await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "flight",
                "status": "confirmed",
                "title": "TP 541",
                "address": "Humberto Delgado Airport (LIS)",
                "terminal": "1",
                "lat": 38.7756,
                "lng": -9.1354,
                "start_datetime": "2027-05-10T08:15",
                "end_datetime": "2027-05-10T11:20",
            },
        )
        assert r_arr.status_code == 200

        # 2. Подтвержденный рейс вылета (терминал указан в тексте notes: "Departure Terminal 2")
        r_dep = await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "flight",
                "status": "confirmed",
                "title": "TP 548",
                "address": "Humberto Delgado Airport (LIS)",
                "lat": 38.7756,
                "lng": -9.1354,
                "start_datetime": "2027-05-12T19:40",
                "end_datetime": "2027-05-12T23:10",
                "notes": "Check-in online. Departure Terminal 2, Gate B14",
            },
        )
        assert r_dep.status_code == 200

        # 3. Бронь жилья на все ночи (10.05 .. 12.05)
        r_stay = await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Baixa Boutique Residence",
                "address": "Rua Augusta 110",
                "lat": 38.7115,
                "lng": -9.1368,
                "start_datetime": "2027-05-10T15:00",
                "end_datetime": "2027-05-12T11:00",
            },
        )
        assert r_stay.status_code == 200

        # 4. Бронь аренды автомобиля (получение 10.05 в аэропорту, возврат 12.05 перед вылетом)
        r_car = await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "car_rental",
                "status": "confirmed",
                "title": "Europcar Compact",
                "provider_name": "Europcar",
                "pickup_location": "LIS Airport Desk T1",
                "dropoff_location": "LIS Airport Car Return P2",
                "lat": 38.7748,
                "lng": -9.1345,
                "dropoff_lat": 38.7762,
                "dropoff_lng": -9.1360,
                "start_datetime": "2027-05-10T12:00",
                "end_datetime": "2027-05-12T16:45",
            },
        )
        assert r_car.status_code == 200
        assert r_car.json()["booking"]["booking_type"] == "car_rental"

        # Добавляем дневные точки прогулки в День 1 и в День 3
        belen_tower = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={
                    "name": "Belem Tower",
                    "lat": 38.6916,
                    "lng": -9.2160,
                    "categories": ["sight"],
                    "auto_enrich": False,
                },
            )
        ).json()
        oceanarium = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={
                    "name": "Oceanario",
                    "lat": 38.7635,
                    "lng": -9.0937,
                    "categories": ["sight"],
                    "auto_enrich": False,
                },
            )
        ).json()

        d1 = (
            await client.post(
                f"/api/trips/{slug}/days/1/stops",
                json={"place_id": belen_tower["id"]},
            )
        ).json()

        # День 1 (С арендой авто):
        # 1. Аэропорт (Терминал 1, Прилет TP 541) -> [walk] -> 2. Получение авто: Europcar -> [taxi] ->
        # 3. Baixa Boutique Residence (Заселение) -> [walk] -> 4. Belem Tower -> [walk] -> 5. Baixa Boutique Residence (Ночевка)
        d1_titles = [s["title"] for s in d1["stops"]]
        assert len(d1_titles) == 5
        assert d1["stops"][0]["stop_role"] == "anchor_start"
        assert d1["stops"][0]["booking_type"] == "flight"
        assert "TP 541" in d1_titles[0]
        assert "Терминал 1" in d1_titles[0]
        assert d1_titles[1].startswith("Получение авто: Europcar")
        assert d1["stops"][1]["booking_type"] == "car_rental"
        assert "Baixa Boutique Residence" in d1_titles[2]
        assert d1["stops"][2]["stop_role"] == "checkin_hotel"
        assert d1_titles[3] == "Belem Tower"
        assert d1["stops"][4]["stop_role"] == "anchor_end"
        assert "Baixa Boutique Residence" in d1_titles[4]
        assert d1["day"]["is_accommodation_change_day"] is False

        # Дефолтный транспорт: Получение авто -> Отель заселения ставится как "taxi" (автомобиль)
        d1_leg_modes = [lg["transport_mode"] for lg in d1["legs"]]
        assert d1_leg_modes[1] == "taxi"

        # День 2 (обычный день в городе): Отель -> Отель, никаких аэропортов и прокатов
        d2 = (await client.get(f"/api/trips/{slug}/days/2/context")).json()
        assert len(d2["stops"]) == 2
        assert "Baixa Boutique Residence" in d2["stops"][0]["title"]
        assert "Baixa Boutique Residence" in d2["stops"][1]["title"]

        # День 3 (вылет): добавляем Oceanario -> обязан встать ПЕРЕД Возвратом авто и Аэропортом вылета!
        d3 = (
            await client.post(
                f"/api/trips/{slug}/days/3/stops",
                json={"place_id": oceanarium["id"]},
            )
        ).json()
        d3_titles = [s["title"] for s in d3["stops"]]
        assert len(d3_titles) == 4
        assert d3["stops"][0]["stop_role"] == "anchor_start"
        assert "Baixa Boutique Residence" in d3_titles[0]
        assert d3_titles[1] == "Oceanario"
        assert d3_titles[2].startswith("Возврат авто: Europcar")
        assert d3["stops"][2]["booking_type"] == "car_rental"
        assert d3["stops"][3]["stop_role"] == "anchor_end"
        assert d3["stops"][3]["booking_type"] == "flight"
        assert "TP 548" in d3_titles[3]
        assert "Терминал 2" in d3_titles[3]
        assert d3["day"]["is_accommodation_change_day"] is False
        # Переход Oceanario -> Возврат авто при активной аренде ставится по умолчанию как "taxi"
        assert d3["legs"][1]["transport_mode"] == "taxi"

        # Ручное удаление остановки возврата авто пользователем уважается и не навязывается повторно,
        # а кнопка «Очистить день» восстанавливает полную якорную цепочку
        dropoff_stop_id = d3["stops"][2]["id"]
        d3_after_del = (
            await client.delete(f"/api/trips/{slug}/days/3/stops/{dropoff_stop_id}")
        ).json()
        assert all(not s["title"].startswith("Возврат авто") for s in d3_after_del["stops"])

        d3_cleared = (await client.delete(f"/api/trips/{slug}/days/3/stops")).json()["context"]
        cleared_titles = [s["title"] for s in d3_cleared["stops"]]
        assert len(cleared_titles) == 3
        assert "Baixa Boutique Residence" in cleared_titles[0]
        assert cleared_titles[1].startswith("Возврат авто: Europcar")
        assert "TP 548" in cleared_titles[2]


@pytest.mark.asyncio
async def test_arrival_and_departure_airport_anchors_without_car_rental():
    """Проверяет поездку без аренды авто: День 1 начинается в Аэропорту и заканчивается в Отеле, последний день — из Отеля в Аэропорт."""
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_res = (
            await client.post(
                "/api/trips",
                json={
                    "name": "City Weekend Without Car",
                    "trip_mode": "city",
                    "base_city_name": "Vienna",
                    "base_lat": 48.2082,
                    "base_lng": 16.3738,
                    "start_date": "2027-10-01",
                    "end_date": "2027-10-02",
                },
            )
        ).json()
        slug = trip_res["slug"]

        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "flight",
                "status": "confirmed",
                "title": "OS 714",
                "address": "Vienna",
                "lat": 48.1103,
                "lng": 16.5697,
                "start_datetime": "2027-10-01T09:00",
                "end_datetime": "2027-10-01T11:30",
                "notes": "Arrival Terminal 3",
            },
        )
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "flight",
                "status": "confirmed",
                "title": "OS 719",
                "address": "Vienna",
                "lat": 48.1103,
                "lng": 16.5697,
                "start_datetime": "2027-10-02T20:15",
            },
        )
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Ringstrasse Grand Hotel",
                "lat": 48.2025,
                "lng": 16.3715,
                "start_datetime": "2027-10-01T15:00",
                "end_datetime": "2027-10-02T11:00",
            },
        )

        d1_initial = (await client.get(f"/api/trips/{slug}/days/1/context")).json()
        assert len(d1_initial["stops"]) == 2
        assert "Аэропорт Vienna" in d1_initial["stops"][0]["title"]
        assert "Прилет OS 714" in d1_initial["stops"][0]["title"]
        assert "Терминал 3" in d1_initial["stops"][0]["title"]
        assert "Ringstrasse Grand Hotel" in d1_initial["stops"][1]["title"]
        # Переход из аэропорта в отель без аренды авто (> 1.5 км) получает дефолтный transport_mode = "transit"!
        assert d1_initial["legs"][0]["transport_mode"] == "transit"

        # Добавляем музей в День 1 -> автоматически формируется цепочка:
        # 1. Аэропорт -> [transit] -> 2. Отель (Заселение) -> [walk] -> 3. Albertina Museum -> [walk] -> 4. Отель (Ночевка)
        albertina = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={
                    "name": "Albertina Museum",
                    "lat": 48.2047,
                    "lng": 16.3682,
                    "categories": ["sight"],
                    "auto_enrich": False,
                },
            )
        ).json()
        d1_with_museum = (
            await client.post(
                f"/api/trips/{slug}/days/1/stops",
                json={"place_id": albertina["id"]},
            )
        ).json()
        d1_m_titles = [s["title"] for s in d1_with_museum["stops"]]
        assert len(d1_m_titles) == 4
        assert "Аэропорт Vienna" in d1_m_titles[0]
        assert "Ringstrasse Grand Hotel" in d1_m_titles[1]
        assert d1_m_titles[2] == "Albertina Museum"
        assert "Ringstrasse Grand Hotel" in d1_m_titles[3]
        assert [lg["transport_mode"] for lg in d1_with_museum["legs"]] == [
            "transit",
            "walk",
            "walk",
        ]

        # Если пользователь вручную удалил промежуточный заезд в отель (пошел в музей с рюкзаком) — выбор уважается!
        checkin_stop_id = d1_with_museum["stops"][1]["id"]
        d1_no_checkin = (
            await client.delete(f"/api/trips/{slug}/days/1/stops/{checkin_stop_id}")
        ).json()
        assert [s["title"] for s in d1_no_checkin["stops"]][1] == "Albertina Museum"
        assert len(d1_no_checkin["stops"]) == 3

        d2 = (await client.get(f"/api/trips/{slug}/days/2/context")).json()
        assert len(d2["stops"]) == 2
        assert "Ringstrasse Grand Hotel" in d2["stops"][0]["title"]
        assert "Аэропорт Vienna" in d2["stops"][1]["title"]
        assert "Вылет OS 719" in d2["stops"][1]["title"]
        # Финальный переход из центрального отеля в далекий аэропорт вылета (> 1.5 км) по умолчанию "transit"
        assert d2["legs"][0]["transport_mode"] == "transit"

        days_summary = (await client.get(f"/api/trips/{slug}/days")).json()
        assert days_summary[0]["is_accommodation_change_day"] is False
        assert days_summary[1]["is_accommodation_change_day"] is False
