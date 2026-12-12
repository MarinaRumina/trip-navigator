"""Географически-независимый (Geography-Agnostic) резолвер координат, часового пояса и остановок Дня N для сводки погоды и брифинга.

Полностью исключает любые зашитые координаты конкретной страны/региона (включая старый фоллбэк Словакии `48.9, 19.5`)
и объединяет работу со списком остановок в двух режимах:
- Городской / гибридный режим v2 (`trip_mode == 'city'` или наличие `TripDay` с `DayStop`):
  читает реальные остановки `day_stops` в порядке `order_index` через `recalculate_day_timeline`,
  используя `calculated_eta` / `fixed_time_slot` / гибкие окна и дистанции `RouteLeg`, а также реальный `TripDay.day_start_time`
  (либо честный режим «Свободный график» вместо фейкового `09:00`).
- Автомобильный режим v1 (`trip_mode == 'roadtrip'` без `day_stops`):
  читает точки дня через `calculate_day_route`.

Приоритет определения опорных координат погоды и заката для Дня N:
1. Медианные координаты остановок `DayStop` (или активных точек `Place.day_number == day_number`) выбранного дня;
2. Координаты активной подтвержденной брони жилья (`accommodation`) или аэропорта/вокзала на эту дату;
3. Медианные координаты всех не удаленных точек поездки (`Place.is_deleted == False`);
4. Базовые координаты города поездки (`TripSettings.base_lat` / `base_lng`) или геокодирование названия города/страны/поездки
   (`CITY_PRESETS` -> бесплатный Nominatim).
"""

from datetime import date, datetime
import statistics
from typing import Any, Optional
from zoneinfo import ZoneInfo
from sqlalchemy.orm import Session

from app.config import DEFAULT_START_DATE
from app.models import Booking, DayStop, Place, TripDay, TripSettings, WeatherCache
from app.schemas import CalculateRouteResponse, RouteStopETASchema
from app.services.city_presets import CITY_PRESETS, infer_timezone_from_coords, search_city_presets
from app.services.routing import calculate_day_route, get_trip_day_date


def resolve_trip_timezone_obj(settings: Optional[TripSettings], fallback_coords: Optional[tuple[float, float]] = None) -> ZoneInfo:
    """Возвращает объект `ZoneInfo` часового пояса поездки без географического хардкода."""
    tz_name = (getattr(settings, "timezone", None) or "").strip()
    if tz_name:
        try:
            return ZoneInfo(tz_name)
        except Exception:
            pass
    if fallback_coords is not None:
        inferred = infer_timezone_from_coords(fallback_coords[0], fallback_coords[1])
        try:
            return ZoneInfo(inferred)
        except Exception:
            pass
    return ZoneInfo("UTC")


def _median_coords(points: list[tuple[float, float]]) -> Optional[tuple[float, float]]:
    """Вычисляет устойчивую медианную точку `(median_lat, median_lng)` по списку координат."""
    valid = [
        (float(lat), float(lng))
        for lat, lng in points
        if lat is not None and lng is not None and (-90.0 <= float(lat) <= 90.0) and (-180.0 <= float(lng) <= 180.0)
    ]
    if not valid:
        return None
    med_lat = float(statistics.median(p[0] for p in valid))
    med_lng = float(statistics.median(p[1] for p in valid))
    return (med_lat, med_lng)


def _match_local_city_preset_sync(query_text: str) -> Optional[tuple[float, float]]:
    """Мгновенно ищет координаты в локальном справочнике `CITY_PRESETS` по названию города/поездки."""
    raw = (query_text or "").strip().lower()
    if not raw:
        return None
    tokens = [tok.strip(" ,.-—()[]") for tok in raw.split() if len(tok.strip(" ,.-—()[]")) >= 3]
    candidates_to_check = [raw, *tokens]
    for cand in candidates_to_check:
        if not cand or cand.isdigit():
            continue
        for item in CITY_PRESETS:
            city_low = item["city"].lower()
            country_low = item["country"].lower()
            aliases_low = item["aliases"].lower()
            if (
                cand == city_low
                or cand == country_low
                or city_low in cand
                or cand in aliases_low.split()
            ):
                return (float(item["lat"]), float(item["lng"]))
    return None


