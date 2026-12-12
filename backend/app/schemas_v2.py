"""Pydantic v2 схемы для сущностей TripPilot 2.0 (City & Hybrid Edition).

Включает модели:
- Участников поездки (`TripMemberSchema`, `TripMemberInviteRequest`);
- Подтвержденных броней (`BookingCreateRequest`, `BookingResponse`);
- Сегментного маршрута дня (`TripDaySchema`, `DayStopCreateRequest`, `DayStopSchema`,
  `LegViaPointSchema`, `RouteLegUpdateRequest`, `RouteLegSchema`);
- Хранилища билетов (`TicketCreateRequest`, `TicketUpdateRequest`, `TicketResponse`);
- Реэкспорт схем логистики, мультикатегорий и `merge_logistics_respecting_locks`.
"""

from datetime import date, datetime
from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field

from app.place_logistics_schemas import (
    CATEGORY_ENRICHMENT_MATRIX,
    VALID_V2_CATEGORIES,
    CategoryEnrichmentRule,
    ForceEnrichRequest,
    PlaceCategoryBadgeSchema,
    PlaceCategoryCode,
    PlaceLogistics,
    TimeIntervalWindow,
    merge_logistics_respecting_locks,
    resolve_combined_enrichment_policy,
)

TripModeType = Literal["city", "roadtrip"]
MapProviderType = Literal["google", "leaflet"]
MemberRoleType = Literal["owner", "editor", "viewer"]
BookingCategoryType = Literal["accommodation", "flight", "train", "ferry", "car_rental", "event_ticket", "other"]
BookingStatusType = Literal["confirmed", "draft", "cancelled"]
StopRoleType = Literal["anchor_start", "checkin_hotel", "visit", "meal", "anchor_end"]
CityTransportModeType = Literal["walk", "transit", "taxi"]
TicketStatusType = Literal["not_required", "need_to_buy", "purchased"]


class TripV2CreateRequest(BaseModel):
    """Запрос на создание новой поездки по стандарту v2.0 (по умолчанию `trip_mode='city'`, `map_provider='google'`)."""

    name: str = Field(..., min_length=1, description="Название поездки")
    slug: Optional[str] = Field(None, description="Уникальный slug папки поездки")
    trip_mode: TripModeType = Field("city", description="Режим поездки: 'city' | 'roadtrip'")
    map_provider: MapProviderType = Field("google", description="Движок карты: 'google' | 'leaflet'")
    base_city_name: Optional[str] = Field(None, description="Базовый город проживания")
    base_lat: Optional[float] = None
    base_lng: Optional[float] = None
    timezone: str = Field("UTC", description="Часовой пояс IANA")
    base_currency: str = Field("EUR", description="Базовая валюта поездки")
    start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$", description="Дата начала YYYY-MM-DD")
    end_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$", description="Дата окончания YYYY-MM-DD")
    google_saved_list_url: Optional[str] = None
    context_md: Optional[str] = None


class TripMemberInviteRequest(BaseModel):
    """Запрос на добавление участника в поездку с назначением роли доступа."""

    email: str = Field(..., min_length=3)
    role: MemberRoleType = "editor"
    display_name_alias: Optional[str] = Field(
        None,
        description="Опциональное историческое имя участника ('Марина', 'Дима' и т.д.) для маппинга трат",
    )


class TripMemberRoleUpdateRequest(BaseModel):
    """Запрос на изменение роли или отображаемого имени участника поездки (`PATCH /members/{target_user_id}`)."""

    role: Optional[MemberRoleType] = None
    display_name_alias: Optional[str] = None


class TripMemberDetailSchema(BaseModel):
    """Полное представление участника поездки (`trip_members` + профиль `UserAccount`)."""

    trip_slug: str
    user_id: int
    email: str
    name: str
    picture_url: Optional[str] = ""
    role: MemberRoleType
    display_name_alias: Optional[str] = None
    joined_at: datetime


class TripInviteTokenCreateRequest(BaseModel):
    """Запрос на генерацию пригласительного токена для вступления в поездку."""

    role: MemberRoleType = "editor"


class TripInviteTokenResponse(BaseModel):
    """Ответ с выданным пригласительным токеном поездки."""

    trip_slug: str
    role: MemberRoleType
    invite_token: str


class TripInviteAcceptRequest(BaseModel):
    """Запрос на принятие приглашения в поездку по `invite_token`."""

    invite_token: str = Field(..., min_length=8)
    display_name_alias: Optional[str] = None


