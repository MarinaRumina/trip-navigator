"""Сервис управления динамическими слоями / типами точек маршрута (`PlaceLayer`).

Обеспечивает:
- Предзаполнение 9 базовых системных слоев (`attraction`, `viewpoint`, `parking`,
  `waypoint`, `snack`, `meal`, `hotel`, `entertainment`, `logistics`) при инициализации поездки.
- Обратную совместимость со старыми кодами категорий (`main` -> `attraction`, `food` -> `meal`).
- Создание новых пользовательских слоев (`is_system = False`).
"""

from typing import Any
from sqlalchemy.orm import Session

from app.migrations_v2 import map_legacy_layer_to_v2_category
from app.models import PlaceCategory, PlaceLayer
from app.place_logistics_schemas import VALID_V2_CATEGORIES

# Обратный маппинг первичной категории v2 (`PlaceCategory`) в системный слой v1 (`Place.layer_category`)
V2_CATEGORY_TO_LEGACY_LAYER: dict[str, str] = {
    "sight": "attraction",
    "viewpoint": "viewpoint",
    "entertainment": "entertainment",
    "food_meal": "meal",
    "food_snack": "snack",
    "shopping": "shopping",
    "road_pass": "waypoint",
    "transport": "logistics",
    "accommodation": "hotel",
    "luggage": "logistics",
    "toilet": "logistics",
}


def map_v2_category_to_legacy_layer(category: str) -> str:
    """Преобразует код категории v2 (`sight`, `food_snack` и др.) в совместимый `layer_category` v1."""
    return V2_CATEGORY_TO_LEGACY_LAYER.get((category or "").strip().lower(), "attraction")


def sync_place_categories_in_db(
    db: Session,
    place_id: int,
    categories: list[str] | None,
    primary_category: str | None = None,
    fallback_layer_category: str | None = None,
) -> tuple[list[PlaceCategory], str | None]:
    """Синхронизирует записи таблицы `place_categories` для точки и возвращает `(rows, synced_legacy_layer)`.

    - Если передан пустой список `categories == []` (например, чистая транзитная `via`-точка без категорий),
      удаляет все категории точки и сохраняет `waypoint` как `layer_category` для совместимости v1.
    - Если `categories is None` (поле не передавалось в запросе v1), создает первичную категорию
      из `fallback_layer_category`, только если у точки еще нет ни одной записи в `place_categories`.

    Args:
        db (Session): Сессия БД поездки.
        place_id (int): Идентификатор точки `Place.id`.
        categories (list[str] | None): Явный список кодов категорий v2 (или `None`).
        primary_category (str | None): Какая из категорий должна иметь `is_primary=True`.
        fallback_layer_category (str | None): Слой v1 для автоматического вывода категории при `categories is None`.

    Returns:
        tuple[list[PlaceCategory], str | None]: Актуальные ORM-записи `PlaceCategory` и совместимый `layer_category`.
    """
    existing_rows = (
        db.query(PlaceCategory)
        .filter(PlaceCategory.place_id == place_id)
        .order_by(PlaceCategory.is_primary.desc(), PlaceCategory.category.asc())
        .all()
    )

    if categories is None:
        if existing_rows:
            primary_row = next((r for r in existing_rows if r.is_primary), existing_rows[0])
            return existing_rows, map_v2_category_to_legacy_layer(primary_row.category)
        derived = map_legacy_layer_to_v2_category(fallback_layer_category)
        row = PlaceCategory(place_id=place_id, category=derived, is_primary=True)
        db.add(row)
        db.flush()
        return [row], fallback_layer_category or map_v2_category_to_legacy_layer(derived)

    cleaned: list[str] = []
    for raw_cat in categories:
        code = (raw_cat or "").strip().lower()
        if code in VALID_V2_CATEGORIES and code not in cleaned:
            cleaned.append(code)

    db.query(PlaceCategory).filter(PlaceCategory.place_id == place_id).delete()
    db.flush()

    if not cleaned:
        return [], "waypoint"

    chosen_primary = (
        primary_category.strip().lower()
        if primary_category and primary_category.strip().lower() in cleaned
        else cleaned[0]
    )
    created_rows: list[PlaceCategory] = []
    for code in cleaned:
        row = PlaceCategory(
            place_id=place_id,
            category=code,
            is_primary=(code == chosen_primary),
        )
        db.add(row)
        created_rows.append(row)
    db.flush()
    created_rows.sort(key=lambda r: (not r.is_primary, r.category))
    return created_rows, map_v2_category_to_legacy_layer(chosen_primary)

