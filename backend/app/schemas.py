"""Pydantic v2 схемы для валидации входящих запросов и сериализации ответов API.

Содержит модели данных для поездок, слоев (`PlaceLayer`), локаций маршрута (`Place`),
OSRM/пешей симуляции с учетом высот, GPS-трекинга, мультивалютных расходов и чата с ИИ.
"""

from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict, Field


class ExternalLinkSchema(BaseModel):
    """Внешняя ссылка на ресурс, привязанная к точке маршрута."""

    title: str
    url: str


class TripCreateRequest(BaseModel):
    """Запрос на создание новой поездки (по умолчанию в v2 создается `trip_mode='city'`, `map_provider='google'`)."""

    name: str = Field(..., min_length=1, description="Название поездки")
    slug: Optional[str] = Field(None, description="Уникальный slug папки поездки")
    trip_mode: str = Field("city", description="Режим поездки ('city' | 'roadtrip')")
    map_provider: str = Field("google", description="Провайдер карты ('google' | 'leaflet')")
    base_city_name: Optional[str] = Field(None, description="Базовый город проживания")
    base_lat: Optional[float] = Field(None, description="Широта базового города")
    base_lng: Optional[float] = Field(None, description="Долгота базового города")
    timezone: str = Field("Europe/Rome", description="Часовой пояс IANA")
    base_currency: str = Field("EUR", description="Базовая валюта (EUR, USD, ILS)")
    start_date: str = Field("2026-10-24", description="Дата начала YYYY-MM-DD")
    end_date: str = Field("2026-10-31", description="Дата окончания YYYY-MM-DD")
    google_saved_list_url: Optional[str] = Field(None, description="Ссылка на список сохраненных мест Google Maps")
    context_md: Optional[str] = Field(None, description="Начальный текст context.md")


class TripSettingsResponse(BaseModel):
    """Ответ с настройками поездки, режимом маршрутизации и курсами валют."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    trip_mode: str = "roadtrip"
    map_provider: str = "leaflet"
    base_city_name: Optional[str] = None
    base_lat: Optional[float] = None
    base_lng: Optional[float] = None
    timezone: str = "Europe/Bratislava"
    base_currency: str
    start_date: str
    end_date: str
    fx_rates: dict[str, float]
    google_saved_list_url: Optional[str] = None


class PlaceLayerCreateRequest(BaseModel):
    """Запрос на создание нового пользовательского слоя / типа точек (`PlaceLayer`)."""

    slug: Optional[str] = None
    title_ru: str = Field(..., min_length=1)
    title_he: Optional[str] = None
    icon_name: str = "MapPin"
    color_hex: str = "#2563eb"
    default_duration_min: int = 60
    default_transport_mode: str = "driving"


class PlaceLayerResponse(BaseModel):
    """Представление слоя / типа точек (`PlaceLayer`) для фронтенда."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    title_ru: str
    title_he: str
    icon_name: str
    color_hex: str
    default_duration_min: int
    default_transport_mode: str
    is_system: bool


class PlaceCreateRequest(BaseModel):
    """Запрос на создание новой точки маршрута (включая Unplanned точки с карты)."""

    name: str
    lat: float
    lng: float
    day_number: Optional[int] = 0
    sort_order: Optional[int] = None
    insert_after_place_id: Optional[int] = Field(
        None,
        description="ID начальной точки сегмента A -> B для строгой вставки сразу после A",
    )
    layer_category: str = "attraction"
    is_optional: bool = False
    branch_group: Optional[str] = None
    branch_option: Optional[int] = None
    transport_mode: str = "driving"
    linked_place_id: Optional[int] = None
    status: str = "planned"
    is_active_in_route: bool = True
    is_unplanned: bool = False
    open_time: Optional[str] = None
    close_time: Optional[str] = None
    requires_daylight: bool = True
    planned_duration_min: int = 60
    elevation_m: Optional[float] = None
    rating: Optional[float] = Field(None, ge=0.0, le=5.0)
    reviews_count: Optional[int] = None
    price_level: Optional[str] = None
    has_wc: Optional[bool] = None
    has_coffee: Optional[bool] = None
    created_by: str = "Марина"
    generate_ai_guide: bool = False


