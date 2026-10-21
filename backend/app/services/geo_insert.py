"""Сервис умной гео-вставки новых точек в маршрут и SQLite-кэширования сегментов OSRM (`RouteLegCache`).

Реализует:
- Минимизацию дополнительного крюка при вставке точки `New` между соседними точками `A` и `B`:
  `detour = dist(A, New) + dist(New, B) - dist(A, B)`.
- Автоматическое определение оптимального `sort_order` внутри конкретного дня (перед первой,
  между двумя соседними или после последней точки).
- Поиск топ-K лучших позиций вставки по всем дням маршрута для вкладки «Все дни».
- Чтение и запись рассчитанных дорожных сегментов `A -> B` в таблицу `route_leg_cache` (SQLite).
"""

import json
from sqlalchemy.orm import Session

from app.models import Place, RouteLegCache, utc_now
from app.schemas import InsertionCandidateSchema
from app.services.kml_importer import haversine_meters

ROAD_FACTOR = 1.35


def build_leg_cache_key(
    lat1: float, lng1: float, lat2: float, lng2: float, mode_suffix: str = ""
) -> str:
    """Формирует канонический ключ сегмента `A -> B` с точностью до 4 знаков (~11 м) и суффиксом режима.

    Args:
        lat1 (float): Широта точки отправления A.
        lng1 (float): Долгота точки отправления A.
        lat2 (float): Широта точки назначения B.
        lng2 (float): Долгота точки назначения B.
        mode_suffix (str): Опциональный суффикс режима (например, `':avoid_motorway'`).

    Returns:
        str: Строковый ключ вида `'48.7799,18.5775->48.9565,18.5169'`.
    """
    base = f"{lat1:.4f},{lng1:.4f}->{lat2:.4f},{lng2:.4f}"
    return f"{base}{mode_suffix}" if mode_suffix else base


def get_cached_leg(
    db: Session,
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    mode_suffix: str = "",
) -> tuple[int, float, list[list[float]]] | None:
    """Читает сохраненный сегмент маршрута `A -> B` из таблицы `route_leg_cache` в SQLite.

    Args:
        db (Session): Активная сессия базы данных поездки.
        lat1 (float): Широта точки A.
        lng1 (float): Долгота точки A.
        lat2 (float): Широта точки B.
        lng2 (float): Долгота точки B.
        mode_suffix (str): Опциональный суффикс режима (`':avoid_motorway'`).

    Returns:
        tuple[int, float, list[list[float]]] | None: Кортеж `(drive_min, distance_km, geom)` или `None`.
    """
    key = build_leg_cache_key(lat1, lng1, lat2, lng2, mode_suffix=mode_suffix)
    row = db.query(RouteLegCache).filter(RouteLegCache.leg_key == key).first()
    if not row:
        return None
    try:
        geom = json.loads(row.geometry_json or "[]")
    except Exception:
        geom = [[lat1, lng1], [lat2, lng2]]
    return int(row.drive_min), float(row.distance_km), geom


def save_cached_leg(
    db: Session,
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    drive_min: int,
    distance_km: float,
    geom: list[list[float]],
    mode_suffix: str = "",
) -> None:
    """Сохраняет или обновляет рассчитанный дорожный сегмент `A -> B` в SQLite (`route_leg_cache`).

    Args:
        db (Session): Активная сессия базы данных поездки.
        lat1 (float): Широта точки A.
        lng1 (float): Долгота точки A.
        lat2 (float): Широта точки B.
        lng2 (float): Долгота точки B.
        drive_min (int): Время в пути в минутах.
        distance_km (float): Дистанция в километрах.
        geom (list[list[float]]): Координаты полилинии сегмента.
        mode_suffix (str): Опциональный суффикс режима (`':avoid_motorway'`).
    """
    key = build_leg_cache_key(lat1, lng1, lat2, lng2, mode_suffix=mode_suffix)
    row = db.query(RouteLegCache).filter(RouteLegCache.leg_key == key).first()
    geom_str = json.dumps(geom)
    if not row:
        row = RouteLegCache(
            leg_key=key,
            drive_min=int(drive_min),
            distance_km=float(distance_km),
            geometry_json=geom_str,
            updated_at=utc_now(),
        )
        db.add(row)
    else:
        row.drive_min = int(drive_min)
        row.distance_km = float(distance_km)
        row.geometry_json = geom_str
        row.updated_at = utc_now()
    db.commit()


