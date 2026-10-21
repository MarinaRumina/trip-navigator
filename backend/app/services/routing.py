"""Сервис маршрутизации OSRM, контекстного обхода автобанов (`context.md`), пеших переходов с рельефом и закона сохранения автомобиля.

Выполняет:
- Парсинг правил прокладки маршрута из `context.md` (`avoid_highways: true`, региональные трассы `507`, `61`, `9` и др.)
  и построение дорожных сегментов в обход автобанов (`D1`/`R1`).
- Закон сохранения автомобиля («Парковка -> Пешком к объекту -> Возврат пешком на ТУ ЖЕ парковку -> Выезд дальше»):
  1) Запрет пеших переходов $> 2.0\\text{ км}$ по междугородним трассам (и $> 600\\text{ м}$ у аэропортов):
     автоматическое включение связанной парковки (`< 1 км`) перед пешим объектом или переключение сегмента на `driving`.
  2) Обязательный пеший возврат от последней пешей точки $W_k$ обратно к припаркованной машине $P_{\\text{park}}$
     перед следующим автомобильным сегментом $D_{\\text{next}}$, с расчетом рельефа и стартом авто-сегмента строго от $P_{\\text{park}}$.
- Контроль закрытия объектов (`closing`), светового дня (`sunset`) и дедлайна аэропорта Братиславы (`14:30`, порог `14:15`).
"""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo
import httpx
from astral import Observer
from astral.sun import sun
from sqlalchemy.orm import Session

from app.config import DEFAULT_START_DATE, DEFAULT_TRIP_SLUG, OSRM_BASE_URL, get_trip_dir
from app.models import Place, TripSettings
from app.schemas import CalculateRouteResponse, RouteStopETASchema
from app.services.context_routing import (
    fetch_osrm_subchain,
    parse_context_routing_rules,
    select_corridor_via_points,
)
from app.services.elevation_walking import calculate_walking_leg
from app.services.geo_insert import (
    build_leg_cache_key,
    find_optimal_insertion_for_day,
    get_cached_leg,
    normalize_day_sort_orders,
    save_cached_leg,
    shift_day_sort_orders_for_insertion,
    suggest_insertions_across_days,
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
    "is_regional_scenic_waypoint",
    "minutes_to_hhmm",
    "normalize_day_sort_orders",
    "parse_hhmm_to_minutes",
    "recommend_best_postpone_day",
    "resolve_day_origin",
    "save_cached_leg",
    "shift_day_sort_orders_for_insertion",
    "suggest_insertions_across_days",
]

SLOVAKIA_TZ = ZoneInfo("Europe/Bratislava")
PROXIMITY_WALK_METERS = 300.0
MAX_INTERCITY_WALK_METERS = 2000.0
MAX_AIRPORT_WALK_METERS = 600.0
NEARBY_PARKING_RADIUS_METERS = 1000.0
RETURN_TO_CAR_MIN_DISTANCE_METERS = 50.0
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
    """Проверяет, является ли точка региональной живописной трассой (требующей обхода автобанов)."""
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


