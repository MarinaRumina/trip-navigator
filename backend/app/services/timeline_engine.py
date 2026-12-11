"""Каскадный движок городского таймлайна (`Stop -> RouteLeg -> Stop`), 5 валидаторов конфликтов и `suggested_fixes`.

Не затрагивает линейный автомобильный маршрутизатор `services/routing.py` (OSRM для `trip_mode == 'roadtrip'`).
Обеспечивает для `trip_mode == 'city'`:
- Синхронизацию попарных переходов `route_legs` и `leg_via_points` с сохранением выбранного транспорта.
- Каскадный расчет `calculated_eta` / `calculated_etd` от `day_start_time` с учетом `fixed_time_slot` и пауз на `via`.
- Детекцию 5 классов конфликтов:
  1) `closed_day` / `siesta_overlap`;
  2) `missed_last_entry` / `insufficient_visit_time`;
  3) `after_last_transit` / `gated_or_weather_closed` на переходах и `via`-точках;
  4) `rain_on_outdoor` (ливень/шторм на открытой локации) + автозагрузка `local_weather_json` для выездов `>10 км` / `>300 м`;
  5) `already_visited_other_day` (кросс-дневной статус посещения).
- Генерацию точечных быстрых решений `suggested_fixes`: `switch_leg_mode`, `swap_stops`, `replace_with_option`.
"""

import json
import re
from typing import Any
from sqlalchemy.orm import Session

from app.models import (
    Booking,
    DayStop,
    LegViaPoint,
    Place,
    RouteLeg,
    TripDay,
    TripSettings,
    utc_now,
)
from app.services.city_weather_and_layers import (
    OPTION_PRIMARY_CATEGORIES,
    evaluate_visit_against_schedule,
    get_base_city_weather_and_daylight,
    is_place_closed_all_day,
    is_place_open_at_instant,
    load_trip_categories_map,
    parse_place_logistics,
    resolve_stop_weather_for_eta,
    weekday_code_for_date,
)
from app.services.day_hotel_anchors import (
    ensure_day_accommodation_anchor_stops,
    format_anchor_stop_display_title,
    is_true_accommodation_change_day,
)
from app.services.flexible_day_anchors import (
    compute_backward_and_forward_anchor_hints,
    resolve_day_transport_bounds,
)
from app.services.google_routes_service import compute_city_route_leg
from app.services.kml_importer import haversine_meters
from app.services.routing import minutes_to_hhmm, parse_hhmm_to_minutes


def _resolve_stop_coordinates(
    stop: DayStop,
    places_by_id: dict[int, Place],
    bookings_by_id: dict[int, Booking],
    fallback_coords: tuple[float, float],
    trip_date_str: str | None = None,
) -> tuple[float, float, float | None, str]:
    """Возвращает `(lat, lng, elevation_m, title)` для остановки (`Place` или якорного `Booking`)."""
    bk = bookings_by_id.get(stop.booking_id) if stop.booking_id else None
    if stop.place_id and stop.place_id in places_by_id:
        pl = places_by_id[stop.place_id]
        display_title = format_anchor_stop_display_title(
            stop=stop,
            base_title=pl.name,
            booking=bk,
            trip_date_str=trip_date_str,
        )
        return float(pl.lat), float(pl.lng), getattr(pl, "elevation_m", None), display_title
    if bk is not None:
        lat = float(bk.lat) if bk.lat is not None else fallback_coords[0]
        lng = float(bk.lng) if bk.lng is not None else fallback_coords[1]
        display_title = format_anchor_stop_display_title(
            stop=stop,
            base_title=bk.address or bk.title,
            booking=bk,
            trip_date_str=trip_date_str,
        )
        return lat, lng, None, display_title
    return fallback_coords[0], fallback_coords[1], None, f"Stop #{stop.id}"


def _extract_last_transit_minutes(
    transit_details: dict[str, Any],
    from_place: Place | None,
    to_place: Place | None,
) -> tuple[int | None, str | None]:
    """Определяет время последнего рейса в минутах от полуночи из `transit_details` или ограничений станции."""
    explicit_last = transit_details.get("last_departure_time")
    if isinstance(explicit_last, str) and re.match(r"^\d{2}:\d{2}$", explicit_last.strip()):
        return parse_hhmm_to_minutes(explicit_last.strip()), explicit_last.strip()

    for line in transit_details.get("lines") or []:
        if isinstance(line, dict) and isinstance(line.get("last_departure_time"), str):
            val = line["last_departure_time"].strip()
            if re.match(r"^\d{2}:\d{2}$", val):
                return parse_hhmm_to_minutes(val), val

    # Проверяем текстовые ограничения и часы закрытия привязанных транспортных станций
    for pl in (from_place, to_place):
        if pl is None:
            continue
        log = parse_place_logistics(pl)
        for restr in log.access_restrictions:
            m = re.search(r"(?:последн\w*\s+(?:рейс|поезд|фуникулер)|last\s+(?:train|departure))\D*(\d{2}:\d{2})", restr, re.I)
            if m:
                hhmm = m.group(1)
                return parse_hhmm_to_minutes(hhmm), hhmm
    return None, None


