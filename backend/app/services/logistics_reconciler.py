"""Универсальный сервис сверки логистики и изменений плана поездки (`logistics_reconciler.py`).

Работает строго без географической привязки (Geography-Agnostic):
1. `Pre-Arrival Reconciliation`: вычисляет фактическое время прилета по самому раннему активному
   (`status != 'cancelled'`) транспорту и выявляет пропущенные дни/невозможные ранние слоты и брони до прилета.
2. `Intercity Gap Detector`: обнаруживает разрыв `> 40 км` между точкой прибытия транспорта (`Node A`)
   и ближайшим жильем/точкой дня (`Node B`) при отсутствии промежуточного переезда.
3. `Slot Feasibility Analyzer`: рассчитывает два сценария достижения каждого жесткого слота (`eta_with_hotel`
   и `eta_direct` без заезда в отель) и формирует точное предупреждение с быстрыми действиями.
4. `reconcile_trip_integrity`: идемпотентная сверка БД — склейка дублей `Place` в радиусе `< 350 м` с переносом
   билетов/файлов `Ticket Vault`, удаление дублей слотов и синхронизация пропущенных дней.
"""

from datetime import date
from pathlib import Path
import shutil
import sqlite3
from typing import Any, Optional
from sqlalchemy.orm import Session

from app.config import get_trip_dir
from app.database import create_session_for_trip
from app.models import Booking, DayStop, Expense, Place, RouteLeg, Ticket, TripDay, TripSettings
from app.services.booking_dedup_and_places import (
    canonicalize_place_title,
    sync_confirmed_bookings_to_places,
)
from app.services.booking_sync_service import reconcile_accommodation_anchors_and_conflicts
from app.services.kml_importer import haversine_meters
from app.services.routing import minutes_to_hhmm, parse_hhmm_to_minutes

INTERCITY_GAP_THRESHOLD_M = 40_000.0  # 40 км
AIRPORT_EXIT_AND_STATION_BUFFER_MIN = 50
HOTEL_CHECKIN_BUFFER_MIN = 30


def _resolve_active_arrival_booking(db: Session) -> Optional[Booking]:
    """Возвращает самый ранний активный (`status != 'cancelled'`) транспорт прибытия (`flight` / `train` / `ferry`)."""
    candidates = (
        db.query(Booking)
        .filter(
            Booking.status == "confirmed",
            Booking.booking_type.in_(("flight", "train", "ferry")),
        )
        .order_by(Booking.start_datetime.asc(), Booking.id.asc())
        .all()
    )
    return candidates[0] if candidates else None


def _resolve_booking_arrival_date_and_min(bk: Booking) -> tuple[Optional[str], Optional[int]]:
    """Извлекает `(YYYY-MM-DD, минуты_от_полуночи)` фактического прибытия транспорта."""
    raw = (bk.end_datetime or bk.start_datetime or "").strip()
    if len(raw) < 10:
        return None, None
    d_str = raw[:10]
    m_val: Optional[int] = None
    if "T" in raw and len(raw) >= 16:
        hhmm = raw[11:16]
        if hhmm not in ("00:00", "23:59"):
            m_val = parse_hhmm_to_minutes(hhmm)
    return d_str, m_val


