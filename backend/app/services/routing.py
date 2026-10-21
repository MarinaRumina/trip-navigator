"""Сервис маршрутизации OSRM (с обходом автобанов D1 на региональных трассах), пеших переходов с рельефом и детекции конфликтов.

Выполняет:
- Запрос дорожной геометрии и времени через OSRM API с поддержкой `exclude=motorway`
  при наличии активных точек слоя `waypoint` («Пути переездов / Трассы», напр. `Трасса 507`, `Трасса 9`, `Трасса 61`).
- Честный расчет пеших переходов (`transport_mode == "walking"` или `Парковка -> Объект`)
  через `elevation_walking.py` (Open-Meteo Elevation API, скорость $3.5\\text{ км/ч}$, правило Нейсмита).
- Умный старт дня (от `Day N-1` или первой точки `Day 1`), симуляцию What-If и проверку:
  * Закрытия объекта (`closing`),
  * Светового дня / заката (`sunset`),
  * Критического дедлайна возврата авто в Аэропорт Братиславы в День 8 до `14:30` (порог тревоги `ETA > 14:15`, `airport_deadline`).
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
    """Проверяет, является ли точка региональной живописной трассой (требующей обхода автобана D1)."""
    if place is None:
        return False
    if getattr(place, "layer_category", "") == "waypoint" or getattr(place, "transport_mode", "") == "pass_through":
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
        for w in ("аэропорт", "letisko", "bts", "edencars", "возврат авто", "возврат машины", "[финиш")
    )


async def fetch_osrm_legs_and_geometry(
    coords: list[tuple[float, float]],
    db: Session | None = None,
    avoid_motorway: bool = False,
) -> tuple[list[tuple[int, float]], list[list[float]], list[list[list[float]]]]:
    """Запрашивает у OSRM время, дистанцию и полилинию каждого сегмента (`A -> B`) с поддержкой `exclude=motorway`."""
    if len(coords) < 2:
        return [], [[lat, lng] for lat, lng in coords], []

    mode_suffix = ":avoid_motorway" if avoid_motorway else ""

    if db is not None:
        cached_legs: list[tuple[int, float]] = []
        cached_geoms: list[list[list[float]]] = []
        all_cached = True
        for i in range(len(coords) - 1):
            lat1, lng1 = coords[i]
            lat2, lng2 = coords[i + 1]
            hit = get_cached_leg(db, lat1, lng1, lat2, lng2, mode_suffix=mode_suffix)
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
        if db is not None:
            hit = get_cached_leg(db, lat1, lng1, lat2, lng2, mode_suffix=mode_suffix)
            if hit is not None:
                legs_fallback.append((hit[0], hit[1]))
                per_leg_fallback.append(hit[2])
                continue
        raw_m = haversine_meters(lat1, lng1, lat2, lng2)
        dist_km = round((raw_m / 1000.0) * 1.35, 2)
        drive_min = (
            max(1, round((dist_km / speed_kmh) * 60.0))
            if raw_m >= PROXIMITY_WALK_METERS
            else 0
        )
        seg_pts = [[lat1, lng1], [lat2, lng2]]
        legs_fallback.append((drive_min, dist_km))
        per_leg_fallback.append(seg_pts)
        if db is not None:
            save_cached_leg(
                db, lat1, lng1, lat2, lng2, drive_min, dist_km, seg_pts, mode_suffix=mode_suffix
            )

    return legs_fallback, [[lat, lng] for lat, lng in coords], per_leg_fallback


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


async def calculate_day_route(
    db: Session,
    day_number: int,
    start_time: str = "09:00",
    start_lat: float | None = None,
    start_lng: float | None = None,
    active_place_ids: list[int] | None = None,
    preview_place_id: int | None = None,
) -> CalculateRouteResponse:
    """Рассчитывает маршрут дня с обходом автобанов для трасс, пешим временем с высотами и проверкой дедлайна BTS."""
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
    has_origin = origin_coord is not None
    has_scenic_waypoint = any(is_regional_scenic_waypoint(p) for p in stops_to_route)

    coords = ([origin_coord] if origin_coord else []) + [
        (p.lat, p.lng) for p in stops_to_route
    ]
    legs, geometry, per_leg_geoms = await fetch_osrm_legs_and_geometry(
        coords, db=db, avoid_motorway=has_scenic_waypoint
    )

    detour_delta_min, detour_delta_km = 0, 0.0
    if preview_place_id is not None and len(stops_to_route) > len(base_stops):
        base_has_scenic = any(is_regional_scenic_waypoint(p) for p in base_stops)
        base_coords = ([origin_coord] if origin_coord else []) + [
            (p.lat, p.lng) for p in base_stops
        ]
        base_legs, _, _ = await fetch_osrm_legs_and_geometry(
            base_coords, db=db, avoid_motorway=base_has_scenic
        )
        detour_delta_min = max(
            0, sum(m for m, _ in legs) - sum(m for m, _ in base_legs)
        )
        detour_delta_km = round(
            max(0.0, sum(k for _, k in legs) - sum(k for _, k in base_legs)), 2
        )

    current_min = parse_hhmm_to_minutes(start_time)
    stop_schemas: list[RouteStopETASchema] = []
    ref_lat = stops_to_route[0].lat if stops_to_route else 48.8
    ref_lng = stops_to_route[0].lng if stops_to_route else 19.5
    day_sunset = calculate_sunset_hhmm(ref_lat, ref_lng, target_date)

    for idx, place in enumerate(stops_to_route):
        leg_idx = idx if has_origin else idx - 1
        drive_min, dist_km = (
            legs[leg_idx] if 0 <= leg_idx < len(legs) else (0, 0.0)
        )
        leg_geom = (
            per_leg_geoms[leg_idx] if 0 <= leg_idx < len(per_leg_geoms) else []
        )
        prev_pl = stops_to_route[idx - 1] if idx > 0 else origin_place
        prev_coord = (
            (prev_pl.lat, prev_pl.lng)
            if prev_pl
            else (origin_coord if idx == 0 else None)
        )

        # Определяем режим движения (driving | walking | pass_through) и перепад высот для пеших участков
        stop_transport = getattr(place, "transport_mode", None) or "driving"
        if getattr(place, "layer_category", "") == "waypoint":
            stop_transport = "pass_through"
        elif (
            prev_pl is not None
            and getattr(prev_pl, "layer_category", "") == "parking"
            and haversine_meters(prev_pl.lat, prev_pl.lng, place.lat, place.lng) <= 800.0
        ):
            stop_transport = "walking"

        elev_gain = 0
        slope_warn: str | None = None
        if stop_transport == "walking" and prev_coord is not None and 0 <= leg_idx < len(legs):
            walk_info = await calculate_walking_leg(
                db, prev_coord[0], prev_coord[1], place.lat, place.lng
            )
            drive_min = walk_info["walk_min"]
            dist_km = walk_info["distance_km"]
            elev_gain = walk_info["elevation_gain_m"]
            slope_warn = walk_info["slope_warning"]
            leg_geom = [[prev_coord[0], prev_coord[1]], [place.lat, place.lng]]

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

        place_sunset = calculate_sunset_hhmm(place.lat, place.lng, target_date)
        sunset_min = parse_hhmm_to_minutes(place_sunset)
        has_conflict, conflict_type, conflict_reason = False, None, None

        # Строгий контроль дедлайна возврата авто в аэропорт Братиславы (День 8 до 14:30, предупреждение при ETA > 14:15)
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
                prev_place_id=prev_pl.id if prev_pl else None,
                prev_place_name=prev_pl.name if prev_pl else None,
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
        total_drive_min=sum(s.drive_from_prev_min for s in stop_schemas),
        total_distance_km=round(
            sum(s.distance_from_prev_km for s in stop_schemas), 2
        ),
        detour_delta_min=detour_delta_min,
        detour_delta_km=detour_delta_km,
        geometry_coords=geometry,
        stops=stop_schemas,
        warnings=day_warnings,
    )