def _has_active_car_rental_on_date(
    bookings_by_id: dict[int, Booking],
    trip_date_str: str,
) -> bool:
    """Проверяет, действует ли в дату `trip_date_str` хотя бы одна подтвержденная бронь `car_rental`."""
    d_str = (trip_date_str or "")[:10]
    if not d_str:
        return False
    for bk in bookings_by_id.values():
        if bk.booking_type != "car_rental" or bk.status != "confirmed":
            continue
        s_d = (bk.start_datetime or "")[:10]
        e_d = (bk.end_datetime or "")[:10] or s_d
        if s_d and s_d <= d_str <= e_d:
            return True
    return False


def _choose_default_transport_mode_for_new_leg(
    from_stop: DayStop,
    to_stop: DayStop,
    places_by_id: dict[int, Place],
    bookings_by_id: dict[int, Booking],
    trip_date_str: str,
    fallback_coords: tuple[float, float],
) -> str:
    """Выбирает умный дефолтный вид транспорта при АВТОСОЗДАНИИ нового `RouteLeg` (не перезаписывая существующий выбор):

    - Переход ОТ `Получения авто` (`car_rental`) или К `Возврату авто` (`car_rental`), а также при активной аренде авто
      на выезде из отеля/города к возврату авто -> `"taxi"` (автомобиль);
    - Переход из `Аэропорта / Вокзала прилета` -> `Отель заселения` (или первую точку города) БЕЗ `car_rental`:
      * если расстояние `> 1500 м` -> `"transit"` (общественный транспорт), иначе `"walk"`;
    - Финальный переход в `Аэропорт / Вокзал вылета` БЕЗ `car_rental`:
      * если расстояние `> 1500 м` -> `"transit"`, а если жилье в пешей доступности `<= 1500 м` от терминала -> `"walk"`;
    - Все остальные обычные внутригородские переходы -> `"walk"`.
    """
    from_bk = bookings_by_id.get(from_stop.booking_id) if from_stop.booking_id else None
    to_bk = bookings_by_id.get(to_stop.booking_id) if to_stop.booking_id else None
    has_active_car = _has_active_car_rental_on_date(bookings_by_id, trip_date_str)

    from_is_hub = from_bk is not None and from_bk.booking_type in ("flight", "train", "ferry")
    to_is_hub = to_bk is not None and to_bk.booking_type in ("flight", "train", "ferry")
    from_is_car_rental = from_bk is not None and from_bk.booking_type == "car_rental"
    to_is_car_rental = to_bk is not None and to_bk.booking_type == "car_rental"

    o_lat, o_lng, _, _ = _resolve_stop_coordinates(
        from_stop, places_by_id, bookings_by_id, fallback_coords, trip_date_str
    )
    d_lat, d_lng, _, _ = _resolve_stop_coordinates(
        to_stop, places_by_id, bookings_by_id, fallback_coords, trip_date_str
    )
    dist_m = haversine_meters(o_lat, o_lng, d_lat, d_lng)

    # 1. Получение авто -> Отель заселения (или следующая точка) ИЛИ любой переход К точке Возврата авто при активной аренде
    if from_is_car_rental or (to_is_car_rental and has_active_car):
        return "taxi"

    # 2. Переход внутри аэропорта: Терминал прилета -> Стойка получения авто (или Стойка возврата -> Терминал вылета)
    if (from_is_hub and to_is_car_rental) or (from_is_car_rental and to_is_hub):
        return "walk" if dist_m <= 1500.0 else "transit"

    # 3. Аэропорт / Вокзал прилета -> Отель заселения (или первая точка города), когда car_rental НЕТ
    if from_is_hub and not has_active_car:
        return "transit" if dist_m > 1500.0 else "walk"
    if from_is_hub and has_active_car:
        return "taxi" if dist_m > 1500.0 else "walk"

    # 4. Финальный переход в Аэропорт / Вокзал вылета
    if to_is_hub:
        if has_active_car and dist_m > 1500.0:
            return "taxi"
        return "transit" if dist_m > 1500.0 else "walk"

    return "walk"


