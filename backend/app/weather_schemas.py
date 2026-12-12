"""Pydantic v2 схемы для погодного радара Open-Meteo, сводки погоды и настройки Telegram-бота.

Выделены в отдельный модуль для соблюдения принципа единственной ответственности (SRP)
и ограничения размера файлов (< 500 строк). Re-экспортируются через `app.schemas`.
"""

from typing import Optional
from pydantic import BaseModel, Field


class StopWeatherSchema(BaseModel):
    """Почасовой прогноз погоды Open-Meteo для конкретной точки маршрута на расчетный час прибытия (ETA)."""

    place_id: int
    name: str
    lat: float
    lng: float
    eta: str
    etd: str
    hour: int
    temp_c: int
    precip_prob_pct: int
    precip_mm: float = 0.0
    precip_intensity_label: str = ""
    wind_speed_kmh: float
    condition: str
    condition_label: str
    is_outdoor: bool = True
    is_visited: bool = False
    rain_warning: Optional[str] = None


class DayWeatherResponse(BaseModel):
    """Сводка погоды по точкам маршрута дня с температурами утром/днем/вечером и анализом перепадов высот."""

    day_number: int
    date_str: str
    trip_date_str: str = ""
    date_mode: str = "trip_date"
    sunset_time: str
    min_temp_c: int
    max_temp_c: int
    max_precip_prob_pct: int
    max_precip_mm: float = 0.0
    dominant_condition: str
    morning_temp_c: int
    afternoon_temp_c: int
    evening_temp_c: int
    elevation_delta_note: str
    stops: list[StopWeatherSchema] = Field(default_factory=list)


class MorningBriefingResponse(BaseModel):
    """Сводка погоды и маршрута дня с готовым текстом для отправки в Telegram и WhatsApp."""

    day_number: int
    date_str: str
    trip_date_str: str = ""
    date_mode: str = "trip_date"
    day_start_time: Optional[str] = None
    total_planned_stops: int = 0
    sunset_time: str
    total_drive_min: int
    total_distance_km: float
    weather: DayWeatherResponse
    warnings: list[str] = Field(default_factory=list)
    share_text: str
    whatsapp_url: str
    telegram_url: str


class SendBriefingResponse(BaseModel):
    """Результат отправки сводки погоды и маршрута в Telegram Bot API и/или WhatsApp Webhook."""

    status: str = "ok"
    telegram_sent: bool = False
    whatsapp_webhook_sent: bool = False
    chat_id: str = ""
    chat_title: str = ""
    share_text: str
    whatsapp_url: str
    telegram_url: str
    detail: str = ""


class TelegramConfigResponse(BaseModel):
    """Текущие настройки Telegram-бота и расписания утренней/вечерней авто-рассылки для поездки."""

    configured: bool = False
    bot_token: str = ""
    chat_id: str = ""
    morning_briefing_time: str = "08:00"
    evening_briefing_enabled: bool = False
    evening_briefing_time: str = "20:00"


class TelegramDetectChatRequest(BaseModel):
    """Запрос на автоматическое определение `chat_id` семейного чата через `getUpdates`."""

    bot_token: str = Field(..., min_length=5, description="Токен Telegram-бота от @BotFather")


class TelegramDetectChatResponse(BaseModel):
    """Результат автоматического поиска `chat_id` через Telegram Bot API `getUpdates`."""

    ok: bool = False
    chat_id: str = ""
    chat_title: str = ""
    detail: str = ""


class TelegramConfigUpdateRequest(BaseModel):
    """Запрос на сохранение настроек Telegram-бота, `chat_id` и расписания авто-рассылки с опциональным тестом."""

    bot_token: str = ""
    chat_id: str = ""
    morning_briefing_time: str = "08:00"
    evening_briefing_enabled: bool = False
    evening_briefing_time: str = "20:00"
    day_number: int = 1
    date_mode: str = "trip_date"
    send_test: bool = True
    user_name: str = "Марина"