async def fetch_osrm_legs_and_geometry(
    coords: list[tuple[float, float]],
    db: Session | None = None,
    avoid_motorway: bool = False,
    prefer_roads: list[str] | None = None,
    day_waypoints: list[Place] | None = None,
) -> tuple[list[tuple[int, float]], list[list[float]], list[list[list[float]]]]:
    """Запрашивает у OSRM время, дистанцию и полилинию каждого сегмента (`A -> B`) с поддержкой региональных коридоров."""
    if len(coords) < 2:
        return [], [[lat, lng] for lat, lng in coords], []

    road_list = prefer_roads or (["504", "507", "61", "9"] if avoid_motorway else [])
    has_corridor_vias = False
    per_pair_vias: list[list[tuple[float, float]]] = []
    for i in range(len(coords) - 1):
        lat1, lng1 = coords[i]
        lat2, lng2 = coords[i + 1]
        vias = (
            select_corridor_via_points(
                lat1,
                lng1,
                lat2,
                lng2,
                road_list,
                day_waypoints=day_waypoints,
                haversine_fn=haversine_meters,
            )
            if avoid_motorway
            else []
        )
        if vias:
            has_corridor_vias = True
        per_pair_vias.append(vias)

    mode_suffix = ":avoid_motorway" if avoid_motorway else ""

    if db is not None:
        cached_legs: list[tuple[int, float]] = []
        cached_geoms: list[list[list[float]]] = []
        all_cached = True
        for i in range(len(coords) - 1):
            lat1, lng1 = coords[i]
            lat2, lng2 = coords[i + 1]
            pair_suffix = ":scenic_corridor" if per_pair_vias[i] else mode_suffix
            hit = get_cached_leg(db, lat1, lng1, lat2, lng2, mode_suffix=pair_suffix)
            if hit is None and pair_suffix == ":avoid_motorway":
                hit = get_cached_leg(db, lat1, lng1, lat2, lng2, mode_suffix="")
            if hit is None:
                all_cached = False
                break
            drive_m, dist_k, seg_geom = hit
            cached_legs.append((drive_m, dist_k))
            cached_geoms.append(
                seg_geom if len(seg_geom) >= 2 else [[lat1, lng1], [lat2, lng2]]
            )

        if all_cached and len(cached_legs) == len(coords) - 1:
            full_cached_geom: list[list[float]] = []
            for seg in cached_geoms:
                for pt in seg:
                    if not full_cached_geom or full_cached_geom[-1] != pt:
                        full_cached_geom.append(pt)
            return cached_legs, full_cached_geom, cached_geoms

    # Если есть промежуточные точки региональных трасс (например, Трасса 507/504),
    # запрашиваем каждый сегмент с его via-точками отдельно или единым списком
    if not has_corridor_vias:
        coord_str = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in coords)
        exclude_param = "&exclude=motorway" if avoid_motorway else ""
        url = (
            f"{OSRM_BASE_URL}/route/v1/driving/{coord_str}"
            f"?overview=full&geometries=geojson&steps=true{exclude_param}"
        )

        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(url)
                if resp.status_code == 400 and avoid_motorway:
                    fallback_url = (
                        f"{OSRM_BASE_URL}/route/v1/driving/{coord_str}"
                        "?overview=full&geometries=geojson&steps=true"
                    )
                    resp = await client.get(fallback_url)
                resp.raise_for_status()
                data = resp.json()
                if data.get("code") == "Ok" and data.get("routes"):
                    route = data["routes"][0]
                    legs: list[tuple[int, float]] = []
                    per_leg_geoms: list[list[list[float]]] = []
                    for idx, leg in enumerate(route.get("legs", [])):
                        dist_m = float(leg.get("distance", 0.0))
                        dur_s = float(leg.get("duration", 0.0))
                        drive_m = (
                            max(1, round(dur_s / 60.0))
                            if dist_m >= PROXIMITY_WALK_METERS
                            else 0
                        )
                        dist_km_val = round(dist_m / 1000.0, 2)
                        legs.append((drive_m, dist_km_val))
                        step_pts: list[list[float]] = []
                        for st in leg.get("steps", []):
                            for pt in st.get("geometry", {}).get("coordinates", []):
                                latlng = [pt[1], pt[0]]
                                if not step_pts or step_pts[-1] != latlng:
                                    step_pts.append(latlng)
                        if len(step_pts) < 2 and idx + 1 < len(coords):
                            step_pts = [
                                [coords[idx][0], coords[idx][1]],
                                [coords[idx + 1][0], coords[idx + 1][1]],
                            ]
                        per_leg_geoms.append(step_pts)
                        if db is not None and idx + 1 < len(coords):
                            save_cached_leg(
                                db,
                                coords[idx][0],
                                coords[idx][1],
                                coords[idx + 1][0],
                                coords[idx + 1][1],
                                drive_m,
                                dist_km_val,
                                step_pts,
                                mode_suffix=mode_suffix,
                            )
                    raw_geom = route.get("geometry", {}).get("coordinates", [])
                    full_geom = [[pt[1], pt[0]] for pt in raw_geom]
                    if len(legs) == len(coords) - 1:
                        return legs, full_geom, per_leg_geoms
        except Exception:
            pass

    legs_fallback: list[tuple[int, float]] = []
    per_leg_fallback: list[list[list[float]]] = []
    speed_kmh = 48.0 if avoid_motorway else 55.0
    for i in range(len(coords) - 1):
        lat1, lng1 = coords[i]
        lat2, lng2 = coords[i + 1]
        vias = per_pair_vias[i]
        pair_suffix = ":scenic_corridor" if vias else mode_suffix

        if db is not None:
            hit = get_cached_leg(db, lat1, lng1, lat2, lng2, mode_suffix=pair_suffix)
            if hit is None and pair_suffix == ":avoid_motorway":
                hit = get_cached_leg(db, lat1, lng1, lat2, lng2, mode_suffix="")
            if hit is not None:
                legs_fallback.append((hit[0], hit[1]))
                per_leg_fallback.append(hit[2])
                continue

        if vias:
            sub_res = await fetch_osrm_subchain([(lat1, lng1), *vias, (lat2, lng2)])
            if sub_res is not None:
                drive_min, dist_km, seg_pts = sub_res
                legs_fallback.append((drive_min, dist_km))
                per_leg_fallback.append(seg_pts)
                if db is not None:
                    save_cached_leg(
                        db,
                        lat1,
                        lng1,
                        lat2,
                        lng2,
                        drive_min,
                        dist_km,
                        seg_pts,
                        mode_suffix=pair_suffix,
                    )
                continue

        chain_pts = [(lat1, lng1), *vias, (lat2, lng2)]
        raw_m = sum(
            haversine_meters(
                chain_pts[k][0],
                chain_pts[k][1],
                chain_pts[k + 1][0],
                chain_pts[k + 1][1],
            )
            for k in range(len(chain_pts) - 1)
        )
        dist_km = round((raw_m / 1000.0) * 1.28, 2)
        drive_min = (
            max(1, round((dist_km / speed_kmh) * 60.0))
            if raw_m >= PROXIMITY_WALK_METERS
            else 0
        )
        seg_pts = [[pt[0], pt[1]] for pt in chain_pts]
        legs_fallback.append((drive_min, dist_km))
        per_leg_fallback.append(seg_pts)
        if db is not None:
            save_cached_leg(
                db,
                lat1,
                lng1,
                lat2,
                lng2,
                drive_min,
                dist_km,
                seg_pts,
                mode_suffix=pair_suffix,
            )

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
            >= PROXIMITY_WALK_METERS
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


