"""Модуль динамического управления подключениями SQLite (`trip.db` и `users.db`).

Обеспечивает:
- Изолированный файл базы данных `data/trips/{trip_slug}/trip.db` (`TripBase`) для каждой поездки.
- Отдельную глобальную базу `data/trips/users.db` (`GlobalBase`) для пользователей, участников поездок и счетчиков квот.
- Включение режима конкурентного доступа `PRAGMA journal_mode=WAL` и `busy_timeout=5000`.
- Автоматическое создание резервных копий `.v1.bak` и идемпотентную миграцию схемы v1 -> v2 (`migrations_v2.py`).
- Предзаполнение базовых настроек (`TripSettings`), категорий расходов (`ExpenseCategory`) и слоев (`PlaceLayer`).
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
from app.migrations_v2 import (
    _backfill_places_categories_and_stories,
    _backfill_trip_days_from_settings,
    checkpoint_and_backup_if_needed,
    migrate_global_db,
    migrate_trip_db,
)
from app.models import (
    AuditLog,
    ExpenseCategory,
    GlobalBase,
    Place,
    TripBase,
    TripSettings,
)
from app.services.place_layers import seed_place_layers
from app.services.place_metadata import infer_wc_and_coffee

# Кэш движков SQLAlchemy по абсолютному пути к файлу .db
_ENGINE_CACHE: dict[str, Engine] = {}


def _configure_sqlite_pragma(dbapi_connection, _connection_record) -> None:
    """Устанавливает `journal_mode=WAL`, `busy_timeout=5000` и `foreign_keys=ON` при каждом подключении SQLite."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA busy_timeout=5000;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.close()


def _cleanup_invalid_route_leg_cache(engine: Engine) -> None:
    """Очищает устаревшие эвристические записи и прямые линии-фолбэки (`<= 2` точек) из кэша маршрутов OSRM."""
    with engine.begin() as conn:
        cache_rows = conn.execute(text("PRAGMA table_info(route_leg_cache);")).fetchall()
        if not cache_rows:
            return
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


def get_global_engine() -> Engine:
    """Возвращает или создает SQLAlchemy Engine для глобальной базы данных (`users.db`, `GlobalBase`).

    Перед первой миграцией v2 делает `PRAGMA wal_checkpoint(FULL)` и сохраняет бэкап `users.db.v1.bak`.

    Returns:
        Engine: Настроенный экземпляр SQLAlchemy Engine в режиме WAL.
    """
    db_path = (get_data_root() / "users.db").resolve()
    cache_key = str(db_path)

    if cache_key not in _ENGINE_CACHE:
        checkpoint_and_backup_if_needed(
            db_path=db_path,
            marker_table="user_accounts",
            marker_column="google_refresh_token_enc",
        )
        engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
        )
        event.listen(engine, "connect", _configure_sqlite_pragma)
        GlobalBase.metadata.create_all(bind=engine)
        migrate_global_db(engine)
        _ENGINE_CACHE[cache_key] = engine
        session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
        with session_factory() as cleanup_session:
            from app.services.auth_session import cleanup_and_merge_legacy_fake_accounts

            cleanup_and_merge_legacy_fake_accounts(cleanup_session)

    return _ENGINE_CACHE[cache_key]


def get_engine_for_trip(trip_slug: str) -> Engine:
    """Возвращает или создает SQLAlchemy Engine для указанной поездки (`trip.db`, `TripBase`) в режиме WAL.

    Перед первой миграцией существующего файла `trip.db` создает бэкап `trip.db.v1.bak`.

    Args:
        trip_slug (str): Уникальный строковый идентификатор поездки.

    Returns:
        Engine: Настроенный экземпляр SQLAlchemy Engine.
    """
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    db_path = (trip_dir / "trip.db").resolve()
    cache_key = str(db_path)

    if cache_key not in _ENGINE_CACHE:
        checkpoint_and_backup_if_needed(
            db_path=db_path,
            marker_table="trip_settings",
            marker_column="trip_mode",
        )
        engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False},
        )
        event.listen(engine, "connect", _configure_sqlite_pragma)
        TripBase.metadata.create_all(bind=engine)
        global_engine = get_global_engine()
        migrate_trip_db(engine, trip_dir=trip_dir, global_engine=global_engine)
        _cleanup_invalid_route_leg_cache(engine)
        _ENGINE_CACHE[cache_key] = engine
        _seed_initial_data(engine, sanitize_trip_slug(trip_slug))

    return _ENGINE_CACHE[cache_key]


def _seed_initial_data(engine: Engine, safe_slug: str) -> None:
    """Предзаполняет базу поездки начальными настройками, днями, слоями точек и категориями расходов.

    Args:
        engine (Engine): Движок SQLAlchemy для базы данных поездки.
        safe_slug (str): Очищенный идентификатор поездки.
    """
    trip_dir = get_trip_dir(safe_slug, create_if_missing=True)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    with session_factory() as session:
        settings = session.query(TripSettings).first()
        if not settings:
            is_legacy_default = safe_slug == DEFAULT_TRIP_SLUG
            default_name = (
                DEFAULT_TRIP_NAME
                if is_legacy_default
                else safe_slug.replace("-", " ").title()
            )
            settings = TripSettings(
                name=default_name,
                slug=safe_slug,
                trip_mode="roadtrip" if is_legacy_default else "city",
                map_provider="leaflet" if is_legacy_default else "google",
                timezone="Europe/Bratislava" if is_legacy_default else "UTC",
                base_currency=DEFAULT_BASE_CURRENCY,
                start_date=DEFAULT_START_DATE,
                end_date=DEFAULT_END_DATE,
                fx_rates_json=json.dumps(DEFAULT_FX_RATES, ensure_ascii=False),
            )
            session.add(settings)
            session.flush()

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
                places_dir = trip_dir / "places"
                for gp in garbage_places:
                    md_file = places_dir / f"{gp.slug}.md"
                    if md_file.exists():
                        md_file.unlink(missing_ok=True)
                    session.delete(gp)

        session.commit()

    # Убеждаемся, что после первичного сидинга TripSettings заполнены trip_days и категории
    with engine.begin() as conn:
        _backfill_trip_days_from_settings(conn)
        _backfill_places_categories_and_stories(conn, trip_dir)


def evict_trip_engine(trip_slug: str) -> None:
    """Закрывает и удаляет закэшированный SQLAlchemy Engine поездки перед удалением её папки на диске."""
    safe_slug = sanitize_trip_slug(trip_slug)
    db_path = (get_data_root() / safe_slug / "trip.db").resolve()
    cache_key = str(db_path)
    engine = _ENGINE_CACHE.pop(cache_key, None)
    if engine is not None:
        try:
            engine.dispose()
        except Exception:
            pass


def create_session_for_trip(trip_slug: str) -> Session:
    """Создает и возвращает новую сессию SQLAlchemy для заданной поездки (`trip.db`)."""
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


def create_global_session() -> Session:
    """Создает и возвращает новую сессию SQLAlchemy для глобальной БД пользователей (`users.db`)."""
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
