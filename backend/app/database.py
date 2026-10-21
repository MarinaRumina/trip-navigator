"""Модуль динамического управления подключениями SQLite (`trip.db`) для каждой поездки.

Обеспечивает:
- Изолированный файл базы данных `data/trips/{trip_slug}/trip.db` для каждой поездки.
- Включение режима конкурентного доступа `PRAGMA journal_mode=WAL`.
- Автоматическую инициализацию схемы таблиц и предзаполнение базовых настроек
  (`TripSettings`) и категорий расходов (`ExpenseCategory`).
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
    get_trip_dir,
    sanitize_trip_slug,
)
from app.models import AuditLog, Base, ExpenseCategory, Place, TripSettings


# Кэш движков SQLAlchemy по абсолютному пути к файлу trip.db
_ENGINE_CACHE: dict[str, Engine] = {}


def _configure_sqlite_pragma(dbapi_connection, _connection_record) -> None:
    """Устанавливает PRAGMA journal_mode=WAL и foreign_keys=ON при каждом подключении SQLite.

    Args:
        dbapi_connection: Низкоуровневое соединение sqlite3.
        _connection_record: Запись пула соединений SQLAlchemy.
    """
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.close()


def _ensure_schema_migrations(engine: Engine) -> None:
    """Гарантирует наличие новых колонок (например, `model_used` в `chat_messages`) в существующих БД."""
    with engine.begin() as conn:
        rows = conn.execute(text("PRAGMA table_info(chat_messages);")).fetchall()
        col_names = {str(r[1]) for r in rows}
        if rows and "model_used" not in col_names:
            conn.execute(text("ALTER TABLE chat_messages ADD COLUMN model_used VARCHAR;"))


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
    """Предзаполняет базу поездки начальными настройками и категориями расходов.

    Выполняется идемпотентно при первом открытии базы данных поездки.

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

        existing_cats = {c.name for c in session.query(ExpenseCategory).all()}
        for cat_name in PRE_SEEDED_EXPENSE_CATEGORIES:
            if cat_name not in existing_cats:
                session.add(ExpenseCategory(name=cat_name))

        if safe_slug == DEFAULT_TRIP_SLUG:
            garbage_names = {
                "Точка на карте (48.575, 17.888)",
                "Точка на карте (48.584, 17.878)",
                "Точка на карте (48.394, 17.759)",
                "macafe",
            }
            garbage_places = (
                session.query(Place)
                .filter(Place.is_unplanned.is_(True), Place.name.in_(garbage_names))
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
    """Создает и возвращает новую сессию SQLAlchemy для заданной поездки.

    Args:
        trip_slug (str): Идентификатор поездки.

    Returns:
        Session: Открытая сессия базы данных.
    """
    engine = get_engine_for_trip(trip_slug)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    return session_factory()


def get_db(trip_slug: str) -> Generator[Session, None, None]:
    """FastAPI-зависимость (Dependency), предоставляющая сессию БД для `trip_slug` из URL.

    Args:
        trip_slug (str): Параметр пути из URL эндпоинта.

    Yields:
        Session: Сессия SQLAlchemy для работы с `trip.db`.
    """
    db = create_session_for_trip(trip_slug)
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
    """Записывает действие пользователя в таблицу `AuditLog` текущей поездки.

    Args:
        db (Session): Активная сессия базы данных.
        user_name (str): Имя участника («Марина», «Дима», «Вика», «Светлана»).
        action_type (str): Короткий код действия (например, `place_create`, `check_in`).
        description (str): Подробное описание изменения.

    Returns:
        AuditLog: Созданная запись журнала аудита.
    """
    entry = AuditLog(
        user_name=user_name or "Марина",
        action_type=action_type,
        description=description,
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)
    return entry