def _sync_adjacent_route_legs(
    db: Session,
    trip_day: TripDay,
    stops: list[DayStop],
    places_by_id: dict[int, Place] | None = None,
    bookings_by_id: dict[int, Booking] | None = None,
    fallback_coords: tuple[float, float] = (48.2082, 16.3738),
) -> list[RouteLeg]:
    """Гарантирует наличие записей `RouteLeg` ровно между соседними остановками `stops[i] -> stops[i+1]`."""
    resolved_places = places_by_id if places_by_id is not None else {p.id: p for p in db.query(Place).all()}
    resolved_bookings = bookings_by_id if bookings_by_id is not None else {b.id: b for b in db.query(Booking).all()}
    existing_legs = db.query(RouteLeg).filter(RouteLeg.day_id == trip_day.id).all()
    existing_map: dict[tuple[int, int], RouteLeg] = {
        (leg.from_stop_id, leg.to_stop_id): leg for leg in existing_legs
    }

    required_pairs: set[tuple[int, int]] = set()
    ordered_legs: list[RouteLeg] = []
    for idx in range(len(stops) - 1):
        pair = (stops[idx].id, stops[idx + 1].id)
        required_pairs.add(pair)
        leg = existing_map.get(pair)
        if leg is None:
            default_mode = _choose_default_transport_mode_for_new_leg(
                from_stop=stops[idx],
                to_stop=stops[idx + 1],
                places_by_id=resolved_places,
                bookings_by_id=resolved_bookings,
                trip_date_str=trip_day.trip_date,
                fallback_coords=fallback_coords,
            )
            leg = RouteLeg(
                day_id=trip_day.id,
                from_stop_id=pair[0],
                to_stop_id=pair[1],
                transport_mode=default_mode,
            )
            db.add(leg)
            db.flush()
        ordered_legs.append(leg)

    for pair, old_leg in existing_map.items():
        if pair not in required_pairs:
            db.delete(old_leg)
    db.flush()
    return ordered_legs


