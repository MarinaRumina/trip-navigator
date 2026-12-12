"""Модели базы данных SQLAlchemy для архитектуры TripPilot 2.0 (City & Hybrid Edition).

Разделяет метаданные на два изолированных реестра:
- `GlobalBase` (`data/trips/users.db`): аккаунты пользователей (`user_accounts`),
  членство и роли в поездках (`trip_members`), а также глобальный счетчик дневного
  расхода квот Google Cloud (`google_api_usage`).
- `TripBase` (`data/trips/{trip_slug}/trip.db`): таблицы конкретной поездки v2 —
  мультикатегории мест (`place_categories`), подтвержденные брони (`bookings`),
  дни поездки (`trip_days`), остановки плана дня (`day_stops`), попарные переходы (`route_legs`),
  транзитные точки (`leg_via_points`), хранилище билетов (`tickets`) и кэш ответов Google API (`google_api_cache`).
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
    UniqueConstraint,
)
from sqlalchemy.orm import declarative_base

GlobalBase = declarative_base()
TripBase = declarative_base()


def utc_now_v2() -> datetime:
    """Возвращает текущее время в UTC без tzinfo для совместимости со столбцами SQLite DateTime."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ==============================================================================
# Глобальные модели (`users.db` -> GlobalBase)
# ==============================================================================


class TripMember(GlobalBase):
    """Участник конкретной поездки с ролью доступа и опциональным алиасом имени из v1 (`PARTICIPANTS`).

    Attributes:
        trip_slug (str): Строковый идентификатор папки поездки (`slovakia-2026`, `naples-2027` и т.д.).
        user_id (int): Внешний ключ на `user_accounts.id`.
        role (str): Роль участника в поездке (`owner` | `editor` | `viewer`).
        display_name_alias (str): Историческое имя участника (`Марина`, `Дима`, `Вика`, `Светлана`) для маппинга старых записей v1.
        invite_token (str): Опциональный одноразовый или групповой токен приглашения.
        joined_at (datetime): Дата и время присоединения к поездке.
    """

    __tablename__ = "trip_members"

    trip_slug = Column(String, primary_key=True, index=True)
    user_id = Column(
        Integer,
        ForeignKey("user_accounts.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    role = Column(String, nullable=False, default="editor")
    display_name_alias = Column(String, nullable=True, index=True)
    invite_token = Column(String, nullable=True)
    joined_at = Column(DateTime, nullable=False, default=utc_now_v2)


class GoogleApiUsage(GlobalBase):
    """Глобальный дневной счетчик запросов к платным API Google Cloud Platform (`places`, `routes`, `elevation`).

    Используется сервисом `quota_guard` как жесткий предохранитель (Hard Cap) на уровне приложения,
    блокирующий внешние запросы при достижении дневного бесплатного лимита.
    """

    __tablename__ = "google_api_usage"

    api_name = Column(String, primary_key=True)
    usage_date = Column(String, primary_key=True)  # YYYY-MM-DD (UTC)
    calls_count = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, nullable=False, default=utc_now_v2, onupdate=utc_now_v2)


# ==============================================================================
# Поездочные модели (`trip.db` -> TripBase)
# ==============================================================================


class PlaceCategory(TripBase):
    """Связь многие-ко-многим между локацией `Place` и её категориями v2 (`sight`, `food_snack`, `viewpoint` и др.)."""

    __tablename__ = "place_categories"

    place_id = Column(
        Integer,
        ForeignKey("places.id", ondelete="CASCADE"),
        primary_key=True,
    )
    category = Column(String, primary_key=True, index=True)
    is_primary = Column(Boolean, nullable=False, default=False)


class Booking(TripBase):
    """Подтвержденная бронь жилья, перелета, поезда, парома или аренды авто (из Gmail, Google Calendar, Telegram или вручную)."""

    __tablename__ = "bookings"

    id = Column(Integer, primary_key=True, index=True)
    booking_type = Column(String, nullable=False)  # accommodation | flight | train | ferry | car_rental | event_ticket | other
    status = Column(String, nullable=False, default="confirmed")  # confirmed | draft | cancelled
    source = Column(String, nullable=False, default="manual")  # gmail | gcal | telegram | manual
    source_message_id = Column(String, nullable=True, index=True)
    title = Column(String, nullable=False)
    confirmation_code = Column(String, nullable=True)
    provider_name = Column(String, nullable=True)
    address = Column(String, nullable=True)
    lat = Column(Float, nullable=True)
    lng = Column(Float, nullable=True)
    google_place_id = Column(String, nullable=True)
    terminal = Column(String, nullable=True)
    origin_city = Column(String, nullable=True)
    origin_code = Column(String, nullable=True)
    destination_city = Column(String, nullable=True)
    destination_code = Column(String, nullable=True)
    pickup_location = Column(String, nullable=True)
    dropoff_location = Column(String, nullable=True)
    dropoff_lat = Column(Float, nullable=True)
    dropoff_lng = Column(Float, nullable=True)
    start_datetime = Column(String, nullable=False)  # ISO datetime / YYYY-MM-DDTHH:MM
    end_datetime = Column(String, nullable=True)
    checkin_time = Column(String, nullable=True)  # HH:MM
    checkout_time = Column(String, nullable=True)  # HH:MM
    quantity = Column(Integer, nullable=True)
    price_amount = Column(Float, nullable=True)
    price_currency = Column(String, nullable=True, default="EUR")
    attachment_path = Column(String, nullable=True)
    external_url = Column(String, nullable=True)
    raw_extracted_json = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now_v2)


