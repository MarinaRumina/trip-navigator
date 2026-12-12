"""Сервис генерации сводки погоды и маршрута дня, настройки Telegram-бота и авто-рассылки.

Обеспечивает:
- Формирование чистого структурированного текста сводки погоды и маршрута дня
  с таймингами (`ETA — ETD`), километражем, честной силой осадков (`мм/ч`) и прямыми ссылками.
- Защиту от ошибки `400 Bad Request (nginx)` при открытии `https://t.me/share/url?...`
  за счет компактного текста (`<= 1500` символов без длинных дублирующихся URL).
- Автоматическое определение `TELEGRAM_CHAT_ID` в 1 клик через `getUpdates` Telegram Bot API.
- Сохранение настроек Telegram-бота в `TripSettings` / `.env` и прямую отправку в семейный чат.
- Фоновый планировщик ежедневной утренней рассылки по расписанию `MORNING_BRIEFING_TIME`.
"""

import asyncio
from datetime import date, datetime, timedelta
import os
from urllib.parse import quote
import httpx
from sqlalchemy.orm import Session

from app.config import (
    BASE_PROJECT_DIR,
    DEFAULT_START_DATE,
    DEFAULT_TRIP_SLUG,
    MORNING_BRIEFING_TIME,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    WHATSAPP_WEBHOOK_URL,
)
from app.database import create_session_for_trip
from app.models import Place, TripSettings
from app.schemas import (
    CalculateRouteResponse,
    DayWeatherResponse,
    MorningBriefingResponse,
    SendBriefingResponse,
    TelegramConfigResponse,
    TelegramDetectChatResponse,
)
from app.services.day_briefing_resolver import build_unified_day_plan_for_weather_and_briefing
from app.services.routing import SLOVAKIA_TZ, get_trip_day_date
from app.services.weather_service import get_day_weather_forecast, is_place_visited

# Хранит даты ('YYYY-MM-DD'), за которые автоматическая утренняя рассылка уже была отправлена
_SENT_BRIEFING_DATES: set[str] = set()

MAX_TELEGRAM_SHARE_TEXT_LEN = 1500
MAX_TELEGRAM_BOT_MESSAGE_LEN = 3900
FAKE_TELEGRAM_CHAT_IDS = {"-100123456789", "123456789"}


def sanitize_telegram_chat_id(raw_chat_id: str | None) -> str:
    """Очищает идентификатор чата Telegram от пробелов и отбрасывает фейковые значения-заглушки.

    Args:
        raw_chat_id (str | None): Исходное значение `chat_id` из БД, `.env` или запроса.

    Returns:
        str: Очищенный идентификатор чата или пустая строка `""`, если передана заглушка `"-100123456789"`.
    """
    cleaned = (raw_chat_id or "").strip()
    if cleaned in FAKE_TELEGRAM_CHAT_IDS:
        return ""
    return cleaned


def split_telegram_message_chunks(
    text: str,
    max_chunk_len: int = MAX_TELEGRAM_BOT_MESSAGE_LEN,
) -> list[str]:
    """Разбивает длинный текст сводки по строкам на части `<= 3900` символов для лимита `sendMessage` (4096).

    Args:
        text (str): Полный текст сводки погоды и маршрута дня.
        max_chunk_len (int): Максимальная длина одного сообщения (по умолчанию 3900 символов).

    Returns:
        list[str]: Список текстовых блоков для последовательной отправки через `sendMessage`.
    """
    clean_text = (text or "").strip()
    if not clean_text:
        return [""]
    if len(clean_text) <= max_chunk_len:
        return [clean_text]

    chunks: list[str] = []
    current_lines: list[str] = []
    current_len = 0

    for line in clean_text.splitlines():
        line_len = len(line) + (1 if current_lines else 0)
        if current_lines and current_len + line_len > max_chunk_len:
            chunks.append("\n".join(current_lines))
            current_lines = [line]
            current_len = len(line)
        else:
            current_lines.append(line)
            current_len += line_len

    if current_lines:
        chunks.append("\n".join(current_lines))
    return chunks or [clean_text[:max_chunk_len]]