class BookingCreateRequest(BaseModel):
    """Запрос на создание или импорт подтвержденной брони жилья, рейса или поезда."""

    booking_type: BookingCategoryType
    status: BookingStatusType = "confirmed"
    source: str = "manual"
    source_message_id: Optional[str] = None
    title: str = Field(..., min_length=1)
    confirmation_code: Optional[str] = None
    provider_name: Optional[str] = None
    address: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    google_place_id: Optional[str] = None
    terminal: Optional[str] = None
    origin_city: Optional[str] = None
    origin_code: Optional[str] = None
    destination_city: Optional[str] = None
    destination_code: Optional[str] = None
    pickup_location: Optional[str] = None
    dropoff_location: Optional[str] = None
    dropoff_lat: Optional[float] = None
    dropoff_lng: Optional[float] = None
    start_datetime: str
    end_datetime: Optional[str] = None
    checkin_time: Optional[str] = None
    checkout_time: Optional[str] = None
    quantity: Optional[int] = Field(None, ge=1)
    price_amount: Optional[float] = Field(None, ge=0)
    price_currency: Optional[str] = "EUR"
    attachment_path: Optional[str] = None
    external_url: Optional[str] = None
    notes: Optional[str] = None


class BookingResponse(BookingCreateRequest):
    """Сериализованная бронь поездки из таблицы `bookings`."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime


class BookingImportResolveRequest(BaseModel):
    """Запрос на разрешение совпадений/конфликтов при ручном импорте брони или билета."""

    keep_existing_ids: list[int] = Field(default_factory=list)
    remove_existing_ids: list[int] = Field(default_factory=list)
    cancel_existing_ids: list[int] = Field(default_factory=list)
    include_new: bool = True
    proposed_booking: dict[str, Any]


class TripDatesUpdateRequest(BaseModel):
    """Запрос на изменение дат поездки (`PATCH /dates`) без потери точек в пуле опций."""

    new_start_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    new_end_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")


class DayStopCreateRequest(BaseModel):
    """Запрос на добавление остановки (`Place` или якорного `Booking`) в активный план дня (длительность опциональна)."""

    place_id: Optional[int] = None
    booking_id: Optional[int] = None
    order_index: int = Field(0, ge=0)
    stop_role: StopRoleType = "visit"
    planned_duration_min: Optional[int] = Field(None, ge=0)
    fixed_time_slot: Optional[str] = Field(None, pattern=r"^\d{2}:\d{2}$")


class DayStopSchema(BaseModel):
    """Сериализованная остановка плана дня (`day_stops`) с расчетными ETA/ETD, обратными дедлайнами и предупреждениями."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    day_id: int
    place_id: Optional[int] = None
    booking_id: Optional[int] = None
    order_index: int
    stop_role: StopRoleType = "visit"
    planned_duration_min: Optional[int] = None
    fixed_time_slot: Optional[str] = None
    calculated_eta: Optional[str] = None
    calculated_etd: Optional[str] = None
    latest_exit_time: Optional[str] = None
    must_finish_by: Optional[str] = None
    deadline_hint: Optional[str] = None
    flexible_window_hint: Optional[str] = None
    local_weather: Optional[dict[str, Any]] = None
    validation_warnings: list[str] = Field(default_factory=list)


class LegViaPointSchema(BaseModel):
    """Транзитная `via`-точка внутри сегмента перехода `RouteLeg`."""

    model_config = ConfigDict(from_attributes=True)

    id: Optional[int] = None
    place_id: int
    order_index: int = 0
    pause_duration_min: int = Field(0, ge=0)


class RouteLegUpdateRequest(BaseModel):
    """Запрос на переключение вида транспорта (`walk` | `transit` | `taxi`), расписания или `via`-точек перехода."""

    transport_mode: Optional[CityTransportModeType] = None
    via_points: Optional[list[LegViaPointSchema]] = None
    last_departure_time: Optional[str] = Field(
        None,
        pattern=r"^\d{2}:\d{2}$",
        description="Опциональное время последнего рейса линии транспорта на данном сегменте (HH:MM)",
    )


class DayStopUpdateRequest(BaseModel):
    """Запрос на частичное обновление остановки дня (`planned_duration_min`, `fixed_time_slot`, `visit_status`)."""

    stop_role: Optional[StopRoleType] = None
    planned_duration_min: Optional[int] = Field(None, ge=0)
    fixed_time_slot: Optional[str] = None
    visit_status: Optional[Literal["unvisited", "visited", "skipped"]] = None


class ReorderDayStopsRequest(BaseModel):
    """Запрос на Drag-and-Drop перестановку остановок `day_stops` внутри дня."""

    stop_ids: list[int] = Field(..., description="Новый упорядоченный массив ID записей day_stops")