def analyze_trip_logistics(db: Session) -> dict[str, Any]:
    """Выполняет полный универсальный аудит логистики: `pre_arrival`, `intercity_gaps` и `slot_feasibility`."""
    settings = db.query(TripSettings).first()
    base_city = (settings.base_city_name if settings else None) or "Целевой город"
    days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    all_bookings = (
        db.query(Booking)
        .filter(Booking.status != "cancelled")
        .order_by(Booking.start_datetime.asc(), Booking.id.asc())
        .all()
    )
    places_by_id = {
        int(p.id): p
        for p in db.query(Place).filter(Place.is_deleted.is_(False)).all()
    }

    # 1. Pre-Arrival Reconciliation
    arrival_bk = _resolve_active_arrival_booking(db)
    pre_arrival_info: dict[str, Any] = {
        "has_issues": False,
        "actual_arrival_date": None,
        "actual_arrival_time": None,
        "arrival_booking_title": arrival_bk.title if arrival_bk else None,
        "skipped_days": [],
        "impossible_stops": [],
        "impossible_bookings": [],
    }
    if arrival_bk is not None:
        arr_date, arr_min = _resolve_booking_arrival_date_and_min(arrival_bk)
        pre_arrival_info["actual_arrival_date"] = arr_date
        pre_arrival_info["actual_arrival_time"] = (
            minutes_to_hhmm(arr_min) if arr_min is not None else None
        )
        if arr_date:
            for d in days:
                if d.trip_date < arr_date:
                    walk_stops = [
                        st
                        for st in db.query(DayStop).filter(DayStop.day_id == d.id).all()
                        if st.stop_role in ("visit", "meal") and st.booking_id is None
                    ]
                    if walk_stops:
                        pre_arrival_info["skipped_days"].append(
                            {
                                "day_number": d.day_number,
                                "trip_date": d.trip_date,
                                "walk_stops_count": len(walk_stops),
                            }
                        )
                elif d.trip_date == arr_date and arr_min is not None:
                    for st in db.query(DayStop).filter(DayStop.day_id == d.id).all():
                        if st.fixed_time_slot and parse_hhmm_to_minutes(st.fixed_time_slot) < arr_min:
                            pl = places_by_id.get(st.place_id) if st.place_id else None
                            pre_arrival_info["impossible_stops"].append(
                                {
                                    "stop_id": st.id,
                                    "day_number": d.day_number,
                                    "title": pl.name if pl else "Точка",
                                    "fixed_time_slot": st.fixed_time_slot,
                                }
                            )

            for bk in all_bookings:
                if bk.id == arrival_bk.id:
                    continue
                b_dt = (bk.start_datetime or "").strip()
                if len(b_dt) < 10:
                    continue
                b_date = b_dt[:10]
                if b_date < arr_date:
                    pre_arrival_info["impossible_bookings"].append(
                        {
                            "id": bk.id,
                            "booking_type": bk.booking_type,
                            "title": bk.title,
                            "start_datetime": bk.start_datetime,
                        }
                    )
                elif (
                    b_date == arr_date
                    and arr_min is not None
                    and bk.booking_type not in ("accommodation",)
                    and "T" in b_dt
                    and b_dt[11:16] not in ("00:00", "23:59")
                    and parse_hhmm_to_minutes(b_dt[11:16]) < arr_min
                ):
                    pre_arrival_info["impossible_bookings"].append(
                        {
                            "id": bk.id,
                            "booking_type": bk.booking_type,
                            "title": bk.title,
                            "start_datetime": bk.start_datetime,
                        }
                    )

        pre_arrival_info["has_issues"] = bool(
            pre_arrival_info["skipped_days"]
            or pre_arrival_info["impossible_stops"]
            or pre_arrival_info["impossible_bookings"]
        )

    # 2. Intercity Gap Detector & 3. Slot Feasibility Analyzer
    intercity_gaps: list[dict[str, Any]] = []
    slot_feasibility: list[dict[str, Any]] = []

    for d in days:
        day_transports = [
            bk
            for bk in all_bookings
            if bk.booking_type == "flight"
            and bk.status == "confirmed"
            and ((bk.start_datetime or "")[:10] == d.trip_date or (bk.end_datetime or "")[:10] == d.trip_date)
        ]
        if not day_transports:
            continue

        arr_bk = day_transports[0]
        if arr_bk.lat is None or arr_bk.lng is None:
            continue

        day_stops = (
            db.query(DayStop)
            .filter(DayStop.day_id == d.id)
            .order_by(DayStop.order_index.asc(), DayStop.id.asc())
            .all()
        )
        # Ищем отель заселения / ночевки или первую целевую точку этого дня
        target_bk = next(
            (
                bk
                for bk in all_bookings
                if bk.booking_type == "accommodation"
                and (bk.start_datetime or "")[:10] <= d.trip_date < ((bk.end_datetime or "9999-12-31")[:10])
                and bk.lat is not None
                and bk.lng is not None
            ),
            None,
        )
        t_lat = float(target_bk.lat) if target_bk and target_bk.lat is not None else (float(settings.base_lat) if settings and settings.base_lat is not None else None)
        t_lng = float(target_bk.lng) if target_bk and target_bk.lng is not None else (float(settings.base_lng) if settings and settings.base_lng is not None else None)
        if t_lat is None or t_lng is None:
            continue

        dist_m = haversine_meters(float(arr_bk.lat), float(arr_bk.lng), t_lat, t_lng)
        if dist_m <= INTERCITY_GAP_THRESHOLD_M:
            continue

        dist_km = round(dist_m / 1000.0, 1)
        has_transfer = any(
            bk.booking_type in ("train", "ferry", "car_rental")
            and (bk.start_datetime or "")[:10] == d.trip_date
            and bk.id != arr_bk.id
            for bk in all_bookings
        )

        _, arr_min = _resolve_booking_arrival_date_and_min(arr_bk)
        arr_hhmm = minutes_to_hhmm(arr_min) if arr_min is not None else "12:00"
        eff_arr_min = arr_min if arr_min is not None else 12 * 60
        intercity_ride_min = max(45, int(round((dist_km / 85.0) * 60.0)))
        suggested_dep_min = eff_arr_min + AIRPORT_EXIT_AND_STATION_BUFFER_MIN

        from_city = (
            getattr(arr_bk, "destination_city", None)
            or getattr(arr_bk, "destination_code", None)
            or arr_bk.address
            or "Город прилета"
        )
        to_city = base_city

        if not has_transfer:
            intercity_gaps.append(
                {
                    "day_number": d.day_number,
                    "trip_date": d.trip_date,
                    "arrival_booking_id": arr_bk.id,
                    "from_label": from_city,
                    "to_label": to_city,
                    "distance_km": dist_km,
                    "arrival_time": arr_hhmm,
                    "suggested_departure_time": minutes_to_hhmm(suggested_dep_min),
                    "estimated_ride_min": intercity_ride_min,
                    "estimated_total_min": AIRPORT_EXIT_AND_STATION_BUFFER_MIN + intercity_ride_min,
                }
            )

        # Проверка успеваемости ко всем жестким слотам этого дня
        has_hotel_checkin = any(st.stop_role == "checkin_hotel" for st in day_stops)
        for st in day_stops:
            if not st.fixed_time_slot:
                continue
            slot_min = parse_hhmm_to_minutes(st.fixed_time_slot)
            eta_direct_min = suggested_dep_min + intercity_ride_min + 15
            eta_with_hotel_min = eta_direct_min + HOTEL_CHECKIN_BUFFER_MIN
            if eta_with_hotel_min > slot_min - 20:
                pl = places_by_id.get(st.place_id) if st.place_id else None
                slot_feasibility.append(
                    {
                        "day_number": d.day_number,
                        "trip_date": d.trip_date,
                        "stop_id": st.id,
                        "place_name": pl.name if pl else "Слот",
                        "slot_time": st.fixed_time_slot,
                        "eta_with_hotel": minutes_to_hhmm(eta_with_hotel_min),
                        "eta_direct": minutes_to_hhmm(eta_direct_min),
                        "delay_with_hotel_min": max(0, eta_with_hotel_min - slot_min),
                        "can_make_direct": eta_direct_min <= slot_min,
                        "has_hotel_checkin": has_hotel_checkin,
                    }
                )

    return {
        "pre_arrival": pre_arrival_info,
        "intercity_gaps": intercity_gaps,
        "slot_feasibility": slot_feasibility,
    }


