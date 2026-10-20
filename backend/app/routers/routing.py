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
from app.database import get_db
from app.models import Place, TripSettings
from app.schemas import CalculateRouteRequest, CalculateRouteResponse
from app.services.routing import calculate_day_route, get_trip_day_date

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
