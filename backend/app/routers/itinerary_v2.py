"""Модульный роутер городского маршрута v2.0 (`trip_days`, `day_stops`, `route_legs`, `DayContextMapLayers`, `nearby-now`).

Не изменяет существующий роутер `routers/routing.py` (OSRM для `trip_mode == 'roadtrip'`).
Эндпоинты:
- `GET /api/trips/{trip_slug}/days` — календарь всех дней поездки с якорными бронями и флагом переезда.
- `PATCH /api/trips/{trip_slug}/days/{day_number}` — обновление `day_start_time` или `title` дня + пересчет.
- `GET /api/trips/{trip_slug}/days/{day_number}/context` — единый сводный ответ `DayContextMapLayers`
  (метаданные дня, погода + закат `Astral`, `stops` с `suggested_fixes`, `legs`, `active_options`, `muted_places`, `category_layers`).
- `POST /api/trips/{trip_slug}/days/{day_number}/stops` — добавление места из опций или брони в план дня.
- `PUT /api/trips/{trip_slug}/days/{day_number}/stops/reorder` — Drag-and-Drop перестановка остановок дня.
- `PATCH /api/trips/{trip_slug}/days/{day_number}/stops/{stop_id}` — изменение длительности, `fixed_time_slot` или отметка `visited`.
- `DELETE /api/trips/{trip_slug}/days/{day_number}/stops/{stop_id}` — возврат остановки из плана обратно в пул опций.
- `PATCH /api/trips/{trip_slug}/legs/{leg_id}` — переключение транспорта (`walk` | `transit` | `taxi`) и `via`-точек перехода.
- `GET /api/trips/{trip_slug}/legs/{leg_id}/navigation-link` — генерация ссылки живой навигации Google Maps «Только следующий шаг».
- `GET /api/trips/{trip_slug}/nearby-now` — радар «Свободный час / Что открыто рядом сейчас».
"""

from datetime import datetime, timezone
import json
from typing import Any, Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from app.config import get_trip_dir
from app.database import get_db, log_audit
from app.models import (
    Booking,
    DayStop,
    LegViaPoint,
    Place,
    RouteLeg,
    Ticket,
    TripDay,
)
from app.schemas_v2 import (
    DayStopCreateRequest,
    DayStopUpdateRequest,
    ReorderDayStopsRequest,
    RouteLegUpdateRequest,
)
from app.services.city_auto_grouper import auto_group_unassigned_places_into_days
from app.services.city_weather_and_layers import (
    build_day_context_layers,
    find_nearby_open_now,
)
from app.services.day_hotel_anchors import (
    compute_default_insert_index_before_end_anchor,
    ensure_day_accommodation_anchor_stops,
    is_true_accommodation_change_day,
)
from app.services.google_routes_service import build_live_step_navigation_url
from app.services.schedule_doc_importer import (
    ScheduleSourceError,
    apply_schedule_import_plan,
    build_schedule_import_preview,
    clear_city_day_stops,
    dismiss_day_schedule_warning,
    reset_trip_schedule_import,
)
from app.services.timeline_engine import recalculate_city_day_timeline

router = APIRouter(prefix="/api/trips/{trip_slug}", tags=["City Itinerary V2"])


def _get_trip_day_or_404(db: Session, day_number: int) -> TripDay:
    """Находит запись `TripDay` по порядковому номеру дня или возвращает HTTP 404."""
    day = db.query(TripDay).filter(TripDay.day_number == day_number).first()
    if not day:
        raise HTTPException(status_code=404, detail=f"День #{day_number} не найден в календаре поездки")
    return day


async def _build_full_day_context_response(
    db: Session,
    trip_day: TripDay,
    allow_external_routes_api: bool = False,
    target_leg_id: int | None = None,
) -> dict[str, Any]:
    """Пересчитывает таймлайн (по умолчанию в черновом режиме за 0 запросов Google) и прикрепляет слои `active_options` / `muted_places`."""
    timeline_data = await recalculate_city_day_timeline(
        db=db,
        trip_day=trip_day,
        allow_external_routes_api=allow_external_routes_api,
        target_leg_id=target_leg_id,
    )
    planned_place_ids = {
        int(st["place_id"])
        for st in timeline_data["stops"]
        if st.get("place_id") is not None
    }
    has_rain_risk = bool(
        timeline_data["weather_and_daylight"].get("has_daytime_rain_risk", False)
    )
    layers_data = build_day_context_layers(
        db=db,
        trip_day=trip_day,
        planned_place_ids=planned_place_ids,
        has_rain_risk=has_rain_risk,
    )
    return {
        **timeline_data,
        **layers_data,
    }