def apply_pre_arrival_sync(
    db: Session,
    cancel_impossible_bookings: bool = True,
) -> dict[str, Any]:
    """Синхронизирует дни и остановки с фактическим временем прилёта (без удаления мест из `places`)."""
    analysis = analyze_trip_logistics(db)
    pre = analysis["pre_arrival"]
    if not pre["has_issues"]:
        return {"updated_days": 0, "returned_stops": 0, "cancelled_bookings": 0}

    arr_date = pre["actual_arrival_date"]
    returned_stops = 0
    updated_days = 0
    cancelled_bookings = 0

    for skipped in pre["skipped_days"]:
        d = db.query(TripDay).filter(TripDay.day_number == skipped["day_number"]).first()
        if not d:
            continue
        stops = db.query(DayStop).filter(DayStop.day_id == d.id).all()
        for st in stops:
            if st.stop_role in ("visit", "meal") and st.booking_id is None:
                db.delete(st)
                returned_stops += 1
        d.title = f"День {d.day_number} (до прилёта)"
        updated_days += 1

    for imp_st in pre["impossible_stops"]:
        st = db.query(DayStop).filter(DayStop.id == imp_st["stop_id"]).first()
        if st:
            db.delete(st)
            returned_stops += 1

    if cancel_impossible_bookings:
        for imp_bk in pre["impossible_bookings"]:
            bk = db.query(Booking).filter(Booking.id == imp_bk["id"]).first()
            if bk:
                bk.status = "cancelled"
                cancelled_bookings += 1

    db.commit()
    reconcile_accommodation_anchors_and_conflicts(db)
    return {
        "actual_arrival_date": arr_date,
        "updated_days": updated_days,
        "returned_stops": returned_stops,
        "cancelled_bookings": cancelled_bookings,
    }


