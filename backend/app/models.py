"""Модели базы данных SQLAlchemy для отдельной поездки (`trip.db`).

Каждая поездка в TripPilot имеет собственную изолированную базу SQLite
в режиме WAL (`data/trips/{trip_slug}/trip.db`), содержащую настройки поездки,
динамические слои точек (`PlaceLayer`), точки маршрута (`Place`), буфер остановок,
мультивалютные расходы, координаты участников, кэш маршрутов и высот.
"""

from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import declarative_base

Base = declarative_base()


def utc_now() -> datetime:
    """Возвращает текущее время в UTC без tzinfo для совместимости с SQLite DateTime."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TripSettings(Base):
    """Глобальные настройки конкретной поездки, включая даты, курсы валют и параметры Telegram-бота."""

    __tablename__ = "trip_settings"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False, default="Словакия 2026")
    slug = Column(String, unique=True, nullable=False, default="slovakia-2026")
    base_currency = Column(String, nullable=False, default="EUR")
    start_date = Column(String, nullable=False, default="2026-10-24")
    end_date = Column(String, nullable=False, default="2026-10-31")
    fx_rates_json = Column(
        Text,
        nullable=False,
        default='{"EUR": 1.0, "USD": 1.08, "ILS": 4.0}',
    )
    telegram_bot_token = Column(String, nullable=True, default="")
    telegram_chat_id = Column(String, nullable=True, default="")
    morning_briefing_time = Column(String, nullable=False, default="08:00")
    evening_briefing_enabled = Column(Boolean, nullable=False, default=False)
    evening_briefing_time = Column(String, nullable=False, default="20:00")


class UserAccount(Base):
    """Аккаунт пользователя TripPilot (Google OAuth / локальный профиль) с привязкой единственной активной поездки.

    Attributes:
        id (int): Первичный ключ пользователя.
        google_sub (str): Уникальный идентификатор субъекта Google OAuth (`sub`).
        email (str): Электронная почта пользователя.
        name (str): Отображаемое имя пользователя.
        picture_url (str): URL круглой аватарки профиля Google.
        active_trip_slug (str): Уникальный slug единственной выбранной (отмеченной звездочкой) поездки.
        preferred_lang (str): Предпочитаемый язык интерфейса (`ru` | `he`).
        preferred_theme (str): Предпочитаемая цветовая тема (`light` | `dark`).
        created_at (datetime): Дата и время регистрации аккаунта в UTC.
    """

    __tablename__ = "user_accounts"

    id = Column(Integer, primary_key=True, index=True)
    google_sub = Column(String, unique=True, index=True, nullable=False)
    email = Column(String, unique=True, index=True, nullable=False)
    name = Column(String, nullable=False)
    picture_url = Column(String, nullable=True, default="")
    active_trip_slug = Column(String, nullable=True, default="slovakia-2026")
    preferred_lang = Column(String, nullable=False, default="ru")
    preferred_theme = Column(String, nullable=False, default="light")
    created_at = Column(DateTime, nullable=False, default=utc_now)


class PlaceLayer(Base):
    """Динамический слой / тип точек маршрута (предзаполненные системные + пользовательские).

    Attributes:
        id (int): Первичный ключ слоя.
        slug (str): Уникальный строковый код слоя (`attraction`, `viewpoint`, `parking`, `waypoint` и т.д.).
        title_ru (str): Название слоя на русском языке.
        title_he (str): Название слоя на иврите.
        icon_name (str): Имя SVG-иконки Lucide (`Landmark`, `Camera`, `ParkingCircle`, `Route` и т.д.).
        color_hex (str): HEX-цвет маркера на карте.
        default_duration_min (int): Длительность осмотра по умолчанию (мин).
        default_transport_mode (str): Режим достижения по умолчанию (`driving` | `walking` | `pass_through`).
        is_system (bool): Является ли слой системным предзаполненным.
    """

    __tablename__ = "place_layers"

    id = Column(Integer, primary_key=True, index=True)
    slug = Column(String, unique=True, index=True, nullable=False)
    title_ru = Column(String, nullable=False)
    title_he = Column(String, nullable=False, default="")
    icon_name = Column(String, nullable=False, default="MapPin")
    color_hex = Column(String, nullable=False, default="#2563eb")
    default_duration_min = Column(Integer, nullable=False, default=60)
    default_transport_mode = Column(String, nullable=False, default="driving")
    is_system = Column(Boolean, nullable=False, default=False)


class Place(Base):
    """Точка маршрута или локация на карте с поддержкой слоев, веток, режима движения и рейтингов."""

    __tablename__ = "places"

    id = Column(Integer, primary_key=True, index=True)
    slug = Column(String, unique=True, index=True, nullable=False)
    kml_feature_id = Column(String, nullable=True)
    name = Column(String, nullable=False)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    day_number = Column(Integer, nullable=True, default=0)
    sort_order = Column(Integer, nullable=False, default=1)
    layer_category = Column(String, nullable=False, default="attraction")
    is_optional = Column(Boolean, nullable=False, default=False)
    branch_group = Column(String, nullable=True)
    branch_option = Column(Integer, nullable=True)
    transport_mode = Column(String, nullable=False, default="driving")
    linked_place_id = Column(Integer, nullable=True)
    status = Column(String, nullable=False, default="planned")
    is_active_in_route = Column(Boolean, nullable=False, default=True)
    is_unplanned = Column(Boolean, nullable=False, default=False)
    skip_reason = Column(String, nullable=True)
    postponed_from_day = Column(Integer, nullable=True)
    postponed_to_day = Column(Integer, nullable=True)
    open_time = Column(String, nullable=True)
    close_time = Column(String, nullable=True)
    requires_daylight = Column(Boolean, nullable=False, default=True)
    planned_duration_min = Column(Integer, nullable=False, default=60)
    external_links_json = Column(Text, nullable=False, default="[]")
    arrived_at = Column(DateTime, nullable=True)
    departed_at = Column(DateTime, nullable=True)
    actual_duration_min = Column(Integer, nullable=True)
    elevation_m = Column(Float, nullable=True)
    rating = Column(Float, nullable=True)
    reviews_count = Column(Integer, nullable=True)
    price_level = Column(String, nullable=True)
    has_wc = Column(Boolean, nullable=False, default=False)
    has_coffee = Column(Boolean, nullable=False, default=False)
    metadata_verified_at = Column(DateTime, nullable=True)
    user_review = Column(Text, nullable=True)
    photos_json = Column(Text, nullable=False, default="[]")
    force_keep_despite_conflict = Column(Boolean, nullable=False, default=False)
    created_by = Column(String, nullable=False, default="System")
    updated_by = Column(String, nullable=False, default="System")
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class UnconfirmedStop(Base):
    """Буфер обнаруженных фоновых остановок (Stay-Point кластеров от 4 минут)."""

    __tablename__ = "unconfirmed_stops"

    id = Column(Integer, primary_key=True, index=True)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    started_at = Column(DateTime, nullable=False)
    ended_at = Column(DateTime, nullable=False)
    duration_min = Column(Integer, nullable=False)
    suggested_name = Column(String, nullable=True)
    status = Column(String, nullable=False, default="pending")
    detected_by_user = Column(String, nullable=False, default="Марина")


class Expense(Base):
    """Запись о расходе с автоматической конвертацией в базовую валюту поездки (EUR)."""

    __tablename__ = "expenses"

    id = Column(Integer, primary_key=True, index=True)
    place_id = Column(Integer, ForeignKey("places.id", ondelete="SET NULL"), nullable=True)
    day_number = Column(Integer, nullable=False, default=1)
    title = Column(String, nullable=False)
    category = Column(String, nullable=False)
    amount_original = Column(Float, nullable=False)
    currency_original = Column(String, nullable=False, default="EUR")
    amount_base = Column(Float, nullable=False)
    exchange_rate_used = Column(Float, nullable=False, default=1.0)
    created_by = Column(String, nullable=False, default="Марина")
    created_at = Column(DateTime, nullable=False, default=utc_now)


class ExpenseCategory(Base):
    """Справочник категорий расходов (предзаполненные + пользовательские)."""

    __tablename__ = "expense_categories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False)


class DeviceLocation(Base):
    """Текущая геопозиция конкретного участника поездки или ручная коррекция."""

    __tablename__ = "device_locations"

    user_name = Column(String, primary_key=True)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    accuracy_meters = Column(Float, nullable=False, default=15.0)
    is_manual_override = Column(Boolean, nullable=False, default=False)
    updated_at = Column(DateTime, nullable=False, default=utc_now)


class GpsPing(Base):
    """История GPS-пингов для работы алгоритма Stay-Point Cluster (>= 4 минут в радиусе 250 м)."""

    __tablename__ = "gps_pings"

    id = Column(Integer, primary_key=True, index=True)
    user_name = Column(String, index=True, nullable=False)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    accuracy_meters = Column(Float, nullable=False, default=15.0)
    timestamp = Column(DateTime, nullable=False, default=utc_now, index=True)


class AuditLog(Base):
    """Журнал изменений маршрута, статусов и бюджета участниками поездки."""

    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_name = Column(String, nullable=False, default="System")
    action_type = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    timestamp = Column(DateTime, nullable=False, default=utc_now)


class ChatMessage(Base):
    """История переписки участников с ИИ-штурманом Gemini."""

    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    user_name = Column(String, nullable=False, default="Марина")
    role = Column(String, nullable=False, default="user")
    content = Column(Text, nullable=False)
    model_used = Column(String, nullable=True)
    timestamp = Column(DateTime, nullable=False, default=utc_now)


class RouteLegCache(Base):
    """Кэш рассчитанных дорожных сегментов OSRM (`A -> B`) в SQLite."""

    __tablename__ = "route_leg_cache"

    id = Column(Integer, primary_key=True, index=True)
    leg_key = Column(String, unique=True, index=True, nullable=False)
    drive_min = Column(Integer, nullable=False, default=0)
    distance_km = Column(Float, nullable=False, default=0.0)
    geometry_json = Column(Text, nullable=False, default="[]")
    updated_at = Column(DateTime, nullable=False, default=utc_now)


class ElevationCache(Base):
    """Кэш высот над уровнем моря (Open-Meteo Elevation API) в SQLite."""

    __tablename__ = "elevation_cache"

    id = Column(Integer, primary_key=True, index=True)
    coord_key = Column(String, unique=True, index=True, nullable=False)
    elevation_m = Column(Float, nullable=False, default=0.0)
    updated_at = Column(DateTime, nullable=False, default=utc_now)


class WeatherCache(Base):
    """Кэш почасового прогноза погоды Open-Meteo на 30 минут по округленным координатам и дате."""

    __tablename__ = "weather_cache"

    id = Column(Integer, primary_key=True, index=True)
    cache_key = Column(String, unique=True, index=True, nullable=False)
    payload_json = Column(Text, nullable=False, default="{}")
    updated_at = Column(DateTime, nullable=False, default=utc_now)


class RouteSegmentGroup(Base):
    """Группа точек маршрута («Участок маршрута») внутри дня с поддержкой общих граничных точек.

    Хранит упорядоченный список ID точек (`place_ids_json`), что позволяет одной и той же
    граничной (стыковочной) точке `C` одновременно завершать Группу 1 (`[A, B, C]`)
    и начинать следующую последовательную Группу 2 (`[C, D, E]`).
    """

    __tablename__ = "route_segment_groups"

    id = Column(Integer, primary_key=True, index=True)
    day_number = Column(Integer, nullable=False, index=True, default=1)
    title = Column(String, nullable=False)
    color = Column(String, nullable=False, default="#3b82f6")
    place_ids_json = Column(Text, nullable=False, default="[]")
    is_collapsed = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=utc_now)
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)

