"""Чисто локальный сервис черновой автогруппировки нераспределенных точек по дням поездки (`0` вызовов Google / LLM API).

Алгоритм:
1. Отбирает еще не добавленные в `day_stops` не посещенные локации категорий `sight`, `viewpoint`, `entertainment`.
2. Для каждого календарного дня `TripDay` определяет стартовый якорь (`start_booking_id` отеля дня, `base_lat/lng` поездки или центроид точек) и день недели (`mon..sun`).
3. Выбирает `K` географически разнесенных семенных центров (Farthest-First / k-means++ seeding по метрике Haversine) и распределяет точки по дням с балансировкой количества/бюджета времени и строгим учетом `closed_weekdays` из `PlaceLogistics`.
4. Внутри каждого дня упорядочивает добавленные остановки методом ближайшего соседа (`Nearest Neighbor`) от стартового отеля дня и создает черновые записи `DayStop`.
"""

from typing import Any
from sqlalchemy.orm import Session

from app.models import Booking, DayStop, Place, TripDay, TripSettings
from app.services.city_weather_and_layers import (
    load_trip_categories_map,
    parse_place_logistics,
    weekday_code_for_date,
)
from app.services.kml_importer import haversine_meters

AUTO_GROUP_ELIGIBLE_CATEGORIES = {"sight", "viewpoint", "entertainment"}


def _resolve_day_anchor_coords(
    trip_day: TripDay,
    bookings_by_id: dict[int, Booking],
    fallback_coords: tuple[float, float],
) -> tuple[float, float]:
    """Определяет координаты утреннего старта дня (подтвержденный отель или базовый город)."""
    if trip_day.start_booking_id and trip_day.start_booking_id in bookings_by_id:
        bk = bookings_by_id[trip_day.start_booking_id]
        if bk.lat is not None and bk.lng is not None:
            return float(bk.lat), float(bk.lng)
    return fallback_coords


def _is_open_on_weekday(place: Place, wd_code: str) -> bool:
    """Проверяет по `PlaceLogistics`, не является ли день недели `wd_code` выходным для данной локации."""
    logistics = parse_place_logistics(place)
    closed = {c.strip().lower()[:3] for c in (logistics.closed_weekdays or []) if c}
    if wd_code in closed:
        return False
    if logistics.weekly_hours and wd_code in logistics.weekly_hours:
        if len(logistics.weekly_hours[wd_code]) == 0:
            return False
    return True


def _pick_farthest_seeds(places: list[Place], k: int) -> list[tuple[float, float]]:
    """Выбирает `k` максимально удаленных друг от друга центров кластеров по Haversine."""
    if not places or k <= 0:
        return []
    seeds: list[tuple[float, float]] = [(float(places[0].lat), float(places[0].lng))]
    while len(seeds) < min(k, len(places)):
        best_pt: tuple[float, float] | None = None
        best_min_dist = -1.0
        for pl in places:
            cand = (float(pl.lat), float(pl.lng))
            min_d = min(haversine_meters(cand[0], cand[1], s[0], s[1]) for s in seeds)
            if min_d > best_min_dist:
                best_min_dist = min_d
                best_pt = cand
        if best_pt is None or best_min_dist <= 0:
            break
        seeds.append(best_pt)
    while len(seeds) < k:
        seeds.append(seeds[-1])
    return seeds


def _order_places_nearest_neighbor(
    places: list[Place],
    start_coords: tuple[float, float],
) -> list[Place]:
    """Упорядочивает точки внутри одного дня методом ближайшего соседа от стартового якоря дня."""
    remaining = list(places)
    ordered: list[Place] = []
    cur_lat, cur_lng = start_coords
    while remaining:
        nearest = min(
            remaining,
            key=lambda p: haversine_meters(cur_lat, cur_lng, float(p.lat), float(p.lng)),
        )
        ordered.append(nearest)
        remaining.remove(nearest)
        cur_lat, cur_lng = float(nearest.lat), float(nearest.lng)
    return ordered


