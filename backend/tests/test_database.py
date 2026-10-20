"""Модульные тесты для конфигурации, динамического подключения SQLite WAL и моделей БД."""

import json
from pathlib import Path
import pytest
from sqlalchemy import text

from app.config import (
    PRE_SEEDED_EXPENSE_CATEGORIES,
    get_trip_dir,
    sanitize_trip_slug,
)
from app.database import (
    _ENGINE_CACHE,
    create_session_for_trip,
    get_engine_for_trip,
    log_audit,
)
from app.models import ExpenseCategory, Place, TripSettings


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Фикстура, изолирующая хранилище поездок во временную папку tmp_path для каждого теста.

    Args:
        tmp_path (Path): Временная директория pytest.
        monkeypatch (pytest.MonkeyPatch): Инструмент подмены переменных окружения.
    """
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    yield tmp_path / "trips"
    _ENGINE_CACHE.clear()


def test_sanitize_trip_slug():
    """Проверяет очистку идентификатора поездки от опасных символов и Path Traversal."""
    assert sanitize_trip_slug("Slovakia-2026") == "slovakia-2026"
    assert sanitize_trip_slug("../etc/passwd") == "etcpasswd"
    with pytest.raises(ValueError):
        sanitize_trip_slug("   ")


def test_get_trip_dir_creates_subfolders(isolated_data_dir: Path):
    """Проверяет автоматическое создание структуры папок `places/` и `uploads/` для поездки."""
    trip_dir = get_trip_dir("slovakia-2026")
    assert trip_dir.exists()
    assert (trip_dir / "places").is_dir()
    assert (trip_dir / "uploads").is_dir()


def test_sqlite_wal_mode_and_initial_seed():
    """Проверяет включение режима WAL в SQLite и авто-заполнение настроек и категорий."""
    engine = get_engine_for_trip("slovakia-2026")
    with engine.connect() as conn:
        mode = conn.execute(text("PRAGMA journal_mode;")).scalar()
        assert mode.lower() == "wal"

    with create_session_for_trip("slovakia-2026") as db:
        settings = db.query(TripSettings).first()
        assert settings is not None
        assert settings.name == "Словакия 2026"
        assert settings.base_currency == "EUR"
        rates = json.loads(settings.fx_rates_json)
        assert rates["EUR"] == 1.0
        assert "ILS" in rates

        categories = [c.name for c in db.query(ExpenseCategory).all()]
        for expected_cat in PRE_SEEDED_EXPENSE_CATEGORIES:
            assert expected_cat in categories


def test_place_crud_and_audit_log():
    """Проверяет создание точки маршрута Place и запись события в AuditLog."""
    with create_session_for_trip("slovakia-2026") as db:
        place = Place(
            slug="spissky_hrad",
            name="Спишский Град",
            lat=49.0004,
            lng=20.7686,
            day_number=2,
            sort_order=1,
            layer_category="main",
            created_by="Марина",
            updated_by="Марина",
        )
        db.add(place)
        db.commit()
        db.refresh(place)
        assert place.id is not None
        assert place.status == "planned"

        audit = log_audit(db, "Марина", "place_create", "Добавлен Спишский Град")
        assert audit.id is not None
        assert audit.user_name == "Марина"
