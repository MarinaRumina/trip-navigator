"""Модульные тесты для GPS-консенсуса, Stay-Point Cluster и дедупликации 350 м (`geo_tracker.py`)."""

from datetime import datetime, timedelta
from pathlib import Path
import pytest

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.models import Place, UnconfirmedStop
from app.services import geo_tracker


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует БД поездок во временной папке для каждого теста."""
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    yield
    _ENGINE_CACHE.clear()


@pytest.mark.asyncio
async def test_multi_device_consensus_and_manual_override():
    """Проверяет выбор наиболее точного GPS среди участников и приоритет ручной поправки."""
    t0 = datetime(2026, 10, 25, 10, 0, 0)
    with create_session_for_trip("slovakia-2026") as db:
        await geo_tracker.process_gps_ping(
            db, "Марина", 49.0001, 20.0001, accuracy_meters=45.0, ping_time=t0
        )
        res = await geo_tracker.process_gps_ping(
            db, "Дима", 49.0005, 20.0005, accuracy_meters=8.0, ping_time=t0
        )
        assert res["consensus"]["user_name"] == "Дима"

        res_manual = await geo_tracker.process_gps_ping(
            db,
            "Вика",
            49.1000,
            20.1000,
            accuracy_meters=100.0,
            is_manual_override=True,
            ping_time=t0 + timedelta(minutes=1),
        )
        assert res_manual["consensus"]["user_name"] == "Вика"
        assert res_manual["consensus"]["is_manual_override"] is True


@pytest.mark.asyncio
async def test_stay_cluster_auto_checkin_and_checkout():
    """Проверяет авто-чекин (Stay-Point >= 4 мин в радиусе 250 м) и авто-выезд (> 400 м)."""
    t0 = datetime(2026, 10, 25, 11, 0, 0)
    with create_session_for_trip("slovakia-2026") as db:
        castle = Place(
            slug="spis_castle",
            name="Спишский Град",
            lat=49.0000,
            lng=20.7680,
            day_number=2,
            sort_order=1,
            layer_category="main",
            status="planned",
        )
        db.add(castle)
        db.commit()

        r1 = await geo_tracker.process_gps_ping(
            db, "Марина", 49.0002, 20.7682, ping_time=t0
        )
        assert r1["auto_checked_in_place_id"] is None

        r2 = await geo_tracker.process_gps_ping(
            db, "Марина", 49.0003, 20.7683, ping_time=t0 + timedelta(minutes=5)
        )
        assert r2["auto_checked_in_place_id"] == castle.id
        db.refresh(castle)
        assert castle.status == "visited"
        assert castle.arrived_at == t0

        r3 = await geo_tracker.process_gps_ping(
            db, "Марина", 49.0250, 20.7900, ping_time=t0 + timedelta(minutes=45)
        )
        assert castle.id in r3["checked_out_place_ids"]
        db.refresh(castle)
        assert castle.actual_duration_min == 45


@pytest.mark.asyncio
async def test_stay_cluster_unplanned_stop_deduplication_and_fuel_filter(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет строгую дедупликацию 350 м (включая discarded и разные девайсы) и фильтр АЗС."""
    t0 = datetime(2026, 10, 25, 14, 0, 0)

    async def mock_nominatim_scenic(lat: float, lng: float):
        return {
            "name": "Смотровая у Татр",
            "is_ignored_poi": False,
            "category": "tourism",
            "type": "viewpoint",
        }

    monkeypatch.setattr(
        geo_tracker, "reverse_geocode_nominatim", mock_nominatim_scenic
    )

    with create_session_for_trip("slovakia-2026") as db:
        await geo_tracker.process_gps_ping(db, "Марина", 48.9000, 19.8000, ping_time=t0)
        res = await geo_tracker.process_gps_ping(
            db, "Марина", 48.9001, 19.8001, ping_time=t0 + timedelta(minutes=6)
        )
        assert res["unconfirmed_stop_id"] is not None
        stop = db.query(UnconfirmedStop).first()
        assert stop is not None
        assert stop.suggested_name == "Смотровая у Татр"
        assert stop.duration_min == 6

        # Пользователь нажал Discard ("Скрыть остановку")
        stop.status = "discarded"
        db.commit()

        # Следующие пинги на том же месте (и от Марины, и от Димы в радиусе < 350 м)
        # НЕ должны создавать дубликат UnconfirmedStop, пока группа не уехала > 1 км!
        res_dup1 = await geo_tracker.process_gps_ping(
            db, "Марина", 48.9002, 19.8002, ping_time=t0 + timedelta(minutes=12)
        )
        assert res_dup1["unconfirmed_stop_id"] is None
        assert db.query(UnconfirmedStop).count() == 1

        await geo_tracker.process_gps_ping(
            db, "Дима", 48.9005, 19.8005, ping_time=t0 + timedelta(minutes=8)
        )
        res_dup2 = await geo_tracker.process_gps_ping(
            db, "Дима", 48.9006, 19.8006, ping_time=t0 + timedelta(minutes=14)
        )
        assert res_dup2["unconfirmed_stop_id"] is None
        assert db.query(UnconfirmedStop).count() == 1

        # Теперь проверим игнорирование заправки (amenity=fuel) в новой точке > 1 км
        async def mock_nominatim_fuel(lat: float, lng: float):
            return {
                "name": "Slovnaft АЗС",
                "is_ignored_poi": True,
                "category": "amenity",
                "type": "fuel",
            }

        monkeypatch.setattr(
            geo_tracker, "reverse_geocode_nominatim", mock_nominatim_fuel
        )
        t_fuel = t0 + timedelta(minutes=30)
        await geo_tracker.process_gps_ping(
            db, "Марина", 48.5000, 19.1000, ping_time=t_fuel
        )
        res_fuel = await geo_tracker.process_gps_ping(
            db, "Марина", 48.5001, 19.1001, ping_time=t_fuel + timedelta(minutes=5)
        )
        assert res_fuel["unconfirmed_stop_id"] is None