async def _build_suggested_fixes_for_stop(
    db: Session,
    trip_day: TripDay,
    stop_idx: int,
    stops: list[DayStop],
    ordered_legs: list[RouteLeg],
    places_by_id: dict[int, Place],
    bookings_by_id: dict[int, Booking],
    warnings: list[dict[str, Any]],
    eta_min: int,
    etd_min: int,
    prev_eta_min: int | None,
    is_rainy_at_eta: bool,
    planned_place_ids: set[int],
    cat_map: dict[int, list[str]],
    wd_code: str,
    base_coords: tuple[float, float],
) -> list[dict[str, Any]]:
    """Генерирует точечные решения `switch_leg_mode`, `swap_stops` и `replace_with_option` для проблемной точки."""
    if not warnings or not stops[stop_idx].place_id:
        return []

    fixes: list[dict[str, Any]] = []
    cur_stop = stops[stop_idx]
    cur_place = places_by_id[cur_stop.place_id]
    warn_codes = {w.get("code") for w in warnings}
    time_conflict_codes = {
        "missed_last_entry",
        "insufficient_visit_time",
        "siesta_overlap",
        "cannot_fit_before_slot",
    }

    # Определяем самый ранний дедлайн, до которого нужно успеть прибыть
    deadlines = [int(w["deadline_min"]) for w in warnings if w.get("deadline_min") is not None]
    target_deadline_min = min(deadlines) if deadlines else None

    # Решение 1: Ускорить предыдущий переход (walk -> taxi / transit)
    if (warn_codes & time_conflict_codes) and stop_idx > 0:
        prev_leg = ordered_legs[stop_idx - 1]
        cur_leg_dur = int(prev_leg.duration_min or 0)
        if prev_leg.transport_mode == "walk" and cur_leg_dur >= 8:
            o_lat, o_lng, o_el, _ = _resolve_stop_coordinates(stops[stop_idx - 1], places_by_id, bookings_by_id, base_coords)
            d_lat, d_lng, d_el, _ = _resolve_stop_coordinates(cur_stop, places_by_id, bookings_by_id, base_coords)
            for candidate_mode, mode_ru in (("taxi", "Такси"), ("transit", "Транспорт")):
                alt_leg = await compute_city_route_leg(
                    trip_db=db,
                    transport_mode=candidate_mode,
                    origin=(o_lat, o_lng, o_el),
                    destination=(d_lat, d_lng, d_el),
                    trip_date_str=trip_day.trip_date,
                    departure_hhmm=minutes_to_hhmm(max(0, eta_min - cur_leg_dur)),
                    allow_external_routes_api=False,
                )
                alt_dur = int(alt_leg["duration_min"])
                saved = cur_leg_dur - alt_dur
                if saved >= 3:
                    proj_eta = eta_min - saved
                    if target_deadline_min is None or proj_eta <= target_deadline_min:
                        fixes.append(
                            {
                                "fix_type": "switch_leg_mode",
                                "leg_id": prev_leg.id,
                                "from_mode": prev_leg.transport_mode,
                                "to_mode": candidate_mode,
                                "saved_min": saved,
                                "projected_eta": minutes_to_hhmm(proj_eta),
                                "label": f"Сменить переход на {mode_ru} (-{saved} мин, успеете к {minutes_to_hhmm(proj_eta)})",
                            }
                        )
                        break

    # Решение 2: Рокировка местами с предыдущей точкой дня, если она открыта дольше
    if (warn_codes & time_conflict_codes) and stop_idx > 0 and prev_eta_min is not None:
        prev_stop = stops[stop_idx - 1]
        if (
            prev_stop.place_id
            and prev_stop.place_id in places_by_id
            and prev_stop.stop_role in ("visit", "meal")
            and not prev_stop.fixed_time_slot
            and not cur_stop.fixed_time_slot
        ):
            prev_place = places_by_id[prev_stop.place_id]
            cur_dur = max(0, int(cur_stop.planned_duration_min or 60))
            prev_dur = max(0, int(prev_stop.planned_duration_min or 60))
            between_dur = int(ordered_legs[stop_idx - 1].duration_min or 10)

            cur_if_first_eta = prev_eta_min
            cur_if_first_etd = cur_if_first_eta + cur_dur
            prev_if_second_eta = cur_if_first_etd + between_dur
            prev_if_second_etd = prev_if_second_eta + prev_dur

            cur_warns = evaluate_visit_against_schedule(
                parse_place_logistics(cur_place), wd_code, cur_if_first_eta, cur_if_first_etd
            )
            prev_warns = evaluate_visit_against_schedule(
                parse_place_logistics(prev_place), wd_code, prev_if_second_eta, prev_if_second_etd
            )
            if not cur_warns and not prev_warns:
                fixes.append(
                    {
                        "fix_type": "swap_stops",
                        "stop_id": cur_stop.id,
                        "swap_with_stop_id": prev_stop.id,
                        "swap_with_place_id": prev_place.id,
                        "swap_with_name": prev_place.name,
                        "label": f"Поменять местами с точкой «{prev_place.name}»",
                    }
                )

    # Решение 3: Подбор до 3 ближайших открытых замен из пула «Актуальные опции»
    need_indoor = ("rain_on_outdoor" in warn_codes) or is_rainy_at_eta
    target_dur = int(cur_stop.planned_duration_min or 60)
    option_candidates: list[tuple[float, Place]] = []

    for cand_pl in places_by_id.values():
        if getattr(cand_pl, "is_deleted", False):
            continue
        if cand_pl.id in planned_place_ids or cand_pl.id == cur_place.id:
            continue
        if cand_pl.visit_status != "unvisited" or cand_pl.status in ("visited", "skipped"):
            continue
        cats = set(cat_map.get(cand_pl.id, []))
        if not (cats & OPTION_PRIMARY_CATEGORIES):
            continue
        env = getattr(cand_pl, "environment", "mixed") or "mixed"
        if need_indoor and env != "indoor":
            continue
        cand_dur = int(cand_pl.planned_duration_min or 60)
        if abs(cand_dur - target_dur) > 60:
            continue
        cand_warns = evaluate_visit_against_schedule(
            parse_place_logistics(cand_pl), wd_code, eta_min, eta_min + cand_dur
        )
        if cand_warns:
            continue
        dist_m = haversine_meters(cur_place.lat, cur_place.lng, cand_pl.lat, cand_pl.lng)
        option_candidates.append((dist_m, cand_pl))

    option_candidates.sort(key=lambda pair: pair[0])
    for dist_m, opt_pl in option_candidates[:3]:
        fixes.append(
            {
                "fix_type": "replace_with_option",
                "stop_id": cur_stop.id,
                "replacement_place_id": opt_pl.id,
                "replacement_name": opt_pl.name,
                "distance_m": int(round(dist_m)),
                "environment": getattr(opt_pl, "environment", "mixed") or "mixed",
                "planned_duration_min": int(opt_pl.planned_duration_min or 60),
                "label": f"Заменить на «{opt_pl.name}» ({int(round(dist_m))} м)",
            }
        )

    return fixes


