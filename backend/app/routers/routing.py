"""Роутер FastAPI для расчета маршрутов OSRM, симуляции What-If и поиска ночлега на вечер.

Содержит эндпоинты:
- `POST /api/trips/{trip_slug}/calculate-route` — расчет ETA/ETD, крюков и конфликтов с закатом.
- `GET /api/trips/{trip_slug}/hotel-links` — генерация прямых ссылок Booking.com и Google Hotels
  на 4 взрослых вокруг финальной активной точки выбранного дня.
"""

from datetime import timedelta
from typing import Any
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.config import DEFAULT_START_DATE
from app.database import get_db, log_audit
from app.models import Place, TripSettings, utc_now
from app.routers.places import serialize_place
from app.routers.route_groups import sync_route_groups_for_day
from app.schemas import (
    CalculateRouteRequest,
    CalculateRouteResponse,
    PlaceResponse,
    ReorderDayPlacesRequest,
    SuggestInsertionsRequest,
    SuggestInsertionsResponse,
)
from app.services.routing import (
    calculate_day_route,
    get_trip_day_date,
    suggest_insertions_across_days,
    unloop_day_route_2opt,
)


router = APIRouter(prefix="/api/trips/{trip_slug}", tags=["Routing"])


@router.post("/calculate-route", response_model=CalculateRouteResponse)
async def calculate_route_endpoint(
    trip_slug: str,
    payload: CalculateRouteRequest,
    db: Session = Depends(get_db),
) -> CalculateRouteResponse:
    """Выполняет расчет маршрута дня через OSRM и проверяет конфликты с закатом и закрытием.

    Поддерживает передачу `preview_place_id` для режима «Примерить в маршрут» (What-If)
    с автоматическим расчетом `detour_delta_min` и `detour_delta_km`.

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (CalculateRouteRequest): Параметры расчета маршрута дня.
        db (Session): Сессия базы данных поездки.

    Returns:
        CalculateRouteResponse: Каскадные ETA/ETD, полилиния маршрута и предупреждения о конфликтах.
    """
    return await calculate_day_route(
        db=db,
        day_number=payload.day_number,
        start_time=payload.start_time,
        start_lat=payload.start_lat,
        start_lng=payload.start_lng,
        active_place_ids=payload.active_place_ids,
        preview_place_id=payload.preview_place_id,
    )


