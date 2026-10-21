"""Сервис управления динамическими слоями / типами точек маршрута (`PlaceLayer`).

Обеспечивает:
- Предзаполнение 9 базовых системных слоев (`attraction`, `viewpoint`, `parking`,
  `waypoint`, `snack`, `meal`, `hotel`, `entertainment`, `logistics`) при инициализации поездки.
- Обратную совместимость со старыми кодами категорий (`main` -> `attraction`, `food` -> `meal`).
- Создание новых пользовательских слоев (`is_system = False`).
"""

from typing import Any
from sqlalchemy.orm import Session

from app.models import PlaceLayer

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