def create_intercity_transfer_booking(
    db: Session,
    day_number: int,
    transfer_kind: str = "high_speed_train",
    departure_time: Optional[str] = None,
    arrival_time: Optional[str] = None,
    status: str = "draft",
) -> Booking:
    """Создаёт бронь/черновик межгородского переезда для выбранного дня и пересчитывает цепочку якорей."""
    trip_day = db.query(TripDay).filter(TripDay.day_number == day_number).first()
    if not trip_day:
        raise ValueError(f"День {day_number} не найден")

    settings = db.query(TripSettings).first()
    base_city = (settings.base_city_name if settings else None) or "Город назначения"
    base_lat = float(settings.base_lat) if settings and settings.base_lat is not None else None
    base_lng = float(settings.base_lng) if settings and settings.base_lng is not None else None

    arr_bk = (
        db.query(Booking)
        .filter(
            Booking.booking_type == "flight",
            Booking.status == "confirmed",
        )
        .order_by(Booking.start_datetime.asc(), Booking.id.asc())
        .all()
    )
    matched_arr = next(
        (
            b
            for b in arr_bk
            if (b.start_datetime or "")[:10] == trip_day.trip_date
            or (b.end_datetime or "")[:10] == trip_day.trip_date
        ),
        None,
    )
    from_city = (
        (getattr(matched_arr, "destination_city", None) or getattr(matched_arr, "destination_code", None) or "Город прилета")
        if matched_arr
        else "Город прилета"
    )
    from_lat = float(matched_arr.lat) if matched_arr and matched_arr.lat is not None else None
    from_lng = float(matched_arr.lng) if matched_arr and matched_arr.lng is not None else None

    _, arr_min = _resolve_booking_arrival_date_and_min(matched_arr) if matched_arr else (None, None)
    dep_min = (
        parse_hhmm_to_minutes(departure_time)
        if departure_time
        else ((arr_min or 12 * 60) + AIRPORT_EXIT_AND_STATION_BUFFER_MIN)
    )
    dist_km = (
        haversine_meters(from_lat, from_lng, base_lat, base_lng) / 1000.0
        if (from_lat is not None and from_lng is not None and base_lat is not None and base_lng is not None)
        else 150.0
    )
    speed_kmh = 180.0 if transfer_kind == "high_speed_train" else (95.0 if transfer_kind == "train" else 75.0)
    ride_min = max(40, int(round((dist_km / speed_kmh) * 60.0)))
    end_min = parse_hhmm_to_minutes(arrival_time) if arrival_time else (dep_min + ride_min)

    kind_labels = {
        "high_speed_train": ("train", f"Скоростной поезд: {from_city} -> {base_city}"),
        "train": ("train", f"Поезд / Электричка: {from_city} -> {base_city}"),
        "bus": ("train", f"Автобус: {from_city} -> {base_city}"),
        "car": ("car_rental", f"Авто / Такси: {from_city} -> {base_city}"),
    }
    b_type, title = kind_labels.get(transfer_kind, kind_labels["train"])

    bk = Booking(
        booking_type=b_type,
        status=status if status in ("confirmed", "draft") else "draft",
        source="manual",
        title=title,
        origin_city=from_city,
        destination_city=base_city,
        lat=from_lat,
        lng=from_lng,
        dropoff_lat=base_lat,
        dropoff_lng=base_lng,
        start_datetime=f"{trip_day.trip_date}T{minutes_to_hhmm(dep_min)}",
        end_datetime=f"{trip_day.trip_date}T{minutes_to_hhmm(end_min)}",
    )
    db.add(bk)
    db.commit()
    db.refresh(bk)
    reconcile_accommodation_anchors_and_conflicts(db)
    return bk