@router.get("/days")
def list_trip_days(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    """Возвращает список всех календарных дней поездки с якорными бронями и признаком смены жилья."""
    _ = trip_slug
    days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    bookings_by_id = {b.id: b for b in db.query(Booking).all()}
    result: list[dict[str, Any]] = []
    for d in days:
        is_change = is_true_accommodation_change_day(
            bookings_by_id.get(d.start_booking_id) if d.start_booking_id else None,
            bookings_by_id.get(d.end_booking_id) if d.end_booking_id else None,
        )
        stops_cnt = db.query(DayStop).filter(DayStop.day_id == d.id).count()
        try:
            sched_warns = json.loads(getattr(d, "schedule_warnings_json", None) or "[]")
            if not isinstance(sched_warns, list):
                sched_warns = []
        except Exception:
            sched_warns = []
        result.append(
            {
                "id": d.id,
                "day_number": d.day_number,
                "trip_date": d.trip_date,
                "title": d.title,
                "day_start_time": d.day_start_time,
                "start_booking_id": d.start_booking_id,
                "end_booking_id": d.end_booking_id,
                "is_accommodation_change_day": is_change,
                "stops_count": stops_cnt,
                "schedule_warnings": sched_warns,
            }
        )
    return result


@router.patch("/days/{day_number}")
async def update_trip_day_meta(
    trip_slug: str,
    day_number: int,
    payload: dict[str, Any],
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Обновляет время старта дня (`day_start_time`) или заголовок (`title`) и пересчитывает таймлайн."""
    _ = trip_slug
    trip_day = _get_trip_day_or_404(db, day_number)
    if "title" in payload:
        trip_day.title = str(payload["title"]).strip() if payload["title"] is not None else None
    if "day_start_time" in payload:
        raw_st = payload["day_start_time"]
        trip_day.day_start_time = (
            str(raw_st).strip()[:5]
            if raw_st is not None and str(raw_st).strip()
            else None
        )
    dep_buf = int(payload["departure_buffer_min"]) if payload.get("departure_buffer_min") is not None else None
    db.flush()
    timeline_data = await recalculate_city_day_timeline(
        db=db,
        trip_day=trip_day,
        allow_external_routes_api=False,
        departure_buffer_min=dep_buf,
    )
    planned_place_ids = {
        int(st["place_id"])
        for st in timeline_data["stops"]
        if st.get("place_id") is not None
    }
    has_rain_risk = bool(
        timeline_data["weather_and_daylight"].get("has_daytime_rain_risk", False)
    )
    layers_data = build_day_context_layers(
        db=db,
        trip_day=trip_day,
        planned_place_ids=planned_place_ids,
        has_rain_risk=has_rain_risk,
    )
    return {**timeline_data, **layers_data}


@router.get("/days/{day_number}/context")
async def get_day_context_map_layers(
    trip_slug: str,
    day_number: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Возвращает полный контекст выбранного Дня N (`DayContextMapLayers`) за один запрос (в черновом/кэш режиме за 0 вызовов Google)."""
    _ = trip_slug
    trip_day = _get_trip_day_or_404(db, day_number)
    return await _build_full_day_context_response(db, trip_day, allow_external_routes_api=False)


@router.post("/days/{day_number}/calculate-exact-route")
async def calculate_exact_city_day_route(
    trip_slug: str,
    day_number: int,
    leg_id: Optional[int] = Query(None, description="Опциональный ID одного перехода для точечного уточнения"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Явно рассчитывает точные маршруты и высоты дня (или одного сегмента `leg_id`) через Google Routes / Elevation API."""
    trip_day = _get_trip_day_or_404(db, day_number)
    log_audit(
        db,
        "Марина",
        "exact_route_calc",
        f"Запрошен точный расчет маршрута Дня {day_number} ({trip_slug}, leg_id={leg_id})",
    )
    return await _build_full_day_context_response(
        db=db,
        trip_day=trip_day,
        allow_external_routes_api=True,
        target_leg_id=leg_id,
    )


@router.post("/days/auto-group-draft")
async def run_draft_auto_grouping_by_days(
    trip_slug: str,
    active_day_number: int = Query(1, ge=1),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Черновая географическая автогруппировка нераспределенных локаций по дням поездки за `0` вызовов Google / LLM API."""
    summary = auto_group_unassigned_places_into_days(db)
    for d_num in summary["days_updated"]:
        d_obj = db.query(TripDay).filter(TripDay.day_number == d_num).first()
        if d_obj:
            await recalculate_city_day_timeline(db, d_obj, allow_external_routes_api=False)
    log_audit(
        db,
        "Марина",
        "auto_group_draft",
        f"Автогруппировка опций по дням ({trip_slug}): распределено {summary['assigned_count']}",
    )
    target_day = (
        db.query(TripDay).filter(TripDay.day_number == active_day_number).first()
        or db.query(TripDay).order_by(TripDay.day_number.asc()).first()
    )
    context_payload = (
        await _build_full_day_context_response(db, target_day, allow_external_routes_api=False)
        if target_day
        else None
    )
    return {
        **summary,
        "context": context_payload,
    }


@router.post("/days/{day_number}/stops")
async def add_stop_to_city_day(
    trip_slug: str,
    day_number: int,
    payload: DayStopCreateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Добавляет место из пула опций (или якорную бронь) в план дня и каскадно пересчитывает таймлайн."""
    trip_day = _get_trip_day_or_404(db, day_number)
    if payload.place_id is None and payload.booking_id is None:
        raise HTTPException(status_code=400, detail="Необходимо указать place_id или booking_id")

    fixed_slot = payload.fixed_time_slot
    duration_min = payload.planned_duration_min if "planned_duration_min" in payload.model_fields_set else None

    if payload.place_id is not None:
        place = db.query(Place).filter(Place.id == payload.place_id).first()
        if not place:
            raise HTTPException(status_code=404, detail="Локация не найдена")
        # Авто-подхват купленного слота из Ticket Vault на дату этого дня (только если точка еще не добавлена с этим слотом)
        if not fixed_slot:
            purchased_ticket = (
                db.query(Ticket)
                .filter(
                    Ticket.place_id == place.id,
                    Ticket.status == "purchased",
                    Ticket.slot_date == trip_day.trip_date,
                )
                .first()
            )
            if purchased_ticket and purchased_ticket.slot_time:
                already_has_slot = (
                    db.query(DayStop)
                    .filter(
                        DayStop.day_id == trip_day.id,
                        DayStop.place_id == place.id,
                        DayStop.fixed_time_slot == purchased_ticket.slot_time,
                    )
                    .first()
                )
                if not already_has_slot:
                    fixed_slot = purchased_ticket.slot_time

    if payload.booking_id is not None:
        bk = db.query(Booking).filter(Booking.id == payload.booking_id).first()
        if not bk:
            raise HTTPException(status_code=404, detail="Бронь не найдена")

    # Перед вычислением позиции вставки убеждаемся, что якорные отели дня уже стоят на своих краях,
    # чтобы новые музеи и кафе вставлялись внутрь дня ПЕРЕД вечерним отелем ночевки (anchor_end)!
    existing_stops = ensure_day_accommodation_anchor_stops(
        db, trip_day, reset_suppression=False
    )
    default_idx = compute_default_insert_index_before_end_anchor(existing_stops, db=db)
    if "order_index" in payload.model_fields_set and payload.order_index is not None:
        insert_idx = min(max(0, payload.order_index), len(existing_stops))
    else:
        insert_idx = default_idx

    if payload.stop_role == "anchor_start":
        trip_day.suppress_start_anchor = False
    elif payload.stop_role == "anchor_end":
        trip_day.suppress_end_anchor = False

    for st in existing_stops:
        if st.order_index >= insert_idx:
            st.order_index += 1

    new_stop = DayStop(
        day_id=trip_day.id,
        place_id=payload.place_id,
        booking_id=payload.booking_id,
        order_index=insert_idx,
        stop_role=payload.stop_role,
        planned_duration_min=duration_min,
        fixed_time_slot=fixed_slot,
    )
    db.add(new_stop)
    db.flush()

    log_audit(db, "Марина", "day_stop_add", f"Добавлена остановка в День {day_number} ({trip_slug})")
    return await _build_full_day_context_response(db, trip_day, allow_external_routes_api=False)


@router.put("/days/{day_number}/stops/reorder")
async def reorder_city_day_stops(
    trip_slug: str,
    day_number: int,
    payload: ReorderDayStopsRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Изменяет порядок остановок дня (Drag-and-Drop) с пересчетом переходов по бакетированному кэшу."""
    _ = trip_slug
    trip_day = _get_trip_day_or_404(db, day_number)
    stops = db.query(DayStop).filter(DayStop.day_id == trip_day.id).all()
    by_id = {st.id: st for st in stops}

    idx_cursor = 0
    seen: set[int] = set()
    for sid in payload.stop_ids:
        if sid in by_id and sid not in seen:
            by_id[sid].order_index = idx_cursor
            idx_cursor += 1
            seen.add(sid)
    for st in sorted(stops, key=lambda x: x.order_index):
        if st.id not in seen:
            st.order_index = idx_cursor
            idx_cursor += 1

    db.flush()
    return await _build_full_day_context_response(db, trip_day, allow_external_routes_api=False)


@router.patch("/days/{day_number}/stops/{stop_id}")
async def update_city_day_stop(
    trip_slug: str,
    day_number: int,
    stop_id: int,
    payload: DayStopUpdateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Обновляет длительность, фиксированный слот или статус посещения (`visited` с привязкой `visited_on_day_id`)."""
    _ = trip_slug
    trip_day = _get_trip_day_or_404(db, day_number)
    stop = (
        db.query(DayStop)
        .filter(DayStop.id == stop_id, DayStop.day_id == trip_day.id)
        .first()
    )
    if not stop:
        raise HTTPException(status_code=404, detail="Остановка дня не найдена")

    data = payload.model_dump(exclude_unset=True)
    new_visit_status = data.pop("visit_status", None)
    for key, val in data.items():
        setattr(stop, key, val)

    if new_visit_status and stop.place_id:
        pl = db.query(Place).filter(Place.id == stop.place_id).first()
        if pl:
            pl.visit_status = new_visit_status
            pl.status = "planned" if new_visit_status == "unvisited" else new_visit_status
            if new_visit_status == "visited":
                pl.visited_on_day_id = trip_day.id
            elif new_visit_status == "unvisited":
                pl.visited_on_day_id = None

    db.flush()
    return await _build_full_day_context_response(db, trip_day, allow_external_routes_api=False)


@router.post("/days/{day_number}/stops/{stop_id}/move-to-day")
async def move_city_stop_to_another_day(
    trip_slug: str,
    day_number: int,
    stop_id: int,
    payload: dict[str, Any],
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Переносит остановку `stop_id` из текущего дня в целевой день `target_day_number` в черновом режиме за `0` вызовов Google."""
    _ = trip_slug
    source_day = _get_trip_day_or_404(db, day_number)
    target_day_num = int(payload.get("target_day_number") or 0)
    target_day = _get_trip_day_or_404(db, target_day_num)

    stop = (
        db.query(DayStop)
        .filter(DayStop.id == stop_id, DayStop.day_id == source_day.id)
        .first()
    )
    if not stop:
        raise HTTPException(status_code=404, detail="Остановка дня не найдена")

    if target_day.id != source_day.id:
        target_stops = ensure_day_accommodation_anchor_stops(
            db, target_day, reset_suppression=False
        )
        insert_pos = compute_default_insert_index_before_end_anchor(target_stops, db=db)
        for st_target in target_stops:
            if st_target.order_index >= insert_pos:
                st_target.order_index += 1
        stop.day_id = target_day.id
        stop.order_index = insert_pos
        db.flush()
        await recalculate_city_day_timeline(db, target_day, allow_external_routes_api=False)

    return await _build_full_day_context_response(db, source_day, allow_external_routes_api=False)


@router.delete("/days/{day_number}/stops/{stop_id}")
async def remove_city_day_stop(
    trip_slug: str,
    day_number: int,
    stop_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Удаляет остановку из плана дня (возвращая место обратно в пул опций) и пересчитывает соседний переход."""
    _ = trip_slug
    trip_day = _get_trip_day_or_404(db, day_number)
    stop = (
        db.query(DayStop)
        .filter(DayStop.id == stop_id, DayStop.day_id == trip_day.id)
        .first()
    )
    if not stop:
        raise HTTPException(status_code=404, detail="Остановка дня не найдена")

    if stop.stop_role == "anchor_start":
        trip_day.suppress_start_anchor = True
    elif stop.stop_role == "anchor_end":
        trip_day.suppress_end_anchor = True
    elif stop.stop_role == "checkin_hotel":
        trip_day.suppress_arrival_checkin_anchor = True
    else:
        linked_bk = (
            db.query(Booking).filter(Booking.id == stop.booking_id).first()
            if stop.booking_id is not None
            else None
        )
        if linked_bk is not None and linked_bk.booking_type == "car_rental":
            trip_day.suppress_car_rental_anchor = True
        else:
            # Если в день прилета пользователь вручную удаляет остановку заезда в отель сразу после аэропорта/получения авто
            # (решил сразу идти гулять с рюкзаком) — запоминаем suppress_arrival_checkin_anchor, чтобы не навязывать её повторно!
            start_bk = (
                db.query(Booking).filter(Booking.id == trip_day.start_booking_id).first()
                if trip_day.start_booking_id
                else None
            )
            end_bk = (
                db.query(Booking).filter(Booking.id == trip_day.end_booking_id).first()
                if trip_day.end_booking_id
                else None
            )
            is_arrival_hotel_checkin = False
            if (
                start_bk is not None
                and start_bk.booking_type in ("flight", "train", "ferry")
                and end_bk is not None
                and end_bk.booking_type == "accommodation"
            ):
                if linked_bk is not None and linked_bk.id == end_bk.id:
                    is_arrival_hotel_checkin = True
                elif stop.place_id is not None:
                    end_stops = (
                        db.query(DayStop)
                        .filter(
                            DayStop.day_id == trip_day.id,
                            DayStop.stop_role == "anchor_end",
                            DayStop.place_id == stop.place_id,
                        )
                        .first()
                    )
                    if end_stops is not None:
                        is_arrival_hotel_checkin = True
            if is_arrival_hotel_checkin:
                trip_day.suppress_arrival_checkin_anchor = True

    db.delete(stop)
    db.flush()
    return await _build_full_day_context_response(db, trip_day, allow_external_routes_api=False)


@router.post("/days/{day_number}/stops/{stop_id}/duplicate")
async def duplicate_city_day_stop_endpoint(
    trip_slug: str,
    day_number: int,
    stop_id: int,
    position: str = Query(
        "after",
        description="Куда вставить копию: 'after' (сразу ниже текущей точки, order_index + 1) или 'end' (в конец дня перед вечерним отелем)",
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Создает копию остановки в этом же дне (`order_index + 1` или в конец дня перед `anchor_end`) за `0` вызовов Google Routes API."""
    trip_day = _get_trip_day_or_404(db, day_number)
    source_stop = (
        db.query(DayStop)
        .filter(DayStop.id == stop_id, DayStop.day_id == trip_day.id)
        .first()
    )
    if not source_stop:
        raise HTTPException(status_code=404, detail="Исходная остановка дня не найдена")

    ordered_stops = (
        db.query(DayStop)
        .filter(DayStop.day_id == trip_day.id)
        .order_by(DayStop.order_index.asc(), DayStop.id.asc())
        .all()
    )
    for norm_idx, st in enumerate(ordered_stops):
        st.order_index = norm_idx

    if position == "end":
        insert_idx = compute_default_insert_index_before_end_anchor(ordered_stops, db=db)
    else:
        src_pos = next(
            (i for i, st in enumerate(ordered_stops) if st.id == source_stop.id),
            len(ordered_stops) - 1,
        )
        # Если дублируют сам вечерний якорь anchor_end — ставим копию перед ним как дневной заход
        if source_stop.stop_role == "anchor_end":
            insert_idx = src_pos
        else:
            insert_idx = min(src_pos + 1, len(ordered_stops))

    for st in ordered_stops:
        if st.order_index >= insert_idx:
            st.order_index += 1

    dup_role = (
        "visit"
        if source_stop.stop_role in ("anchor_start", "anchor_end")
        else source_stop.stop_role
    )
    duplicated = DayStop(
        day_id=trip_day.id,
        place_id=source_stop.place_id,
        booking_id=source_stop.booking_id if source_stop.place_id is None else None,
        order_index=insert_idx,
        stop_role=dup_role,
        planned_duration_min=source_stop.planned_duration_min,
        # Жесткий билетный слот не дублируем автоматически, чтобы не создать ложный конфликт двух входов в одну минуту
        fixed_time_slot=None,
    )
    db.add(duplicated)
    db.flush()
    log_audit(
        db,
        "Марина",
        "day_stop_duplicate",
        f"Дублирована остановка #{stop_id} в День {day_number} ({trip_slug}, position={position})",
    )
    return await _build_full_day_context_response(db, trip_day, allow_external_routes_api=False)


@router.patch("/legs/{leg_id}")
async def update_route_leg_mode_and_vias(
    trip_slug: str,
    leg_id: int,
    payload: RouteLegUpdateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Переключает транспорт (`walk` | `transit` | `taxi`), расписание и `via`-точки на конкретном `route_leg`."""
    _ = trip_slug
    leg = db.query(RouteLeg).filter(RouteLeg.id == leg_id).first()
    if not leg:
        raise HTTPException(status_code=404, detail="Сегмент перехода route_leg не найден")

    trip_day = db.query(TripDay).filter(TripDay.id == leg.day_id).first()
    if not trip_day:
        raise HTTPException(status_code=404, detail="День сегмента не найден")

    if payload.transport_mode is not None:
        leg.transport_mode = payload.transport_mode

    if payload.last_departure_time is not None:
        try:
            td = json.loads(leg.transit_details_json or "{}")
        except Exception:
            td = {}
        td["last_departure_time"] = payload.last_departure_time
        leg.transit_details_json = json.dumps(td, ensure_ascii=False)

    if payload.via_points is not None:
        db.query(LegViaPoint).filter(LegViaPoint.leg_id == leg.id).delete()
        db.flush()
        for idx, vp in enumerate(payload.via_points):
            pl = db.query(Place).filter(Place.id == vp.place_id).first()
            if not pl:
                raise HTTPException(status_code=404, detail=f"Транзитная via-точка place_id={vp.place_id} не найдена")
            db.add(
                LegViaPoint(
                    leg_id=leg.id,
                    place_id=vp.place_id,
                    order_index=vp.order_index if vp.order_index else idx,
                    pause_duration_min=max(0, vp.pause_duration_min),
                )
            )
    db.flush()
    return await _build_full_day_context_response(db, trip_day, allow_external_routes_api=False)


@router.get("/legs/{leg_id}/navigation-link")
def get_route_leg_live_navigation_link(
    trip_slug: str,
    leg_id: int,
    current_lat: Optional[float] = Query(None, description="Текущая GPS-широта смартфона"),
    current_lng: Optional[float] = Query(None, description="Текущая GPS-долгота смартфона"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Генерирует Deep Link живой навигации Google Maps от текущего GPS к следующей точке через `via`-узлы сегмента."""
    _ = trip_slug
    leg = db.query(RouteLeg).filter(RouteLeg.id == leg_id).first()
    if not leg:
        raise HTTPException(status_code=404, detail="Сегмент перехода route_leg не найден")

    to_stop = db.query(DayStop).filter(DayStop.id == leg.to_stop_id).first()
    if not to_stop:
        raise HTTPException(status_code=404, detail="Целевая остановка сегмента не найдена")

    dest_lat, dest_lng = 40.8518, 14.2681
    dest_gpid: str | None = None
    if to_stop.place_id:
        pl = db.query(Place).filter(Place.id == to_stop.place_id).first()
        if pl:
            dest_lat, dest_lng, dest_gpid = pl.lat, pl.lng, pl.google_place_id
    elif to_stop.booking_id:
        bk = db.query(Booking).filter(Booking.id == to_stop.booking_id).first()
        if bk and bk.lat is not None and bk.lng is not None:
            dest_lat, dest_lng, dest_gpid = bk.lat, bk.lng, bk.google_place_id

    via_rows = (
        db.query(LegViaPoint, Place)
        .join(Place, Place.id == LegViaPoint.place_id)
        .filter(LegViaPoint.leg_id == leg.id)
        .order_by(LegViaPoint.order_index.asc(), LegViaPoint.id.asc())
        .all()
    )
    via_coords = [(pl.lat, pl.lng) for _vr, pl in via_rows]
    origin_gps = (
        (float(current_lat), float(current_lng))
        if current_lat is not None and current_lng is not None
        else None
    )
    url = build_live_step_navigation_url(
        destination_lat=dest_lat,
        destination_lng=dest_lng,
        transport_mode=leg.transport_mode,
        destination_google_place_id=dest_gpid,
        via_coords=via_coords,
        origin_gps=origin_gps,
    )
    return {
        "leg_id": leg.id,
        "transport_mode": leg.transport_mode,
        "via_count": len(via_coords),
        "navigation_url": url,
    }


@router.get("/nearby-now")
def get_nearby_open_now_radar(
    trip_slug: str,
    lat: float = Query(..., description="Текущая широта GPS пользователя"),
    lng: float = Query(..., description="Текущая долгота GPS пользователя"),
    at_datetime: Optional[str] = Query(None, description="ISO дата-время проверки (YYYY-MM-DDTHH:MM)"),
    max_walk_min: int = Query(15, ge=1, le=60, description="Пеший радиус в минутах"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Радар «Свободный час / Что открыто рядом сейчас» (опции и еда/кофе в радиусе `max_walk_min`, вне сиесты и до `last_entry`)."""
    _ = trip_slug
    target_iso = at_datetime or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M")
    items = find_nearby_open_now(
        db=db,
        lat=lat,
        lng=lng,
        at_datetime_iso=target_iso,
        max_walk_min=max_walk_min,
    )
    return {
        "lat": lat,
        "lng": lng,
        "at_datetime": target_iso,
        "max_walk_min": max_walk_min,
        "count": len(items),
        "items": items,
    }


@router.post("/schedule-import/preview")
async def preview_schedule_import_endpoint(
    trip_slug: str,
    raw_text: Optional[str] = Form(None, description="Произвольный текст расписания по дням"),
    google_doc_url: Optional[str] = Form(None, description="Публичная ссылка на Google Docs / Drive"),
    file: Optional[UploadFile] = File(None, description="Файл расписания (.txt, .md, .docx, .pdf)"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Строит предпросмотр (`Preview`) автораспределения расписания по дням с приоритетом подтвержденных броней."""
    file_bytes: Optional[bytes] = None
    file_name: Optional[str] = None
    content_type: Optional[str] = None
    if file is not None:
        file_bytes = await file.read()
        file_name = file.filename
        content_type = file.content_type

    try:
        return await build_schedule_import_preview(
            db=db,
            trip_dir=get_trip_dir(trip_slug),
            raw_text=raw_text,
            google_doc_url=google_doc_url,
            file_name=file_name,
            file_bytes=file_bytes,
            content_type=content_type,
        )
    except ScheduleSourceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Не удалось разобрать документ расписания: {exc}",
        ) from exc


@router.post("/schedule-import/apply")
async def apply_schedule_import_endpoint(
    trip_slug: str,
    payload: dict[str, Any],
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Применяет предпросмотр расписания к дням поездки строго в `Draft Leg Mode` (`0` вызовов Google Routes API)."""
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise HTTPException(
            status_code=422,
            detail="Сначала выполните «Разобрать расписание» — список пунктов для применения пуст.",
        )
    apply_mode = str(payload.get("apply_mode") or "rebuild").strip().lower()
    active_day_num = int(payload.get("active_day_number") or 1)
    intro_notes = payload.get("intro_logistics_notes")
    day_titles = payload.get("day_titles") if isinstance(payload.get("day_titles"), dict) else None

    try:
        summary = await apply_schedule_import_plan(
            db=db,
            items=items,
            apply_mode=apply_mode,
            trip_dir=get_trip_dir(trip_slug),
            intro_logistics_notes=str(intro_notes) if intro_notes else None,
            day_titles=day_titles,
        )
    except ScheduleSourceError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    log_audit(
        db,
        "Марина",
        "schedule_import_apply",
        (
            f"Применено расписание по дням ({trip_slug}, режим={apply_mode}): "
            f"распределено {summary['assigned_stops_count']}, создано мест {summary['created_places_count']}"
        ),
    )
    target_day = (
        db.query(TripDay).filter(TripDay.day_number == active_day_num).first()
        or db.query(TripDay).order_by(TripDay.day_number.asc()).first()
    )
    context_payload = (
        await _build_full_day_context_response(db, target_day, allow_external_routes_api=False)
        if target_day
        else None
    )
    return {
        **summary,
        "context": context_payload,
    }


@router.delete("/days/{day_number}/schedule-warnings/{warning_id}")
async def delete_day_schedule_warning_endpoint(
    trip_slug: str,
    day_number: int,
    warning_id: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Скрывает информационную пометку о расхождении с загруженным расписанием в Дне N."""
    _ = trip_slug
    trip_day = _get_trip_day_or_404(db, day_number)
    dismiss_day_schedule_warning(db, trip_day, warning_id)
    return await _build_full_day_context_response(db, trip_day, allow_external_routes_api=False)


@router.delete("/days/{day_number}/stops")
async def clear_city_day_stops_endpoint(
    trip_slug: str,
    day_number: int,
    keep_purchased_tickets: bool = Query(
        True,
        description="Сохранить в дне остановки с реально купленными билетами",
    ),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Очищает маршрут выбранного дня (возвращая точки в пул опций без их удаления из поездки)."""
    trip_day = _get_trip_day_or_404(db, day_number)
    removed = await clear_city_day_stops(
        db=db,
        trip_day=trip_day,
        keep_purchased_tickets=keep_purchased_tickets,
    )
    log_audit(
        db,
        "Марина",
        "day_stops_clear",
        f"Очищен план Дня {day_number} ({trip_slug}): убрано остановок {removed}, keep_tickets={keep_purchased_tickets}",
    )
    ctx = await _build_full_day_context_response(db, trip_day, allow_external_routes_api=False)
    return {
        "removed_stops_count": removed,
        "context": ctx,
    }


@router.post("/schedule-import/reset")
async def reset_schedule_import_endpoint(
    trip_slug: str,
    payload: Optional[dict[str, Any]] = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Полностью сбрасывает импортированное расписание по дням и удаляет точки `source='schedule_doc'` (сохраняя купленные билеты и список карты)."""
    body = payload or {}
    delete_places = bool(body.get("delete_imported_places", True))
    keep_tickets = bool(body.get("keep_purchased_tickets", True))
    active_day_num = int(body.get("active_day_number") or 1)

    summary = await reset_trip_schedule_import(
        db=db,
        delete_imported_places=delete_places,
        keep_purchased_tickets=keep_tickets,
    )
    log_audit(
        db,
        "Марина",
        "schedule_import_reset",
        (
            f"Сброшен импорт расписания ({trip_slug}): убрано остановок {summary['removed_stops_count']}, "
            f"удалено точек расписания {summary['removed_places_count']}"
        ),
    )
    target_day = (
        db.query(TripDay).filter(TripDay.day_number == active_day_num).first()
        or db.query(TripDay).order_by(TripDay.day_number.asc()).first()
    )
    ctx = (
        await _build_full_day_context_response(db, target_day, allow_external_routes_api=False)
        if target_day
        else None
    )
    return {
        **summary,
        "context": ctx,
    }