PRE_SEEDED_PLACE_LAYERS: list[dict[str, Any]] = [
    {
        "slug": "attraction",
        "title_ru": "Достопримечательности / Замки / Природа",
        "title_he": "אטרקציות / טירות / טבע",
        "icon_name": "Landmark",
        "color_hex": "#2563eb",
        "default_duration_min": 60,
        "default_transport_mode": "driving",
        "is_system": True,
    },
    {
        "slug": "viewpoint",
        "title_ru": "Фото-стопы",
        "title_he": "עצירות צילום",
        "icon_name": "Camera",
        "color_hex": "#0ea5e9",
        "default_duration_min": 20,
        "default_transport_mode": "driving",
        "is_system": True,
    },
    {
        "slug": "parking",
        "title_ru": "Парковки",
        "title_he": "חניה",
        "icon_name": "ParkingCircle",
        "color_hex": "#06b6d4",
        "default_duration_min": 0,
        "default_transport_mode": "driving",
        "is_system": True,
    },
    {
        "slug": "waypoint",
        "title_ru": "Пути переездов / Живописные трассы",
        "title_he": "דרכי מעבר / כבישים נופיים",
        "icon_name": "Route",
        "color_hex": "#6366f1",
        "default_duration_min": 0,
        "default_transport_mode": "pass_through",
        "is_system": True,
    },
    {
        "slug": "snack",
        "title_ru": "Перекусы / Кафе / Сыроварни",
        "title_he": "נשנושים / בתי קפה / גבינות",
        "icon_name": "Coffee",
        "color_hex": "#f97316",
        "default_duration_min": 35,
        "default_transport_mode": "driving",
        "is_system": True,
    },
    {
        "slug": "meal",
        "title_ru": "Обеды и Ужины (Колыбы / Рестораны)",
        "title_he": "ארוחות צהריים וערב (מסעדות)",
        "icon_name": "Utensils",
        "color_hex": "#ef4444",
        "default_duration_min": 60,
        "default_transport_mode": "driving",
        "is_system": True,
    },
    {
        "slug": "hotel",
        "title_ru": "Ночлег (Отели / Апартаменты)",
        "title_he": "לינה (מלונות / דירות)",
        "icon_name": "BedDouble",
        "color_hex": "#8b5cf6",
        "default_duration_min": 0,
        "default_transport_mode": "driving",
        "is_system": True,
    },
    {
        "slug": "entertainment",
        "title_ru": "Развлечения / Мастер-классы / Термы",
        "title_he": "אטרקציות / מרחצאות / סדנאות",
        "icon_name": "Sparkles",
        "color_hex": "#f59e0b",
        "default_duration_min": 90,
        "default_transport_mode": "driving",
        "is_system": True,
    },
    {
        "slug": "shopping",
        "title_ru": "Покупки",
        "title_he": "קניות / מזכרות",
        "icon_name": "ShoppingBag",
        "color_hex": "#ec4899",
        "default_duration_min": 45,
        "default_transport_mode": "driving",
        "is_system": True,
    },
    {
        "slug": "logistics",
        "title_ru": "Логистика (Аэропорт / Прокат авто)",
        "title_he": "לוגיסטיקה (שדה תעופה / רכב)",
        "icon_name": "Plane",
        "color_hex": "#64748b",
        "default_duration_min": 15,
        "default_transport_mode": "driving",
        "is_system": True,
    },
]


def seed_place_layers(session: Session) -> None:
    """Идемпотентно предзаполняет и актуализирует базовые системные слои `PlaceLayer` в БД поездки.

    Args:
        session (Session): Активная сессия SQLAlchemy.
    """
    existing_map = {row.slug: row for row in session.query(PlaceLayer).all()}
    for item in PRE_SEEDED_PLACE_LAYERS:
        slug = item["slug"]
        if slug not in existing_map:
            session.add(PlaceLayer(**item))
        elif slug == "viewpoint" and existing_map[slug].title_ru == "Смотровые / Фото-стопы":
            existing_map[slug].title_ru = item["title_ru"]
            existing_map[slug].title_he = item["title_he"]


def get_layer_by_slug(db: Session, slug: str) -> PlaceLayer | None:
    """Находит слой `PlaceLayer` по его `slug` (с учетом алиасов `main` -> `attraction`, `food` -> `meal`).

    Args:
        db (Session): Активная сессия базы данных.
        slug (str): Строковый код слоя.

    Returns:
        PlaceLayer | None: Найденный слой или `None`.
    """
    alias_map = {
        "main": "attraction",
        "food": "meal",
        "optional": "attraction",
    }
    lookup = alias_map.get(slug, slug)
    return db.query(PlaceLayer).filter(PlaceLayer.slug == lookup).first()