@router.get("/hotel-links")
def get_last_minute_hotel_links(
    trip_slug: str,
    day_number: int = 1,
    adults: int = 4,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Генерирует ссылки поиска ночлега на вечер вокруг последней активной точки дня.

    Рассчитывает даты заезда и выезда по календарю поездки и формирует deep-links
    в Booking.com и Google Hotels на 4 взрослых.

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута (1..8).
        adults (int): Количество взрослых путешественников (по умолчанию 4).
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, Any]: Координаты финальной точки дня и ссылки на Booking.com и Google Hotels.
    """
    settings = db.query(TripSettings).first()
    start_date_str = settings.start_date if settings else DEFAULT_START_DATE
    checkin_date = get_trip_day_date(start_date_str, day_number)
    checkout_date = checkin_date + timedelta(days=1)

    last_stop = (
        db.query(Place)
        .filter(
            Place.day_number == day_number,
            Place.is_active_in_route.is_(True),
            Place.status != "skipped",
        )
        .order_by(Place.sort_order.desc(), Place.id.desc())
        .first()
    )

    lat = last_stop.lat if last_stop else 49.0811
    lng = last_stop.lng if last_stop else 19.6122
    anchor_name = last_stop.name if last_stop else "Центр маршрута дня"

    checkin_str = checkin_date.isoformat()
    checkout_str = checkout_date.isoformat()

    booking_url = (
        f"https://www.booking.com/searchresults.ru.html"
        f"?latitude={lat:.5f}&longitude={lng:.5f}"
        f"&checkin={checkin_str}&checkout={checkout_str}"
        f"&group_adults={adults}&no_rooms=2&radius=20"
    )
    google_hotels_url = (
        f"https://www.google.com/travel/hotels"
        f"?q=hotels+near+{lat:.5f},{lng:.5f}"
        f"&checkin={checkin_str}&checkout={checkout_str}&adults={adults}"
    )

    return {
        "day_number": day_number,
        "anchor_place_name": anchor_name,
        "lat": lat,
        "lng": lng,
        "checkin": checkin_str,
        "checkout": checkout_str,
        "adults": adults,
        "booking_url": booking_url,
        "google_hotels_url": google_hotels_url,
    }


@router.post("/suggest-insertions", response_model=SuggestInsertionsResponse)
def suggest_place_insertions_endpoint(
    trip_slug: str,
    payload: SuggestInsertionsRequest,
    db: Session = Depends(get_db),
) -> SuggestInsertionsResponse:
    """Находит топ-3 лучших места для гео-вставки новой точки по всем дням маршрута.

    Минимизирует дополнительный крюк `dist(A, New) + dist(New, B) - dist(A, B)` для каждого дня.

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (SuggestInsertionsRequest): Координаты `lat`, `lng` и `top_k`.
        db (Session): Сессия БД поездки.

    Returns:
        SuggestInsertionsResponse: Список лучших кандидатов вставки по дням.
    """
    candidates = suggest_insertions_across_days(
        db=db,
        lat=payload.lat,
        lng=payload.lng,
        top_k=payload.top_k,
    )
    return SuggestInsertionsResponse(candidates=candidates)


@router.put("/days/{day_number}/reorder", response_model=list[PlaceResponse])
def reorder_day_places_endpoint(
    trip_slug: str,
    day_number: int,
    payload: ReorderDayPlacesRequest,
    db: Session = Depends(get_db),
) -> list[PlaceResponse]:
    """Обновляет порядок (`sort_order`) точек заданного дня после перетаскивания (Drag-and-Drop).

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута.
        payload (ReorderDayPlacesRequest): Упорядоченный список `place_ids` и `updated_by`.
        db (Session): Сессия БД поездки.

    Returns:
        list[PlaceResponse]: Обновленный отсортированный список точек дня.
    """
    day_places = (
        db.query(Place)
        .filter(Place.day_number == day_number)
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    place_map = {p.id: p for p in day_places}

    next_order = 1
    seen_ids: set[int] = set()
    for pid in payload.place_ids:
        if pid in place_map and pid not in seen_ids:
            pl = place_map[pid]
            pl.sort_order = next_order
            pl.updated_by = payload.updated_by
            pl.updated_at = utc_now()
            seen_ids.add(pid)
            next_order += 1

    for pl in day_places:
        if pl.id not in seen_ids:
            pl.sort_order = next_order
            next_order += 1

    sync_route_groups_for_day(db, day_number=day_number)
    db.commit()
    log_audit(
        db,
        payload.updated_by,
        "place_reorder",
        f"Изменен порядок точек маршрута (День {day_number})",
    )

    ordered = (
        db.query(Place)
        .filter(Place.day_number == day_number)
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    return [serialize_place(p) for p in ordered]


@router.post("/days/{day_number}/unloop", response_model=list[PlaceResponse])
def unloop_day_places_endpoint(
    trip_slug: str,
    day_number: int,
    updated_by: str = "Марина",
    db: Session = Depends(get_db),
) -> list[PlaceResponse]:
    """Распутывает возвратные петли и развороты на 180° в маршруте дня (2-opt / Or-opt).

    Сохраняет на месте старт и финиш дня, удерживает неразрывными связки «парковка + объект»
    и возвращает обновленный список всех точек дня.

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута.
        updated_by (str): Имя участника, вызвавшего распутывание.
        db (Session): Сессия БД поездки.

    Returns:
        list[PlaceResponse]: Отсортированный список точек дня после распутывания петель.
    """
    _ = trip_slug
    changed = unloop_day_route_2opt(db, day_number)
    sync_route_groups_for_day(db, day_number=day_number)
    db.commit()
    if changed:
        log_audit(
            db,
            updated_by,
            "place_unloop",
            f"Автоматически распутаны петли маршрута (День {day_number})",
        )
    ordered = (
        db.query(Place)
        .filter(Place.day_number == day_number)
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    return [serialize_place(p) for p in ordered]