async def resolve_day_reference_coordinates(
    db: Session,
    day_number: int,
    trip_date_str: str,
    day_stop_coords: Optional[list[tuple[float, float]]] = None,
) -> tuple[float, float]:
    """Определяет точные координаты региона Дня N строго по данным самой поездки (без хардкода Словакии).

    Порядок приоритета:
    1. Координаты остановок `DayStop` (или точек дня) выбранного дня;
    2. Координаты активной брони жилья (`accommodation`) или аэропорта/вокзала на дату `trip_date_str`;
    3. Медианные координаты всех не удаленных `places` этой поездки (`is_deleted == False`);
    4. `TripSettings.base_lat / base_lng` либо геокодирование `base_city_name` / `country` / `TripSettings.name`
       (с сохранением найденных `base_lat` / `base_lng` в `TripSettings`, чтобы не повторять запрос).
    """
    # 1. Координаты запланированных остановок выбранного дня
    if day_stop_coords:
        med = _median_coords(day_stop_coords)
        if med is not None:
            return med

    trip_day = db.query(TripDay).filter(TripDay.day_number == day_number).first()
    places_by_id = {
        p.id: p
        for p in db.query(Place).filter(Place.is_deleted.is_(False)).all()
    }
    bookings_all = (
        db.query(Booking)
        .filter(Booking.status != "cancelled")
        .order_by(Booking.id.asc())
        .all()
    )
    bookings_by_id = {b.id: b for b in bookings_all}

    if trip_day is not None:
        raw_day_stops = (
            db.query(DayStop)
            .filter(DayStop.day_id == trip_day.id)
            .order_by(DayStop.order_index.asc(), DayStop.id.asc())
            .all()
        )
        extracted_stop_pts: list[tuple[float, float]] = []
        for st in raw_day_stops:
            if st.place_id and st.place_id in places_by_id:
                pl = places_by_id[st.place_id]
                extracted_stop_pts.append((float(pl.lat), float(pl.lng)))
            elif st.booking_id and st.booking_id in bookings_by_id:
                bk = bookings_by_id[st.booking_id]
                if bk.lat is not None and bk.lng is not None:
                    extracted_stop_pts.append((float(bk.lat), float(bk.lng)))
        med_stops = _median_coords(extracted_stop_pts)
        if med_stops is not None:
            return med_stops

    # Для legacy roadtrip проверяем активные точки дня Place.day_number == day_number
    legacy_day_pts = [
        (float(p.lat), float(p.lng))
        for p in places_by_id.values()
        if p.day_number == day_number and p.status != "skipped" and p.is_active_in_route
    ]
    med_legacy = _median_coords(legacy_day_pts)
    if med_legacy is not None:
        return med_legacy

    # 2. Координаты активной брони жилья (accommodation) или аэропорта/вокзала на эту дату
    d_prefix = (trip_date_str or "")[:10]
    active_booking_pts: list[tuple[float, float]] = []
    if trip_day is not None:
        for b_id in (trip_day.start_booking_id, trip_day.end_booking_id):
            bk = bookings_by_id.get(b_id) if b_id else None
            if bk is not None and bk.lat is not None and bk.lng is not None:
                active_booking_pts.append((float(bk.lat), float(bk.lng)))

    for bk in bookings_all:
        if bk.booking_type not in ("accommodation", "flight", "train", "ferry"):
            continue
        if bk.lat is None or bk.lng is None:
            continue
        s_d = (bk.start_datetime or "")[:10]
        e_d = (bk.end_datetime or "")[:10] or s_d
        if d_prefix and s_d and s_d <= d_prefix <= e_d:
            active_booking_pts.append((float(bk.lat), float(bk.lng)))

    med_bk = _median_coords(active_booking_pts)
    if med_bk is not None:
        return med_bk

    # 3. Медианные координаты всех не удаленных places этой поездки (is_deleted == False)
    all_place_pts = [(float(p.lat), float(p.lng)) for p in places_by_id.values()]
    med_all_places = _median_coords(all_place_pts)
    if med_all_places is not None:
        return med_all_places

    # 4. Базовые координаты города поездки или геокодирование названия города / страны / поездки
    settings = db.query(TripSettings).first()
    if settings is not None:
        if settings.base_lat is not None and settings.base_lng is not None:
            return (float(settings.base_lat), float(settings.base_lng))

        for query_field in (
            getattr(settings, "base_city_name", None),
            getattr(settings, "country", None),
            settings.name,
            settings.slug.replace("-", " ") if settings.slug else None,
        ):
            if not query_field or not str(query_field).strip():
                continue
            preset_hit = _match_local_city_preset_sync(str(query_field))
            if preset_hit is not None:
                settings.base_lat, settings.base_lng = preset_hit[0], preset_hit[1]
                db.commit()
                return preset_hit
            geocoded = await search_city_presets(str(query_field).strip())
            if geocoded:
                g_lat, g_lng = float(geocoded[0]["lat"]), float(geocoded[0]["lng"])
                settings.base_lat, settings.base_lng = g_lat, g_lng
                db.commit()
                return (g_lat, g_lng)

    return (0.0, 0.0)


