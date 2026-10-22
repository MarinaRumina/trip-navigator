"""Сервис генерации утренней сводки дня и автоматической/ручной отправки в Telegram и WhatsApp.

Обеспечивает:
- Формирование чистого структурированных текста утренней сводки погоды и маршрута дня
  с таймингами (`ETA — ETD`), километражем, предупреждениями и прямыми ссылками на навигацию.
- Генерацию ссылок шаринга в 1 клик (`https://wa.me/?text=...` и `https://t.me/share/url?...`).
- Прямую отправку сводки через Telegram Bot API (`TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID`)
  и опциональный вебхук `WHATSAPP_WEBHOOK_URL`.
- Фоновый планировщик утренней рассылки по расписанию `MORNING_BRIEFING_TIME` (по умолчанию `"08:00"`).
"""

import asyncio
from datetime import datetime
import os
from urllib.parse import quote
import httpx
from sqlalchemy.orm import Session

from app.config import (
    DEFAULT_START_DATE,
    DEFAULT_TRIP_SLUG,
    MORNING_BRIEFING_TIME,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    WHATSAPP_WEBHOOK_URL,
)
from app.database import create_session_for_trip
from app.models import TripSettings
from app.schemas import (
    CalculateRouteResponse,
    DayWeatherResponse,
    MorningBriefingResponse,
    SendBriefingResponse,
)
from app.services.routing import SLOVAKIA_TZ, calculate_day_route, get_trip_day_date
from app.services.weather_service import get_day_weather_forecast

# Хранит даты ('YYYY-MM-DD'), за которые автоматическая утренняя рассылка уже была отправлена
_SENT_BRIEFING_DATES: set[str] = set()


def format_temp_signed(temp_c: int) -> str:
    """Форматирует температуру со знаком `+` для положительных значений (`+13°C`, `0°C`, `-3°C`)."""
    if temp_c > 0:
        return f"+{temp_c}°C"
    return f"{temp_c}°C"


def build_morning_briefing_text(
    trip_name: str,
    route_res: CalculateRouteResponse,
    weather_res: DayWeatherResponse,
) -> tuple[str, list[str]]:
    """Формирует структурированный текст утренней сводки дня для чтения и отправки в мессенджеры.

    Args:
        trip_name (str): Название поездки (например, `'Словакия 2026'`).
        route_res (CalculateRouteResponse): Рассчитанный маршрут дня с ETA/ETD и конфликтами.
        weather_res (DayWeatherResponse): Почасовой прогноз погоды по точкам маршрута дня.

    Returns:
        tuple[str, list[str]]: Готовый текст сводки `share_text` и список предупреждений `warnings`.
    """
    weather_by_id = {w.place_id: w for w in weather_res.stops}
    warnings: list[str] = []

    lines: list[str] = [
        f"Утренняя сводка: {trip_name} — День {route_res.day_number} ({route_res.date_str})",
        f"Маршрут: {len(route_res.stops)} точек • {route_res.total_distance_km} км • {route_res.total_drive_min} мин в пути",
        f"Закат: {route_res.sunset_time}",
        "",
        "Погода по маршруту:",
        (
            f"• Утро: {format_temp_signed(weather_res.morning_temp_c)} | "
            f"День: {format_temp_signed(weather_res.afternoon_temp_c)} | "
            f"Вечер: {format_temp_signed(weather_res.evening_temp_c)}"
        ),
        f"• {weather_res.elevation_delta_note} (осадки до {weather_res.max_precip_prob_pct}%)",
        "",
        "План остановок на сегодня:",
    ]

    for idx, stop in enumerate(route_res.stops, start=1):
        w = weather_by_id.get(stop.place_id)
        w_str = ""
        if w:
            precip_part = f", {w.precip_prob_pct}% осадки" if w.precip_prob_pct >= 30 else ""
            w_str = f" [{format_temp_signed(w.temp_c)} • {w.condition_label}{precip_part}]"
            if w.rain_warning:
                warnings.append(f"{stop.name}: {w.rain_warning}")

        if stop.has_conflict and stop.conflict_reason:
            warnings.append(f"{stop.name}: {stop.conflict_reason}")

        leg_str = (
            f" (+{stop.drive_from_prev_min} мин / {stop.distance_from_prev_km} км)"
            if idx > 1 or stop.drive_from_prev_min > 0
            else " (Старт)"
        )
        nav_url = f"https://www.google.com/maps/dir/?api=1&destination={stop.lat},{stop.lng}"
        lines.append(
            f"{idx}. {stop.eta}–{stop.etd} {stop.name}{leg_str}{w_str}\n   Навигация: {nav_url}"
        )

    if warnings:
        lines.append("")
        lines.append("Обратите внимание:")
        for warn in warnings:
            lines.append(f"! {warn}")

    return "\n".join(lines), warnings