class PlaceUpdateRequest(BaseModel):
    """Запрос на частичное обновление параметров точки маршрута."""

    name: Optional[str] = None
    lat: Optional[float] = None
    lng: Optional[float] = None
    day_number: Optional[int] = None
    sort_order: Optional[int] = None
    layer_category: Optional[str] = None
    is_optional: Optional[bool] = None
    branch_group: Optional[str] = None
    branch_option: Optional[int] = None
    transport_mode: Optional[str] = None
    linked_place_id: Optional[int] = None
    status: Optional[str] = None
    is_active_in_route: Optional[bool] = None
    is_unplanned: Optional[bool] = None
    skip_reason: Optional[str] = None
    postponed_from_day: Optional[int] = None
    postponed_to_day: Optional[int] = None
    open_time: Optional[str] = None
    close_time: Optional[str] = None
    requires_daylight: Optional[bool] = None
    planned_duration_min: Optional[int] = None
    arrived_at: Optional[datetime] = None
    departed_at: Optional[datetime] = None
    actual_duration_min: Optional[int] = None
    elevation_m: Optional[float] = None
    rating: Optional[float] = Field(None, ge=0.0, le=5.0)
    reviews_count: Optional[int] = None
    price_level: Optional[str] = None
    has_wc: Optional[bool] = None
    has_coffee: Optional[bool] = None
    user_review: Optional[str] = None
    force_keep_despite_conflict: Optional[bool] = None
    updated_by: str = "Марина"


class PlaceResponse(BaseModel):
    """Полное представление точки маршрута для фронтенда."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str
    name: str
    lat: float
    lng: float
    day_number: Optional[int]
    sort_order: int
    layer_category: str
    is_optional: bool = False
    branch_group: Optional[str] = None
    branch_option: Optional[int] = None
    transport_mode: str = "driving"
    linked_place_id: Optional[int] = None
    status: str
    is_active_in_route: bool
    is_unplanned: bool
    skip_reason: Optional[str]
    postponed_from_day: Optional[int]
    postponed_to_day: Optional[int]
    open_time: Optional[str]
    close_time: Optional[str]
    requires_daylight: bool
    planned_duration_min: int
    external_links: list[ExternalLinkSchema]
    arrived_at: Optional[datetime]
    departed_at: Optional[datetime]
    actual_duration_min: Optional[int]
    elevation_m: Optional[float] = None
    rating: Optional[float]
    reviews_count: Optional[int] = None
    price_level: Optional[str] = None
    has_wc: bool = False
    has_coffee: bool = False
    metadata_verified_at: Optional[datetime] = None
    user_review: Optional[str]
    photos: list[str]
    force_keep_despite_conflict: bool
    created_by: str
    updated_by: str
    updated_at: datetime
    model_used: Optional[str] = None


class PlaceGuideResponse(BaseModel):
    """Ответ с содержимым Markdown-гида точки и именем сработавшей ИИ-модели."""

    place_id: int
    slug: str
    markdown_content: str
    model_used: Optional[str] = None


class PlaceGuideUpdateRequest(BaseModel):
    """Запрос на сохранение или дополнение Markdown-гида точки (`places/{slug}.md`)."""

    markdown_content: str
    updated_by: str = "Марина"
    append: bool = False


class CalculateRouteRequest(BaseModel):
    """Запрос на расчет маршрута дня и симуляцию What-If («Примерить в маршрут»)."""

    day_number: int = Field(..., ge=1, le=30)
    start_time: str = Field("09:00", description="Время старта маршрута HH:MM")
    start_lat: Optional[float] = None
    start_lng: Optional[float] = None
    active_place_ids: Optional[list[int]] = None
    preview_place_id: Optional[int] = Field(
        None,
        description="ID опциональной точки для симуляции крюка (What-If)",
    )


class RouteStopETASchema(BaseModel):
    """Расчетный тайминг и характеристики перехода к остановке в цепочке маршрута дня."""

    place_id: int
    name: str
    lat: float
    lng: float
    eta: str
    etd: str
    planned_duration_min: int
    effective_duration_min: int = 0
    drive_from_prev_min: int
    distance_from_prev_km: float
    transport_mode: str = "driving"
    elevation_gain_m: int = 0
    slope_warning: Optional[str] = None
    return_to_car_min: int = 0
    return_to_car_km: float = 0.0
    return_to_car_warning: Optional[str] = None
    prev_place_id: Optional[int] = None
    prev_place_name: Optional[str] = None
    leg_coords: list[list[float]] = Field(default_factory=list)
    sunset_time: str
    close_time: Optional[str]
    requires_daylight: bool
    has_conflict: bool
    conflict_type: Optional[str] = None
    conflict_reason: Optional[str] = None
    recommended_postpone_day: Optional[int] = None
    recommended_postpone_detour_km: Optional[float] = None


class CalculateRouteResponse(BaseModel):
    """Результат расчета маршрута через OSRM и проверки конфликтов."""

    day_number: int
    date_str: str
    sunset_time: str
    total_drive_min: int
    total_distance_km: float
    detour_delta_min: int = 0
    detour_delta_km: float = 0.0
    geometry_coords: list[list[float]]
    stops: list[RouteStopETASchema]
    warnings: list[str] = Field(default_factory=list)


class GpsPingRequest(BaseModel):
    """Пакет геопозиции от мобильного устройства участника или ручной коррекции."""

    user_name: str = "Марина"
    lat: float
    lng: float
    accuracy_meters: float = 15.0
    is_manual_override: bool = False
    timestamp: Optional[datetime] = None


class UnconfirmedStopResponse(BaseModel):
    """Обнаруженная фоновая остановка (>= 4 минут в радиусе 250 м)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lat: float
    lng: float
    started_at: datetime
    ended_at: datetime
    duration_min: int
    suggested_name: Optional[str]
    status: str
    detected_by_user: str