def purge_foreign_weather_cache_entries(
    db: Session,
    valid_coords: list[tuple[float, float]],
) -> None:
    """Удаляет из `WeatherCache` устаревшие записи от чужих координат (например, старый фоллбэк `48.90:19.50:*`)."""
    if not valid_coords:
        return
    allowed_prefixes = {
        f"{round(float(lat), 2):.2f}:{round(float(lng), 2):.2f}:"
        for lat, lng in valid_coords
    }
    rows = db.query(WeatherCache).all()
    removed = False
    for row in rows:
        key = str(row.cache_key or "")
        if not any(key.startswith(pref) for pref in allowed_prefixes):
            # Удаляем записи, отстоящие более чем на ~1.5 градуса (~150 км) от всех реальных точек дня/поездки
            parts = key.split(":")
            if len(parts) >= 3:
                try:
                    c_lat, c_lng = float(parts[0]), float(parts[1])
                    if all(abs(c_lat - v_lat) > 1.5 or abs(c_lng - v_lng) > 1.5 for v_lat, v_lng in valid_coords):
                        db.delete(row)
                        removed = True
                except ValueError:
                    continue
    if removed:
        db.commit()


def is_city_day_mode(db: Session, settings: Optional[TripSettings], day_number: int) -> bool:
    """Проверяет, должен ли День N рассчитываться по модели v2 (`TripDay` + `DayStop`), а не по legacy `Place.day_number`."""
    if settings is not None and str(settings.trip_mode or "").lower() == "city":
        return True
    trip_day = db.query(TripDay).filter(TripDay.day_number == day_number).first()
    if trip_day is not None:
        stops_cnt = db.query(DayStop).filter(DayStop.day_id == trip_day.id).count()
        if stops_cnt > 0:
            return True
    return False