def test_format_nominatim_place_description_roads_pois_and_addresses():
    """Проверяет форматирование ответа Nominatim для дорог (напр. 1753), замков, костелов, кафе и полных адресов."""
    road_res = geo_tracker.format_nominatim_place_description(
        {
            "category": "highway",
            "type": "tertiary",
            "name": "1753",
            "address": {"road": "1753", "village": "Cimenná"},
        },
        48.72,
        18.23,
    )
    assert road_res["formatted_title"] == "Дорога / Трасса № 1753 (в районе Cimenná)"
    assert road_res["place_type_label"] == "Дорога / Трасса"

    castle_res = geo_tracker.format_nominatim_place_description(
        {
            "category": "historic",
            "type": "castle",
            "name": "Бецков (Beckov)",
            "address": {"village": "Beckov"},
        },
        48.79,
        17.89,
    )
    assert castle_res["formatted_title"].startswith("Достопримечательность / Замок: Бецков")
    assert castle_res["place_type_label"] == "Достопримечательность / Замок"

    cafe_res = geo_tracker.format_nominatim_place_description(
        {
            "category": "amenity",
            "type": "restaurant",
            "name": "Koliba pod Hradom",
            "address": {"town": "Бойнице"},
        },
        48.78,
        18.58,
    )
    assert cafe_res["formatted_title"] == "Кафе / Ресторан: Koliba pod Hradom (Бойнице)"
    assert cafe_res["place_type_label"] == "Кафе / Ресторан"

    addr_res = geo_tracker.format_nominatim_place_description(
        {
            "category": "building",
            "type": "yes",
            "name": "12",
            "address": {"road": "ул. Главная", "house_number": "12", "town": "Бойнице"},
        },
        48.78,
        18.58,
    )
    assert addr_res["formatted_title"] == "Адрес: ул. Главная 12, Бойнице"
    assert addr_res["place_type_label"] == "Адрес"
