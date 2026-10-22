"""Роутер FastAPI для живого погодного радара, утренней сводки дня и поиска пит-стопов «WC + Кофе».

Содержит эндпоинты:
- `GET /api/trips/{trip_slug}/days/{day_number}/weather` — почасовой прогноз погоды Open-Meteo по точкам дня.
- `GET /api/trips/{trip_slug}/days/{day_number}/briefing` — полная утренняя сводка дня и ссылки шаринга.
- `POST /api/trips/{trip_slug}/days/{day_number}/send-briefing` — отправка сводки в Telegram / WhatsApp.
- `GET /api/trips/{trip_slug}/pitstops` — поиск проверенных санитарных остановок (`WC + Кофе`) в радиусе 5 км по пути.
"""

from typing import Any
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db, log_audit
from app.models import Place
from app.routers.places import serialize_place
from app.schemas import (
    DayWeatherResponse,
    MorningBriefingResponse,
    PlaceResponse,
    SendBriefingResponse,
)
from app.services.kml_importer import haversine_meters
from app.services.notifications import (
    build_morning_briefing,
    dispatch_morning_briefing_notifications,
)
from app.services.place_metadata import infer_wc_and_coffee
from app.services.weather_service import get_day_weather_forecast

router = APIRouter(prefix="/api/trips/{trip_slug}", tags=["Weather & Briefing"])


@router.get("/days/{day_number}/weather", response_model=DayWeatherResponse)
async def get_day_weather_endpoint(
    trip_slug: str,
    day_number: int,
    start_time: str = "09:00",
    db: Session = Depends(get_db),
) -> DayWeatherResponse:
    """Возвращает живой почасовой прогноз погоды Open-Meteo для каждой точки маршрута дня на час её ETA.

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута (1..8).
        start_time (str): Время старта маршрута `'HH:MM'`.
        db (Session): Сессия базы данных поездки.

    Returns:
        DayWeatherResponse: Погода по точкам и дневная сводка температур.
    """
    _ = trip_slug
    return await get_day_weather_forecast(db=db, day_number=day_number, start_time=start_time)


@router.get("/days/{day_number}/briefing", response_model=MorningBriefingResponse)
async def get_morning_briefing_endpoint(
    trip_slug: str,
    day_number: int,
    start_time: str = "09:00",
    db: Session = Depends(get_db),
) -> MorningBriefingResponse:
    """Формирует полную утреннюю сводку погоды и маршрута дня с текстом для WhatsApp и Telegram.

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута.
        start_time (str): Время утреннего старта `'HH:MM'`.
        db (Session): Сессия базы данных поездки.

    Returns:
        MorningBriefingResponse: Данные сводки дня и ссылки шаринга.
    """
    _ = trip_slug
    return await build_morning_briefing(db=db, day_number=day_number, start_time=start_time)


@router.post("/days/{day_number}/send-briefing", response_model=SendBriefingResponse)
async def send_morning_briefing_endpoint(
    trip_slug: str,
    day_number: int,
    payload: dict[str, Any] | None = None,
    db: Session = Depends(get_db),
) -> SendBriefingResponse:
    """Отправляет утреннюю сводку дня в семейный чат через Telegram Bot API и/или WhatsApp Webhook.

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута.
        payload (dict[str, Any] | None): Опциональные `start_time` и `user_name`.
        db (Session): Сессия базы данных поездки.

    Returns:
        SendBriefingResponse: Результат рассылки и ссылки для ручного шаринга.
    """
    body = payload or {}
    start_time = str(body.get("start_time") or "09:00")
    user_name = str(body.get("user_name") or "Марина")
    res = await dispatch_morning_briefing_notifications(
        db=db, trip_slug=trip_slug, day_number=day_number, start_time=start_time
    )
    log_audit(
        db,
        user_name,
        "send_briefing",
        f"Сформирована/отправлена утренняя сводка Дня {day_number}",
    )
    return res


@router.get("/pitstops", response_model=list[PlaceResponse])
def find_wc_coffee_pitstops_endpoint(
    trip_slug: str,
    day_number: int | None = None,
    lat: float | None = None,
    lng: float | None = None,
    radius_km: float = 5.0,
    db: Session = Depends(get_db),
) -> list[PlaceResponse]:
    """Находит ближайшие по курсу движения проверенные точки с туалетом и кофе (`WC + Кофе`) в радиусе 5 км.

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int | None): Номер активного дня маршрута.
        lat (float | None): Опциональная широта текущей геопозиции.
        lng (float | None): Опциональная долгота текущей геопозиции.
        radius_km (float): Радиус поиска в километрах от линии маршрута или геопозиции (по умолчанию 5.0 км).
        db (Session): Сессия базы данных поездки.

    Returns:
        list[PlaceResponse]: Список подходящих санитарных остановок и кафе по ходу маршрута.
    """
    _ = trip_slug
    all_places = db.query(Place).filter(Place.status != "skipped").all()

    anchors: list[tuple[float, float]] = []
    if lat is not None and lng is not None:
        anchors.append((float(lat), float(lng)))
    if day_number is not None:
        day_active = [
            p
            for p in all_places
            if p.day_number == day_number and p.is_active_in_route
        ]
        for p in day_active:
            anchors.append((p.lat, p.lng))

    max_dist_m = max(1000.0, float(radius_km) * 1000.0)
    candidates_with_dist: list[tuple[float, Place]] = []

    for pl in all_places:
        inferred_wc, inferred_coffee = infer_wc_and_coffee(
            pl.name, "", pl.layer_category
        )
        has_wc = bool(getattr(pl, "has_wc", False)) or inferred_wc
        has_coffee = bool(getattr(pl, "has_coffee", False)) or inferred_coffee
        if not (has_wc and has_coffee):
            continue

        if anchors:
            min_d = min(
                haversine_meters(a_lat, a_lng, pl.lat, pl.lng)
                for a_lat, a_lng in anchors
            )
        else:
            min_d = 0.0

        if not anchors or min_d <= max_dist_m or (day_number is not None and pl.day_number == day_number):
            candidates_with_dist.append((min_d, pl))

    candidates_with_dist.sort(key=lambda item: (item[0], item[1].sort_order))
    return [serialize_place(pl) for _, pl in candidates_with_dist]
