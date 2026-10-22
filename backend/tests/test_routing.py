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

        # Проверяем, что аварийные прямые линии (len <= 2) при недоступности сети НЕ засоряют RouteLegCache,
        # а полноценные дорожные геометрии (len >= 3) сохраняются и читаются из кэша
        from app.services.geo_insert import save_cached_leg

        save_cached_leg(
            db, p1.lat, p1.lng, p2.lat, p2.lng, 25, 18.4, [[p1.lat, p1.lng], [p2.lat, p2.lng]]
        )
        assert get_cached_leg(db, p1.lat, p1.lng, p2.lat, p2.lng) is None

        real_geom = [[p1.lat, p1.lng], [49.1800, 19.4200], [p2.lat, p2.lng]]
        save_cached_leg(db, p1.lat, p1.lng, p2.lat, p2.lng, 25, 18.4, real_geom)
        cached = get_cached_leg(db, p1.lat, p1.lng, p2.lat, p2.lng)
        assert cached is not None
        assert cached[0] == 25
        assert len(cached[2]) == 3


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
    assert up_res["slope_warning"] == "Подъем +40 м"

    # Крутой спуск (-30 м на 200 м дистанции, уклон 15% > 8%) -> штраф +2 мин
    down_res = compute_walking_minutes_and_slope(200.0, 300.0, 270.0)
    assert down_res["elevation_gain_m"] == -30
    assert down_res["slope_warning"] == "Спуск -30 м"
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
        assert castle_stop.return_to_car_min == 0
        assert castle_stop.return_to_car_warning is None
        # Маршрут идет строго последовательно от точки к точке (castle -> airport)
        assert airport_stop.prev_place_id == castle.id
        assert airport_stop.has_conflict is True
        assert airport_stop.conflict_type == "airport_deadline"
        assert "14:30" in (airport_stop.conflict_reason or "")
        assert any("ОПАЗДЫВАЕТЕ В АЭРОПОРТ" in w for w in res.warnings)


@pytest.mark.asyncio
async def test_deterministic_routing_includes_close_stops_and_3km_walk_rule():
    """Проверяет детерминированный роутер: честное включение близких точек (< 500 м), отсутствие петель и правило walking <= 3 км."""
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
        beckov_castle = Place(
            slug="d1_beckov_castle",
            name="1.4. Замок Бецков (Hrad Beckov)",
            lat=48.7911,
            lng=17.8981,
            day_number=1,
            sort_order=2,
            layer_category="viewpoint",
            # Выбран walking, но расстояние от Пьештяни ~23 км (> 3 км) -> обязан построиться как driving!
            transport_mode="walking",
            is_active_in_route=True,
            planned_duration_min=20,
        )
        cemetery_park = Place(
            slug="d1_beckov_cemetery_park",
            name="1.4б. Парковка возле кладбища",
            lat=48.7921,
            lng=17.8992,
            day_number=1,
            sort_order=3,
            layer_category="parking",
            # Близкая точка (< 200 м от замка Бецков) с is_active_in_route=True ОБЯЗАНА быть в маршруте!
            transport_mode="driving",
            is_active_in_route=True,
            planned_duration_min=0,
        )
        window_view = Place(
            slug="d1_beckov_window",
            name="1.4в. Окно в прошлое Бецков",
            lat=48.7925,
            lng=17.8998,
            day_number=1,
            sort_order=4,
            layer_category="viewpoint",
            # Расстояние от 1.4б < 3 км и выбран walking -> сегмент строится как walking!
            transport_mode="walking",
            is_active_in_route=True,
            planned_duration_min=15,
        )
        next_stop = Place(
            slug="d1_trencin",
            name="1.5. Тренчинский замок",
            lat=48.8945,
            lng=18.0450,
            day_number=1,
            sort_order=5,
            layer_category="attraction",
            transport_mode="driving",
            is_active_in_route=True,
            planned_duration_min=60,
        )
        db.add_all([city, beckov_castle, cemetery_park, window_view, next_stop])
        db.commit()

        res = await calculate_day_route(db=db, day_number=1, start_time="10:00")
        stop_ids = [s.place_id for s in res.stops]
        assert stop_ids == [
            city.id,
            beckov_castle.id,
            cemetery_park.id,
            window_view.id,
            next_stop.id,
        ]

        s_castle = res.stops[1]
        s_cemetery = res.stops[2]
        s_window = res.stops[3]
        s_trencin = res.stops[4]

        # 1) Расстояние Пьештяни -> Замок Бецков > 3 км, поэтому даже при transport_mode="walking" сегмент строится как driving
        assert s_castle.transport_mode == "driving"
        assert s_castle.prev_place_id == city.id

        # 2) Близкая точка 1.4б (< 200 м) НЕ игнорируется и имеет ненулевой сегмент от замка Бецков
        assert s_cemetery.prev_place_id == beckov_castle.id
        assert s_cemetery.drive_from_prev_min >= 1
        assert s_cemetery.distance_from_prev_km > 0

        # 3) Точка 1.4в с transport_mode="walking" и дистанцией < 3 км имеет режим walking и 0 виртуальных возвратов
        assert s_window.prev_place_id == cemetery_park.id
        assert s_window.transport_mode == "walking"
        assert s_window.return_to_car_min == 0
        assert s_window.return_to_car_warning is None

        # 4) Следующая точка 1.5 стартует строго от предыдущей точки (1.4в), без прыжка назад к далекой парковке
        assert s_trencin.prev_place_id == window_view.id
        assert s_trencin.transport_mode == "driving"