def _build_telegram_error_hint(status_code: int, description: str) -> str:
    """Формирует понятную подсказку пользователю по коду и описанию ошибки от Telegram Bot API."""
    low = (description or "").lower()
    if "chat not found" in low:
        return (
            "Подсказка: бот не видит указанный чат. Откройте бота в Telegram, нажмите /start "
            "(или напишите сообщение в семейную группу с ботом) и нажмите «Определить Chat ID автоматически»."
        )
    if status_code == 401 or "unauthorized" in low or "not found" in low:
        return "Подсказка: проверьте правильность токена бота от @BotFather."
    if status_code == 403 or "blocked" in low or "kicked" in low:
        return "Подсказка: бот заблокирован или удален из чата. Разблокируйте бота (/start) или верните его в группу."
    if "message is too long" in low:
        return "Подсказка: текст сводки превысил лимит Telegram (4096 символов)."
    return "Подсказка: проверьте токен бота, Chat ID и отправьте боту любое сообщение в Telegram."


def format_temp_signed(temp_c: int) -> str:
    """Форматирует температуру со знаком `+` для положительных значений (`+13°C`, `0°C`, `-3°C`)."""
    if temp_c > 0:
        return f"+{temp_c}°C"
    return f"{temp_c}°C"


def build_compact_telegram_share_text(
    share_text: str,
    max_len: int = MAX_TELEGRAM_SHARE_TEXT_LEN,
) -> str:
    """Формирует компактную версию текста сводки (`<= 1500` символов) для URL `https://t.me/share/url`.

    Удаляет длинные строки `Навигация: https://www.google.com/maps/...`, которые при URL-кодировании
    кириллицы приводят к превышению лимита длины заголовка URI в nginx (`400 Bad Request`).

    Args:
        share_text (str): Полный текст сводки дня.
        max_len (int): Максимальная длина строки (по умолчанию 1500 символов).

    Returns:
        str: Компактный текст сводки без длинных URL, гарантированно не длиннее `max_len`.
    """
    filtered_lines: list[str] = []
    for line in (share_text or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("Навигация: http"):
            continue
        filtered_lines.append(line)

    compact = "\n".join(filtered_lines).strip()
    if len(compact) <= max_len:
        return compact
    return compact[: max(0, max_len - 4)].rstrip() + "\n..."


def build_morning_briefing_text(
    trip_name: str,
    route_res: CalculateRouteResponse,
    weather_res: DayWeatherResponse,
    visited_place_ids: set[int] | None = None,
    day_start_time: str | None = "09:00",
) -> tuple[str, list[str]]:
    """Формирует структурированный текст сводки погоды и маршрута дня для чтения и отправки в Telegram.

    Уже посещенные точки дня (`status == 'visited'` или с отметкой чек-ина `arrived_at`)
    исключаются из текста сводки и предупреждений, чтобы в семейный чат отправлялся
    только актуальный оставшийся маршрут и прогноз по предстоящим точкам.

    Args:
        trip_name (str): Название поездки.
        route_res (CalculateRouteResponse): Рассчитанный маршрут дня с ETA/ETD и конфликтами.
        weather_res (DayWeatherResponse): Почасовой прогноз погоды по точкам маршрута дня.
        visited_place_ids (set[int] | None): Множество ID уже посещенных точек дня для исключения.
        day_start_time (str | None): Время старта дня (`'HH:MM'` или `None` для свободного графика).

    Returns:
        tuple[str, list[str]]: Готовый текст сводки `share_text` и список предупреждений `warnings`.
    """
    weather_by_id = {w.place_id: w for w in weather_res.stops}
    excluded_ids: set[int] = set(visited_place_ids or set())
    for w in weather_res.stops:
        if getattr(w, "is_visited", False):
            excluded_ids.add(w.place_id)

    total_planned_count = len(route_res.stops)
    upcoming_stops = [s for s in route_res.stops if s.place_id not in excluded_ids]
    upcoming_drive_min = sum(s.drive_from_prev_min for s in upcoming_stops)
    upcoming_distance_km = round(sum(s.distance_from_prev_km for s in upcoming_stops), 2)

    warnings: list[str] = []
    mode_caption = (
        f"Погода сегодня ({weather_res.date_str})"
        if weather_res.date_mode == "today"
        else f"Прогноз на дату маршрута ({weather_res.date_str})"
    )
    start_caption = f"Старт в {day_start_time}" if day_start_time else "Свободный график"

    lines: list[str] = [
        f"Сводка погоды: {trip_name} — День {route_res.day_number}",
        f"Режим: {mode_caption}",
        f"Маршрут: {start_caption} • {len(upcoming_stops)} точек • {upcoming_distance_km} км • {upcoming_drive_min} мин в пути",
        f"Закат: {weather_res.sunset_time or route_res.sunset_time}",
        "",
        "Погода по маршруту:",
        (
            f"• Утро: {format_temp_signed(weather_res.morning_temp_c)} | "
            f"День: {format_temp_signed(weather_res.afternoon_temp_c)} | "
            f"Вечер: {format_temp_signed(weather_res.evening_temp_c)}"
        ),
        f"• {weather_res.elevation_delta_note}",
        "",
        "План остановок по часам прибытия (ETA):",
    ]

    if not upcoming_stops:
        if total_planned_count == 0:
            lines.append("В план этого дня еще не добавлены точки.")
        else:
            lines.append("Все активные точки этого дня уже посещены.")

    for idx, stop in enumerate(upcoming_stops, start=1):
        w = weather_by_id.get(stop.place_id)
        w_str = ""
        if w:
            detail_label = w.precip_intensity_label or w.condition_label
            w_str = f" [{format_temp_signed(w.temp_c)} • {detail_label}]"
            if w.rain_warning:
                warnings.append(f"{stop.name}: {w.rain_warning}")

        if stop.has_conflict and stop.conflict_reason:
            warnings.append(f"{stop.name}: {stop.conflict_reason}")

        leg_str = (
            f" (+{stop.drive_from_prev_min} мин / {stop.distance_from_prev_km} км)"
            if idx > 1 or stop.drive_from_prev_min > 0
            else " (Старт)"
        )
        time_span = (
            f"{stop.eta}–{stop.etd}"
            if stop.etd and stop.etd != stop.eta
            else f"{stop.eta}"
        )
        nav_url = f"https://www.google.com/maps/dir/?api=1&destination={stop.lat},{stop.lng}"
        lines.append(
            f"{idx}. {time_span} {stop.name}{leg_str}{w_str}\n   Навигация: {nav_url}"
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
    date_mode: str = "trip_date",
) -> MorningBriefingResponse:
    """Собирает полную сводку погоды и маршрута дня (`day_stops` в City v2 или `Place` в Roadtrip + ссылки Telegram/WhatsApp).

    Args:
        db (Session): Сессия базы данных поездки.
        day_number (int): Номер дня маршрута.
        start_time (str): Время старта маршрута `'HH:MM'`.
        date_mode (str): Режим даты прогноза (`'trip_date'` или `'today'`).

    Returns:
        MorningBriefingResponse: Полная модель сводки погоды и маршрута дня.
    """
    settings = db.query(TripSettings).first()
    trip_name = settings.name if settings else "TripPilot"
    plan = await build_unified_day_plan_for_weather_and_briefing(
        db=db,
        day_number=day_number,
        start_time=start_time,
    )
    route_res = plan["route_res"]
    visited_place_ids: set[int] = plan["visited_stop_keys"]
    effective_day_start_time: str | None = plan["day_start_time"]

    weather_res = await get_day_weather_forecast(
        db=db, day_number=day_number, start_time=start_time, date_mode=date_mode
    )

    upcoming_stops = [s for s in route_res.stops if s.place_id not in visited_place_ids]
    upcoming_drive_min = sum(s.drive_from_prev_min for s in upcoming_stops)
    upcoming_distance_km = round(sum(s.distance_from_prev_km for s in upcoming_stops), 2)

    share_text, warnings = build_morning_briefing_text(
        trip_name,
        route_res,
        weather_res,
        visited_place_ids=visited_place_ids,
        day_start_time=effective_day_start_time,
    )
    compact_tg_text = build_compact_telegram_share_text(share_text, MAX_TELEGRAM_SHARE_TEXT_LEN)
    whatsapp_url = f"https://wa.me/?text={quote(share_text)}"
    telegram_url = (
        f"https://t.me/share/url?url={quote('https://maps.google.com')}"
        f"&text={quote(compact_tg_text)}"
    )

    return MorningBriefingResponse(
        day_number=day_number,
        date_str=weather_res.date_str,
        trip_date_str=weather_res.trip_date_str or route_res.date_str,
        date_mode=weather_res.date_mode,
        day_start_time=effective_day_start_time,
        total_planned_stops=len(route_res.stops),
        sunset_time=weather_res.sunset_time or route_res.sunset_time,
        total_drive_min=upcoming_drive_min,
        total_distance_km=upcoming_distance_km,
        weather=weather_res,
        warnings=warnings,
        share_text=share_text,
        whatsapp_url=whatsapp_url,
        telegram_url=telegram_url,
    )


def get_telegram_config_state(db: Session) -> TelegramConfigResponse:
    """Читает текущие настройки Telegram-бота и времени утренней/вечерней рассылки из `TripSettings` или `.env`.

    Args:
        db (Session): Сессия базы данных поездки.

    Returns:
        TelegramConfigResponse: Текущий токен, `chat_id`, расписание утренней/вечерней рассылки и флаг `configured`.
    """
    settings = db.query(TripSettings).first()
    raw_db_chat = (getattr(settings, "telegram_chat_id", "") or "").strip() if settings else ""
    if settings and raw_db_chat in FAKE_TELEGRAM_CHAT_IDS:
        settings.telegram_chat_id = ""
        db.commit()

    db_token = (getattr(settings, "telegram_bot_token", "") or "").strip() if settings else ""
    db_chat_id = sanitize_telegram_chat_id(raw_db_chat)
    db_time = (getattr(settings, "morning_briefing_time", "") or "").strip() if settings else ""
    db_evening_enabled = bool(getattr(settings, "evening_briefing_enabled", False)) if settings else False
    db_evening_time = (getattr(settings, "evening_briefing_time", "") or "").strip() if settings else ""

    token = db_token or os.getenv("TELEGRAM_BOT_TOKEN", TELEGRAM_BOT_TOKEN).strip()
    chat_id = db_chat_id or sanitize_telegram_chat_id(os.getenv("TELEGRAM_CHAT_ID", TELEGRAM_CHAT_ID))
    briefing_time = db_time or os.getenv("MORNING_BRIEFING_TIME", MORNING_BRIEFING_TIME).strip() or "08:00"
    evening_time = db_evening_time or os.getenv("EVENING_BRIEFING_TIME", "20:00").strip() or "20:00"

    return TelegramConfigResponse(
        configured=bool(token and chat_id),
        bot_token=token,
        chat_id=chat_id,
        morning_briefing_time=briefing_time,
        evening_briefing_enabled=db_evening_enabled,
        evening_briefing_time=evening_time,
    )


def _persist_env_vars(updates: dict[str, str]) -> None:
    """Сохраняет переменные окружения в память процесса и в файл `backend/.env` (вне тестовой среды)."""
    for k, v in updates.items():
        os.environ[k] = v

    if os.getenv("PYTEST_CURRENT_TEST"):
        return

    env_path = BASE_PROJECT_DIR / "backend" / ".env"
    try:
        existing_lines: list[str] = []
        if env_path.exists():
            existing_lines = env_path.read_text(encoding="utf-8").splitlines()
        remaining = dict(updates)
        new_lines: list[str] = []
        for line in existing_lines:
            stripped = line.strip()
            if "=" in stripped and not stripped.startswith("#"):
                key = stripped.split("=", 1)[0].strip()
                if key in remaining:
                    new_lines.append(f"{key}={remaining.pop(key)}")
                    continue
            new_lines.append(line)
        for key, val in remaining.items():
            new_lines.append(f"{key}={val}")
        env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    except Exception:
        pass


def save_telegram_config_state(
    db: Session,
    bot_token: str,
    chat_id: str,
    morning_briefing_time: str = "08:00",
    evening_briefing_enabled: bool | None = None,
    evening_briefing_time: str | None = None,
) -> TelegramConfigResponse:
    """Сохраняет настройки Telegram-бота и времени утренней/вечерней рассылки в `TripSettings` и `.env`.

    Args:
        db (Session): Сессия базы данных поездки.
        bot_token (str): Токен бота от `@BotFather`.
        chat_id (str): Идентификатор чата или семейной группы Telegram.
        morning_briefing_time (str): Время ежедневной утренней рассылки в формате `'HH:MM'`.
        evening_briefing_enabled (bool | None): Флаг включения вечерней рассылки сводки «на завтра».
        evening_briefing_time (str | None): Время вечерней рассылки сводки «на завтра» в формате `'HH:MM'`.

    Returns:
        TelegramConfigResponse: Сохраненные настройки.
    """
    clean_token = (bot_token or "").strip()
    clean_chat = sanitize_telegram_chat_id(chat_id)
    clean_time = (morning_briefing_time or "08:00").strip() or "08:00"

    settings = db.query(TripSettings).first()
    resolved_evening_enabled = (
        bool(evening_briefing_enabled)
        if evening_briefing_enabled is not None
        else (bool(getattr(settings, "evening_briefing_enabled", False)) if settings else False)
    )
    resolved_evening_time = (
        (evening_briefing_time or "").strip()
        if evening_briefing_time is not None
        else ((getattr(settings, "evening_briefing_time", "") or "").strip() if settings else "")
    ) or "20:00"

    if settings:
        settings.telegram_bot_token = clean_token
        settings.telegram_chat_id = clean_chat
        settings.morning_briefing_time = clean_time
        settings.evening_briefing_enabled = resolved_evening_enabled
        settings.evening_briefing_time = resolved_evening_time
        db.commit()

    _persist_env_vars(
        {
            "TELEGRAM_BOT_TOKEN": clean_token,
            "TELEGRAM_CHAT_ID": clean_chat,
            "MORNING_BRIEFING_TIME": clean_time,
            "EVENING_BRIEFING_TIME": resolved_evening_time,
        }
    )

    return TelegramConfigResponse(
        configured=bool(clean_token and clean_chat),
        bot_token=clean_token,
        chat_id=clean_chat,
        morning_briefing_time=clean_time,
        evening_briefing_enabled=resolved_evening_enabled,
        evening_briefing_time=resolved_evening_time,
    )


async def detect_telegram_chat_id(bot_token: str) -> TelegramDetectChatResponse:
    """Автоматически определяет `chat_id` последнего чата/группы через `getUpdates` Telegram Bot API.

    Перед запросом `getUpdates` вызывает `deleteWebhook`, чтобы гарантировать работу long-polling
    и получение последних сообщений от бота.

    Args:
        bot_token (str): Токен Telegram-бота от `@BotFather`.

    Returns:
        TelegramDetectChatResponse: Найденный `chat_id`, человекопонятное название чата и статус.
    """
    clean_token = (bot_token or "").strip()
    if not clean_token:
        return TelegramDetectChatResponse(
            ok=False,
            detail="Введите токен бота от @BotFather",
        )

    delete_webhook_url = f"https://api.telegram.org/bot{clean_token}/deleteWebhook"
    updates_url = f"https://api.telegram.org/bot{clean_token}/getUpdates"
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            try:
                await client.get(delete_webhook_url)
            except Exception:
                pass
            resp = await client.get(updates_url)
            if getattr(resp, "status_code", 200) >= 400:
                err_desc = ""
                try:
                    err_json = resp.json()
                    if isinstance(err_json, dict):
                        err_desc = str(err_json.get("description") or "")
                except Exception:
                    pass
                reason = err_desc or f"HTTP {resp.status_code}"
                return TelegramDetectChatResponse(
                    ok=False,
                    detail=f"Ошибка Telegram API ({reason}). {_build_telegram_error_hint(resp.status_code, reason)}",
                )
            resp.raise_for_status()
            payload = resp.json()
    except Exception as exc:
        return TelegramDetectChatResponse(
            ok=False,
            detail=f"Не удалось подключиться к Telegram Bot API: {exc}",
        )

    updates = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(updates, list) or not updates:
        return TelegramDetectChatResponse(
            ok=False,
            detail=(
                "Бот еще не видит сообщений. Откройте вашего бота в Telegram, нажмите /start "
                "(или напишите любое сообщение в семейную группу с ботом) и нажмите кнопку еще раз!"
            ),
        )

    for upd in reversed(updates):
        if not isinstance(upd, dict):
            continue
        for key in ("message", "edited_message", "my_chat_member", "channel_post", "chat_member"):
            obj = upd.get(key)
            if isinstance(obj, dict) and isinstance(obj.get("chat"), dict):
                chat = obj["chat"]
                cid = chat.get("id")
                clean_cid = sanitize_telegram_chat_id(str(cid) if cid is not None else "")
                if clean_cid:
                    title = (
                        chat.get("title")
                        or " ".join(
                            filter(None, [chat.get("first_name"), chat.get("last_name")])
                        )
                        or chat.get("username")
                        or "Личный чат"
                    )
                    return TelegramDetectChatResponse(
                        ok=True,
                        chat_id=clean_cid,
                        chat_title=str(title),
                        detail=f"Найден чат: «{title}» (ID: {clean_cid})",
                    )

    return TelegramDetectChatResponse(
        ok=False,
        detail=(
            "Бот еще не видит сообщений. Откройте вашего бота в Telegram, нажмите /start "
            "(или напишите любое сообщение в семейную группу с ботом) и нажмите кнопку еще раз!"
        ),
    )


async def dispatch_morning_briefing_notifications(
    db: Session,
    trip_slug: str,
    day_number: int,
    start_time: str = "09:00",
    date_mode: str = "trip_date",
) -> SendBriefingResponse:
    """Отправляет сводку погоды и маршрута в Telegram Bot API и/или WhatsApp Webhook.

    Если `bot_token` задан, а `chat_id` пуст (или содержал старую заглушку), автоматически
    вызывает `detect_telegram_chat_id` через `getUpdates` и сохраняет найденный чат.
    Длинные сводки (`> 3900` символов) автоматически разбиваются по строкам, чтобы не нарушать
    лимит `sendMessage` (4096 символов).

    Args:
        db (Session): Сессия базы данных поездки.
        trip_slug (str): Идентификатор поездки.
        day_number (int): Номер дня маршрута.
        start_time (str): Время старта маршрута `'HH:MM'`.
        date_mode (str): Режим даты (`'trip_date'` или `'today'`).

    Returns:
        SendBriefingResponse: Честный статус отправки, `chat_id`, `chat_title` и детализация ошибок.
    """
    briefing = await build_morning_briefing(
        db=db, day_number=day_number, start_time=start_time, date_mode=date_mode
    )
    tg_cfg = get_telegram_config_state(db)
    tg_token = tg_cfg.bot_token
    tg_chat_id = sanitize_telegram_chat_id(tg_cfg.chat_id)
    tg_chat_title = ""
    wa_webhook = os.getenv("WHATSAPP_WEBHOOK_URL", WHATSAPP_WEBHOOK_URL).strip()

    telegram_sent = False
    whatsapp_sent = False
    details: list[str] = []

    if tg_token and not tg_chat_id:
        detected = await detect_telegram_chat_id(tg_token)
        if detected.ok and detected.chat_id:
            tg_chat_id = detected.chat_id
            tg_chat_title = detected.chat_title
            save_telegram_config_state(
                db=db,
                bot_token=tg_token,
                chat_id=tg_chat_id,
                morning_briefing_time=tg_cfg.morning_briefing_time,
            )
        else:
            details.append(detected.detail)

    if tg_token and tg_chat_id:
        tg_api_url = f"https://api.telegram.org/bot{tg_token}/sendMessage"
        chunks = split_telegram_message_chunks(briefing.share_text, MAX_TELEGRAM_BOT_MESSAGE_LEN)
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                all_sent = True
                for chunk in chunks:
                    resp = await client.post(
                        tg_api_url,
                        json={"chat_id": tg_chat_id, "text": chunk},
                    )
                    if getattr(resp, "status_code", 200) >= 400:
                        err_desc = ""
                        try:
                            err_json = resp.json()
                            if isinstance(err_json, dict):
                                err_desc = str(err_json.get("description") or "")
                        except Exception:
                            pass
                        reason = err_desc or f"HTTP {resp.status_code}"
                        hint = _build_telegram_error_hint(resp.status_code, reason)
                        details.append(f"Ошибка Telegram API ({reason}). {hint}")
                        all_sent = False
                        break
                    resp.raise_for_status()
                    try:
                        body_json = resp.json()
                        if isinstance(body_json, dict) and isinstance(body_json.get("result"), dict):
                            chat_obj = body_json["result"].get("chat")
                            if isinstance(chat_obj, dict) and not tg_chat_title:
                                tg_chat_title = str(
                                    chat_obj.get("title")
                                    or " ".join(
                                        filter(
                                            None,
                                            [chat_obj.get("first_name"), chat_obj.get("last_name")],
                                        )
                                    )
                                    or chat_obj.get("username")
                                    or ""
                                )
                    except Exception:
                        pass

                if all_sent:
                    telegram_sent = True
                    chat_display = (
                        f"«{tg_chat_title}», ID: {tg_chat_id}"
                        if tg_chat_title
                        else f"ID: {tg_chat_id}"
                    )
                    details.append(
                        f"Настройки сохранены, тестовая сводка успешно отправлена в Telegram (чат: {chat_display})"
                    )
        except Exception as exc:
            details.append(
                f"Ошибка подключения к Telegram Bot API: {exc}. "
                "Подсказка: проверьте интернет-соединение и правильность токена бота."
            )
    elif not tg_token:
        details.append(
            "Токен Telegram-бота не задан. Вставьте токен от @BotFather в настройках рассылки."
        )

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
        status="ok" if telegram_sent or not tg_token else "error",
        telegram_sent=telegram_sent,
        whatsapp_webhook_sent=whatsapp_sent,
        chat_id=tg_chat_id,
        chat_title=tg_chat_title,
        share_text=briefing.share_text,
        whatsapp_url=briefing.whatsapp_url,
        telegram_url=briefing.telegram_url,
        detail="; ".join(details),
    )


def match_trip_day_for_date(
    start_str: str,
    target_date: date,
    total_days: int = 8,
) -> int | None:
    """Определяет номер дня маршрута (`1..total_days`), дата которого строго совпадает с `target_date`.

    Если `target_date` находится до начала поездки или после её завершения, возвращает `None`,
    чтобы автоматическая рассылка не срабатывала вне дат активной поездки.

    Args:
        start_str (str): Дата начала поездки в формате `'YYYY-MM-DD'`.
        target_date (date): Проверяемая календарная дата.
        total_days (int): Количество дней в маршруте поездки (по умолчанию 8).

    Returns:
        int | None: Номер дня поездки (`1..total_days`) или `None`, если дата вне поездки.
    """
    for day_num in range(1, max(1, total_days) + 1):
        if get_trip_day_date(start_str, day_num) == target_date:
            return day_num
    return None


async def run_scheduled_morning_briefing_if_due(
    trip_slug: str = DEFAULT_TRIP_SLUG,
    now_dt: datetime | None = None,
) -> bool:
    """Проверяет расписание и выполняет авто-рассылку сводки ТОЛЬКО в дни активной поездки.

    Поддерживает два режима авто-рассылки:
    1. Утренняя сводка «на сегодня» (в `morning_briefing_time`, если `today` входит в даты поездки `1..N`).
    2. Опциональная вечерняя сводка «на завтра» (если `evening_briefing_enabled == True`, время `>= evening_briefing_time`,
       и завтрашний день `today + 1 day` входит в даты поездки `1..N`).

    Если поездка еще не началась или уже завершилась, автоматическая рассылка не выполняется (`False`).

    Args:
        trip_slug (str): Идентификатор активной поездки.
        now_dt (datetime | None): Текущее время (для тестирования) или текущее время в Братиславе.

    Returns:
        bool: `True`, если хотя бы одна рассылка (утренняя или вечерняя) была выполнена в этот вызов.
    """
    current_dt = now_dt or datetime.now(SLOVAKIA_TZ)
    today_date = current_dt.date()
    today_str = today_date.isoformat()
    current_hhmm = current_dt.strftime("%H:%M")

    with create_session_for_trip(trip_slug) as db:
        tg_cfg = get_telegram_config_state(db)
        settings = db.query(TripSettings).first()
        start_str = settings.start_date if settings else DEFAULT_START_DATE

        max_place_day = (
            max((p.day_number or 1 for p in db.query(Place).all()), default=8)
        )
        total_days = max(8, int(max_place_day))

        dispatched_any = False

        # 1. Утренняя рассылка на сегодня (только если сегодняшняя дата входит в дни поездки)
        matched_today_day = match_trip_day_for_date(start_str, today_date, total_days)
        target_morning_hhmm = tg_cfg.morning_briefing_time or "08:00"
        if (
            matched_today_day is not None
            and today_str not in _SENT_BRIEFING_DATES
            and current_hhmm >= target_morning_hhmm
        ):
            await dispatch_morning_briefing_notifications(
                db=db,
                trip_slug=trip_slug,
                day_number=matched_today_day,
                date_mode="today",
            )
            _SENT_BRIEFING_DATES.add(today_str)
            dispatched_any = True

        # 2. Вечерняя рассылка сводки «на завтра» (если включена и завтрашний день входит в поездку)
        evening_key = f"evening:{today_str}"
        tomorrow_date = today_date + timedelta(days=1)
        matched_tomorrow_day = match_trip_day_for_date(start_str, tomorrow_date, total_days)
        target_evening_hhmm = tg_cfg.evening_briefing_time or "20:00"
        if (
            tg_cfg.evening_briefing_enabled
            and matched_tomorrow_day is not None
            and evening_key not in _SENT_BRIEFING_DATES
            and current_hhmm >= target_evening_hhmm
        ):
            await dispatch_morning_briefing_notifications(
                db=db,
                trip_slug=trip_slug,
                day_number=matched_tomorrow_day,
                date_mode="trip_date",
            )
            _SENT_BRIEFING_DATES.add(evening_key)
            dispatched_any = True

        return dispatched_any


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
