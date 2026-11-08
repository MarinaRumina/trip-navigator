"""Роутер FastAPI для живого погодного радара, сводки погоды, Telegram-бота и пит-стопов «WC + Кофе».

Содержит эндпоинты:
- `GET /api/trips/{trip_slug}/days/{day_number}/weather` — почасовой прогноз погоды Open-Meteo по точкам дня.
- `GET /api/trips/{trip_slug}/days/{day_number}/briefing` — полная сводка погоды и маршрута дня (`trip_date` | `today`).
- `POST /api/trips/{trip_slug}/days/{day_number}/send-briefing` — отправка сводки в Telegram / WhatsApp.
- `GET /api/trips/{trip_slug}/telegram/config` — чтение настроек Telegram-бота и времени утренней рассылки.
- `POST /api/trips/{trip_slug}/telegram/detect-chat` — авто-определение `chat_id` семейного чата через `getUpdates`.
- `POST /api/trips/{trip_slug}/telegram/config` — сохранение настроек Telegram-бота и тестовая отправка сводки.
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
    TelegramConfigResponse,
    TelegramConfigUpdateRequest,
    TelegramDetectChatRequest,
    TelegramDetectChatResponse,
)
from app.services.kml_importer import haversine_meters
from app.services.notifications import (
    build_morning_briefing,
    detect_telegram_chat_id,
    dispatch_morning_briefing_notifications,
    get_telegram_config_state,
    sanitize_telegram_chat_id,
    save_telegram_config_state,
)
from app.services.place_metadata import infer_wc_and_coffee
from app.services.weather_service import get_day_weather_forecast

router = APIRouter(prefix="/api/trips/{trip_slug}", tags=["Weather & Briefing"])


@router.get("/days/{day_number}/weather", response_model=DayWeatherResponse)
async def get_day_weather_endpoint(
    trip_slug: str,
    day_number: int,
    start_time: str = "09:00",
    date_mode: str = "trip_date",
    db: Session = Depends(get_db),
) -> DayWeatherResponse:
    """Возвращает живой почасовой прогноз погоды Open-Meteo для каждой точки маршрута дня на час её ETA.

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута (1..8).
        start_time (str): Время старта маршрута `'HH:MM'`.
        date_mode (str): Режим даты (`'trip_date'` — на дату поездки, `'today'` — погода сегодня).
        db (Session): Сессия базы данных поездки.

    Returns:
        DayWeatherResponse: Погода по точкам и дневная сводка температур.
    """
    _ = trip_slug
    return await get_day_weather_forecast(
        db=db, day_number=day_number, start_time=start_time, date_mode=date_mode
    )


@router.get("/days/{day_number}/briefing", response_model=MorningBriefingResponse)
async def get_morning_briefing_endpoint(
    trip_slug: str,
    day_number: int,
    start_time: str = "09:00",
    date_mode: str = "trip_date",
    db: Session = Depends(get_db),
) -> MorningBriefingResponse:
    """Формирует полную сводку погоды и маршрута дня с текстом для Telegram и WhatsApp (без уже посещенных точек).

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута.
        start_time (str): Время утреннего старта `'HH:MM'`.
        date_mode (str): Режим даты (`'trip_date'` / `'route_date'` или `'today'`).
        db (Session): Сессия базы данных поездки.

    Returns:
        MorningBriefingResponse: Данные сводки дня и ссылки шаринга по предстоящим точкам.
    """
    _ = trip_slug
    normalized_mode = "today" if str(date_mode).strip().lower() == "today" else "trip_date"
    return await build_morning_briefing(
        db=db, day_number=day_number, start_time=start_time, date_mode=normalized_mode
    )


@router.post("/days/{day_number}/send-briefing", response_model=SendBriefingResponse)
async def send_morning_briefing_endpoint(
    trip_slug: str,
    day_number: int,
    payload: dict[str, Any] | None = None,
    db: Session = Depends(get_db),
) -> SendBriefingResponse:
    """Отправляет сводку погоды и маршрута дня в семейный чат через Telegram Bot API и/или WhatsApp Webhook.

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута.
        payload (dict[str, Any] | None): Опциональные `start_time`, `date_mode` и `user_name`.
        db (Session): Сессия базы данных поездки.

    Returns:
        SendBriefingResponse: Результат рассылки и ссылки для ручного шаринга.
    """
    body = payload or {}
    start_time = str(body.get("start_time") or "09:00")
    date_mode = str(body.get("date_mode") or "trip_date")
    user_name = str(body.get("user_name") or "Марина")
    res = await dispatch_morning_briefing_notifications(
        db=db,
        trip_slug=trip_slug,
        day_number=day_number,
        start_time=start_time,
        date_mode=date_mode,
    )
    log_audit(
        db,
        user_name,
        "send_briefing",
        f"Сформирована/отправлена сводка погоды Дня {day_number}",
    )
    return res


@router.get("/telegram/config", response_model=TelegramConfigResponse)
def get_telegram_config_endpoint(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> TelegramConfigResponse:
    """Возвращает текущие настройки Telegram-бота и времени утренней авто-рассылки для поездки.

    Args:
        trip_slug (str): Идентификатор поездки.
        db (Session): Сессия базы данных поездки.

    Returns:
        TelegramConfigResponse: Токен, `chat_id`, время рассылки и статус `configured`.
    """
    _ = trip_slug
    return get_telegram_config_state(db)


@router.post("/telegram/detect-chat", response_model=TelegramDetectChatResponse)
async def detect_telegram_chat_endpoint(
    trip_slug: str,
    payload: TelegramDetectChatRequest,
    db: Session = Depends(get_db),
) -> TelegramDetectChatResponse:
    """Автоматически определяет `chat_id` семейного чата через `getUpdates` Telegram Bot API.

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (TelegramDetectChatRequest): Токен Telegram-бота от `@BotFather`.
        db (Session): Сессия базы данных поездки.

    Returns:
        TelegramDetectChatResponse: Найденный `chat_id`, название чата и статус.
    """
    _ = trip_slug
    _ = db
    return await detect_telegram_chat_id(payload.bot_token)


@router.post("/telegram/config", response_model=SendBriefingResponse)
async def save_telegram_config_endpoint(
    trip_slug: str,
    payload: TelegramConfigUpdateRequest,
    db: Session = Depends(get_db),
) -> SendBriefingResponse:
    """Сохраняет настройки Telegram-бота в `TripSettings` / `.env` и при `send_test=True` отправляет сводку.

    Если `chat_id` не передан (или содержал старую заглушку `-100123456789`), сначала автоматически
    вызывает `detect_telegram_chat_id` через `getUpdates` и сохраняет найденный чат.

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (TelegramConfigUpdateRequest): Параметры бота, `chat_id`, времени рассылки и флаг теста.
        db (Session): Сессия базы данных поездки.

    Returns:
        SendBriefingResponse: Честный статус сохранения и отправки тестовой сводки в Telegram.
    """
    clean_token = (payload.bot_token or "").strip()
    clean_chat = sanitize_telegram_chat_id(payload.chat_id)
    detected_title = ""
    detect_error_detail = ""

    if clean_token and not clean_chat:
        detected = await detect_telegram_chat_id(clean_token)
        if detected.ok and detected.chat_id:
            clean_chat = detected.chat_id
            detected_title = detected.chat_title
        else:
            detect_error_detail = detected.detail

    cfg = save_telegram_config_state(
        db=db,
        bot_token=clean_token,
        chat_id=clean_chat,
        morning_briefing_time=payload.morning_briefing_time,
        evening_briefing_enabled=payload.evening_briefing_enabled,
        evening_briefing_time=payload.evening_briefing_time,
    )
    log_audit(
        db,
        payload.user_name,
        "configure_telegram",
        (
            f"Обновлены настройки Telegram-рассылки (chat_id={cfg.chat_id}, "
            f"утро={cfg.morning_briefing_time}, вечер_на_завтра={cfg.evening_briefing_enabled}:{cfg.evening_briefing_time})"
        ),
    )
    if payload.send_test:
        if cfg.configured:
            res = await dispatch_morning_briefing_notifications(
                db=db,
                trip_slug=trip_slug,
                day_number=payload.day_number,
                date_mode=payload.date_mode,
            )
            if detected_title and not res.chat_title:
                res.chat_title = detected_title
            return res

        briefing = await build_morning_briefing(
            db=db, day_number=payload.day_number, date_mode=payload.date_mode
        )
        error_msg = (
            detect_error_detail
            or (
                "Укажите токен бота от @BotFather для отправки тестовой сводки в Telegram."
                if not clean_token
                else "Бот еще не видит сообщений. Откройте вашего бота в Telegram, нажмите /start (или напишите любое сообщение в семейную группу с ботом) и нажмите кнопку еще раз!"
            )
        )
        return SendBriefingResponse(
            status="error",
            telegram_sent=False,
            whatsapp_webhook_sent=False,
            chat_id=cfg.chat_id,
            chat_title=detected_title,
            share_text=briefing.share_text,
            whatsapp_url=briefing.whatsapp_url,
            telegram_url=briefing.telegram_url,
            detail=error_msg,
        )

    briefing = await build_morning_briefing(
        db=db, day_number=payload.day_number, date_mode=payload.date_mode
    )
    return SendBriefingResponse(
        status="ok",
        telegram_sent=False,
        whatsapp_webhook_sent=False,
        chat_id=cfg.chat_id,
        chat_title=detected_title,
        share_text=briefing.share_text,
        whatsapp_url=briefing.whatsapp_url,
        telegram_url=briefing.telegram_url,
        detail="Настройки Telegram-рассылки сохранены",
    )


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