def auto_group_unassigned_places_into_days(db: Session) -> dict[str, Any]:
    """Географически распределяет нераспределенные локации по дням поездки за `0` обращений к внешним API."""
    days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    if not days:
        return {"assigned_count": 0, "days_updated": []}

    settings = db.query(TripSettings).first()
    bookings_by_id = {b.id: b for b in db.query(Booking).all()}
    cat_map = load_trip_categories_map(db)

    already_planned_ids = {
        int(row[0])
        for row in db.query(DayStop.place_id).filter(DayStop.place_id.isnot(None)).all()
        if row[0] is not None
    }

    candidates: list[Place] = []
    for pl in db.query(Place).order_by(Place.id.asc()).all():
        if getattr(pl, "is_deleted", False):
            continue
        if pl.id in already_planned_ids:
            continue
        if pl.visit_status == "visited" or pl.status in ("visited", "skipped"):
            continue
        cats = set(cat_map.get(pl.id, []))
        if cats & AUTO_GROUP_ELIGIBLE_CATEGORIES:
            candidates.append(pl)

    if not candidates:
        return {"assigned_count": 0, "days_updated": []}

    avg_lat = sum(float(p.lat) for p in candidates) / len(candidates)
    avg_lng = sum(float(p.lng) for p in candidates) / len(candidates)
    base_fallback = (
        (float(settings.base_lat), float(settings.base_lng))
        if settings and settings.base_lat is not None and settings.base_lng is not None
        else (avg_lat, avg_lng)
    )

    k_days = len(days)
    seeds = _pick_farthest_seeds(candidates, k_days)

    existing_stops_by_day: dict[int, list[DayStop]] = {
        d.id: (
            db.query(DayStop)
            .filter(DayStop.day_id == d.id)
            .order_by(DayStop.order_index.asc(), DayStop.id.asc())
            .all()
        )
        for d in days
    }
    day_load_min: dict[int, int] = {
        d.id: sum(max(30, int(s.planned_duration_min or 60)) for s in existing_stops_by_day[d.id])
        for d in days
    }
    day_weekdays: dict[int, str] = {
        d.id: weekday_code_for_date(d.trip_date) for d in days
    }
    day_anchors: dict[int, tuple[float, float]] = {
        d.id: _resolve_day_anchor_coords(d, bookings_by_id, base_fallback) for d in days
    }

    # Сопоставляем семенные центры кластеров дням по близости к стартовым отелям дней
    day_centers: dict[int, tuple[float, float]] = {}
    free_seeds = list(seeds)
    for d in days:
        anc = day_anchors[d.id]
        best_seed = min(
            free_seeds,
            key=lambda s: haversine_meters(anc[0], anc[1], s[0], s[1]),
        )
        day_centers[d.id] = best_seed
        free_seeds.remove(best_seed)

    assigned_by_day: dict[int, list[Place]] = {d.id: [] for d in days}

    for pl in candidates:
        open_days = [d for d in days if _is_open_on_weekday(pl, day_weekdays[d.id])]
        pool_days = open_days if open_days else days

        # Комбинированная стоимость: расстояние до центра кластера дня + мягкий штраф за перегрузку дня по времени
        chosen_day = min(
            pool_days,
            key=lambda d: (
                haversine_meters(
                    float(pl.lat),
                    float(pl.lng),
                    day_centers[d.id][0],
                    day_centers[d.id][1],
                )
                + day_load_min[d.id] * 18.0
            ),
        )
        assigned_by_day[chosen_day.id].append(pl)
        day_load_min[chosen_day.id] += max(30, int(pl.planned_duration_min or 60))
        # Плавно уточняем центроид кластера дня
        cnt = len(assigned_by_day[chosen_day.id])
        c_lat, c_lng = day_centers[chosen_day.id]
        day_centers[chosen_day.id] = (
            (c_lat * cnt + float(pl.lat)) / (cnt + 1),
            (c_lng * cnt + float(pl.lng)) / (cnt + 1),
        )

    from app.services.day_hotel_anchors import (
        compute_default_insert_index_before_end_anchor,
        ensure_day_accommodation_anchor_stops,
    )

    days_updated: list[int] = []
    total_assigned = 0
    for d in days:
        batch = assigned_by_day[d.id]
        if not batch:
            continue
        ordered_batch = _order_places_nearest_neighbor(batch, day_anchors[d.id])
        current_day_stops = ensure_day_accommodation_anchor_stops(
            db, d, reset_suppression=False
        )
        insert_pos = compute_default_insert_index_before_end_anchor(current_day_stops)
        for st_shift in current_day_stops:
            if st_shift.order_index >= insert_pos:
                st_shift.order_index += len(ordered_batch)
        next_idx = insert_pos
        for pl in ordered_batch:
            db.add(
                DayStop(
                    day_id=d.id,
                    place_id=pl.id,
                    booking_id=None,
                    order_index=next_idx,
                    stop_role="visit",
                    planned_duration_min=int(pl.planned_duration_min or 60),
                    fixed_time_slot=None,
                )
            )
            next_idx += 1
            total_assigned += 1
        days_updated.append(d.day_number)

    db.commit()
    return {
        "assigned_count": total_assigned,
        "days_updated": days_updated,
    }
