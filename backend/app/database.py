"""Модуль динамического управления подключениями SQLite (`trip.db`) для каждой поездки.

Обеспечивает:
- Изолированный файл базы данных `data/trips/{trip_slug}/trip.db` для каждой поездки.
- Включение режима конкурентного доступа `PRAGMA journal_mode=WAL`.
- Автоматические миграции новых колонок таблицы `places` и `chat_messages`.
- Предзаполнение базовых настроек (`TripSettings`), категорий расходов (`ExpenseCategory`)
  и базовых слоев точек (`PlaceLayer`).
"""

import json
from typing import Generator
from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import (
    DEFAULT_BASE_CURRENCY,
    DEFAULT_END_DATE,
    DEFAULT_FX_RATES,
    DEFAULT_START_DATE,
    DEFAULT_TRIP_NAME,
    DEFAULT_TRIP_SLUG,
    PRE_SEEDED_EXPENSE_CATEGORIES,
    get_data_root,
    get_trip_dir,
    sanitize_trip_slug,
)
from app.models import AuditLog, Base, ExpenseCategory, Place, TripSettings
from app.services.place_layers import seed_place_layers
from app.services.place_metadata import infer_wc_and_coffee

# Кэш движков SQLAlchemy по абсолютному пути к файлу trip.db
_ENGINE_CACHE: dict[str, Engine] = {}