class RouteLegSchema(BaseModel):
    """Сериализованный попарный переход (`route_legs`) между соседними остановками дня."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    day_id: int
    from_stop_id: int
    to_stop_id: int
    transport_mode: CityTransportModeType = "walk"
    duration_min: Optional[int] = None
    distance_m: Optional[int] = None
    elevation_gain_m: Optional[int] = None
    encoded_polyline: Optional[str] = None
    transit_details: Optional[dict[str, Any]] = None
    leg_warnings: list[str] = Field(default_factory=list)
    via_points: list[LegViaPointSchema] = Field(default_factory=list)
    updated_at: datetime


class TripDaySchema(BaseModel):
    """Полное представление дня поездки (`trip_days`) с остановками и попарными переходами."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    day_number: int
    trip_date: str
    title: Optional[str] = None
    day_start_time: Optional[str] = None
    start_booking_id: Optional[int] = None
    end_booking_id: Optional[int] = None
    stops: list[DayStopSchema] = Field(default_factory=list)
    legs: list[RouteLegSchema] = Field(default_factory=list)


class GoogleListSyncRequest(BaseModel):
    """Запрос на синхронизацию со списком сохраненных мест Google Maps по публичной ссылке."""

    url: str = Field(..., min_length=5, description="Публичный URL папки сохраненных мест Google Maps")
    raw_payload: Optional[str] = Field(
        None,
        description="Опциональное тело списка (для офлайн-импорта или тестирования без сети)",
    )


class TicketCreateRequest(BaseModel):
    """Запрос на сохранение билета или ваучера в `Ticket Vault`."""

    place_id: int
    status: TicketStatusType = "not_required"
    slot_date: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    slot_time: Optional[str] = Field(None, pattern=r"^\d{2}:\d{2}$")
    cost_amount: Optional[float] = Field(None, ge=0)
    cost_currency: str = "EUR"
    sync_to_expenses: bool = Field(
        False,
        description="Автоматически создать/обновить связанную запись в таблице expenses при cost_amount > 0",
    )
    payment_date: Optional[date] = Field(
        None,
        description="Дата покупки билета для записи расхода (YYYY-MM-DD, по умолчанию сегодня)",
    )
    paid_by_user_id: Optional[int] = None
    expense_id: Optional[int] = None
    booking_url: Optional[str] = None
    file_path: Optional[str] = None
    qr_payload: Optional[str] = None
    notes: Optional[str] = None


class TicketUpdateRequest(BaseModel):
    """Запрос на частичное обновление статуса, времени слота или QR-кода билета."""

    status: Optional[TicketStatusType] = None
    slot_date: Optional[str] = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    slot_time: Optional[str] = Field(None, pattern=r"^\d{2}:\d{2}$")
    cost_amount: Optional[float] = Field(None, ge=0)
    cost_currency: Optional[str] = None
    sync_to_expenses: Optional[bool] = None
    payment_date: Optional[date] = None
    paid_by_user_id: Optional[int] = None
    expense_id: Optional[int] = None
    booking_url: Optional[str] = None
    file_path: Optional[str] = None
    qr_payload: Optional[str] = None
    notes: Optional[str] = None


class TicketResponse(BaseModel):
    """Сериализованный билет из `Ticket Vault` (`tickets`)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    place_id: int
    status: TicketStatusType = "not_required"
    slot_date: Optional[str] = None
    slot_time: Optional[str] = None
    cost_amount: Optional[float] = None
    cost_currency: str = "EUR"
    expense_id: Optional[int] = None
    booking_url: Optional[str] = None
    file_path: Optional[str] = None
    qr_payload: Optional[str] = None
    notes: Optional[str] = None
    created_at: datetime


__all__ = [
    "BookingCategoryType",
    "BookingCreateRequest",
    "BookingResponse",
    "BookingStatusType",
    "CATEGORY_ENRICHMENT_MATRIX",
    "CategoryEnrichmentRule",
    "CityTransportModeType",
    "DayStopCreateRequest",
    "DayStopSchema",
    "DayStopUpdateRequest",
    "ForceEnrichRequest",
    "GoogleListSyncRequest",
    "LegViaPointSchema",
    "MapProviderType",
    "MemberRoleType",
    "PlaceCategoryBadgeSchema",
    "PlaceCategoryCode",
    "PlaceLogistics",
    "ReorderDayStopsRequest",
    "RouteLegSchema",
    "RouteLegUpdateRequest",
    "StopRoleType",
    "TicketCreateRequest",
    "TicketResponse",
    "TicketStatusType",
    "TicketUpdateRequest",
    "TimeIntervalWindow",
    "TripDaySchema",
    "TripInviteAcceptRequest",
    "TripInviteTokenCreateRequest",
    "TripInviteTokenResponse",
    "TripMemberDetailSchema",
    "TripMemberInviteRequest",
    "TripModeType",
    "TripV2CreateRequest",
    "VALID_V2_CATEGORIES",
    "merge_logistics_respecting_locks",
    "resolve_combined_enrichment_policy",
]