async def recalculate_city_day_timeline(
    db: Session,
    trip_day: TripDay,
    allow_external_routes_api: bool = False,
    target_leg_id: int | None = None,
    departure_buffer_min: int | None = None,
) -> dict[str, Any]:
    """Пересчитывает сегменты `route_legs`, свободный или каскадный график дня, обратные дедлайны до жестких слотов/рейсов и `suggested_fixes`."""
    settings = db.query(TripSettings).first()
    ensure_day_accommodation_anchor_stops(db, trip_day, reset_suppression=False)
    places_by_id = {p.id: p for p in db.query(Place).all()}
    bookings_by_id = {b.id: b for b in db.query(Booking).all()}
    all_days = db.query(TripDay).all()
    days_by_id = {d.id: d.day_number for d in all_days}
    cat_map = load_trip_categories_map(db)

    stops = (
        db.query(DayStop)
        .filter(DayStop.day_id == trip_day.id)
        .order_by(DayStop.order_index.asc(), DayStop.id.asc())
        .all()
    )
    for idx, st in enumerate(stops):
        st.order_index = idx
    db.flush()

    first_coords = (48.2082, 16.3738)
    if stops:
        f_lat, f_lng, _, _ = _resolve_stop_coordinates(stops[0], places_by_id, bookings_by_id, first_coords)
        first_coords = (f_lat, f_lng)

    city_weather, base_hourly, base_coords, base_elev = await get_base_city_weather_and_daylight(
        db=db,
        settings=settings,
        trip_day=trip_day,
        fallback_coords=first_coords,
    )
    ordered_legs = _sync_adjacent_route_legs(
        db=db,
        trip_day=trip_day,
        stops=stops,
        places_by_id=places_by_id,
        bookings_by_id=bookings_by_id,
        fallback_coords=base_coords,
    )
    wd_code = weekday_code_for_date(trip_day.trip_date)
    planned_place_ids = {st.place_id for st in stops if st.place_id is not None}

    transport_bounds = resolve_day_transport_bounds(
        db=db,
        trip_day=trip_day,
        total_days_count=len(all_days),
        departure_buffer_min=departure_buffer_min,
    )

    has_explicit_day_start = bool(
        trip_day.day_start_time and ":" in str(trip_day.day_start_time).strip()
    )
    cursor_min: int | None = (
        parse_hhmm_to_minutes(str(trip_day.day_start_time).strip()[:5])
        if has_explicit_day_start
        else None
    )
    if (
        cursor_min is not None
        and transport_bounds.get("earliest_start_min") is not None
        and cursor_min < int(transport_bounds["earliest_start_min"])
    ):
        cursor_min = int(transport_bounds["earliest_start_min"])

    stop_etas_min: list[int | None] = []
    stop_etds_min: list[int | None] = []
    stop_rain_flags: list[bool] = []
    stop_warnings_list: list[list[dict[str, Any]]] = []
    serialized_legs: list[dict[str, Any]] = []

    for idx, st in enumerate(stops):
        if idx > 0:
            leg = ordered_legs[idx - 1]
            prev_st = stops[idx - 1]
            prev_etd = stop_etds_min[idx - 1]
            o_lat, o_lng, o_el, _ = _resolve_stop_coordinates(prev_st, places_by_id, bookings_by_id, base_coords)
            d_lat, d_lng, d_el, _ = _resolve_stop_coordinates(st, places_by_id, bookings_by_id, base_coords)

            via_rows = (
                db.query(LegViaPoint)
                .filter(LegViaPoint.leg_id == leg.id)
                .order_by(LegViaPoint.order_index.asc(), LegViaPoint.id.asc())
                .all()
            )
            via_payloads: list[dict[str, Any]] = []
            for vr in via_rows:
                vp = places_by_id.get(vr.place_id)
                if vp is not None:
                    via_payloads.append(
                        {
                            "id": vr.id,
                            "place_id": vp.id,
                            "name": vp.name,
                            "lat": vp.lat,
                            "lng": vp.lng,
                            "elevation_m": getattr(vp, "elevation_m", None),
                            "pause_duration_min": vr.pause_duration_min,
                            "order_index": vr.order_index,
                        }
                    )

            allow_ext_for_leg = allow_external_routes_api and (
                target_leg_id is None or leg.id == target_leg_id
            )
            dep_hhmm_for_bucket = minutes_to_hhmm(prev_etd) if prev_etd is not None else "12:00"
            leg_calc = await compute_city_route_leg(
                trip_db=db,
                transport_mode=leg.transport_mode,
                origin=(o_lat, o_lng, o_el),
                destination=(d_lat, d_lng, d_el),
                via_points=via_payloads,
                trip_date_str=trip_day.trip_date,
                departure_hhmm=dep_hhmm_for_bucket,
                allow_external_routes_api=allow_ext_for_leg,
            )
            existing_td: dict[str, Any] = {}
            if leg.transit_details_json:
                try:
                    existing_td = json.loads(leg.transit_details_json) or {}
                except Exception:
                    existing_td = {}
            merged_td = {**existing_td, **(leg_calc["transit_details"] or {})}
            if "last_departure_time" in existing_td and "last_departure_time" not in (leg_calc["transit_details"] or {}):
                merged_td["last_departure_time"] = existing_td["last_departure_time"]

            leg_warns = list(leg_calc["leg_warnings"])
            from_pl = places_by_id.get(prev_st.place_id) if prev_st.place_id else None
            to_pl = places_by_id.get(st.place_id) if st.place_id else None

            if leg.transport_mode == "transit" and prev_etd is not None:
                last_dep_m, last_dep_str = _extract_last_transit_minutes(merged_td, from_pl, to_pl)
                if last_dep_m is not None and prev_etd > last_dep_m:
                    leg_warns.append(
                        {
                            "code": "after_last_transit",
                            "departure_time": minutes_to_hhmm(prev_etd),
                            "last_departure_time": last_dep_str,
                            "message": (
                                f"Выход в {minutes_to_hhmm(prev_etd)} позже последнего рейса транспорта ({last_dep_str})"
                            ),
                        }
                    )

            mid_ref_min = (
                prev_etd + max(1, int(leg_calc["travel_duration_min"]) // 2)
                if prev_etd is not None
                else 13 * 60
            )
            mid_weather, _ = await resolve_stop_weather_for_eta(
                db, base_coords, base_elev, base_hourly, d_lat, d_lng, d_el,
                trip_day.trip_date, minutes_to_hhmm(mid_ref_min), is_outdoor=True,
            )
            storm_on_leg = mid_weather["precip_prob_pct"] >= 50 or mid_weather["precip_mm"] >= 1.5
            for vp_info in via_payloads:
                vp_obj = places_by_id.get(vp_info["place_id"])
                if not vp_obj:
                    continue
                vp_log = parse_place_logistics(vp_obj)
                is_closed_now = (
                    not is_place_open_at_instant(vp_log, wd_code, mid_ref_min)
                    if prev_etd is not None
                    else is_place_closed_all_day(vp_log, wd_code)
                )
                if is_closed_now or (vp_log.seasonal_or_gated and storm_on_leg):
                    leg_warns.append(
                        {
                            "code": "gated_or_weather_closed",
                            "via_place_id": vp_obj.id,
                            "via_name": vp_obj.name,
                            "message": f"Транзитный проход «{vp_obj.name}» закрыт в это время или перекрыт из-за непогоды",
                        }
                    )

            leg.duration_min = int(leg_calc["duration_min"])
            leg.distance_m = int(leg_calc["distance_m"])
            leg.elevation_gain_m = int(leg_calc["elevation_gain_m"])
            leg.encoded_polyline = leg_calc["encoded_polyline"]
            leg.transit_details_json = json.dumps(merged_td, ensure_ascii=False)
            leg.leg_warnings_json = json.dumps(leg_warns, ensure_ascii=False)
            leg.updated_at = utc_now()

            cursor_min = (prev_etd + int(leg.duration_min)) if prev_etd is not None else None
            serialized_legs.append(
                {
                    "id": leg.id,
                    "day_id": leg.day_id,
                    "from_stop_id": leg.from_stop_id,
                    "to_stop_id": leg.to_stop_id,
                    "transport_mode": leg.transport_mode,
                    "duration_min": leg.duration_min,
                    "travel_duration_min": leg_calc["travel_duration_min"],
                    "via_pause_min": leg_calc["via_pause_min"],
                    "distance_m": leg.distance_m,
                    "elevation_gain_m": leg.elevation_gain_m,
                    "encoded_polyline": leg.encoded_polyline,
                    "transit_details": merged_td,
                    "leg_warnings": leg_warns,
                    "via_points": via_payloads,
                    "estimation_source": leg_calc["estimation_source"],
                }
            )

        stop_warns: list[dict[str, Any]] = []
        raw_eta_min: int | None = cursor_min
        effective_start_min: int | None = raw_eta_min
        has_fixed_slot = bool(st.fixed_time_slot and ":" in st.fixed_time_slot)

        if has_fixed_slot:
            slot_m = parse_hhmm_to_minutes(st.fixed_time_slot)
            if raw_eta_min is None:
                effective_start_min = slot_m
            elif raw_eta_min < slot_m:
                effective_start_min = slot_m
            elif raw_eta_min > slot_m:
                stop_warns.append(
                    {
                        "code": "missed_last_entry",
                        "deadline_min": slot_m,
                        "fixed_time_slot": st.fixed_time_slot,
                        "message": (
                            f"Опоздание к фиксированному слоту билета ({st.fixed_time_slot}): "
                            f"расчетное прибытие в {minutes_to_hhmm(raw_eta_min)}"
                        ),
                    }
                )
            # Отображаемое время визита слотовой точки всегда начинается со времени слота (напр. 17:30 – 18:15),
            # а не с раннего прихода raw_eta (10:42 – 18:15)!
            display_eta_min: int | None = slot_m
        else:
            display_eta_min = raw_eta_min

        has_positive_duration = (
            st.planned_duration_min is not None and int(st.planned_duration_min) > 0
        )
        dur_min = max(0, int(st.planned_duration_min or 0))
        if effective_start_min is not None:
            if has_positive_duration:
                etd_min: int | None = effective_start_min + dur_min
            elif has_explicit_day_start and not has_fixed_slot:
                # В режиме «Без часов» (planned_duration_min is None) точка не задерживает курсор времени,
                # но мы НЕ выводим нулевые бессмысленные интервалы вида «09:30 – 09:30»!
                etd_min = effective_start_min
            else:
                # Свободный день или слотовая точка без заданной длительности: показываем только сам слот (17:30)
                etd_min = None
        else:
            etd_min = None

        if has_fixed_slot:
            st.calculated_eta = minutes_to_hhmm(display_eta_min) if display_eta_min is not None else None
            st.calculated_etd = (
                minutes_to_hhmm(display_eta_min + dur_min)
                if (display_eta_min is not None and has_positive_duration)
                else None
            )
        elif has_positive_duration and display_eta_min is not None and etd_min is not None:
            st.calculated_eta = minutes_to_hhmm(display_eta_min)
            st.calculated_etd = minutes_to_hhmm(etd_min)
        else:
            # Режим «Без часов» (planned_duration_min is None / 0) без фиксированного слота:
            # никаких бессмысленных нулевых интервалов вида «09:30 – 09:30» или «09:42 – 09:42»!
            st.calculated_eta = None
            st.calculated_etd = None

        s_lat, s_lng, s_el, _ = _resolve_stop_coordinates(st, places_by_id, bookings_by_id, base_coords)
        pl_obj = places_by_id.get(st.place_id) if st.place_id else None
        is_outdoor = (getattr(pl_obj, "environment", "mixed") == "outdoor") if pl_obj else False

        weather_probe_hhmm = (
            st.calculated_eta
            or (minutes_to_hhmm(effective_start_min) if effective_start_min is not None else "13:00")
        )
        eta_weather, remote_weather = await resolve_stop_weather_for_eta(
            db=db,
            base_coords=base_coords,
            base_elev_m=base_elev,
            base_hourly=base_hourly,
            stop_lat=s_lat,
            stop_lng=s_lng,
            stop_elev_m=s_el,
            date_str=trip_day.trip_date,
            eta_hhmm=weather_probe_hhmm,
            is_outdoor=is_outdoor,
        )
        st.local_weather_json = (
            json.dumps(remote_weather, ensure_ascii=False) if remote_weather else None
        )
        is_rainy_now = eta_weather["precip_prob_pct"] >= 45 or eta_weather["precip_mm"] >= 1.0

        if pl_obj is not None:
            pl_log = parse_place_logistics(pl_obj)
            if effective_start_min is not None:
                check_end = etd_min if etd_min is not None else effective_start_min
                sched_warns = evaluate_visit_against_schedule(
                    pl_log, wd_code, effective_start_min, check_end
                )
                stop_warns.extend(sched_warns)
            elif is_place_closed_all_day(pl_log, wd_code):
                # В свободном графике без часов проверяем открытость места в этот день недели
                stop_warns.append(
                    {
                        "code": "closed_day",
                        "message": f"Объект закрыт в этот день недели ({wd_code})",
                    }
                )

            if is_outdoor and is_rainy_now:
                time_label = f"в {st.calculated_eta}" if st.calculated_eta else "в этот день"
                stop_warns.append(
                    {
                        "code": "rain_on_outdoor",
                        "precip_prob_pct": eta_weather["precip_prob_pct"],
                        "precip_mm": eta_weather["precip_mm"],
                        "message": (
                            f"Осадки ({eta_weather['condition_label']}, {eta_weather['precip_prob_pct']}%) "
                            f"на открытой локации {time_label} — рассмотрите крытую альтернативу"
                        ),
                    }
                )

            if (
                pl_obj.visit_status == "visited"
                and pl_obj.visited_on_day_id is not None
                and pl_obj.visited_on_day_id != trip_day.id
            ):
                other_day_num = days_by_id.get(pl_obj.visited_on_day_id, 1)
                stop_warns.append(
                    {
                        "code": "already_visited_other_day",
                        "visited_day_id": pl_obj.visited_on_day_id,
                        "visited_day_number": other_day_num,
                        "message": f"Уже посещено в День {other_day_num} — требуется перестройка участка",
                    }
                )

        stop_etas_min.append(effective_start_min)
        stop_etds_min.append(etd_min)
        stop_rain_flags.append(is_rainy_now)
        stop_warnings_list.append(stop_warns)

    # Расчет обратных дедлайнов (latest_exit_time / must_finish_by) от жестких слотов и рейсов вылета
    anchor_hints = compute_backward_and_forward_anchor_hints(
        stops=stops,
        ordered_legs=ordered_legs,
        places_by_id=places_by_id,
        trip_date_str=trip_day.trip_date,
        transport_bounds=transport_bounds,
    )
    for idx, ah in enumerate(anchor_hints):
        if ah["extra_warnings"]:
            stop_warnings_list[idx].extend(ah["extra_warnings"])

    # Второй проход: генерация точечных suggested_fixes для всех проблемных остановок
    serialized_stops: list[dict[str, Any]] = []
    for idx, st in enumerate(stops):
        warns = stop_warnings_list[idx]
        ah = anchor_hints[idx] if idx < len(anchor_hints) else {}
        eff_eta_for_fix = stop_etas_min[idx] if stop_etas_min[idx] is not None else 12 * 60
        eff_etd_for_fix = stop_etds_min[idx] if stop_etds_min[idx] is not None else (eff_eta_for_fix + int(st.planned_duration_min or 60))
        prev_eta = stop_etas_min[idx - 1] if idx > 0 else None
        fixes = await _build_suggested_fixes_for_stop(
            db=db,
            trip_day=trip_day,
            stop_idx=idx,
            stops=stops,
            ordered_legs=ordered_legs,
            places_by_id=places_by_id,
            bookings_by_id=bookings_by_id,
            warnings=warns,
            eta_min=eff_eta_for_fix,
            etd_min=eff_etd_for_fix,
            prev_eta_min=prev_eta,
            is_rainy_at_eta=stop_rain_flags[idx],
            planned_place_ids=planned_place_ids,
            cat_map=cat_map,
            wd_code=wd_code,
            base_coords=base_coords,
        )
        st.validation_warnings_json = json.dumps(warns, ensure_ascii=False)
        s_lat, s_lng, _, s_title = _resolve_stop_coordinates(
            st, places_by_id, bookings_by_id, base_coords, trip_day.trip_date
        )
        local_w = json.loads(st.local_weather_json) if st.local_weather_json else None
        st_bk = bookings_by_id.get(st.booking_id) if st.booking_id else None

        serialized_stops.append(
            {
                "id": st.id,
                "day_id": st.day_id,
                "place_id": st.place_id,
                "booking_id": st.booking_id,
                "booking_type": st_bk.booking_type if st_bk is not None else None,
                "title": s_title,
                "lat": s_lat,
                "lng": s_lng,
                "order_index": st.order_index,
                "stop_role": st.stop_role,
                "planned_duration_min": st.planned_duration_min,
                "fixed_time_slot": st.fixed_time_slot,
                "calculated_eta": st.calculated_eta,
                "calculated_etd": st.calculated_etd,
                "latest_exit_time": ah.get("latest_exit_time"),
                "must_finish_by": ah.get("must_finish_by"),
                "deadline_hint": ah.get("deadline_hint"),
                "flexible_window_hint": ah.get("flexible_window_hint"),
                "local_weather": local_w,
                "validation_warnings": warns,
                "suggested_fixes": fixes,
            }
        )

    db.commit()
    is_change_day = is_true_accommodation_change_day(
        bookings_by_id.get(trip_day.start_booking_id) if trip_day.start_booking_id else None,
        bookings_by_id.get(trip_day.end_booking_id) if trip_day.end_booking_id else None,
    )
    draft_legs_count = sum(
        1
        for lg in serialized_legs
        if lg.get("estimation_source") in ("draft_haversine", "haversine_fallback")
    )
    raw_sched_warns = getattr(trip_day, "schedule_warnings_json", None) or "[]"
    try:
        parsed_sched_warns = json.loads(raw_sched_warns)
        if not isinstance(parsed_sched_warns, list):
            parsed_sched_warns = []
    except Exception:
        parsed_sched_warns = []

    return {
        "day": {
            "id": trip_day.id,
            "day_number": trip_day.day_number,
            "trip_date": trip_day.trip_date,
            "title": trip_day.title,
            "day_start_time": trip_day.day_start_time,
            "start_booking_id": trip_day.start_booking_id,
            "end_booking_id": trip_day.end_booking_id,
            "is_accommodation_change_day": is_change_day,
            "suggest_luggage_layer": is_change_day,
            "transport_bounds": transport_bounds,
            "schedule_warnings": parsed_sched_warns,
        },
        "weather_and_daylight": city_weather,
        "stops": serialized_stops,
        "legs": serialized_legs,
        "draft_legs_count": draft_legs_count,
    }
