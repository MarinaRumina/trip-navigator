"""Модели базы данных SQLAlchemy для отдельной поездки (`trip.db`).

Каждая поездка в TripPilot имеет собственную изолированную базу SQLite
в режиме WAL (`data/trips/{trip_slug}/trip.db`), содержащую настройки поездки,
точки маршрута, буфер незапланированных остановок, мультивалютные расходы,
координаты участников, журнал действий и историю чата с ИИ-штурманом.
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
    """Возвращает текущее время в UTC без tzinfo для совместимости с SQLite DateTime.

    Returns:
        datetime: Текущий момент времени в UTC.
    """
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TripSettings(Base):
    """Глобальные настройки конкретной поездки, включая даты и курсы валют.

    Attributes:
        id (int): Первичный ключ настроек.
        name (str): Отображаемое название поездки (по умолчанию «Словакия 2026»).
        slug (str): Уникальный строковый идентификатор папки поездки.
        base_currency (str): Базовая валюта учета бюджета (по умолчанию EUR).
        start_date (str): Дата начала поездки в формате YYYY-MM-DD.
        end_date (str): Дата окончания поездки в формате YYYY-MM-DD.
        fx_rates_json (str): JSON-словарь курсов валют (EUR, USD, ILS) к базовой валюте.
    """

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


class Place(Base):
    """Точка маршрута или локация на карте (основной план, опции, еда, отели, парковка).

    Attributes:
        id (int): Уникальный идентификатор точки.
        slug (str): Уникальный идентификатор файла описания `places/{slug}.md`.
        kml_feature_id (str | None): Идентификатор объекта из KML для идемпотентного Upsert.
        name (str): Название локации.
        lat (float): Географическая широта.
        lng (float): Географическая долгота.
        day_number (int | None): Номер дня (1..8) или 0 для глобального слоя без привязки ко дню.
        sort_order (int): Порядковый номер локации внутри маршрута дня.
        layer_category (str): Категория слоя (`main`, `optional`, `food`, `entertainment`, `hotel`, `parking`).
        status (str): Статус посещения (`planned`, `visited`, `skipped`, `postponed`).
        is_active_in_route (bool): Включена ли точка в текущий расчет маршрута OSRM (чекбокс).
        is_unplanned (bool): Добавлена ли точка «на лету» (клик по карте, поиск или авто-кластер).
        skip_reason (str | None): Причина пропуска точки.
        postponed_from_day (int | None): Из какого дня была перенесена точка.
        postponed_to_day (int | None): На какой день была перенесена точка.
        open_time (str | None): Время открытия локации в формате HH:MM.
        close_time (str | None): Время закрытия локации в формате HH:MM.
        requires_daylight (bool): Требуется ли световой день (для природы, замков, смотровых).
        planned_duration_min (int): Планируемое время осмотра в минутах.
        external_links_json (str): JSON-массив внешних ссылок `[{title, url}]`.
        arrived_at (datetime | None): Фактическое время прибытия (Check-in).
        departed_at (datetime | None): Фактическое время выезда (Check-out).
        actual_duration_min (int | None): Фактическая длительность визита в минутах.
        rating (int | None): Оценка от 1 до 5 звезд.
        user_review (str | None): Текстовый отзыв участников.
        photos_json (str): JSON-список прикрепленных фотографий из папки `uploads/`.
        force_keep_despite_conflict (bool): Флаг «Всё равно едем» при конфликте с закатом/закрытием.
        created_by (str): Имя участника, создавшего запись.
        updated_by (str): Имя участника, последним обновившего запись.
        updated_at (datetime): Дата и время последнего обновления.
    """

    __tablename__ = "places"

    id = Column(Integer, primary_key=True, index=True)
    slug = Column(String, unique=True, index=True, nullable=False)
    kml_feature_id = Column(String, nullable=True)
    name = Column(String, nullable=False)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    day_number = Column(Integer, nullable=True, default=0)
    sort_order = Column(Integer, nullable=False, default=1)
    layer_category = Column(String, nullable=False, default="main")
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
    rating = Column(Integer, nullable=True)
    user_review = Column(Text, nullable=True)
    photos_json = Column(Text, nullable=False, default="[]")
    force_keep_despite_conflict = Column(Boolean, nullable=False, default=False)
    created_by = Column(String, nullable=False, default="System")
    updated_by = Column(String, nullable=False, default="System")
    updated_at = Column(DateTime, nullable=False, default=utc_now, onupdate=utc_now)


class UnconfirmedStop(Base):
    """Буфер обнаруженных фоновых остановок (Stay-Point кластеров от 4 минут).

    Attributes:
        id (int): Первичный ключ остановки.
        lat (float): Широта центра кластера остановки.
        lng (float): Долгота центра кластера остановки.
        started_at (datetime): Время начала остановки.
        ended_at (datetime): Время окончания остановки.
        duration_min (int): Длительность остановки в минутах.
        suggested_name (str | None): Предложенное название из обратного геокодирования Nominatim.
        status (str): Статус (`pending`, `promoted_to_place`, `discarded`).
        detected_by_user (str): Имя участника, по чьему треку обнаружена остановка.
    """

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
    """Запись о расходе с автоматической конвертацией в базовую валюту поездки (EUR).

    Attributes:
        id (int): Первичный ключ расхода.
        place_id (int | None): Привязка к конкретной локации (опционально).
        day_number (int): Номер дня поездки.
        title (str): Описание расхода.
        category (str): Категория расхода (например, «Еда», «Билеты», «Топливо»).
        amount_original (float): Сумма в исходной валюте оплаты.
        currency_original (str): Исходная валюта (`EUR`, `USD`, `ILS`).
        amount_base (float): Сумма, сконвертированная в базовую валюту поездки (EUR).
        exchange_rate_used (float): Использованный курс конвертации.
        created_by (str): Имя участника, добавившего расход.
        created_at (datetime): Дата и время создания записи.
    """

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
    """Справочник категорий расходов (предзаполненные + пользовательские).

    Attributes:
        id (int): Первичный ключ категории.
        name (str): Уникальное название категории.
    """

    __tablename__ = "expense_categories"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, unique=True, nullable=False)


class DeviceLocation(Base):
    """Текущая геопозиция конкретного участника поездки или ручная коррекция.

    Attributes:
        user_name (str): Имя участника (первичный ключ).
        lat (float): Широта.
        lng (float): Долгота.
        accuracy_meters (float): Погрешность GPS в метрах.
        is_manual_override (bool): Установлена ли точка вручную кнопкой «Поправить геопозицию».
        updated_at (datetime): Время получения сигнала.
    """

    __tablename__ = "device_locations"

    user_name = Column(String, primary_key=True)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    accuracy_meters = Column(Float, nullable=False, default=15.0)
    is_manual_override = Column(Boolean, nullable=False, default=False)
    updated_at = Column(DateTime, nullable=False, default=utc_now)


class GpsPing(Base):
    """История GPS-пингов для работы алгоритма Stay-Point Cluster (>= 4 минут в радиусе 250 м).

    Attributes:
        id (int): Первичный ключ пинга.
        user_name (str): Имя участника.
        lat (float): Широта.
        lng (float): Долгота.
        accuracy_meters (float): Погрешность измерения в метрах.
        timestamp (datetime): Время фиксации координаты.
    """

    __tablename__ = "gps_pings"

    id = Column(Integer, primary_key=True, index=True)
    user_name = Column(String, index=True, nullable=False)
    lat = Column(Float, nullable=False)
    lng = Column(Float, nullable=False)
    accuracy_meters = Column(Float, nullable=False, default=15.0)
    timestamp = Column(DateTime, nullable=False, default=utc_now, index=True)


class AuditLog(Base):
    """Журнал изменений маршрута, статусов и бюджета участниками поездки.

    Attributes:
        id (int): Первичный ключ записи лога.
        user_name (str): Имя участника, совершившего действие.
        action_type (str): Тип действия (например, `check_in`, `skip_place`, `add_expense`).
        description (str): Человекочитаемое описание действия.
        timestamp (datetime): Время события.
    """

    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_name = Column(String, nullable=False, default="System")
    action_type = Column(String, nullable=False)
    description = Column(Text, nullable=False)
    timestamp = Column(DateTime, nullable=False, default=utc_now)


class ChatMessage(Base):
    """История переписки участников с ИИ-штурманом Gemini.

    Attributes:
        id (int): Первичный ключ сообщения.
        user_name (str): Имя участника (или `Gemini` для ответов ассистента).
        role (str): Роль отправителя (`user` или `assistant`).
        content (str): Текст сообщения (Markdown).
        model_used (str | None): Имя ИИ-модели, сгенерировавшей ответ.
        timestamp (datetime): Время отправки сообщения.
    """

    __tablename__ = "chat_messages"

    id = Column(Integer, primary_key=True, index=True)
    user_name = Column(String, nullable=False, default="Марина")
    role = Column(String, nullable=False, default="user")
    content = Column(Text, nullable=False)
    model_used = Column(String, nullable=True)
    timestamp = Column(DateTime, nullable=False, default=utc_now)


class RouteLegCache(Base):
    """Кэш рассчитанных дорожных сегментов OSRM (`A -> B`) в SQLite.

    Обеспечивает мгновенный пересчет маршрута и таймингов при перетаскивании
    карточек (Drag-and-Drop) и переключении чекбоксов без повторных сетевых запросов.

    Attributes:
        id (int): Первичный ключ записи кэша.
        leg_key (str): Уникальный ключ сегмента `"lat1,lng1->lat2,lng2"` (округление до 4 знаков).
        drive_min (int): Время в пути по дорогам в минутах.
        distance_km (float): Протяженность участка дороги в километрах.
        geometry_json (str): JSON-массив координат полилинии участка `[[lat, lng], ...]`.
        updated_at (datetime): Время сохранения сегмента в кэш.
    """

    __tablename__ = "route_leg_cache"

    id = Column(Integer, primary_key=True, index=True)
    leg_key = Column(String, unique=True, index=True, nullable=False)
    drive_min = Column(Integer, nullable=False, default=0)
    distance_km = Column(Float, nullable=False, default=0.0)
    geometry_json = Column(Text, nullable=False, default="[]")
    updated_at = Column(DateTime, nullable=False, default=utc_now)

