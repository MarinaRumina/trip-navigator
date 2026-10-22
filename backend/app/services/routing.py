"""Детерминированный сервис маршрутизации OSRM и пеших переходов с рельефом.

Строгие правила построения маршрута дня:
1. Никаких искусственных «обходных координат» — маршрут строится строго по координатам
   активных точек `A -> B`.
2. Никакого игнорирования близких точек (`< 500 м`): каждая точка с `is_active_in_route = True`
   гарантированно участвует в маршруте со своим сегментом `A -> B`.
3. Никаких автоматических пеших возвратов через город (`parked_car_location`) и скрытых перестановок:
   маршрут идет строго последовательно от точки к точке в порядке `sort_order`.
4. Режим `walking` vs `driving`:
   - Сегмент `A -> B` считается пешим (`walking`) ТОЛЬКО если у точки `B` явно выбран режим
     `transport_mode == "walking"` И расстояние между `A` и `B` не превышает `3 км` (`3000 м`).
   - Во всех остальных случаях сегмент строится как автомобильный (`driving`) по координатам `A -> B`.
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import httpx
from astral import Observer
from astral.sun import sun
from sqlalchemy.orm import Session

from app.config import DEFAULT_START_DATE, OSRM_BASE_URL
from app.models import Place, TripSettings
from app.schemas import CalculateRouteResponse, RouteStopETASchema
from app.services.elevation_walking import calculate_walking_leg
from app.services.geo_insert import (
    build_leg_cache_key,
    find_optimal_insertion_for_day,
    get_cached_leg,
    insert_place_after_anchor,
    normalize_day_sort_orders,
    save_cached_leg,
    shift_day_sort_orders_for_insertion,
    suggest_insertions_across_days,
    unloop_day_route_2opt,
)
from app.services.kml_importer import haversine_meters

__all__ = [
    "build_leg_cache_key",
    "calculate_day_route",
    "calculate_sunset_hhmm",
    "fetch_osrm_legs_and_geometry",
    "find_optimal_insertion_for_day",
    "get_cached_leg",
    "get_trip_day_date",
    "insert_place_after_anchor",
    "is_regional_scenic_waypoint",
    "minutes_to_hhmm",
    "normalize_day_sort_orders",
    "parse_hhmm_to_minutes",
    "recommend_best_postpone_day",
    "resolve_day_origin",
    "save_cached_leg",
    "shift_day_sort_orders_for_insertion",
    "suggest_insertions_across_days",
    "unloop_day_route_2opt",
]

SLOVAKIA_TZ = ZoneInfo("Europe/Bratislava")
MAX_WALK_SEGMENT_METERS = 3000.0
MIN_NONZERO_SEGMENT_METERS = 1.0
MAX_GPS_ORIGIN_DISTANCE_METERS = 150_000.0
AIRPORT_DEADLINE_WARN_MINUTES = 14 * 60 + 15  # 14:15 (дедлайн сдачи авто 14:30)

SCENIC_ROUTE_KEYWORDS = (
    "трасса",
    "серпантин",
    "долина",
    "дорога свободы",
    "cesta slobody",
    "507",
    "517",
    "537",
    "574",
    "584",
    "502",
    "1774",
)


def parse_hhmm_to_minutes(hhmm: str) -> int:
    """Переводит время `'HH:MM'` в количество минут от полуночи (00:00)."""
    parts = hhmm.strip().split(":")
    return int(parts[0]) * 60 + int(parts[1])


def minutes_to_hhmm(total_minutes: int) -> str:
    """Форматирует количество минут от начала суток обратно в строку `'HH:MM'`."""
    clamped = max(0, total_minutes) % (24 * 60)
    return f"{clamped // 60:02d}:{clamped % 60:02d}"


def get_trip_day_date(start_date_str: str, day_number: int) -> date:
    """Вычисляет календарную дату для заданного порядкового дня поездки."""
    base = datetime.strptime(start_date_str or DEFAULT_START_DATE, "%Y-%m-%d").date()
    return base + timedelta(days=max(0, day_number - 1))


def calculate_sunset_hhmm(lat: float, lng: float, target_date: date) -> str:
    """Рассчитывает местное время астрономического заката через `astral` (`Europe/Bratislava`)."""
    try:
        observer = Observer(latitude=lat, longitude=lng)
        s = sun(observer, date=target_date, tzinfo=SLOVAKIA_TZ)
        return s["sunset"].strftime("%H:%M")
    except Exception:
        return "16:45"


def is_regional_scenic_waypoint(place: Place | None) -> bool:
    """Проверяет, является ли точка путевой точкой трассы (`waypoint` / `pass_through`)."""
    if place is None:
        return False
    if (
        getattr(place, "layer_category", "") == "waypoint"
        or getattr(place, "transport_mode", "") == "pass_through"
    ):
        return True
    n_low = (place.name or "").lower()
    return any(kw in n_low for kw in SCENIC_ROUTE_KEYWORDS)


def _is_airport_return_stop(place: Place, day_number: int) -> bool:
    """Определяет финальную точку возврата авто / аэропорта Братиславы в День 8."""
    if day_number != 8:
        return False
    n_low = (place.name or "").lower()
    return any(
        w in n_low
        for w in (
            "аэропорт",
            "letisko",
            "bts",
            "edencars",
            "возврат авто",
            "возврат машины",
            "[финиш",
        )
    )


OSRM_CAR_MIRROR_URL = "https://routing.openstreetmap.de/routed-car"


def _ensure_leg_reaches_endpoints(
    step_pts: list[list[float]],
    start_coord: tuple[float, float],
    end_coord: tuple[float, float],
) -> list[list[float]]:
    """Гарантирует, что полилиния сегмента физически начинается в `start_coord` и заканчивается в `end_coord`.

    Если OSRM `routed-car` привязал точку парковки/объекта к соседней улице на расстоянии от маркера
    (например, `1.4б. Парковка возле кладбища` в Бецкове), доводит полилинию непосредственно в координаты точки,
    чтобы ни одна активная точка не обходилась маршрутом стороной.
    """
    start_pt = [float(start_coord[0]), float(start_coord[1])]
    end_pt = [float(end_coord[0]), float(end_coord[1])]
    if not step_pts:
        return [start_pt, end_pt]

    pts = [[float(p[0]), float(p[1])] for p in step_pts]
    raw_m = haversine_meters(start_pt[0], start_pt[1], end_pt[0], end_pt[1])

    # Если на коротком перегоне (< 500 м) OSRM увел конец полилинии по другой улице мимо целевой точки (> 35 м),
    # обрезаем ложный хвост на точке поворота, ближайшей по широте/дистанции к целевой точке
    end_snap_m = haversine_meters(pts[-1][0], pts[-1][1], end_pt[0], end_pt[1])
    if raw_m <= 500.0 and end_snap_m > 35.0 and len(pts) > 2:
        best_turn_idx = min(
            range(len(pts)),
            key=lambda i: abs(pts[i][0] - end_pt[0]) * 111_000.0
            + haversine_meters(pts[i][0], pts[i][1], end_pt[0], end_pt[1]) * 0.35,
        )
        pts = pts[: best_turn_idx + 1]

    start_snap_m = haversine_meters(start_pt[0], start_pt[1], pts[0][0], pts[0][1])
    if raw_m <= 500.0 and start_snap_m > 35.0 and len(pts) > 2:
        best_start_idx = min(
            range(len(pts)),
            key=lambda i: abs(pts[i][0] - start_pt[0]) * 111_000.0
            + haversine_meters(pts[i][0], pts[i][1], start_pt[0], start_pt[1]) * 0.35,
        )
        pts = pts[best_start_idx:]

    if haversine_meters(start_pt[0], start_pt[1], pts[0][0], pts[0][1]) > 2.0:
        pts.insert(0, start_pt)
    else:
        pts[0] = start_pt

    if haversine_meters(pts[-1][0], pts[-1][1], end_pt[0], end_pt[1]) > 2.0:
        pts.append(end_pt)
    else:
        pts[-1] = end_pt

    if len(pts) < 2:
        return [start_pt, end_pt]
    return pts


def _extract_osrm_route_data(
    route: dict,
    coords: list[tuple[float, float]],
    db: Session | None,
) -> tuple[list[tuple[int, float]], list[list[float]], list[list[list[float]]]] | None:
    """Извлекает сегменты и полилинии из ответа OSRM и кэширует реальные дорожные геометрии с точным заходом в точки."""
    legs: list[tuple[int, float]] = []
    per_leg_geoms: list[list[list[float]]] = []
    raw_full_geom = route.get("geometry", {}).get("coordinates", [])
    full_geom = [[pt[1], pt[0]] for pt in raw_full_geom]

    route_legs = route.get("legs", [])
    for idx, leg in enumerate(route_legs):
        raw_m = (
            haversine_meters(
                coords[idx][0],
                coords[idx][1],
                coords[idx + 1][0],
                coords[idx + 1][1],
            )
            if idx + 1 < len(coords)
            else 0.0
        )
        step_pts: list[list[float]] = []
        for st in leg.get("steps", []):
            for pt in st.get("geometry", {}).get("coordinates", []):
                latlng = [pt[1], pt[0]]
                if not step_pts or step_pts[-1] != latlng:
                    step_pts.append(latlng)
        if len(step_pts) <= 2 and len(route_legs) == 1 and len(full_geom) > 2:
            step_pts = list(full_geom)
        if idx + 1 < len(coords):
            step_pts = _ensure_leg_reaches_endpoints(
                step_pts, coords[idx], coords[idx + 1]
            )

        poly_m = sum(
            haversine_meters(
                step_pts[k][0],
                step_pts[k][1],
                step_pts[k + 1][0],
                step_pts[k + 1][1],
            )
            for k in range(len(step_pts) - 1)
        )
        dist_m = max(float(leg.get("distance", 0.0)), raw_m, poly_m)
        dur_s = max(float(leg.get("duration", 0.0)), dist_m / 13.8)
        drive_m = (
            max(1, round(dur_s / 60.0))
            if dist_m > MIN_NONZERO_SEGMENT_METERS
            else 0
        )
        dist_km_val = (
            max(0.01, round(dist_m / 1000.0, 2))
            if dist_m > MIN_NONZERO_SEGMENT_METERS
            else 0.0
        )
        legs.append((drive_m, dist_km_val))
        per_leg_geoms.append(step_pts)
        if db is not None and idx + 1 < len(coords) and (len(step_pts) > 2 or raw_m <= 2000.0):
            save_cached_leg(
                db,
                coords[idx][0],
                coords[idx][1],
                coords[idx + 1][0],
                coords[idx + 1][1],
                drive_m,
                dist_km_val,
                step_pts,
                mode_suffix="",
            )

    if len(legs) == len(coords) - 1:
        rebuilt_full: list[list[float]] = []
        for seg in per_leg_geoms:
            for pt in seg:
                if not rebuilt_full or rebuilt_full[-1] != pt:
                    rebuilt_full.append(pt)
        return legs, (rebuilt_full or full_geom), per_leg_geoms
    return None


async def fetch_osrm_legs_and_geometry(
    coords: list[tuple[float, float]],
    db: Session | None = None,
    avoid_motorway: bool = False,
    prefer_roads: list[str] | None = None,
    day_waypoints: list[Place] | None = None,
) -> tuple[list[tuple[int, float]], list[list[float]], list[list[list[float]]]]:
    """Запрашивает у OSRM (и резервного зеркала OpenStreetMap.de) время, дистанцию и полилинию каждого автомобильного сегмента.

    Никогда не сохраняет в `RouteLegCache` прямые линии-фолбэки при сетевых сбоях.
    """
    _ = (avoid_motorway, prefer_roads, day_waypoints)
    if len(coords) < 2:
        return [], [[lat, lng] for lat, lng in coords], []

    if db is not None:
        cached_legs: list[tuple[int, float]] = []
        cached_geoms: list[list[list[float]]] = []
        all_cached = True
        for i in range(len(coords) - 1):
            lat1, lng1 = coords[i]
            lat2, lng2 = coords[i + 1]
            raw_m = haversine_meters(lat1, lng1, lat2, lng2)
            hit = get_cached_leg(db, lat1, lng1, lat2, lng2, mode_suffix="")
            if hit is None or (raw_m > MIN_NONZERO_SEGMENT_METERS and hit[0] <= 0):
                all_cached = False
                break
            drive_m, dist_k, seg_geom = hit
            seg_geom = _ensure_leg_reaches_endpoints(
                seg_geom if len(seg_geom) >= 2 else [[lat1, lng1], [lat2, lng2]],
                (lat1, lng1),
                (lat2, lng2),
            )
            if raw_m > MIN_NONZERO_SEGMENT_METERS:
                dist_k = max(0.01, dist_k, round(raw_m / 1000.0, 2))
                drive_m = max(1, drive_m)
            cached_legs.append((drive_m, dist_k))
            cached_geoms.append(seg_geom)

        if all_cached and len(cached_legs) == len(coords) - 1:
            full_cached_geom: list[list[float]] = []
            for seg in cached_geoms:
                for pt in seg:
                    if not full_cached_geom or full_cached_geom[-1] != pt:
                        full_cached_geom.append(pt)
            return cached_legs, full_cached_geom, cached_geoms

    coord_str = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in coords)
    candidate_urls = [
        f"{OSRM_BASE_URL}/route/v1/driving/{coord_str}?overview=full&geometries=geojson&steps=true",
        f"{OSRM_CAR_MIRROR_URL}/route/v1/driving/{coord_str}?overview=full&geometries=geojson&steps=true",
    ]

    for url in candidate_urls:
        try:
            async with httpx.AsyncClient(timeout=5.5) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
                if data.get("code") == "Ok" and data.get("routes"):
                    extracted = _extract_osrm_route_data(
                        data["routes"][0], coords, db
                    )
                    if extracted is not None:
                        return extracted
        except Exception:
            continue

    # Оффлайн-фолбэк: считаем по гаверсинусу, но НИКОГДА не сохраняем прямую линию в RouteLegCache!
    legs_fallback: list[tuple[int, float]] = []
    per_leg_fallback: list[list[list[float]]] = []
    speed_kmh = 55.0
    for i in range(len(coords) - 1):
        lat1, lng1 = coords[i]
        lat2, lng2 = coords[i + 1]
        raw_m = haversine_meters(lat1, lng1, lat2, lng2)

        if db is not None:
            hit = get_cached_leg(db, lat1, lng1, lat2, lng2, mode_suffix="")
            if hit is not None and (raw_m <= MIN_NONZERO_SEGMENT_METERS or hit[0] > 0):
                drive_m, dist_k, seg_geom = hit
                seg_geom = _ensure_leg_reaches_endpoints(
                    seg_geom if len(seg_geom) >= 2 else [[lat1, lng1], [lat2, lng2]],
                    (lat1, lng1),
                    (lat2, lng2),
                )
                if raw_m > MIN_NONZERO_SEGMENT_METERS:
                    dist_k = max(0.01, dist_k, round(raw_m / 1000.0, 2))
                    drive_m = max(1, drive_m)
                legs_fallback.append((drive_m, dist_k))
                per_leg_fallback.append(seg_geom)
                continue

        dist_km = (
            max(0.01, round((raw_m / 1000.0) * 1.28, 2))
            if raw_m > MIN_NONZERO_SEGMENT_METERS
            else 0.0
        )
        drive_min = (
            max(1, round((dist_km / speed_kmh) * 60.0))
            if raw_m > MIN_NONZERO_SEGMENT_METERS
            else 0
        )
        seg_pts = [[lat1, lng1], [lat2, lng2]]
        legs_fallback.append((drive_min, dist_km))
        per_leg_fallback.append(seg_pts)

    full_fallback_geom: list[list[float]] = []
    for seg in per_leg_fallback:
        for pt in seg:
            if not full_fallback_geom or full_fallback_geom[-1] != pt:
                full_fallback_geom.append(pt)
    return legs_fallback, full_fallback_geom, per_leg_fallback


def recommend_best_postpone_day(
    db: Session, place: Place, current_day: int, total_days: int = 8
) -> tuple[int, float]:
    """Определяет лучший день для переноса точки по минимальному отклонению от центроида дня."""
    all_places = (
        db.query(Place).filter(Place.day_number > 0, Place.status != "skipped").all()
    )
    best_day = 1 if current_day != 1 else 2
    best_dist_km = 9999.0
    for day in range(1, total_days + 1):
        if day == current_day:
            continue
        day_pts = [p for p in all_places if p.day_number == day]
        if not day_pts:
            continue
        avg_lat = sum(p.lat for p in day_pts) / len(day_pts)
        avg_lng = sum(p.lng for p in day_pts) / len(day_pts)
        dist_km = round(
            (haversine_meters(place.lat, place.lng, avg_lat, avg_lng) / 1000.0) * 1.3, 1
        )
        if dist_km < best_dist_km:
            best_dist_km, best_day = dist_km, day
    return best_day, (0.0 if best_dist_km == 9999.0 else best_dist_km)


def resolve_day_origin(
    db: Session,
    day_number: int,
    target_date: date,
    first_stop: Place | None,
    start_lat: float | None,
    start_lng: float | None,
) -> tuple[tuple[float, float] | None, Place | None]:
    """Определяет точку утреннего старта для дня маршрута (`Day 1` vs `Day N`)."""
    if first_stop is None:
        return None, None

    today_sk = datetime.now(SLOVAKIA_TZ).date()
    if start_lat is not None and start_lng is not None and today_sk == target_date:
        dist_m = haversine_meters(
            float(start_lat), float(start_lng), first_stop.lat, first_stop.lng
        )
        if dist_m <= MAX_GPS_ORIGIN_DISTANCE_METERS:
            return (float(start_lat), float(start_lng)), None

    if day_number > 1:
        prev_last = (
            db.query(Place)
            .filter(
                Place.day_number == day_number - 1,
                Place.is_active_in_route.is_(True),
                Place.status != "skipped",
            )
            .order_by(Place.sort_order.desc(), Place.id.desc())
            .first()
        )
        if (
            prev_last
            and haversine_meters(
                prev_last.lat, prev_last.lng, first_stop.lat, first_stop.lng
            )
            > MIN_NONZERO_SEGMENT_METERS
        ):
            return (prev_last.lat, prev_last.lng), prev_last

    return None, None


def _insert_preview_place_into_route(
    base_stops: list[Place],
    preview_place: Place,
    day_number: int,
    origin_coord: tuple[float, float] | None = None,
) -> list[Place]:
    """Встраивает примеряемую точку `preview_place` (What-If) на правильную позицию в маршруте дня."""
    if not base_stops:
        return [preview_place]

    max_active_order = max(p.sort_order for p in base_stops)
    if (
        preview_place.day_number == day_number
        and preview_place.sort_order is not None
        and preview_place.sort_order <= max_active_order
    ):
        combined = list(base_stops) + [preview_place]
        combined.sort(key=lambda p: (p.sort_order, p.id))
        return combined

    best_idx = len(base_stops)
    best_detour_m = float("inf")

    for insert_idx in range(len(base_stops) + 1):
        if insert_idx == 0:
            if origin_coord is not None:
                prev_lat, prev_lng = origin_coord
                next_p = base_stops[0]
                detour_m = (
                    haversine_meters(prev_lat, prev_lng, preview_place.lat, preview_place.lng)
                    + haversine_meters(preview_place.lat, preview_place.lng, next_p.lat, next_p.lng)
                    - haversine_meters(prev_lat, prev_lng, next_p.lat, next_p.lng)
                )
            else:
                next_p = base_stops[0]
                detour_m = haversine_meters(
                    preview_place.lat, preview_place.lng, next_p.lat, next_p.lng
                )
        elif insert_idx == len(base_stops):
            prev_p = base_stops[-1]
            detour_m = haversine_meters(
                prev_p.lat, prev_p.lng, preview_place.lat, preview_place.lng
            )
        else:
            prev_p = base_stops[insert_idx - 1]
            next_p = base_stops[insert_idx]
            detour_m = (
                haversine_meters(prev_p.lat, prev_p.lng, preview_place.lat, preview_place.lng)
                + haversine_meters(preview_place.lat, preview_place.lng, next_p.lat, next_p.lng)
                - haversine_meters(prev_p.lat, prev_p.lng, next_p.lat, next_p.lng)
            )

        if detour_m < best_detour_m:
            best_detour_m = detour_m
            best_idx = insert_idx

    result = list(base_stops)
    result.insert(best_idx, preview_place)
    return result


async def calculate_day_route(
    db: Session,
    day_number: int,
    start_time: str = "09:00",
    start_lat: float | None = None,
    start_lng: float | None = None,
    active_place_ids: list[int] | None = None,
    preview_place_id: int | None = None,
) -> CalculateRouteResponse:
    """Рассчитывает маршрут дня строго по порядку активных точек (`sort_order`) без эвристических петель."""
    settings = db.query(TripSettings).first()
    target_date = get_trip_day_date(
        settings.start_date if settings else DEFAULT_START_DATE, day_number
    )
    day_places = (
        db.query(Place)
        .filter(Place.day_number == day_number, Place.status != "skipped")
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    base_stops = (
        [p for p in day_places if p.id in set(active_place_ids)]
        if active_place_ids is not None
        else [p for p in day_places if p.is_active_in_route]
    )

    preliminary_first = base_stops[0] if base_stops else None
    preliminary_origin, _ = resolve_day_origin(
        db, day_number, target_date, preliminary_first, start_lat, start_lng
    )

    stops_to_route = list(base_stops)
    if preview_place_id is not None and all(
        p.id != preview_place_id for p in stops_to_route
    ):
        preview_place = db.query(Place).filter(Place.id == preview_place_id).first()
        if preview_place:
            stops_to_route = _insert_preview_place_into_route(
                base_stops, preview_place, day_number, origin_coord=preliminary_origin
            )

    origin_coord, origin_place = resolve_day_origin(
        db,
        day_number,
        target_date,
        stops_to_route[0] if stops_to_route else None,
        start_lat,
        start_lng,
    )

    current_min = parse_hhmm_to_minutes(start_time)
    stop_schemas: list[RouteStopETASchema] = []
    full_day_geometry: list[list[float]] = []

    ref_lat = stops_to_route[0].lat if stops_to_route else 48.8
    ref_lng = stops_to_route[0].lng if stops_to_route else 19.5
    day_sunset = calculate_sunset_hhmm(ref_lat, ref_lng, target_date)

    place_by_id = {p.id: p for p in day_places}
    last_car_coord: tuple[float, float] | None = origin_coord
    last_car_place: Place | None = origin_place
    prev_was_walking = False

    for idx, place in enumerate(stops_to_route):
        if idx == 0:
            leg_start_coord = origin_coord
            leg_start_place = origin_place
        else:
            leg_start_place = stops_to_route[idx - 1]
            leg_start_coord = (leg_start_place.lat, leg_start_place.lng)

        dist_ab_m = (
            haversine_meters(
                leg_start_coord[0], leg_start_coord[1], place.lat, place.lng
            )
            if leg_start_coord is not None
            else 0.0
        )

        # Сегмент A -> B считается пешим ТОЛЬКО если у точки B явно выбран transport_mode == "walking"
        # И расстояние между A и B не превышает 3 км (3000 м).
        is_walking_leg = (
            leg_start_coord is not None
            and getattr(place, "transport_mode", None) == "walking"
            and dist_ab_m <= MAX_WALK_SEGMENT_METERS
        )
        stop_transport = "walking" if is_walking_leg else "driving"

        drive_min = 0
        dist_km = 0.0
        elev_gain = 0
        slope_warn: str | None = None
        return_to_car_min = 0
        return_to_car_km = 0.0
        return_to_car_warn: str | None = None
        leg_geom: list[list[float]] = []

        if leg_start_coord is not None:
            if is_walking_leg:
                if last_car_coord is None:
                    last_car_coord = leg_start_coord
                    last_car_place = leg_start_place
                walk_info = await calculate_walking_leg(
                    db,
                    leg_start_coord[0],
                    leg_start_coord[1],
                    place.lat,
                    place.lng,
                    h1_override=getattr(leg_start_place, "elevation_m", None)
                    if leg_start_place
                    else None,
                    h2_override=getattr(place, "elevation_m", None),
                )
                drive_min = walk_info["walk_min"]
                dist_km = walk_info["distance_km"]
                elev_gain = walk_info["elevation_gain_m"]
                slope_warn = walk_info["slope_warning"]
                leg_geom = [
                    [leg_start_coord[0], leg_start_coord[1]],
                    [place.lat, place.lng],
                ]
                prev_was_walking = True
            else:
                # Если предыдущая точка A была пешеходной (напр. 1.4. Замок Бецков), а текущая B — автомобильная (1.5a),
                # то машина осталась на парковке P_car (1.4а): учитываем короткий пеший спуск к парковке и строим OSRM от P_car -> B!
                car_origin_coord = leg_start_coord
                car_origin_place = leg_start_place
                if prev_was_walking or (
                    leg_start_place is not None
                    and getattr(leg_start_place, "transport_mode", "") == "walking"
                ):
                    candidate_car_coord: tuple[float, float] | None = None
                    candidate_car_place: Place | None = None
                    if (
                        last_car_coord is not None
                        and haversine_meters(
                            leg_start_coord[0],
                            leg_start_coord[1],
                            last_car_coord[0],
                            last_car_coord[1],
                        )
                        <= MAX_WALK_SEGMENT_METERS
                    ):
                        candidate_car_coord = last_car_coord
                        candidate_car_place = last_car_place
                    elif (
                        leg_start_place is not None
                        and getattr(leg_start_place, "linked_place_id", None)
                        is not None
                    ):
                        linked_p = place_by_id.get(
                            int(leg_start_place.linked_place_id)
                        )
                        if (
                            linked_p is not None
                            and haversine_meters(
                                leg_start_coord[0],
                                leg_start_coord[1],
                                linked_p.lat,
                                linked_p.lng,
                            )
                            <= MAX_WALK_SEGMENT_METERS
                        ):
                            candidate_car_coord = (linked_p.lat, linked_p.lng)
                            candidate_car_place = linked_p

                    if (
                        candidate_car_coord is not None
                        and haversine_meters(
                            leg_start_coord[0],
                            leg_start_coord[1],
                            candidate_car_coord[0],
                            candidate_car_coord[1],
                        )
                        > 5.0
                    ):
                        ret_walk = await calculate_walking_leg(
                            db,
                            leg_start_coord[0],
                            leg_start_coord[1],
                            candidate_car_coord[0],
                            candidate_car_coord[1],
                            h1_override=getattr(
                                leg_start_place, "elevation_m", None
                            )
                            if leg_start_place
                            else None,
                            h2_override=getattr(
                                candidate_car_place, "elevation_m", None
                            )
                            if candidate_car_place
                            else None,
                        )
                        return_to_car_min = ret_walk["walk_min"]
                        return_to_car_km = ret_walk["distance_km"]
                        return_to_car_warn = ret_walk["slope_warning"]
                        car_origin_coord = candidate_car_coord
                        car_origin_place = candidate_car_place

                pair_legs, _, pair_geoms = await fetch_osrm_legs_and_geometry(
                    [car_origin_coord, (place.lat, place.lng)],
                    db=db,
                )
                if pair_legs:
                    drive_min, dist_km = pair_legs[0]
                if pair_geoms:
                    leg_geom = pair_geoms[0]

                if return_to_car_min > 0:
                    drive_min += return_to_car_min
                    dist_km = round(dist_km + return_to_car_km, 2)
                    walk_back_pt = [leg_start_coord[0], leg_start_coord[1]]
                    if not leg_geom or leg_geom[0] != walk_back_pt:
                        leg_geom = [walk_back_pt] + list(leg_geom)

                last_car_coord = (place.lat, place.lng)
                last_car_place = place
                prev_was_walking = False
        else:
            if getattr(place, "transport_mode", "") != "walking":
                last_car_coord = (place.lat, place.lng)
                last_car_place = place
                prev_was_walking = False
            else:
                prev_was_walking = True

        is_pass_through = (
            getattr(place, "layer_category", "") == "waypoint"
            or getattr(place, "transport_mode", "") == "pass_through"
        )
        raw_dur = (
            0
            if is_pass_through
            else (
                place.planned_duration_min
                if place.planned_duration_min is not None
                else 60
            )
        )
        eff_dur = max(0, raw_dur)

        eta_min = current_min + drive_min
        etd_min = eta_min + eff_dur
        current_min = etd_min

        for pt in leg_geom:
            if not full_day_geometry or full_day_geometry[-1] != pt:
                full_day_geometry.append(pt)

        place_sunset = calculate_sunset_hhmm(place.lat, place.lng, target_date)
        sunset_min = parse_hhmm_to_minutes(place_sunset)
        has_conflict, conflict_type, conflict_reason = False, None, None

        if _is_airport_return_stop(place, day_number) and eta_min > AIRPORT_DEADLINE_WARN_MINUTES:
            has_conflict = True
            conflict_type = "airport_deadline"
            conflict_reason = (
                f"КРИТИЧЕСКИЙ ДЕДЛАЙН АЭРОПОРТА (14:30): прибытие в {minutes_to_hhmm(eta_min)} "
                f"(позже 14:15) — риск опоздания на сдачу авто и рейс!"
            )
        elif not place.force_keep_despite_conflict:
            if place.close_time and etd_min > parse_hhmm_to_minutes(place.close_time):
                has_conflict, conflict_type = True, "closing"
                conflict_reason = f"Не успеваем до закрытия ({place.close_time}, выезд в {minutes_to_hhmm(etd_min)})"
            if (
                not has_conflict
                and place.requires_daylight
                and (eta_min + 30 > sunset_min)
            ):
                has_conflict, conflict_type = True, "sunset"
                conflict_reason = (
                    f"Инфо: прибытие близко к закату ({place_sunset}), рекомендуем учесть сумерки"
                )

        rec_day, rec_km = (
            recommend_best_postpone_day(db, place, day_number)
            if has_conflict and conflict_type != "airport_deadline"
            else (None, None)
        )
        stop_schemas.append(
            RouteStopETASchema(
                place_id=place.id,
                name=place.name,
                lat=place.lat,
                lng=place.lng,
                eta=minutes_to_hhmm(eta_min),
                etd=minutes_to_hhmm(etd_min),
                planned_duration_min=raw_dur,
                effective_duration_min=eff_dur,
                drive_from_prev_min=drive_min,
                distance_from_prev_km=dist_km,
                transport_mode=stop_transport,
                elevation_gain_m=elev_gain,
                slope_warning=slope_warn,
                return_to_car_min=return_to_car_min,
                return_to_car_km=return_to_car_km,
                return_to_car_warning=return_to_car_warn,
                prev_place_id=leg_start_place.id if leg_start_place else None,
                prev_place_name=leg_start_place.name if leg_start_place else None,
                leg_coords=leg_geom,
                sunset_time=place_sunset,
                close_time=place.close_time,
                requires_daylight=place.requires_daylight,
                has_conflict=has_conflict,
                conflict_type=conflict_type,
                conflict_reason=conflict_reason,
                recommended_postpone_day=rec_day,
                recommended_postpone_detour_km=rec_km,
            )
        )

    total_drive_min = sum(s.drive_from_prev_min for s in stop_schemas)
    total_distance_km = round(
        sum(s.distance_from_prev_km for s in stop_schemas), 2
    )

    detour_delta_min, detour_delta_km = 0, 0.0
    if preview_place_id is not None and len(stops_to_route) > len(base_stops):
        base_res = await calculate_day_route(
            db=db,
            day_number=day_number,
            start_time=start_time,
            start_lat=start_lat,
            start_lng=start_lng,
            active_place_ids=[p.id for p in base_stops],
            preview_place_id=None,
        )
        detour_delta_min = max(0, total_drive_min - base_res.total_drive_min)
        detour_delta_km = round(
            max(0.0, total_distance_km - base_res.total_distance_km), 2
        )

    day_warnings: list[str] = [
        s.conflict_reason
        for s in stop_schemas
        if s.has_conflict and s.conflict_reason
    ]
    if any(s.conflict_type == "airport_deadline" for s in stop_schemas):
        day_warnings.insert(
            0,
            "ВНИМАНИЕ: ВЫ ОПАЗДЫВАЕТЕ В АЭРОПОРТ БРАТИСЛАВЫ (возврат машины к 14:30)! Отключите часть точек Дня 8.",
        )

    return CalculateRouteResponse(
        day_number=day_number,
        date_str=target_date.isoformat(),
        sunset_time=day_sunset,
        total_drive_min=total_drive_min,
        total_distance_km=total_distance_km,
        detour_delta_min=detour_delta_min,
        detour_delta_km=detour_delta_km,
        geometry_coords=full_day_geometry,
        stops=stop_schemas,
        warnings=day_warnings,
    )