async def build_morning_briefing(
    db: Session,
    day_number: int,
    start_time: str = "09:00",
) -> MorningBriefingResponse:
    """Собирает полную утреннюю сводку дня (маршрут + погода + ссылки для WhatsApp и Telegram).

    Args:
        db (Session): Сессия базы данных поездки.
        day_number (int): Номер дня маршрута (1..8).
        start_time (str): Время старта маршрута `'HH:MM'`.

    Returns:
        MorningBriefingResponse: Полная модель утренней сводки дня.
    """
    settings = db.query(TripSettings).first()
    trip_name = settings.name if settings else "Словакия 2026"
    route_res = await calculate_day_route(db=db, day_number=day_number, start_time=start_time)
    weather_res = await get_day_weather_forecast(db=db, day_number=day_number, start_time=start_time)

    share_text, warnings = build_morning_briefing_text(trip_name, route_res, weather_res)
    encoded_text = quote(share_text)
    whatsapp_url = f"https://wa.me/?text={encoded_text}"
    telegram_url = f"https://t.me/share/url?url={quote('https://maps.google.com')}&text={encoded_text}"

    return MorningBriefingResponse(
        day_number=day_number,
        date_str=route_res.date_str,
        sunset_time=route_res.sunset_time,
        total_drive_min=route_res.total_drive_min,
        total_distance_km=route_res.total_distance_km,
        weather=weather_res,
        warnings=warnings,
        share_text=share_text,
        whatsapp_url=whatsapp_url,
        telegram_url=telegram_url,
    )


async def dispatch_morning_briefing_notifications(
    db: Session,
    trip_slug: str,
    day_number: int,
    start_time: str = "09:00",
) -> SendBriefingResponse:
    """Отправляет утреннюю сводку в Telegram Bot API и/или WhatsApp Webhook (если настроены в `.env`).

    Args:
        db (Session): Сессия базы данных поездки.
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута.
        start_time (str): Время старта маршрута `'HH:MM'`.

    Returns:
        SendBriefingResponse: Статус отправки и готовые ссылки для мессенджеров.
    """
    briefing = await build_morning_briefing(db=db, day_number=day_number, start_time=start_time)

    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN).strip()
    tg_chat_id = os.getenv("TELEGRAM_CHAT_ID", TELEGRAM_CHAT_ID).strip()
    wa_webhook = os.getenv("WHATSAPP_WEBHOOK_URL", WHATSAPP_WEBHOOK_URL).strip()

    telegram_sent = False
    whatsapp_sent = False
    details: list[str] = []

    if tg_token and tg_chat_id:
        tg_api_url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.post(
                    tg_api_url,
                    json={"chat_id": tg_chat_id, "text": briefing.share_text},
                )
                resp.raise_for_status()
                telegram_sent = True
                details.append("Отправлено в Telegram-чат через бота")
        except Exception as exc:
            details.append(f"Ошибка Telegram Bot API: {exc}")
    else:
        details.append("Сформирована ссылка для отправки в Telegram в 1 клик")

    if wa_webhook:
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.post(
                    wa_webhook,
                    json={
                        "trip_slug": trip_slug,
                        "day_number": day_number,
                        "text": briefing.share_text,
                    },
                )
                resp.raise_for_status()
                whatsapp_sent = True
                details.append("Отправлено через WhatsApp Webhook")
        except Exception as exc:
            details.append(f"Ошибка WhatsApp Webhook: {exc}")

    return SendBriefingResponse(
        status="ok",
        telegram_sent=telegram_sent,
        whatsapp_webhook_sent=whatsapp_sent,
        share_text=briefing.share_text,
        whatsapp_url=briefing.whatsapp_url,
        telegram_url=briefing.telegram_url,
        detail="; ".join(details),
    )


async def run_scheduled_morning_briefing_if_due(
    trip_slug: str = DEFAULT_TRIP_SLUG,
    now_dt: datetime | None = None,
) -> bool:
    """Проверяет наступление времени `MORNING_BRIEFING_TIME` и выполняет авто-рассылку сводки дня.

    Args:
        trip_slug (str): Идентификатор активной поездки.
        now_dt (datetime | None): Текущее время (для тестирования) или текущее время в Братиславе.

    Returns:
        bool: `True`, если рассылка была выполнена в этот вызов.
    """
    current_dt = now_dt or datetime.now(SLOVAKIA_TZ)
    today_str = current_dt.date().isoformat()
    if today_str in _SENT_BRIEFING_DATES:
        return False

    target_hhmm = os.getenv("MORNING_BRIEFING_TIME", MORNING_BRIEFING_TIME).strip() or "08:00"
    current_hhmm = current_dt.strftime("%H:%M")
    if current_hhmm < target_hhmm:
        return False

    with create_session_for_trip(trip_slug) as db:
        settings = db.query(TripSettings).first()
        start_str = settings.start_date if settings else DEFAULT_START_DATE
        matched_day = 1
        for day_num in range(1, 9):
            if get_trip_day_date(start_str, day_num) == current_dt.date():
                matched_day = day_num
                break
        await dispatch_morning_briefing_notifications(
            db=db, trip_slug=trip_slug, day_number=matched_day
        )
        _SENT_BRIEFING_DATES.add(today_str)
        return True


async def morning_briefing_scheduler_loop() -> None:
    """Фоновый цикл планировщика утренней рассылки (проверяет расписание каждые 60 секунд)."""
    while True:
        try:
            await run_scheduled_morning_briefing_if_due()
        except asyncio.CancelledError:
            break
        except Exception:
            pass
        await asyncio.sleep(60)