async def build_unified_day_plan_for_weather_and_briefing(
    db: Session,
    day_number: int,
    start_time: str = "09:00",
) -> dict[str, Any]:
    """Возвращает единое представление маршрута Дня N для сводки погоды и Telegram-брифинга (City v2 и Roadtrip v1).

    Returns:
        dict[str, Any]: Словарь с полями:
            - `is_city_mode` (bool)
            - `trip_date` (date)
            - `trip_date_str` (str)
            - `day_start_time` (Optional[str]): реальное время старта или `None` для свободного графика в City Mode
            - `route_res` (CalculateRouteResponse): совместимый список остановок с ETA/ETD/дистанциями
            - `places_by_id` (dict[int, Place])
            - `visited_stop_keys` (set[int]): ID остановок/мест, которые реально посещены в этот день
            - `stop_coords` (list[tuple[float, float]])
    """
    settings = db.query(TripSettings).first()
    use_city = is_city_day_mode(db, settings, day_number)
    all_places = db.query(Place).filter(Place.is_deleted.is_(False)).all()
    places_by_id = {p.id: p for p in all_places}

    if not use_city:
        trip_date = get_trip_day_date(
            settings.start_date if settings else DEFAULT_START_DATE, day_number
        )
        route_res = await calculate_day_route(db=db, day_number=day_number, start_time=start_time)
        visited_ids = {
            st.place_id
            for st in route_res.stops
            if (pl := places_by_id.get(st.place_id)) is not None
            and (
                pl.status == "visited"
                or getattr(pl, "visit_status", None) == "visited"
                or getattr(pl, "arrived_at", None) is not None
            )
        }
        coords = [(float(s.lat), float(s.lng)) for s in route_res.stops]
        return {
            "is_city_mode": False,
            "trip_date": trip_date,
            "trip_date_str": trip_date.isoformat(),
            "day_start_time": start_time or "09:00",
            "route_res": route_res,
            "places_by_id": places_by_id,
            "visited_stop_keys": visited_ids,
            "stop_coords": coords,
        }

    # Городской режим v2: используем TripDay -> DayStop и каскадный движок timeline_engine
    from app.services.timeline_engine import recalculate_city_day_timeline

    trip_day = db.query(TripDay).filter(TripDay.day_number == day_number).first()
    if trip_day is None:
        fallback_date = get_trip_day_date(
            settings.start_date if settings else DEFAULT_START_DATE, day_number
        )
        empty_route = CalculateRouteResponse(
            day_number=day_number,
            date_str=fallback_date.isoformat(),
            sunset_time="",
            total_drive_min=0,
            total_distance_km=0.0,
            detour_delta_min=0,
            detour_delta_km=0.0,
            geometry_coords=[],
            stops=[],
            warnings=[],
        )
        return {
            "is_city_mode": True,
            "trip_date": fallback_date,
            "trip_date_str": fallback_date.isoformat(),
            "day_start_time": None,
            "route_res": empty_route,
            "places_by_id": places_by_id,
            "visited_stop_keys": set(),
            "stop_coords": [],
        }

    # Гарантируем, что базовые координаты поездки установлены в реальный город до вызова timeline_engine
    ref_lat, ref_lng = await resolve_day_reference_coordinates(
        db=db,
        day_number=day_number,
        trip_date_str=trip_day.trip_date,
    )
    if settings is not None and (settings.base_lat is None or settings.base_lng is None) and (ref_lat or ref_lng):
        settings.base_lat, settings.base_lng = ref_lat, ref_lng
        db.commit()

    timeline = await recalculate_city_day_timeline(
        db=db,
        trip_day=trip_day,
        allow_external_routes_api=False,
    )
    # Перечитываем places_by_id на случай, если ensure_day_accommodation_anchor_stops создал точку отеля/аэропорта
    all_places = db.query(Place).filter(Place.is_deleted.is_(False)).all()
    places_by_id = {p.id: p for p in all_places}

    t_stops: list[dict[str, Any]] = timeline["stops"]
    t_legs: list[dict[str, Any]] = timeline["legs"]
    legs_by_to_stop_id = {int(lg["to_stop_id"]): lg for lg in t_legs if lg.get("to_stop_id") is not None}

    route_stops: list[RouteStopETASchema] = []
    visited_keys: set[int] = set()
    stop_coords: list[tuple[float, float]] = []
    sunset_hhmm = str(timeline.get("weather_and_daylight", {}).get("sunset_time") or "18:00")
    total_stops = len(t_stops)

    for idx, st in enumerate(t_stops):
        stop_row_id = int(st["id"])
        raw_place_id = st.get("place_id")
        # Если одна и та же локация (напр., отель утром и вечером) встречается несколько раз в дне,
        # сохраняем реальный place_id для первой записи (клик в UI открывает карточку места), а для повторов даем уникальный ключ
        effective_key = int(raw_place_id) if (raw_place_id is not None and all(rs.place_id != int(raw_place_id) for rs in route_stops)) else (1_000_000 + stop_row_id)
        pl_obj = places_by_id.get(int(raw_place_id)) if raw_place_id is not None else None

        in_leg = legs_by_to_stop_id.get(stop_row_id)
        leg_min = int(in_leg["duration_min"]) if in_leg else 0
        leg_km = round(float(in_leg["distance_m"]) / 1000.0, 2) if in_leg else 0.0
        leg_mode = str(in_leg["transport_mode"]) if in_leg else "walk"

        calc_eta = st.get("calculated_eta") or st.get("fixed_time_slot")
        calc_etd = st.get("calculated_etd")
        flex_hint = st.get("flexible_window_hint")
        deadline_hint = st.get("deadline_hint")

        if calc_eta:
            eta_label = str(calc_eta)
            etd_label = str(calc_etd) if calc_etd else str(calc_eta)
        elif flex_hint:
            eta_label = str(flex_hint)
            etd_label = ""
        elif st.get("latest_exit_time"):
            eta_label = f"до {st['latest_exit_time']}"
            etd_label = ""
        else:
            # Для почасового прогноза погоды в свободном графике равномерно распределяем точки с 09:30 до 19:30
            approx_hour = min(21, round(9 + (idx / max(1, total_stops - 1)) * 10)) if total_stops > 1 else 12
            eta_label = f"~{approx_hour:02d}:00"
            etd_label = ""

        val_warns = st.get("validation_warnings") or []
        non_weather_warns = [w for w in val_warns if w.get("code") != "rain_on_outdoor"]
        has_conf = len(non_weather_warns) > 0
        conf_reason = "; ".join(str(w.get("message") or "") for w in non_weather_warns if w.get("message")) or None
        if not conf_reason and deadline_hint:
            conf_reason = None

        is_visited_today = bool(
            pl_obj is not None
            and (
                (pl_obj.visit_status == "visited" and (pl_obj.visited_on_day_id in (None, trip_day.id)))
                or pl_obj.status == "visited"
                or getattr(pl_obj, "arrived_at", None) is not None
            )
        )
        if is_visited_today:
            visited_keys.add(effective_key)

        s_lat = float(st["lat"])
        s_lng = float(st["lng"])
        stop_coords.append((s_lat, s_lng))

        route_stops.append(
            RouteStopETASchema(
                place_id=effective_key,
                name=str(st["title"]),
                lat=s_lat,
                lng=s_lng,
                eta=eta_label,
                etd=etd_label,
                planned_duration_min=int(st["planned_duration_min"] or 0),
                effective_duration_min=int(st["planned_duration_min"] or 0),
                drive_from_prev_min=leg_min,
                distance_from_prev_km=leg_km,
                transport_mode="walking" if leg_mode == "walk" else ("transit" if leg_mode == "transit" else "driving"),
                elevation_gain_m=int(in_leg.get("elevation_gain_m") or 0) if in_leg else 0,
                sunset_time=sunset_hhmm,
                close_time=getattr(pl_obj, "close_time", None) if pl_obj else None,
                requires_daylight=(getattr(pl_obj, "environment", "mixed") == "outdoor") if pl_obj else False,
                has_conflict=has_conf,
                conflict_type="closing" if has_conf else None,
                conflict_reason=conf_reason,
            )
        )

    try:
        parsed_trip_d = date.fromisoformat(trip_day.trip_date[:10])
    except ValueError:
        parsed_trip_d = get_trip_day_date(
            settings.start_date if settings else DEFAULT_START_DATE, day_number
        )

    total_min = sum(int(lg.get("duration_min") or 0) for lg in t_legs)
    total_km = round(sum(float(lg.get("distance_m") or 0) for lg in t_legs) / 1000.0, 2)
    route_res = CalculateRouteResponse(
        day_number=day_number,
        date_str=trip_day.trip_date,
        sunset_time=sunset_hhmm,
        total_drive_min=total_min,
        total_distance_km=total_km,
        detour_delta_min=0,
        detour_delta_km=0.0,
        geometry_coords=[[c[0], c[1]] for c in stop_coords],
        stops=route_stops,
        warnings=[],
    )
    return {
        "is_city_mode": True,
        "trip_date": parsed_trip_d,
        "trip_date_str": trip_day.trip_date,
        "day_start_time": trip_day.day_start_time,
        "route_res": route_res,
        "places_by_id": places_by_id,
        "visited_stop_keys": visited_keys,
        "stop_coords": stop_coords,
    }