class ExpenseCreateRequest(BaseModel):
    """Запрос на добавление расхода с мультивалютной конвертацией."""

    place_id: Optional[int] = None
    day_number: int = 1
    title: str
    category: str
    amount_original: float = Field(..., gt=0)
    currency_original: str = "EUR"
    created_by: str = "Марина"


class ExpenseResponse(BaseModel):
    """Ответ с сохраненным расходом в исходной и базовой валюте."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    place_id: Optional[int]
    day_number: int
    title: str
    category: str
    amount_original: float
    currency_original: str
    amount_base: float
    exchange_rate_used: float
    created_by: str
    created_at: datetime


class AiChatRequest(BaseModel):
    """Запрос к ИИ-штурману Gemini с учетом контекста поездки и текущей геопозиции."""

    user_name: str = "Марина"
    message: str
    current_lat: Optional[float] = None
    current_lng: Optional[float] = None
    active_day: Optional[int] = None
    use_google_search: bool = False


class AiChatResponse(BaseModel):
    """Ответ ИИ-штурмана в чате с метаданными сработавшей модели (`model_used`)."""

    reply: str
    model_used: Optional[str] = None
    message: dict[str, Any]


class SuggestInsertionsRequest(BaseModel):
    """Запрос на поиск оптимальных мест гео-вставки новой точки по всем дням маршрута."""

    lat: float
    lng: float
    top_k: int = Field(3, ge=1, le=8)


class InsertionCandidateSchema(BaseModel):
    """Вариант географически оптимальной вставки новой точки в маршрут конкретного дня."""

    day_number: int
    sort_order: int
    detour_km: float
    position_type: str
    prev_place_name: Optional[str] = None
    next_place_name: Optional[str] = None
    label: str


class SuggestInsertionsResponse(BaseModel):
    """Список лучших кандидатов для встраивания новой точки по дням маршрута."""

    candidates: list[InsertionCandidateSchema]


class ReorderDayPlacesRequest(BaseModel):
    """Запрос на изменение порядка точек внутри дня (Drag-and-Drop)."""

    place_ids: list[int] = Field(..., description="Новый порядок ID точек дня")
    updated_by: str = "Марина"


class ReverseGeocodeResponse(BaseModel):
    """Ответ обратного геокодирования координат клика на карте с рейтингом и уровнем цен."""

    name: str
    formatted_title: str = ""
    place_type_label: str = ""
    lat: float
    lng: float
    category: str = ""
    type: str = ""
    suggested_layer_category: str = "attraction"
    rating: Optional[float] = None
    reviews_count: Optional[int] = None
    price_level: Optional[str] = None
    has_wc: bool = False
    has_coffee: bool = False


class EnrichPlacesAIRequest(BaseModel):
    """Запрос на пакетное ИИ-обогащение точек маршрута (всего маршрута или конкретного дня)."""

    day_number: Optional[int] = Field(
        None,
        description="Опциональный номер дня (1..N или 0). Если не указан, обрабатываются все дни.",
    )
    force_refresh: bool = Field(
        True,
        description="Перепроверять ли точки через ИИ принудительно.",
    )
    user_name: str = "Марина"


class EnrichPlacesAIResponse(BaseModel):
    """Ответ пакетного ИИ-обогащения точек маршрута."""

    status: str = "ok"
    day_number: Optional[int] = None
    processed_count: int = 0
    updated_count: int = 0
    model_used: Optional[str] = None
    places: list[PlaceResponse] = Field(default_factory=list)


class RouteSegmentGroupCreateRequest(BaseModel):
    """Запрос на создание новой группы участков маршрута (`RouteSegmentGroup`) внутри дня."""

    day_number: int = Field(1, ge=0, le=30)
    title: str = Field(..., min_length=1)
    color: str = "#3b82f6"
    place_ids: list[int] = Field(default_factory=list)
    is_collapsed: bool = False
    created_by: str = "Марина"


class RouteSegmentGroupUpdateRequest(BaseModel):
    """Запрос на обновление названия, цвета, состояния сворачивания или списка точек группы."""

    title: Optional[str] = None
    color: Optional[str] = None
    place_ids: Optional[list[int]] = None
    add_place_id: Optional[int] = None
    remove_place_id: Optional[int] = None
    is_collapsed: Optional[bool] = None
    updated_by: str = "Марина"


class RouteSegmentGroupResponse(BaseModel):
    """Представление группы участков маршрута (`RouteSegmentGroup`) для фронтенда."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    day_number: int
    title: str
    color: str
    place_ids: list[int] = Field(default_factory=list)
    is_collapsed: bool = False
    created_at: datetime
    updated_at: datetime


class GoogleAuthRequest(BaseModel):
    """Запрос на авторизацию пользователя через Google OAuth (ID Token или dev-профиль)."""

    id_token: Optional[str] = Field(
        None,
        description="JWT ID Token от Google Identity Services или токен dev-режима",
    )
    google_sub: Optional[str] = Field(
        None,
        description="Уникальный Google Subject ID (для dev-режима или прямого OAuth)",
    )
    email: Optional[str] = Field(
        None,
        description="Email аккаунта Google",
    )
    name: Optional[str] = Field(
        None,
        description="Отображаемое имя пользователя",
    )
    picture_url: Optional[str] = Field(
        "",
        description="URL аватарки пользователя",
    )
    active_trip_slug: Optional[str] = Field(
        None,
        description="Идентификатор активной поездки для сохранения при входе",
    )
    preferred_lang: Optional[str] = Field(
        None,
        description="Предпочитаемый язык интерфейса (ru | he)",
    )
    preferred_theme: Optional[str] = Field(
        None,
        description="Предпочитаемая тема интерфейса (light | dark)",
    )


class ActiveTripUpdateRequest(BaseModel):
    """Запрос на сохранение единственной выбранной (активной) поездки в аккаунте пользователя."""

    active_trip_slug: Optional[str] = Field(
        None,
        description="Уникальный slug выбранной активной поездки (только 1 активная поездка со звездочкой)",
    )
    preferred_lang: Optional[str] = Field(
        None,
        description="Опциональное обновление языка интерфейса (ru | he)",
    )
    preferred_theme: Optional[str] = Field(
        None,
        description="Опциональное обновление темы интерфейса (light | dark)",
    )
    user_id: Optional[int] = Field(
        None,
        description="Опциональный ID пользователя",
    )
    email: Optional[str] = Field(
        None,
        description="Опциональный email пользователя",
    )


class UserAccountResponse(BaseModel):
    """Профиль авторизованного пользователя TripPilot с привязанной активной поездкой."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    google_sub: str
    email: str
    name: str
    picture_url: Optional[str] = ""
    active_trip_slug: Optional[str] = None
    preferred_lang: str = "ru"
    preferred_theme: str = "light"
    created_at: datetime


from app.weather_schemas import (  # noqa: E402, F401
    DayWeatherResponse,
    MorningBriefingResponse,
    SendBriefingResponse,
    StopWeatherSchema,
    TelegramConfigResponse,
    TelegramConfigUpdateRequest,
    TelegramDetectChatRequest,
    TelegramDetectChatResponse,
)