def _ensure_parking_before_long_walks(
    db: Session,
    stops: list[Place],
    day_places: list[Place],
    origin_coord: tuple[float, float] | None,
    persist_activation: bool = False,
) -> list[Place]:
    """Гарантирует наличие активной парковки перед точкой `walking`, если до неё > 2.0 км.

    Если для точки с `transport_mode == "walking"` расстояние от предыдущей активной точки превышает 2.0 км,
    ищет связанную (`linked_place_id`) или ближайшую (`<= 1.0 км`) точку со слоем `parking` в том же дне
    и автоматически включает/вставляет её непосредственно перед пешим объектом.
    Также следит, чтобы парковка всегда стояла ПЕРЕД своим связанным пешим объектом.
    """
    result: list[Place] = []
    active_ids = {p.id for p in stops}
    day_parkings = [p for p in day_places if p.layer_category == "parking"]
    db_changed = False

    for place in stops:
        prev_coord = (
            (result[-1].lat, result[-1].lng) if result else origin_coord
        )
        mode = getattr(place, "transport_mode", None) or "driving"
        if mode == "walking" and place.layer_category not in ("parking", "waypoint"):
            dist_prev = (
                haversine_meters(prev_coord[0], prev_coord[1], place.lat, place.lng)
                if prev_coord is not None
                else 99999.0
            )
            if dist_prev > MAX_INTERCITY_WALK_METERS:
                # Ищем связанную или ближайшую парковку в радиусе <= 1 км
                cand_park = next(
                    (
                        pk
                        for pk in day_parkings
                        if pk.id == getattr(place, "linked_place_id", None)
                        or getattr(pk, "linked_place_id", None) == place.id
                    ),
                    None,
                )
                if cand_park is None:
                    nearby_parks = [
                        pk
                        for pk in day_parkings
                        if haversine_meters(pk.lat, pk.lng, place.lat, place.lng)
                        <= NEARBY_PARKING_RADIUS_METERS
                    ]
                    if nearby_parks:
                        nearby_parks.sort(
                            key=lambda pk: haversine_meters(
                                pk.lat, pk.lng, place.lat, place.lng
                            )
                        )
                        cand_park = nearby_parks[0]

                if cand_park is not None and cand_park.id not in active_ids:
                    result.append(cand_park)
                    active_ids.add(cand_park.id)
                    if persist_activation and not cand_park.is_active_in_route:
                        cand_park.is_active_in_route = True
                        db_changed = True

        result.append(place)

    # Если связанная парковка оказалась сразу ПОСЛЕ своего пешего объекта, меняем их местами
    i = 0
    while i < len(result) - 1:
        cur_p = result[i]
        nxt_p = result[i + 1]
        if (
            cur_p.layer_category != "parking"
            and nxt_p.layer_category == "parking"
            and (
                getattr(cur_p, "linked_place_id", None) == nxt_p.id
                or getattr(nxt_p, "linked_place_id", None) == cur_p.id
                or haversine_meters(cur_p.lat, cur_p.lng, nxt_p.lat, nxt_p.lng) <= 800.0
            )
        ):
            result[i], result[i + 1] = nxt_p, cur_p
            i += 2
            continue
        i += 1

    if db_changed:
        db.commit()

    return result