def reconcile_trip_integrity(
    trip_slug: str,
    create_backup: bool = True,
) -> dict[str, Any]:
    """Идемпотентная сверка и автоочистка целостности поездки в `trip.db`:
    1) делает резервную копию `.pre_reconcile.bak` (при `create_backup=True`);
    2) склеивает дубли `Place` с разными суффиксами в радиусе `< 350 м` с переносом `Ticket`, `DayStop`, `Expense`;
    3) удаляет дублирующие слоты на одно и то же место в одном дне и сортирует `DayStop` хронологически;
    4) переводит старые рейсы прилета до нового фактического прилета в статус `cancelled` и пересчитывает якоря.
    """
    trip_dir = get_trip_dir(trip_slug, create_if_missing=False)
    db_path = trip_dir / "trip.db"
    if create_backup and db_path.is_file():
        bak_path = trip_dir / "trip.db.pre_reconcile.bak"
        raw_conn = sqlite3.connect(str(db_path))
        try:
            raw_conn.execute("PRAGMA wal_checkpoint(FULL);")
            raw_conn.commit()
        finally:
            raw_conn.close()
        shutil.copy2(db_path, bak_path)

    merged_places_count = 0
    removed_dup_stops = 0
    cancelled_old_flights = 0

    with create_session_for_trip(trip_slug) as db:
        # 1. Склейка дублей Place с совпадающим каноническим именем в радиусе < 350 м
        active_places = (
            db.query(Place)
            .filter(Place.is_deleted.is_(False))
            .order_by(Place.id.asc())
            .all()
        )
        canonical_masters: list[Place] = []
        for pl in active_places:
            pl_canon = canonicalize_place_title(pl.name)
            pl_tokens = {t for t in pl_canon.split() if len(t) >= 3}
            master = next(
                (
                    m
                    for m in canonical_masters
                    if haversine_meters(m.lat, m.lng, pl.lat, pl.lng) <= 350.0
                    and (
                        canonicalize_place_title(m.name) == pl_canon
                        or bool(pl_tokens & {t for t in canonicalize_place_title(m.name).split() if len(t) >= 3})
                    )
                    and pl.source in ("ticket_sync", "booking_sync", "schedule_doc")
                ),
                None,
            )
            if master is None:
                canonical_masters.append(pl)
                continue

            # Переносим Ticket, DayStop, Expense на master-точку
            for tk in db.query(Ticket).filter(Ticket.place_id == pl.id).all():
                tk.place_id = master.id
            for st in db.query(DayStop).filter(DayStop.place_id == pl.id).all():
                st.place_id = master.id
            for exp in db.query(Expense).filter(Expense.place_id == pl.id).all():
                exp.place_id = master.id
            pl.is_deleted = True
            merged_places_count += 1
        db.flush()

        # 2. Дедупликация билетов и DayStop на одно и то же место в одном дне
        for d in db.query(TripDay).order_by(TripDay.day_number.asc()).all():
            stops = (
                db.query(DayStop)
                .filter(DayStop.day_id == d.id)
                .order_by(DayStop.order_index.asc(), DayStop.id.asc())
                .all()
            )
            by_place_walk: dict[int, list[DayStop]] = {}
            for st in stops:
                if st.place_id and st.stop_role in ("visit", "meal") and st.booking_id is None:
                    by_place_walk.setdefault(int(st.place_id), []).append(st)

            for pid, p_stops in by_place_walk.items():
                if len(p_stops) <= 1:
                    continue
                # Ищем актуальный купленный билет на эту дату
                actual_tk = (
                    db.query(Ticket)
                    .filter(Ticket.place_id == pid, Ticket.slot_date == d.trip_date)
                    .order_by(Ticket.id.desc())
                    .first()
                )
                keeper: DayStop | None = None
                if actual_tk and actual_tk.slot_time:
                    keeper = next(
                        (s for s in p_stops if s.fixed_time_slot == actual_tk.slot_time),
                        None,
                    )
                if keeper is None:
                    keeper = p_stops[-1]
                for s in p_stops:
                    if s.id != keeper.id:
                        db.delete(s)
                        removed_dup_stops += 1

        # 3. Если есть несколько подтвержденных рейсов прилета в разные начальные даты поездки,
        # более ранний отмененный/замененный рейс (до нового прилета) переводим в cancelled
        confirmed_flights = (
            db.query(Booking)
            .filter(Booking.booking_type == "flight", Booking.status == "confirmed")
            .order_by(Booking.start_datetime.asc(), Booking.id.asc())
            .all()
        )
        if len(confirmed_flights) >= 2:
            settings = db.query(TripSettings).first()
            trip_start = (settings.start_date if settings else "")[:10]
            # Если более ранний рейс приходится на дату ДО текущего start_date, а другой — на start_date
            has_flight_on_start = any((f.start_datetime or "")[:10] == trip_start for f in confirmed_flights)
            if has_flight_on_start and trip_start:
                for f in confirmed_flights:
                    if (f.start_datetime or "")[:10] < trip_start:
                        f.status = "cancelled"
                        cancelled_old_flights += 1

        db.commit()
        reconcile_accommodation_anchors_and_conflicts(db)
        pre_sync = apply_pre_arrival_sync(db, cancel_impossible_bookings=False)

    return {
        "trip_slug": trip_slug,
        "merged_duplicate_places": merged_places_count,
        "removed_duplicate_stops": removed_dup_stops,
        "cancelled_old_flights": cancelled_old_flights,
        "pre_arrival_sync": pre_sync,
    }
