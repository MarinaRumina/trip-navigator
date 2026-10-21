"""Модульные тесты для сервиса маршрутизации OSRM, каскадных ETA/ETD, старта дня и заката."""

from datetime import date
from pathlib import Path
import pytest

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.models import Place, RouteLegCache
from app.services.routing import (
    calculate_day_route,
    calculate_sunset_hhmm,
    find_optimal_insertion_for_day,
    get_cached_leg,
    minutes_to_hhmm,
    parse_hhmm_to_minutes,
    recommend_best_postpone_day,
    suggest_insertions_across_days,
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

        # Проверяем, что сегменты сохранены в кэше SQLite (RouteLegCache)
        assert db.query(RouteLegCache).count() >= 1
        cached = get_cached_leg(db, p1.lat, p1.lng, p2.lat, p2.lng)
        assert cached is not None
        assert cached[0] > 0


def test_smart_geo_insertion_between_nearest_stops_and_across_days():
    """Проверяет умную гео-вставку новой точки МЕЖДУ двумя соседними точками маршрута (минимальный крюк)."""
    with create_session_for_trip("slovakia-2026") as db:
        s1 = Place(
            slug="s1_bratislava",
            name="Братислава",
            lat=48.1486,
            lng=17.1077,
            day_number=1,
            sort_order=1,
            layer_category="main",
            is_active_in_route=True,
        )
        s2 = Place(
            slug="s2_trencin",
            name="Тренчин",
            lat=48.8945,
            lng=18.0450,
            day_number=1,
            sort_order=2,
            layer_category="main",
            is_active_in_route=True,
        )
        s3 = Place(
            slug="s3_bojnice",
            name="Бойнице",
            lat=48.7799,
            lng=18.5775,
            day_number=1,
            sort_order=3,
            layer_category="main",
            is_active_in_route=True,
        )
        s_day5 = Place(
            slug="s_day5_kosice",
            name="Кошице",
            lat=48.7164,
            lng=21.2611,
            day_number=5,
            sort_order=1,
            layer_category="main",
            is_active_in_route=True,
        )
        db.add_all([s1, s2, s3, s_day5])
        db.commit()

        # Точка Пьештяни (48.5918, 17.8272) лежит строго между Братиславой (1) и Тренчином (2)
        cand = find_optimal_insertion_for_day(db, day_number=1, lat=48.5918, lng=17.8272)
        assert cand.position_type == "between"
        assert cand.prev_place_name == "Братислава"
        assert cand.next_place_name == "Тренчин"
        assert cand.sort_order == 2
        assert "между «Братислава» и «Тренчин»" in cand.label

        # Поиск кандидатов по всем дням возвращает День 1 на первом месте
        top_cands = suggest_insertions_across_days(db, lat=48.5918, lng=17.8272, top_k=3)
        assert len(top_cands) >= 2
        assert top_cands[0].day_number == 1
        assert top_cands[0].sort_order == 2


@pytest.mark.asyncio
async def test_what_if_inserts_optional_place_in_middle_by_sort_order_not_at_end():
    """Проверяет, что в режиме What-If опциональная точка (`1.7б`) встает между `1.6` и `1.8`, а не в конец дня."""
    with create_session_for_trip("slovakia-2026") as db:
        p16 = Place(
            slug="d1_16_trencin",
            name="1.6. Центр Тренчина",
            lat=48.8960,
            lng=18.0453,
            day_number=1,
            sort_order=11,
            layer_category="main",
            is_active_in_route=True,
            planned_duration_min=45,
        )
        p17b = Place(
            slug="d1_17b_bridge_view",
            name="1.7б. [ОПЦ / ФОТО-СТОП] Вид с моста на Тренчинский замок",
            lat=48.8976,
            lng=18.0379,
            day_number=1,
            sort_order=13,
            layer_category="optional",
            is_active_in_route=False,
            planned_duration_min=20,
        )
        p111 = Place(
            slug="d1_111_bojnice_dinner",
            name="1.11. [УЖИН И НОЧЕВКА] Бойнице",
            lat=48.7795,
            lng=18.5812,
            day_number=1,
            sort_order=19,
            layer_category="hotel",
            is_active_in_route=True,
            planned_duration_min=60,
        )
        db.add_all([p16, p17b, p111])
        db.commit()

        res = await calculate_day_route(
            db=db,
            day_number=1,
            start_time="14:00",
            preview_place_id=p17b.id,
        )
        assert [s.place_id for s in res.stops] == [p16.id, p17b.id, p111.id]
        stop_17b = res.stops[1]
        assert stop_17b.prev_place_id == p16.id
        assert stop_17b.drive_from_prev_min <= 5
        assert res.detour_delta_km < 5.0


@pytest.mark.asyncio
async def test_walking_elevation_and_day8_airport_deadline():
    """Проверяет расчет пешего подъема в гору (3.5 км/ч + штраф +2.5 мин за +10м) и критический дедлайн аэропорта Дня 8 (14:15)."""
    from app.services.elevation_walking import compute_walking_minutes_and_slope

    # 350 метров пешком в гору с набором высоты +40 м:
    # базовая ходьба = 350 / 58.333 = 6 мин; штраф за +40м = 4 * 2.5 = +10 мин -> итого 16 мин
    up_res = compute_walking_minutes_and_slope(350.0, 220.0, 260.0)
    assert up_res["walk_min"] == 16
    assert up_res["elevation_gain_m"] == 40
    assert up_res["slope_warning"] == "↗ Подъем +40 м"

    # Крутой спуск (-30 м на 200 м дистанции, уклон 15% > 8%) -> штраф +2 мин
    down_res = compute_walking_minutes_and_slope(200.0, 300.0, 270.0)
    assert down_res["elevation_gain_m"] == -30
    assert down_res["slope_warning"] == "↘ Спуск -30 м"
    assert down_res["walk_min"] >= 5

    with create_session_for_trip("slovakia-2026") as db:
        park = Place(
            slug="d8_castle_park",
            name="8.1а. Парковка у замка",
            lat=48.1421,
            lng=17.1002,
            day_number=8,
            sort_order=1,
            layer_category="parking",
            transport_mode="driving",
            is_active_in_route=True,
            planned_duration_min=0,
        )
        castle = Place(
            slug="d8_castle",
            name="8.1. Братиславский Град",
            lat=48.1426,
            lng=17.1005,
            day_number=8,
            sort_order=2,
            layer_category="attraction",
            transport_mode="walking",
            is_active_in_route=True,
            planned_duration_min=180,
        )
        airport = Place(
            slug="d8_airport_finish",
            name="8.7. [ФИНИШ] Возврат машины EDENcars / Аэропорт Братиславы",
            lat=48.1702,
            lng=17.2127,
            day_number=8,
            sort_order=3,
            layer_category="logistics",
            transport_mode="driving",
            is_active_in_route=True,
            planned_duration_min=0,
        )
        db.add_all([park, castle, airport])
        db.commit()

        # Если выезжаем поздно (11:30 + 3 часа в замке = 14:30+), возникает конфликт airport_deadline!
        res = await calculate_day_route(db=db, day_number=8, start_time="11:30")
        castle_stop = next(s for s in res.stops if s.place_id == castle.id)
        airport_stop = next(s for s in res.stops if s.place_id == airport.id)

        assert castle_stop.transport_mode == "walking"
        assert castle_stop.return_to_car_min >= 1
        assert "Возврат на парковку к машине" in (castle_stop.return_to_car_warning or "")
        # Выезд в аэропорт начинается строго с парковки, где была оставлена машина!
        assert airport_stop.prev_place_id == park.id
        assert airport_stop.has_conflict is True
        assert airport_stop.conflict_type == "airport_deadline"
        assert "14:30" in (airport_stop.conflict_reason or "")
        assert any("ОПАЗДЫВАЕТЕ В АЭРОПОРТ" in w for w in res.warnings)


@pytest.mark.asyncio
async def test_law_of_car_conservation_prevents_intercity_walk_and_activates_parking():
    """Проверяет Закон сохранения автомобиля: авто-активацию парковки перед замком, запрет пеших переходов > 2 км и возврат к машине."""
    from app.services.context_routing import parse_context_routing_rules, select_corridor_via_points
    from app.config import get_trip_dir

    trip_dir = get_trip_dir("slovakia-2026")
    (trip_dir / "context.md").write_text(
        "1.1 Приоритет маршрутизации: Живописность > Скорость (avoid_highways: true).\n"
        "Предпочитать региональные трассы (`507`, `504`, `61`, `9`) вместо автобана D1.\n",
        encoding="utf-8",
    )
    rules = parse_context_routing_rules(trip_dir, day_number=1)
    assert rules["avoid_highways"] is True
    assert "507" in rules["prefer_roads"]

    # Между Пьештяни и Бецковом выбираются промежуточные точки вдоль живописного коридора Вага (507)
    from app.services.kml_importer import haversine_meters
    vias = select_corridor_via_points(
        48.5841, 17.8339, 48.7911, 17.8981, rules["prefer_roads"], haversine_fn=haversine_meters
    )
    assert len(vias) >= 1

    with create_session_for_trip("slovakia-2026") as db:
        city = Place(
            slug="d1_piestany",
            name="1.3. [ПРОГУЛКА] Пьештяни",
            lat=48.5841,
            lng=17.8339,
            day_number=1,
            sort_order=1,
            layer_category="attraction",
            transport_mode="driving",
            is_active_in_route=True,
            planned_duration_min=30,
        )
        # Парковка 1.4а сначала выключена (is_active_in_route=False), а замок 1.4 помечен как walking (25 км от Пьештяни!)
        beckov_park = Place(
            slug="d1_beckov_park",
            name="1.4а. Парковка под замком Бецков",
            lat=48.7895,
            lng=17.8975,
            day_number=1,
            sort_order=2,
            layer_category="parking",
            transport_mode="driving",
            is_active_in_route=False,
            planned_duration_min=0,
        )
        beckov_castle = Place(
            slug="d1_beckov_castle",
            name="1.4. Замок Бецков (Hrad Beckov)",
            lat=48.7911,
            lng=17.8981,
            day_number=1,
            sort_order=3,
            layer_category="viewpoint",
            transport_mode="walking",
            is_active_in_route=True,
            planned_duration_min=20,
        )
        next_park = Place(
            slug="d1_cachtice_park",
            name="1.5a. Парковка у замка Чахтице",
            lat=48.7250,
            lng=17.7610,
            day_number=1,
            sort_order=4,
            layer_category="parking",
            transport_mode="driving",
            is_active_in_route=True,
            planned_duration_min=0,
        )
        db.add_all([city, beckov_park, beckov_castle, next_park])
        db.commit()
        beckov_castle.linked_place_id = beckov_park.id
        beckov_park.linked_place_id = beckov_castle.id
        db.commit()

        res = await calculate_day_route(db=db, day_number=1, start_time="10:00")
        # Парковка 1.4а автоматически вставлена в маршрут перед замком 1.4!
        stop_ids = [s.place_id for s in res.stops]
        assert stop_ids == [city.id, beckov_park.id, beckov_castle.id, next_park.id]

        park_stop = res.stops[1]
        castle_stop = res.stops[2]
        cachtice_stop = res.stops[3]

        # Переезд Пьештяни -> Парковка Бецкова выполняется НА АВТО (driving), а не пешком 511 минут!
        assert park_stop.transport_mode == "driving"
        assert park_stop.drive_from_prev_min < 60

        # Переход Парковка Бецкова -> Замок Бецков выполняется ПЕШКОМ (walking) + включает возврат к машине
        assert castle_stop.transport_mode == "walking"
        assert castle_stop.drive_from_prev_min <= 15
        assert castle_stop.return_to_car_min >= 1
        assert "Возврат на парковку к машине" in (castle_stop.return_to_car_warning or "")

        # Выезд к следующей точке (Парковка Чахтице) стартует от Парковки Бецкова (beckov_park.id)
        assert cachtice_stop.prev_place_id == beckov_park.id
        assert cachtice_stop.transport_mode == "driving"