def _resolve_effective_stop_modes(
    stops: list[Place],
    origin_coord: tuple[float, float] | None,
    origin_place: Place | None,
) -> list[str]:
    """Определяет фактический режим достижения каждой точки с защитой от междугородних пеших переходов (> 2 км)."""
    modes: list[str] = []
    for idx, place in enumerate(stops):
        prev_pl = stops[idx - 1] if idx > 0 else origin_place
        prev_coord = (
            (prev_pl.lat, prev_pl.lng)
            if prev_pl is not None
            else (origin_coord if idx == 0 else None)
        )
        mode = getattr(place, "transport_mode", None) or "driving"
        cat = getattr(place, "layer_category", "")

        if cat == "waypoint":
            mode = "pass_through"
        elif cat == "parking":
            mode = "driving"
        elif (
            prev_pl is not None
            and getattr(prev_pl, "layer_category", "") == "parking"
            and haversine_meters(prev_pl.lat, prev_pl.lng, place.lat, place.lng)
            <= NEARBY_PARKING_RADIUS_METERS
        ):
            mode = "walking"

        if mode == "walking":
            if prev_coord is None:
                mode = "driving"
            else:
                dist_m = haversine_meters(
                    prev_coord[0], prev_coord[1], place.lat, place.lng
                )
                if cat == "logistics" and dist_m > MAX_AIRPORT_WALK_METERS:
                    mode = "driving"
                elif dist_m > MAX_INTERCITY_WALK_METERS:
                    mode = "driving"

        modes.append(mode)
    return modes