@pytest.mark.asyncio
async def test_driving_from_walking_stop_starts_from_parking_and_uses_db_elevation():
    """Проверяет цепочку 1.4а (авто) -> 1.4 (пешком) -> 1.4б (авто) -> 1.5а (авто): точное встраивание 1.4б в полилинию и обновление автомобильного якоря."""
    from app.services.geo_insert import save_cached_leg

    with create_session_for_trip("slovakia-2026") as db:
        park_14a = Place(
            slug="d1_14a_park",
            name="1.4а. Парковка у замка Бецков",
            lat=48.7895,
            lng=17.8975,
            elevation_m=195.0,
            day_number=1,
            sort_order=1,
            layer_category="parking",
            transport_mode="driving",
            is_active_in_route=True,
            planned_duration_min=0,
        )
        castle_14 = Place(
            slug="d1_14_castle",
            name="1.4. Замок Бецков",
            lat=48.7911,
            lng=17.8981,
            elevation_m=245.0,
            day_number=1,
            sort_order=2,
            layer_category="attraction",
            transport_mode="walking",
            is_active_in_route=True,
            planned_duration_min=60,
        )
        cemetery_14b = Place(
            slug="d1_14b_cemetery",
            name="1.4б. Парковка возле кладбища",
            lat=48.7905,
            lng=17.8992,
            elevation_m=205.0,
            day_number=1,
            sort_order=3,
            layer_category="parking",
            transport_mode="driving",
            is_active_in_route=True,
            planned_duration_min=0,
        )
        road_15a = Place(
            slug="d1_15a_road",
            name="1.5a. Трасса 507 вдоль Вага",
            lat=48.8420,
            lng=17.9650,
            elevation_m=205.0,
            day_number=1,
            sort_order=4,
            layer_category="waypoint",
            transport_mode="driving",
            is_active_in_route=True,
            planned_duration_min=0,
        )
        db.add_all([park_14a, castle_14, cemetery_14b, road_15a])
        db.commit()

        # Имитируем снаппинг OSRM к западной улице (в 160 м от 1.4б), чтобы проверить принудительную доводку полилинии в 1.4б
        snapped_to_14b = [
            [park_14a.lat, park_14a.lng],
            [48.7901, 17.8968],
            [48.7912, 17.8972],
        ]
        save_cached_leg(
            db,
            park_14a.lat,
            park_14a.lng,
            cemetery_14b.lat,
            cemetery_14b.lng,
            1,
            0.22,
            snapped_to_14b,
        )

        # Кэшируем дорожный сегмент от НОВОГО автомобильного якоря 1.4б до 1.5a
        road_geom = [
            [48.7912, 17.8972],
            [48.8100, 17.9200],
            [48.8280, 17.9450],
            [road_15a.lat, road_15a.lng],
        ]
        save_cached_leg(
            db,
            cemetery_14b.lat,
            cemetery_14b.lng,
            road_15a.lat,
            road_15a.lng,
            9,
            8.2,
            road_geom,
        )

        res = await calculate_day_route(db=db, day_number=1, start_time="10:00")
        assert len(res.stops) == 4
        s_castle = res.stops[1]
        s_14b = res.stops[2]
        s_road = res.stops[3]

        # Набор высоты от 195 м до 245 м (+50 м) вычислен мгновенно из БД Place.elevation_m без эмодзи
        assert s_castle.elevation_gain_m == 50
        assert s_castle.slope_warning == "Подъем +50 м"

        # Сегмент к #11 (1.4б) идет от 1.4а (с учетом спуска от замка 1.4) и заканчивается СТРОГО в координатах 1.4б
        assert s_14b.prev_place_id == castle_14.id
        assert s_14b.drive_from_prev_min >= 1
        assert s_14b.distance_from_prev_km > 0.0
        assert s_14b.leg_coords[-1] == [cemetery_14b.lat, cemetery_14b.lng]

        # Следующий сегмент #11 -> #12 (1.5a) стартует СТРОГО от нового автомобильного якоря 1.4б, не обходя его стороной!
        assert s_road.prev_place_id == cemetery_14b.id
        assert s_road.leg_coords[0] == [cemetery_14b.lat, cemetery_14b.lng]
        assert s_road.leg_coords[-1] == [road_15a.lat, road_15a.lng]
        assert [cemetery_14b.lat, cemetery_14b.lng] in res.geometry_coords


