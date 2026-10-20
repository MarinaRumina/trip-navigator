"""Модульные тесты для сервиса маршрутизации OSRM, каскадных ETA/ETD, старта дня и заката."""

from datetime import date
from pathlib import Path
import pytest

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.models import Place
from app.services.routing import (
    calculate_day_route,
    calculate_sunset_hhmm,
    minutes_to_hhmm,
    parse_hhmm_to_minutes,
    recommend_best_postpone_day,
)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует БД поездок во временной папке для каждого теста."""
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    yield
    _ENGINE_CACHE.clear()


def test_time_parsing_helpers():
    """Проверяет конвертацию времени HH:MM в минуты и обратно."""
    assert parse_hhmm_to_minutes("09:30") == 570
    assert minutes_to_hhmm(570) == "09:30"
    assert minutes_to_hhmm(1005) == "16:45"


def test_calculate_sunset_winter_time_switch():
    """Проверяет расчет заката в Словакии до и после перехода на зимнее время (25.10.2026)."""
    sunset_oct24 = calculate_sunset_hhmm(48.8, 19.5, date(2026, 10, 24))
    sunset_oct25 = calculate_sunset_hhmm(48.8, 19.5, date(2026, 10, 25))

    assert parse_hhmm_to_minutes(sunset_oct24) > parse_hhmm_to_minutes(sunset_oct25)
    assert sunset_oct25.startswith("16:")


@pytest.mark.asyncio
async def test_always_adds_planned_duration_and_day_start_origin():
    """Проверяет, что каждая активная точка с duration > 0 прибавляет время к ETA, а День 2 стартует от Дня 1."""
    with create_session_for_trip("slovakia-2026") as db:
        d1_hotel = Place(
            slug="d1_hotel",
            name="Ночевка в Бойнице",
            lat=48.7790,
            lng=18.5770,
            day_number=1,
            sort_order=10,
            layer_category="hotel",
            is_active_in_route=True,
            planned_duration_min=0,
            requires_daylight=False,
        )
        # Замок и соседний перекус в центре города (даже если они в 200 метрах друг от друга!)
        d2_castle = Place(
            slug="d2_castle",
            name="Тренчинский замок",
            lat=48.8945,
            lng=18.0450,
            day_number=2,
            sort_order=1,
            layer_category="main",
            is_active_in_route=True,
            planned_duration_min=60,
            requires_daylight=True,
        )
        d2_lunch = Place(
            slug="d2_lunch",
            name="Перекус в центре Тренчина",
            lat=48.8950,
            lng=18.0445,
            day_number=2,
            sort_order=2,
            layer_category="food",
            is_active_in_route=True,
            planned_duration_min=45,
            requires_daylight=False,
        )
        db.add_all([d1_hotel, d2_castle, d2_lunch])
        db.commit()

        res = await calculate_day_route(
            db=db,
            day_number=2,
            start_time="09:00",
            start_lat=31.99,
            start_lng=34.94,
        )
        assert len(res.stops) == 2
        s_castle, s_lunch = res.stops

        assert s_castle.prev_place_id == d1_hotel.id
        assert s_castle.drive_from_prev_min > 0
        # Перекус обязан прибавить все 45 минут к своему ETA (не обнуляться!)
        assert (
            parse_hhmm_to_minutes(s_lunch.etd) - parse_hhmm_to_minutes(s_lunch.eta)
            == 45
        )


@pytest.mark.asyncio
async def test_calculate_day_route_and_conflicts_and_what_if():
    """Проверяет расчет ETA/ETD, детекцию конфликта закрытия/заката и What-If симуляцию крюка."""
    with create_session_for_trip("slovakia-2026") as db:
        p1 = Place(
            slug="stop_1",
            name="Оравский град",
            lat=49.2617,
            lng=19.3583,
            day_number=2,
            sort_order=1,
            layer_category="main",
            is_active_in_route=True,
            planned_duration_min=180,
            close_time="17:00",
            requires_daylight=True,
        )
        p2 = Place(
            slug="stop_2",
            name="Липтовска Мара (смотровая)",
            lat=49.0985,
            lng=19.4892,
            day_number=2,
            sort_order=2,
            layer_category="main",
            is_active_in_route=True,
            planned_duration_min=120,
            close_time="15:00",
            requires_daylight=True,
        )
        p_opt = Place(
            slug="stop_opt",
            name="Сыроварня в Жилине",
            lat=49.2231,
            lng=18.7394,
            day_number=0,
            sort_order=1,
            layer_category="food",
            is_active_in_route=False,
            planned_duration_min=60,
        )
        p_day3 = Place(
            slug="stop_day3",
            name="Деменовская пещера",
            lat=49.0050,
            lng=19.5850,
            day_number=3,
            sort_order=1,
            layer_category="main",
            is_active_in_route=True,
        )
        db.add_all([p1, p2, p_opt, p_day3])
        db.commit()

        res = await calculate_day_route(
            db=db,
            day_number=2,
            start_time="13:30",
            preview_place_id=p_opt.id,
        )
        assert res.day_number == 2
        assert len(res.stops) == 3
        assert res.detour_delta_min > 0
        assert res.detour_delta_km > 0

        stop2_res = next(s for s in res.stops if s.place_id == p2.id)
        assert stop2_res.has_conflict is True
        assert stop2_res.conflict_type in ("closing", "sunset")
        assert stop2_res.recommended_postpone_day == 3

        rec_day, rec_km = recommend_best_postpone_day(db, p2, current_day=2)
        assert rec_day == 3
        assert rec_km >= 0.0