async def calculate_day_route(
    db: Session,
    day_number: int,
    start_time: str = "09:00",
    start_lat: float | None = None,
    start_lng: float | None = None,
    active_place_ids: list[int] | None = None,
    preview_place_id: int | None = None,
) -> CalculateRouteResponse:
    """Рассчитывает маршрут дня с обходом автобанов, пешим временем с высотами и возвратом на парковку к машине."""
    settings = db.query(TripSettings).first()
    trip_slug = settings.slug if settings and settings.slug else DEFAULT_TRIP_SLUG
    trip_dir = get_trip_dir(trip_slug, create_if_missing=False)
    context_rules = parse_context_routing_rules(trip_dir, day_number=day_number)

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

    base_stops = _ensure_parking_before_long_walks(
        db,
        base_stops,
        day_places,
        origin_coord=preliminary_origin,
        persist_activation=(active_place_ids is None and preview_place_id is None),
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
            stops_to_route = _ensure_parking_before_long_walks(
                db,
                stops_to_route,
                day_places,
                origin_coord=preliminary_origin,
                persist_activation=False,
            )

    origin_coord, origin_place = resolve_day_origin(
        db,
        day_number,
        target_date,
        stops_to_route[0] if stops_to_route else None,
        start_lat,
        start_lng,
    )
    has_scenic_waypoint = bool(context_rules["avoid_highways"]) or any(
        is_regional_scenic_waypoint(p) for p in stops_to_route
    )
    day_waypoints = [p for p in day_places if p.layer_category == "waypoint"]

    effective_modes = _resolve_effective_stop_modes(
        stops_to_route, origin_coord, origin_place
    )

    # Отслеживаем точку, где припаркована машина перед каждой пешей прогулкой
    parked_car_place: Place | None = origin_place
    parked_car_coord: tuple[float, float] | None = origin_coord

    current_min = parse_hhmm_to_minutes(start_time)
    stop_schemas: list[RouteStopETASchema] = []
    full_day_geometry: list[list[float]] = []

    ref_lat = stops_to_route[0].lat if stops_to_route else 48.8
    ref_lng = stops_to_route[0].lng if stops_to_route else 19.5
    day_sunset = calculate_sunset_hhmm(ref_lat, ref_lng, target_date)

    for idx, place in enumerate(stops_to_route):
        stop_transport = effective_modes[idx]
        prev_mode = effective_modes[idx - 1] if idx > 0 else "driving"

        # Если текущий переход НЕ пеший, а предыдущий был пешим — машина выезжает СТРОГО с парковки (parked_car_coord)!
        if idx == 0:
            leg_start_coord = origin_coord
            leg_start_place = origin_place
        elif stop_transport != "walking" and prev_mode == "walking" and parked_car_coord is not None:
            leg_start_coord = parked_car_coord
            leg_start_place = parked_car_place
        else:
            leg_start_place = stops_to_route[idx - 1]
            leg_start_coord = (leg_start_place.lat, leg_start_place.lng)

        drive_min = 0
        dist_km = 0.0
        elev_gain = 0
        slope_warn: str | None = None
        leg_geom: list[list[float]] = []

        if leg_start_coord is not None:
            if stop_transport == "walking":
                walk_info = await calculate_walking_leg(
                    db, leg_start_coord[0], leg_start_coord[1], place.lat, place.lng
                )
                drive_min = walk_info["walk_min"]
                dist_km = walk_info["distance_km"]
                elev_gain = walk_info["elevation_gain_m"]
                slope_warn = walk_info["slope_warning"]
                leg_geom = [
                    [leg_start_coord[0], leg_start_coord[1]],
                    [place.lat, place.lng],
                ]
            else:
                pair_legs, _, pair_geoms = await fetch_osrm_legs_and_geometry(
                    [leg_start_coord, (place.lat, place.lng)],
                    db=db,
                    avoid_motorway=has_scenic_waypoint,
                    prefer_roads=context_rules["prefer_roads"],
                    day_waypoints=day_waypoints,
                )
                if pair_legs:
                    drive_min, dist_km = pair_legs[0]
                if pair_geoms:
                    leg_geom = pair_geoms[0]

        # Если мы приехали на точку на транспорте, либо это парковка / пункт выдачи авто (logistics), машина теперь находится здесь
        if (
            stop_transport != "walking"
            or place.layer_category in ("parking", "logistics")
        ):
            parked_car_place = place
            parked_car_coord = (place.lat, place.lng)

        raw_dur = (
            0
            if stop_transport == "pass_through"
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

        # Проверяем, нужно ли после осмотра этой пешей точки вернуться пешком к припаркованной машине:
        # 1) если следующая точка требует транспорта (не walking), ИЛИ
        # 2) если это последняя точка дня, мы шли от парковки, и это не ночлег/ужин.
        return_to_car_min = 0
        return_to_car_km = 0.0
        return_to_car_warning: str | None = None

        next_requires_car = (
            idx + 1 < len(stops_to_route) and effective_modes[idx + 1] != "walking"
        ) or (
            idx == len(stops_to_route) - 1
            and parked_car_place is not None
            and parked_car_place.layer_category == "parking"
            and place.layer_category not in ("hotel", "meal")
        )

        if (
            stop_transport == "walking"
            and place.layer_category != "logistics"
            and next_requires_car
            and parked_car_coord is not None
            and haversine_meters(
                place.lat, place.lng, parked_car_coord[0], parked_car_coord[1]
            )
            > RETURN_TO_CAR_MIN_DISTANCE_METERS
        ):
            ret_walk = await calculate_walking_leg(
                db, place.lat, place.lng, parked_car_coord[0], parked_car_coord[1]
            )
            return_to_car_min = ret_walk["walk_min"]
            return_to_car_km = ret_walk["distance_km"]
            ret_m = int(round(return_to_car_km * 1000))
            ret_slope = (
                f", {ret_walk['slope_warning']}"
                if ret_walk.get("slope_warning")
                else ""
            )
            car_name = (
                parked_car_place.name if parked_car_place is not None else "Парковка"
            )
            return_to_car_warning = (
                f"🚶 Возврат на парковку к машине ({car_name}): "
                f"+{return_to_car_min} мин ({ret_m} м{ret_slope})"
            )
            current_min += return_to_car_min
            if leg_geom:
                leg_geom = [
                    *leg_geom,
                    [parked_car_coord[0], parked_car_coord[1]],
                ]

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
                f"⚠️ КРИТИЧЕСКИЙ ДЕДЛАЙН АЭРОПОРТА (14:30): прибытие в {minutes_to_hhmm(eta_min)} "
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
                return_to_car_warning=return_to_car_warning,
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

    total_drive_min = sum(
        s.drive_from_prev_min + s.return_to_car_min for s in stop_schemas
    )
    total_distance_km = round(
        sum(s.distance_from_prev_km + s.return_to_car_km for s in stop_schemas), 2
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
            "⚠️ ВНИМАНИЕ: ВЫ ОПАЗДЫВАЕТЕ В АЭРОПОРТ БРАТИСЛАВЫ (возврат машины к 14:30)! Отключите часть точек Дня 8.",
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