def _configure_sqlite_pragma(dbapi_connection, _connection_record) -> None:
    """Устанавливает PRAGMA journal_mode=WAL и foreign_keys=ON при каждом подключении SQLite."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.close()


def _ensure_schema_migrations(engine: Engine) -> None:
    """Гарантирует наличие новых колонок в таблицах `trip_settings`, `places` и `chat_messages` в существующих БД."""
    with engine.begin() as conn:
        settings_rows = conn.execute(text("PRAGMA table_info(trip_settings);")).fetchall()
        settings_cols = {str(r[1]) for r in settings_rows}
        if settings_rows:
            settings_migrations = [
                ("telegram_bot_token", "ALTER TABLE trip_settings ADD COLUMN telegram_bot_token VARCHAR DEFAULT '';"),
                ("telegram_chat_id", "ALTER TABLE trip_settings ADD COLUMN telegram_chat_id VARCHAR DEFAULT '';"),
                ("morning_briefing_time", "ALTER TABLE trip_settings ADD COLUMN morning_briefing_time VARCHAR NOT NULL DEFAULT '08:00';"),
                ("evening_briefing_enabled", "ALTER TABLE trip_settings ADD COLUMN evening_briefing_enabled BOOLEAN NOT NULL DEFAULT 0;"),
                ("evening_briefing_time", "ALTER TABLE trip_settings ADD COLUMN evening_briefing_time VARCHAR NOT NULL DEFAULT '20:00';"),
            ]
            for col_name, ddl in settings_migrations:
                if col_name not in settings_cols:
                    conn.execute(text(ddl))

        chat_rows = conn.execute(text("PRAGMA table_info(chat_messages);")).fetchall()
        chat_cols = {str(r[1]) for r in chat_rows}
        if chat_rows and "model_used" not in chat_cols:
            conn.execute(text("ALTER TABLE chat_messages ADD COLUMN model_used VARCHAR;"))

        place_rows = conn.execute(text("PRAGMA table_info(places);")).fetchall()
        place_cols = {str(r[1]) for r in place_rows}
        if place_rows:
            migrations = [
                ("is_optional", "ALTER TABLE places ADD COLUMN is_optional BOOLEAN NOT NULL DEFAULT 0;"),
                ("branch_group", "ALTER TABLE places ADD COLUMN branch_group VARCHAR;"),
                ("branch_option", "ALTER TABLE places ADD COLUMN branch_option INTEGER;"),
                ("transport_mode", "ALTER TABLE places ADD COLUMN transport_mode VARCHAR NOT NULL DEFAULT 'driving';"),
                ("linked_place_id", "ALTER TABLE places ADD COLUMN linked_place_id INTEGER;"),
                ("reviews_count", "ALTER TABLE places ADD COLUMN reviews_count INTEGER;"),
                ("price_level", "ALTER TABLE places ADD COLUMN price_level VARCHAR;"),
                ("has_wc", "ALTER TABLE places ADD COLUMN has_wc BOOLEAN NOT NULL DEFAULT 0;"),
                ("has_coffee", "ALTER TABLE places ADD COLUMN has_coffee BOOLEAN NOT NULL DEFAULT 0;"),
                ("metadata_verified_at", "ALTER TABLE places ADD COLUMN metadata_verified_at DATETIME;"),
                ("elevation_m", "ALTER TABLE places ADD COLUMN elevation_m FLOAT;"),
            ]
            for col_name, ddl in migrations:
                if col_name not in place_cols:
                    conn.execute(text(ddl))

        # Очистка устаревших эвристических записей и прямых линий-фолбэков (<= 2 точек) из кэша маршрутов
        cache_rows = conn.execute(text("PRAGMA table_info(route_leg_cache);")).fetchall()
        if cache_rows:
            conn.execute(
                text(
                    "DELETE FROM route_leg_cache "
                    "WHERE leg_key LIKE :p1 "
                    "OR leg_key LIKE :p2 "
                    "OR drive_min <= 0;"
                ),
                {"p1": "%:scenic_corridor", "p2": "%:avoid_motorway"},
            )
            all_cached = conn.execute(
                text("SELECT id, geometry_json FROM route_leg_cache;")
            ).fetchall()
            straight_ids: list[int] = []
            for row_id, geom_str in all_cached:
                try:
                    pts = json.loads(geom_str or "[]")
                    if not isinstance(pts, list) or len(pts) <= 2:
                        straight_ids.append(int(row_id))
                except Exception:
                    straight_ids.append(int(row_id))
            for sid in straight_ids:
                conn.execute(
                    text("DELETE FROM route_leg_cache WHERE id = :sid;"),
                    {"sid": sid},
                )



def get_engine_for_trip(trip_slug: str) -> Engine:
    """Возвращает или создает SQLAlchemy Engine для указанной поездки в режиме WAL.

    Args:
        trip_slug (str): Уникальный строковый идентификатор поездки.

    Returns:
        Engine: Настроенный экземпляр SQLAlchemy Engine.
    """
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    db_path = (trip_dir / "trip.db").resolve()
    cache_key = str(db_path)

    if cache_key not in _ENGINE_CACHE:
        engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
        )
        event.listen(engine, "connect", _configure_sqlite_pragma)
        Base.metadata.create_all(bind=engine)
        _ensure_schema_migrations(engine)
        _ENGINE_CACHE[cache_key] = engine
        _seed_initial_data(engine, sanitize_trip_slug(trip_slug))

    return _ENGINE_CACHE[cache_key]


def _seed_initial_data(engine: Engine, safe_slug: str) -> None:
    """Предзаполняет базу поездки начальными настройками, слоями точек и категориями расходов.

    Args:
        engine (Engine): Движок SQLAlchemy для базы данных поездки.
        safe_slug (str): Очищенный идентификатор поездки.
    """
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with session_factory() as session:
        settings = session.query(TripSettings).first()
        if not settings:
            default_name = (
                DEFAULT_TRIP_NAME
                if safe_slug == DEFAULT_TRIP_SLUG
                else safe_slug.replace("-", " ").title()
            )
            settings = TripSettings(
                name=default_name,
                slug=safe_slug,
                base_currency=DEFAULT_BASE_CURRENCY,
                start_date=DEFAULT_START_DATE,
                end_date=DEFAULT_END_DATE,
                fx_rates_json=json.dumps(DEFAULT_FX_RATES, ensure_ascii=False),
            )
            session.add(settings)

        seed_place_layers(session)

        existing_cats = {c.name for c in session.query(ExpenseCategory).all()}
        for cat_name in PRE_SEEDED_EXPENSE_CATEGORIES:
            if cat_name not in existing_cats:
                session.add(ExpenseCategory(name=cat_name))

        for existing_pl in session.query(Place).all():
            if not getattr(existing_pl, "has_wc", False) and not getattr(existing_pl, "has_coffee", False):
                inferred_wc, inferred_coffee = infer_wc_and_coffee(
                    existing_pl.name, "", existing_pl.layer_category
                )
                if inferred_wc or inferred_coffee:
                    existing_pl.has_wc = inferred_wc
                    existing_pl.has_coffee = inferred_coffee

        if safe_slug == DEFAULT_TRIP_SLUG:
            garbage_names = {
                "Точка на карте (48.575, 17.888)",
                "Точка на карте (48.584, 17.878)",
                "Точка на карте (48.394, 17.759)",
                "macafe",
                "1753",
            }
            garbage_places = (
                session.query(Place)
                .filter(Place.name.in_(garbage_names))
                .all()
            )
            if garbage_places:
                places_dir = get_trip_dir(safe_slug, create_if_missing=False) / "places"
                for gp in garbage_places:
                    md_file = places_dir / f"{gp.slug}.md"
                    if md_file.exists():
                        md_file.unlink(missing_ok=True)
                    session.delete(gp)

        session.commit()


def create_session_for_trip(trip_slug: str) -> Session:
    """Создает и возвращает новую сессию SQLAlchemy для заданной поездки."""
    engine = get_engine_for_trip(trip_slug)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return session_factory()


def get_db(trip_slug: str) -> Generator[Session, None, None]:
    """FastAPI-зависимость (Dependency), предоставляющая сессию БД для `trip_slug` из URL."""
    db = create_session_for_trip(trip_slug)
    try:
        yield db
    finally:
        db.close()


def get_global_engine() -> Engine:
    """Возвращает или создает SQLAlchemy Engine для глобальной базы данных пользователей (`users.db`).

    Returns:
        Engine: Настроенный экземпляр SQLAlchemy Engine в режиме WAL.
    """
    db_path = (get_data_root() / "users.db").resolve()
    cache_key = str(db_path)

    if cache_key not in _ENGINE_CACHE:
        engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
        )
        event.listen(engine, "connect", _configure_sqlite_pragma)
        Base.metadata.create_all(bind=engine)
        _ENGINE_CACHE[cache_key] = engine

    return _ENGINE_CACHE[cache_key]


def create_global_session() -> Session:
    """Создает и возвращает новую сессию SQLAlchemy для глобальной БД пользователей."""
    engine = get_global_engine()
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return session_factory()


def get_global_db() -> Generator[Session, None, None]:
    """FastAPI-зависимость (Dependency), предоставляющая сессию глобальной БД пользователей (`UserAccount`)."""
    db = create_global_session()
    try:
        yield db
    finally:
        db.close()


def log_audit(
    db: Session,
    user_name: str,
    action_type: str,
    description: str,
) -> AuditLog:
    """Записывает действие пользователя в таблицу `AuditLog` текущей поездки."""
    entry = AuditLog(
        user_name=user_name or "Марина",
        action_type=action_type,
        description=description,
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry
