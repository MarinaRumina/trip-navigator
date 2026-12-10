"""Схемы мультикатегорий, матрицы ИИ-обогащения, расписания с сиестой и защиты ручных правок (`locked_fields`).

Реализует Раздел 5 архитектурной спецификации `SPEC_V2_CITY_MODE.md`:
- Справочник 10 категорий v2 (`PlaceCategoryCode`) и матрицу приоритетов авто-обогащения (`CATEGORY_ENRICHMENT_MATRIX`).
- Структуру `PlaceLogistics` (интервалы работы по дням недели с поддержкой двойных окон сиесты,
  `last_entry_offset_min`, сезонные/погодные/ночные ограничения, цены и официальная касса).
- Детерминированную функцию `merge_logistics_respecting_locks`, гарантирующую, что поля,
  отредактированные пользователем вручную и занесенные в `locked_fields_json`, никогда не затираются ИИ-агентом.
"""

from dataclasses import dataclass
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

PlaceCategoryCode = Literal[
    "sight",
    "entertainment",
    "viewpoint",
    "food_meal",
    "food_snack",
    "shopping",
    "road_pass",
    "transport",
    "accommodation",
    "luggage",
    "toilet",
]

VALID_V2_CATEGORIES: tuple[str, ...] = (
    "sight",
    "entertainment",
    "viewpoint",
    "food_meal",
    "food_snack",
    "shopping",
    "road_pass",
    "transport",
    "accommodation",
    "luggage",
    "toilet",
)


@dataclass(frozen=True)
class CategoryEnrichmentRule:
    """Правило автоматического обогащения для конкретной категории локации по Матрице Раздела 5.2."""

    code: str
    priority: int
    auto_google_places: bool
    auto_logistics_agent: bool
    auto_ai_tips: bool
    auto_ai_story_in_plan: bool


# Матрица приоритетов автообогащения (чем выше priority, тем глубже автоматическая проверка при совмещении категорий)
CATEGORY_ENRICHMENT_MATRIX: dict[str, CategoryEnrichmentRule] = {
    "sight": CategoryEnrichmentRule("sight", 100, True, True, True, True),
    "entertainment": CategoryEnrichmentRule("entertainment", 90, True, True, True, False),
    "viewpoint": CategoryEnrichmentRule("viewpoint", 75, True, False, True, False),
    "food_meal": CategoryEnrichmentRule("food_meal", 65, True, False, True, False),
    "food_snack": CategoryEnrichmentRule("food_snack", 60, True, False, True, False),
    "road_pass": CategoryEnrichmentRule("road_pass", 50, False, False, False, False),
    "shopping": CategoryEnrichmentRule("shopping", 40, True, False, False, False),
    "luggage": CategoryEnrichmentRule("luggage", 35, True, False, False, False),
    "accommodation": CategoryEnrichmentRule("accommodation", 30, True, False, False, False),
    "transport": CategoryEnrichmentRule("transport", 25, True, False, False, False),
    "toilet": CategoryEnrichmentRule("toilet", 10, True, False, False, False),
}


def resolve_combined_enrichment_policy(
    categories: list[str],
    in_day_plan: bool = False,
    seasonal_or_gated: bool = False,
) -> dict[str, bool]:
    """Вычисляет итоговую политику автообогащения для мультикатегорийной точки по максимальному приоритету.

    Args:
        categories (list[str]): Назначенные точке категории (например, `["food_snack", "sight"]`).
        in_day_plan (bool): Стоит ли точка уже в активном плане одного из дней поездки.
        seasonal_or_gated (bool): Помечен ли перевал/тропа (`road_pass`) флагом закрываемого прохода.

    Returns:
        dict[str, bool]: Флаги `google_places`, `logistics_agent`, `ai_tips`, `ai_story`.
    """
    rules = [
        CATEGORY_ENRICHMENT_MATRIX[c]
        for c in categories
        if c in CATEGORY_ENRICHMENT_MATRIX
    ]
    if not rules:
        return {
            "google_places": False,
            "logistics_agent": False,
            "ai_tips": False,
            "ai_story": False,
        }

    auto_places = any(r.auto_google_places for r in rules)
    auto_logistics = any(r.auto_logistics_agent for r in rules) or (
        "road_pass" in categories and seasonal_or_gated
    )
    auto_tips = any(
        r.auto_ai_tips and (r.code != "viewpoint" or in_day_plan)
        for r in rules
    )
    auto_story = in_day_plan and any(r.auto_ai_story_in_plan for r in rules)

    return {
        "google_places": auto_places,
        "logistics_agent": auto_logistics,
        "ai_tips": auto_tips,
        "ai_story": auto_story,
    }


class TimeIntervalWindow(BaseModel):
    """Один непрерывный интервал работы объекта внутри дня (`HH:MM` — `HH:MM`), позволяет описать сиесту."""

    open_time: str = Field(..., pattern=r"^\d{2}:\d{2}$", description="Время открытия HH:MM")
    close_time: str = Field(..., pattern=r"^\d{2}:\d{2}$", description="Время закрытия HH:MM")


class PlaceLogistics(BaseModel):
    """Изолированный блок логистики и расписания места (`places.logistics_json`).

    Поддерживает несколько интервалов в один день недели (например, утреннее и вечернее окно с перерывом на сиесту),
    смещение последнего входа (`last_entry_offset_min`), выходные дни и ограничения по погоде/сезону/ночи.
    """

    weekly_hours: dict[str, list[TimeIntervalWindow]] = Field(
        default_factory=dict,
        description="Расписание по дням ('mon'..'sun'), где пустой список означает выходной, а 2 интервала — сиесту",
    )
    closed_weekdays: list[str] = Field(
        default_factory=list,
        description="Явный список выходных дней недели ('mon', 'tue' и т.д.)",
    )
    last_entry_offset_min: int = Field(
        0,
        ge=0,
        le=240,
        description="За сколько минут до закрытия прекращается вход посетителей (например, 60 для музеев)",
    )
    seasonal_or_gated: bool = Field(
        False,
        description="Имеет ли объект запираемые на ночь/шторм ворота, калитки или сезонный перевал",
    )
    access_restrictions: list[str] = Field(
        default_factory=list,
        description="Погодные, ночные, дресс-код или сезонные ограничения доступа",
    )
    adult_ticket_price: Optional[str] = Field(
        None,
        description="Стоимость билета или среднего чека строго на 1 взрослого человека",
    )
    official_ticket_url: Optional[str] = Field(
        None,
        description="Прямая ссылка на официальную билетную кассу или условия бронирования",
    )
    reservation_required: bool = Field(
        False,
        description="Требуется ли обязательная предварительная бронь слота или столика",
    )


class PlaceCategoryBadgeSchema(BaseModel):
    """Представление одной назначенной категории места с флагом главной иконки пина."""

    category: PlaceCategoryCode
    is_primary: bool = False


class ForceEnrichRequest(BaseModel):
    """Запрос на принудительное ИИ-обогащение любой точки (включая `via`-точки, перевалы и станции транспорта)."""

    enrich_logistics: bool = Field(
        True,
        description="Проверить расписание, сиесту, last_entry, перекрытия и цены с учетом locked_fields",
    )
    enrich_practical_tips: bool = Field(
        True,
        description="Сгенерировать или обновить прикладную шпаргалку ai_practical_tips",
    )
    enrich_story: bool = Field(
        True,
        description="Сгенерировать развернутый историко-культурный рассказ ai_story",
    )
    promote_via_to_place: bool = Field(
        False,
        description="Превратить чистую транзитную via-точку в полноценную категорию при ручном вызове",
    )
    requested_by: str = "Марина"


def merge_logistics_respecting_locks(
    existing_logistics: PlaceLogistics | dict[str, Any] | None,
    incoming_logistics: PlaceLogistics | dict[str, Any],
    locked_fields: list[str] | set[str] | None = None,
    manual_edit: bool = False,
) -> tuple[PlaceLogistics, list[str]]:
    """Объединяет новые данные логистики с текущими, строго защищая заблокированные пользователем поля.

    Поведение:
    - Если `manual_edit == False` (обновление от ИИ-агента или автосинхронизации Google Places):
      любое поле, чей ключ присутствует в `locked_fields`, сохраняет свое прежнее значение из `existing_logistics`
      и НЕ перезаписывается данными ИИ.
    - Если `manual_edit == True` (ручная правка пользователем в UI):
      измененные ключи обновляются в `PlaceLogistics` и автоматически добавляются в список `locked_fields`,
      защищая их от всех последующих запусков ИИ-агента.

    Args:
        existing_logistics (PlaceLogistics | dict | None): Текущее состояние `logistics_json` из БД.
        incoming_logistics (PlaceLogistics | dict): Новые значения полей (частичный dict или `PlaceLogistics`).
        locked_fields (list[str] | set[str] | None): Текущий список защищенных ключей из `locked_fields_json`.
        manual_edit (bool): Выполнено ли обновление вручную пользователем (`True`) или автоматикой (`False`).

    Returns:
        tuple[PlaceLogistics, list[str]]: Обновленный объект `PlaceLogistics` и отсортированный список `locked_fields`.
    """
    base_model = (
        existing_logistics
        if isinstance(existing_logistics, PlaceLogistics)
        else PlaceLogistics.model_validate(existing_logistics or {})
    )
    base_dict = base_model.model_dump()

    if isinstance(incoming_logistics, PlaceLogistics):
        patch_dict = incoming_logistics.model_dump(exclude_unset=True)
        if not patch_dict:
            patch_dict = incoming_logistics.model_dump()
    else:
        patch_dict = dict(incoming_logistics)

    locks: set[str] = set(locked_fields or [])
    valid_keys = set(PlaceLogistics.model_fields.keys())

    for key, new_val in patch_dict.items():
        if key not in valid_keys:
            continue
        if manual_edit:
            if base_dict.get(key) != new_val:
                locks.add(key)
            base_dict[key] = new_val
        else:
            if key in locks:
                continue
            base_dict[key] = new_val

    merged = PlaceLogistics.model_validate(base_dict)
    return merged, sorted(locks)