class TripDay(TripBase):
    """Календарный день поездки с привязкой утренней/вечерней якорной брони отеля или рейса и кэшем погоды."""

    __tablename__ = "trip_days"
    __table_args__ = (
        UniqueConstraint("day_number", name="uq_trip_days_day_number"),
        UniqueConstraint("trip_date", name="uq_trip_days_trip_date"),
    )

    id = Column(Integer, primary_key=True, index=True)
    day_number = Column(Integer, nullable=False, index=True)
    trip_date = Column(String, nullable=False, index=True)  # YYYY-MM-DD
    title = Column(String, nullable=True)
    day_start_time = Column(String, nullable=True, default=None)
    start_booking_id = Column(
        Integer,
        ForeignKey("bookings.id", ondelete="SET NULL"),
        nullable=True,
    )
    end_booking_id = Column(
        Integer,
        ForeignKey("bookings.id", ondelete="SET NULL"),
        nullable=True,
    )
    weather_cache_json = Column(Text, nullable=True)
    weather_updated_at = Column(DateTime, nullable=True)
    schedule_warnings_json = Column(Text, nullable=False, default="[]")
    suppress_start_anchor = Column(Boolean, nullable=False, default=False)
    suppress_end_anchor = Column(Boolean, nullable=False, default=False)
    suppress_car_rental_anchor = Column(Boolean, nullable=False, default=False)
    suppress_arrival_checkin_anchor = Column(Boolean, nullable=False, default=False)


class DayStop(TripBase):
    """Упорядоченная остановка в активном плане конкретного дня (`trip_days`)."""

    __tablename__ = "day_stops"

    id = Column(Integer, primary_key=True, index=True)
    day_id = Column(
        Integer,
        ForeignKey("trip_days.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    place_id = Column(
        Integer,
        ForeignKey("places.id", ondelete="CASCADE"),
        nullable=True,
    )
    booking_id = Column(
        Integer,
        ForeignKey("bookings.id", ondelete="CASCADE"),
        nullable=True,
    )
    order_index = Column(Integer, nullable=False, default=0)
    stop_role = Column(String, nullable=False, default="visit")  # anchor_start | visit | meal | anchor_end
    planned_duration_min = Column(Integer, nullable=True, default=None)
    fixed_time_slot = Column(String, nullable=True)  # HH:MM
    calculated_eta = Column(String, nullable=True)  # HH:MM
    calculated_etd = Column(String, nullable=True)  # HH:MM
    local_weather_json = Column(Text, nullable=True)
    validation_warnings_json = Column(Text, nullable=False, default="[]")


class RouteLeg(TripBase):
    """Попарный переход (`Leg`) между соседними остановками дня с индивидуальным видом транспорта."""

    __tablename__ = "route_legs"
    __table_args__ = (
        UniqueConstraint("from_stop_id", "to_stop_id", name="uq_route_legs_from_to"),
    )

    id = Column(Integer, primary_key=True, index=True)
    day_id = Column(
        Integer,
        ForeignKey("trip_days.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    from_stop_id = Column(
        Integer,
        ForeignKey("day_stops.id", ondelete="CASCADE"),
        nullable=False,
    )
    to_stop_id = Column(
        Integer,
        ForeignKey("day_stops.id", ondelete="CASCADE"),
        nullable=False,
    )
    transport_mode = Column(String, nullable=False, default="walk")  # walk | transit | taxi
    duration_min = Column(Integer, nullable=True)
    distance_m = Column(Integer, nullable=True)
    elevation_gain_m = Column(Integer, nullable=True)
    encoded_polyline = Column(Text, nullable=True)
    transit_details_json = Column(Text, nullable=True)
    leg_warnings_json = Column(Text, nullable=False, default="[]")
    updated_at = Column(DateTime, nullable=False, default=utc_now_v2, onupdate=utc_now_v2)


class LegViaPoint(TripBase):
    """Вложенная транзитная точка (`via`-waypoint) внутри перехода `RouteLeg`, связанная с полноценным `Place`."""

    __tablename__ = "leg_via_points"

    id = Column(Integer, primary_key=True, index=True)
    leg_id = Column(
        Integer,
        ForeignKey("route_legs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    place_id = Column(
        Integer,
        ForeignKey("places.id", ondelete="CASCADE"),
        nullable=False,
    )
    order_index = Column(Integer, nullable=False, default=0)
    pause_duration_min = Column(Integer, nullable=False, default=0)


class Ticket(TripBase):
    """Хранилище входных билетов и ваучеров (`Ticket Vault`) с офлайн QR-строкой и связкой с расходами."""

    __tablename__ = "tickets"

    id = Column(Integer, primary_key=True, index=True)
    place_id = Column(
        Integer,
        ForeignKey("places.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status = Column(String, nullable=False, default="not_required")  # not_required | need_to_buy | purchased
    slot_date = Column(String, nullable=True)  # YYYY-MM-DD
    slot_time = Column(String, nullable=True)  # HH:MM
    cost_amount = Column(Float, nullable=True)
    cost_currency = Column(String, nullable=False, default="EUR")
    expense_id = Column(
        Integer,
        ForeignKey("expenses.id", ondelete="SET NULL"),
        nullable=True,
    )
    booking_url = Column(String, nullable=True)
    file_path = Column(String, nullable=True)
    qr_payload = Column(Text, nullable=True)
    notes = Column(Text, nullable=True)
    created_at = Column(DateTime, nullable=False, default=utc_now_v2)


class GoogleApiCache(TripBase):
    """Постоянный SQLite-кэш ответов Google Places, Routes и Elevation API для экономии дневных квот."""

    __tablename__ = "google_api_cache"

    cache_key = Column(String, primary_key=True)
    api_name = Column(String, nullable=False, index=True)
    response_json = Column(Text, nullable=False)
    expires_at = Column(DateTime, nullable=True, index=True)
    created_at = Column(DateTime, nullable=False, default=utc_now_v2)