def road_distance_km(
    lat1: float, lng1: float, lat2: float, lng2: float
) -> float:
    """Вычисляет оценочную дорожную дистанцию между двумя точками в км (гаверсинус * 1.35).

    Args:
        lat1 (float): Широта первой точки.
        lng1 (float): Долгота первой точки.
        lat2 (float): Широта второй точки.
        lng2 (float): Долгота второй точки.

    Returns:
        float: Дорожное расстояние в километрах.
    """
    return (haversine_meters(lat1, lng1, lat2, lng2) / 1000.0) * ROAD_FACTOR


def find_optimal_insertion_for_day(
    db: Session, day_number: int, lat: float, lng: float
) -> InsertionCandidateSchema:
    """Находит географически оптимальную позицию вставки новой точки в маршрут заданного дня.

    Минимизирует дополнительный крюк `dist(A, New) + dist(New, B) - dist(A, B)` среди всех
    пар соседних точек `A -> B`, а также проверяет края маршрута (перед первой и после последней).

    Args:
        db (Session): Сессия БД поездки.
        day_number (int): Номер дня маршрута (1..8).
        lat (float): Широта новой точки.
        lng (float): Долгота новой точки.

    Returns:
        InsertionCandidateSchema: Лучший кандидат вставки с `sort_order`, `detour_km` и описанием.
    """
    all_day_places = (
        db.query(Place)
        .filter(Place.day_number == day_number, Place.status != "skipped")
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    active_stops = [p for p in all_day_places if p.is_active_in_route]
    stops = active_stops if active_stops else all_day_places

    if not stops:
        return InsertionCandidateSchema(
            day_number=day_number,
            sort_order=1,
            detour_km=0.0,
            position_type="after_last",
            prev_place_name=None,
            next_place_name=None,
            label=f"День {day_number} — в начало маршрута дня",
        )

    prev_day_last: Place | None = None
    if day_number > 1:
        prev_day_last = (
            db.query(Place)
            .filter(
                Place.day_number == day_number - 1,
                Place.is_active_in_route.is_(True),
                Place.status != "skipped",
            )
            .order_by(Place.sort_order.desc(), Place.id.desc())
            .first()
        )

    max_sort_order = max(p.sort_order for p in all_day_places)

    if len(stops) == 1:
        only = stops[0]
        dist_to_only = road_distance_km(only.lat, only.lng, lat, lng)
        if prev_day_last:
            detour_before = max(
                0.0,
                road_distance_km(prev_day_last.lat, prev_day_last.lng, lat, lng)
                + dist_to_only
                - road_distance_km(
                    prev_day_last.lat, prev_day_last.lng, only.lat, only.lng
                ),
            )
            if detour_before < dist_to_only:
                return InsertionCandidateSchema(
                    day_number=day_number,
                    sort_order=only.sort_order,
                    detour_km=round(detour_before, 1),
                    position_type="before_first",
                    prev_place_name=prev_day_last.name,
                    next_place_name=only.name,
                    label=f"День {day_number} — перед «{only.name}»",
                )
        return InsertionCandidateSchema(
            day_number=day_number,
            sort_order=max_sort_order + 1,
            detour_km=round(dist_to_only, 1),
            position_type="after_last",
            prev_place_name=only.name,
            next_place_name=None,
            label=f"День {day_number} — после «{only.name}»",
        )

    candidates: list[tuple[float, int, InsertionCandidateSchema]] = []

    # 1. Вставка между соседними точками A и B (приоритет 0 при равенстве крюка)
    for i in range(len(stops) - 1):
        stop_a = stops[i]
        stop_b = stops[i + 1]
        base_ab = road_distance_km(stop_a.lat, stop_a.lng, stop_b.lat, stop_b.lng)
        detour = max(
            0.0,
            road_distance_km(stop_a.lat, stop_a.lng, lat, lng)
            + road_distance_km(lat, lng, stop_b.lat, stop_b.lng)
            - base_ab,
        )
        cand = InsertionCandidateSchema(
            day_number=day_number,
            sort_order=stop_a.sort_order + 1,
            detour_km=round(detour, 1),
            position_type="between",
            prev_place_name=stop_a.name,
            next_place_name=stop_b.name,
            label=f"День {day_number} — между «{stop_a.name}» и «{stop_b.name}»",
        )
        candidates.append((detour, 0, cand))

    # 2. Вставка перед первой точкой дня
    first_stop = stops[0]
    if prev_day_last:
        detour_before = max(
            0.0,
            road_distance_km(prev_day_last.lat, prev_day_last.lng, lat, lng)
            + road_distance_km(lat, lng, first_stop.lat, first_stop.lng)
            - road_distance_km(
                prev_day_last.lat, prev_day_last.lng, first_stop.lat, first_stop.lng
            ),
        )
    else:
        detour_before = road_distance_km(lat, lng, first_stop.lat, first_stop.lng)

    candidates.append(
        (
            detour_before,
            1,
            InsertionCandidateSchema(
                day_number=day_number,
                sort_order=first_stop.sort_order,
                detour_km=round(detour_before, 1),
                position_type="before_first",
                prev_place_name=prev_day_last.name if prev_day_last else None,
                next_place_name=first_stop.name,
                label=f"День {day_number} — перед «{first_stop.name}»",
            ),
        )
    )

    # 3. Вставка после последней точки дня
    last_stop = stops[-1]
    detour_after = road_distance_km(last_stop.lat, last_stop.lng, lat, lng)
    candidates.append(
        (
            detour_after,
            1,
            InsertionCandidateSchema(
                day_number=day_number,
                sort_order=max_sort_order + 1,
                detour_km=round(detour_after, 1),
                position_type="after_last",
                prev_place_name=last_stop.name,
                next_place_name=None,
                label=f"День {day_number} — после «{last_stop.name}»",
            ),
        )
    )

    candidates.sort(key=lambda item: (round(item[0], 3), item[1]))
    return candidates[0][2]


def suggest_insertions_across_days(
    db: Session, lat: float, lng: float, top_k: int = 3
) -> list[InsertionCandidateSchema]:
    """Находит топ-K лучших вариантов гео-вставки новой точки по всем дням маршрута.

    Args:
        db (Session): Сессия БД поездки.
        lat (float): Широта новой точки.
        lng (float): Долгота новой точки.
        top_k (int): Количество возвращаемых лучших вариантов (по умолчанию 3).

    Returns:
        list[InsertionCandidateSchema]: Отсортированный по минимальному крюку список кандидатов.
    """
    day_rows = (
        db.query(Place.day_number)
        .filter(Place.day_number.isnot(None), Place.day_number > 0, Place.status != "skipped")
        .distinct()
        .all()
    )
    days = sorted({int(r[0]) for r in day_rows if r[0] is not None})
    if not days:
        days = [1]

    all_candidates = [
        find_optimal_insertion_for_day(db, d, lat, lng) for d in days
    ]
    all_candidates.sort(key=lambda c: (c.detour_km, c.day_number))
    return all_candidates[: max(1, top_k)]


def shift_day_sort_orders_for_insertion(
    db: Session, day_number: int, insert_sort_order: int
) -> None:
    """Сдвигает `sort_order` существующих точек дня (`>= insert_sort_order`) на +1 перед вставкой.

    Args:
        db (Session): Сессия БД поездки.
        day_number (int): Номер дня маршрута.
        insert_sort_order (int): Позиция, на которую вставляется новая точка.
    """
    subsequent = (
        db.query(Place)
        .filter(
            Place.day_number == day_number,
            Place.sort_order >= insert_sort_order,
        )
        .order_by(Place.sort_order.desc())
        .all()
    )
    for pl in subsequent:
        pl.sort_order = pl.sort_order + 1
    db.flush()


def normalize_day_sort_orders(db: Session, day_number: int) -> None:
    """Нормализует порядковые номера `sort_order` (1..N) всех точек заданного дня без пропусков.

    Args:
        db (Session): Сессия БД поездки.
        day_number (int): Номер дня маршрута.
    """
    day_places = (
        db.query(Place)
        .filter(Place.day_number == day_number)
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    for idx, pl in enumerate(day_places, start=1):
        pl.sort_order = idx
    db.flush()