def test_unloop_day_route_2opt_fixes_trnava_loop_and_protects_linked_pairs():
    """Проверяет 2-opt распутывание возвратных петель (сценарий Дня 1: Трнава между 1.4а Парковка Бецкова и 1.4 Замок Бецков) и строгую вставку после якоря."""
    from app.services.routing import (
        find_optimal_insertion_for_day,
        insert_place_after_anchor,
        unloop_day_route_2opt,
    )

    with create_session_for_trip("slovakia-2026") as db:
        budmerice = Place(
            slug="d1_budmerice",
            name="1.2. Усадьба Будмерице",
            lat=48.3586,
            lng=17.4063,
            day_number=1,
            sort_order=1,
            layer_category="attraction",
            is_active_in_route=True,
        )
        bucany = Place(
            slug="d1_bucany",
            name="Трасса: Дорога / Трасса № 61 (в районе Bučany)",
            lat=48.4148,
            lng=17.7176,
            day_number=1,
            sort_order=2,
            layer_category="waypoint",
            is_active_in_route=True,
        )
        hlohovec = Place(
            slug="d1_hlohovec",
            name="Трасса: Дорога / Трасса № 507 (в районе Hlohovec)",
            lat=48.4638,
            lng=17.8130,
            day_number=1,
            sort_order=3,
            layer_category="waypoint",
            is_active_in_route=True,
        )
        beckov_park = Place(
            slug="d1_beckov_park",
            name="1.4а Парковка под замком Бецков",
            lat=48.7912,
            lng=17.8962,
            day_number=1,
            sort_order=4,
            layer_category="parking",
            is_active_in_route=True,
        )
        trnava_loop = Place(
            slug="d1_trnava_loop",
            name="Трасса: Дорога / Трасса № 61 (в районе Трнава)",
            lat=48.3666,
            lng=17.5944,
            day_number=1,
            sort_order=5,
            layer_category="waypoint",
            is_active_in_route=True,
        )
        beckov_castle = Place(
            slug="d1_beckov_castle",
            name="1.4 Замок Бецков",
            lat=48.7908,
            lng=17.8981,
            day_number=1,
            sort_order=6,
            layer_category="attraction",
            transport_mode="walking",
            is_active_in_route=True,
        )
        trencin_end = Place(
            slug="d1_trencin_end",
            name="1.5. Тренчинский замок",
            lat=48.8945,
            lng=18.0450,
            day_number=1,
            sort_order=7,
            layer_category="attraction",
            is_active_in_route=True,
        )
        db.add_all(
            [
                budmerice,
                bucany,
                hlohovec,
                beckov_park,
                trnava_loop,
                beckov_castle,
                trencin_end,
            ]
        )
        db.commit()

        # Эвристическая гео-вставка далекой точки никогда не должна разрывать связанную пару 1.4а и 1.4
        opt_sort = find_optimal_insertion_for_day(
            db, 1, 48.8400, 17.9500
        ).sort_order
        assert opt_sort != beckov_castle.sort_order

        # Распутываем петлю: Трнава должна встать между Будмерице и Bučany, а 1.4а и 1.4 объединиться рядом!
        was_reordered = unloop_day_route_2opt(db, 1)
        assert was_reordered is True
        db.commit()
        unlooped = (
            db.query(Place)
            .filter(Place.day_number == 1)
            .order_by(Place.sort_order.asc())
            .all()
        )
        ordered_slugs = [p.slug for p in unlooped]
        assert ordered_slugs == [
            "d1_budmerice",
            "d1_trnava_loop",
            "d1_bucany",
            "d1_hlohovec",
            "d1_beckov_park",
            "d1_beckov_castle",
            "d1_trencin_end",
        ]

        # Проверяем строгую вставку сразу после якоря A (insert_place_after_anchor)
        sort_after_bucany = insert_place_after_anchor(
            db, 1, bucany.id, 48.4300, 17.7500
        )
        assert sort_after_bucany == bucany.sort_order + 1
        db.refresh(hlohovec)
        assert hlohovec.sort_order == bucany.sort_order + 2







