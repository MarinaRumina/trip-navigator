"""Тесты миграции схемы SQLite v1 -> v2, разделения GlobalBase/TripBase, Quota Guard и защиты locked_fields."""

from pathlib import Path
import sqlite3
import httpx
from httpx import ASGITransport
import pytest
from sqlalchemy import text

from app.database import (
    _ENGINE_CACHE,
    create_global_session,
    create_session_for_trip,
    get_engine_for_trip,
    get_global_engine,
)
from app.main import app
from app.migrations_v2 import migrate_global_db, migrate_trip_db
from app.models import (
    Booking,
    DayStop,
    Expense,
    Place,
    PlaceCategory,
    RouteLeg,
    Ticket,
    TripDay,
    TripMember,
    TripSettings,
    UserAccount,
)
from app.schemas_v2 import (
    PlaceLogistics,
    TimeIntervalWindow,
    merge_logistics_respecting_locks,
    resolve_combined_enrichment_policy,
)
from app.services.quota_guard import (
    QuotaExceededError,
    execute_with_quota_guard,
    get_daily_quota_snapshot,
)


@pytest.fixture(autouse=True)
def isolated_data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует директорию `DATA_DIR` во временной папке pytest для каждого теста."""
    _ENGINE_CACHE.clear()
    data_root = tmp_path / "trips"
    monkeypatch.setenv("DATA_DIR", str(data_root))
    yield data_root
    _ENGINE_CACHE.clear()


def _create_legacy_v1_databases(data_root: Path) -> tuple[Path, Path]:
    """Создает имитацию существующих баз v1 (`users.db` и `slovakia-2026/trip.db`) строго со старыми колонками."""
    data_root.mkdir(parents=True, exist_ok=True)
    users_db_path = data_root / "users.db"
    u_conn = sqlite3.connect(str(users_db_path))
    u_conn.execute("PRAGMA journal_mode=WAL;")
    u_conn.execute(
        """
        CREATE TABLE user_accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            google_sub VARCHAR UNIQUE NOT NULL,
            email VARCHAR UNIQUE NOT NULL,
            name VARCHAR NOT NULL,
            picture_url VARCHAR DEFAULT '',
            active_trip_slug VARCHAR DEFAULT 'slovakia-2026',
            preferred_lang VARCHAR NOT NULL DEFAULT 'ru',
            preferred_theme VARCHAR NOT NULL DEFAULT 'light',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        """
    )
    u_conn.execute(
        "INSERT INTO user_accounts (google_sub, email, name, active_trip_slug) "
        "VALUES ('sub-marina-1', 'marina@example.com', 'Марина Р.', 'slovakia-2026');"
    )
    u_conn.execute(
        "INSERT INTO user_accounts (google_sub, email, name, active_trip_slug) "
        "VALUES ('sub-dima-2', 'dima@example.com', 'Дима', 'slovakia-2026');"
    )
    u_conn.commit()
    u_conn.close()

    trip_dir = data_root / "slovakia-2026"
    (trip_dir / "places").mkdir(parents=True, exist_ok=True)
    (trip_dir / "uploads").mkdir(parents=True, exist_ok=True)
    (trip_dir / "places" / "d1_bojnice_castle.md").write_text(
        "# Бойницкий замок\n\nСказочный замок XII века.",
        encoding="utf-8",
    )

    trip_db_path = trip_dir / "trip.db"
    t_conn = sqlite3.connect(str(trip_db_path))
    t_conn.execute("PRAGMA journal_mode=WAL;")
    t_conn.executescript(
        """
        CREATE TABLE trip_settings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name VARCHAR NOT NULL,
            slug VARCHAR UNIQUE NOT NULL,
            base_currency VARCHAR NOT NULL,
            start_date VARCHAR NOT NULL,
            end_date VARCHAR NOT NULL,
            fx_rates_json TEXT NOT NULL
        );
        INSERT INTO trip_settings (name, slug, base_currency, start_date, end_date, fx_rates_json)
        VALUES ('Словакия 2026', 'slovakia-2026', 'EUR', '2026-10-24', '2026-10-31', '{"EUR": 1.0, "ILS": 4.0}');

        CREATE TABLE places (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug VARCHAR UNIQUE NOT NULL,
            kml_feature_id VARCHAR,
            name VARCHAR NOT NULL,
            lat FLOAT NOT NULL,
            lng FLOAT NOT NULL,
            day_number INTEGER DEFAULT 1,
            sort_order INTEGER NOT NULL DEFAULT 1,
            layer_category VARCHAR NOT NULL DEFAULT 'attraction',
            status VARCHAR NOT NULL DEFAULT 'visited',
            is_active_in_route BOOLEAN NOT NULL DEFAULT 1,
            is_unplanned BOOLEAN NOT NULL DEFAULT 0,
            skip_reason VARCHAR,
            postponed_from_day INTEGER,
            postponed_to_day INTEGER,
            open_time VARCHAR,
            close_time VARCHAR,
            requires_daylight BOOLEAN NOT NULL DEFAULT 1,
            planned_duration_min INTEGER NOT NULL DEFAULT 120,
            external_links_json TEXT NOT NULL DEFAULT '[]',
            arrived_at DATETIME,
            departed_at DATETIME,
            actual_duration_min INTEGER,
            rating FLOAT,
            user_review TEXT,
            photos_json TEXT NOT NULL DEFAULT '[]',
            force_keep_despite_conflict BOOLEAN NOT NULL DEFAULT 0,
            created_by VARCHAR NOT NULL DEFAULT 'Марина',
            updated_by VARCHAR NOT NULL DEFAULT 'Марина',
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO places (slug, name, lat, lng, day_number, sort_order, layer_category, status, user_review)
        VALUES ('d1_bojnice_castle', 'Бойницкий замок', 48.7799, 18.5775, 1, 1, 'attraction', 'visited', 'Потрясающий парк!');
        INSERT INTO places (slug, name, lat, lng, day_number, sort_order, layer_category, status)
        VALUES ('food_koliba', 'Колыба у замка', 48.7810, 18.5800, 1, 2, 'meal', 'planned');

        CREATE TABLE expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            place_id INTEGER,
            day_number INTEGER NOT NULL DEFAULT 1,
            title VARCHAR NOT NULL,
            category VARCHAR NOT NULL,
            amount_original FLOAT NOT NULL,
            currency_original VARCHAR NOT NULL DEFAULT 'EUR',
            amount_base FLOAT NOT NULL,
            exchange_rate_used FLOAT NOT NULL DEFAULT 1.0,
            created_by VARCHAR NOT NULL DEFAULT 'Марина',
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO expenses (place_id, day_number, title, category, amount_original, currency_original, amount_base, exchange_rate_used, created_by)
        VALUES (1, 1, 'Билеты в замок', 'Билеты', 32.0, 'EUR', 32.0, 1.0, 'Марина');

        CREATE TABLE device_locations (
            user_name VARCHAR PRIMARY KEY,
            lat FLOAT NOT NULL,
            lng FLOAT NOT NULL,
            accuracy_meters FLOAT NOT NULL DEFAULT 10.0,
            is_manual_override BOOLEAN NOT NULL DEFAULT 0,
            updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
        );
        INSERT INTO device_locations (user_name, lat, lng) VALUES ('Дима', 48.7801, 18.5779);
        """
    )
    t_conn.commit()
    t_conn.close()
    return users_db_path, trip_db_path


def test_v1_to_v2_migration_backup_preservation_and_idempotency(isolated_data_root: Path):
    """Проверяет миграцию копии БД v1 (`slovakia-2026`): создание `.v1.bak`, сохранность всех данных и идемпотентность."""
    users_db_path, trip_db_path = _create_legacy_v1_databases(isolated_data_root)

    # Первый запуск движков должен выполнить wal_checkpoint, создать .v1.bak и применить миграцию v2
    global_engine = get_global_engine()
    trip_engine = get_engine_for_trip("slovakia-2026")

    users_bak = users_db_path.with_name("users.db.v1.bak")
    trip_bak = trip_db_path.with_name("trip.db.v1.bak")
    assert users_bak.exists() and users_bak.stat().st_size > 0
    assert trip_bak.exists() and trip_bak.stat().st_size > 0
    assert (isolated_data_root / "slovakia-2026" / "tickets").is_dir()

    # Разделение GlobalBase и TripBase: в новой users.db нет поездочных таблиц вроде trip_days / route_legs
    with global_engine.connect() as g_conn:
        g_tables = {
            r[0]
            for r in g_conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table';")
            ).fetchall()
        }
        assert {"user_accounts", "trip_members", "google_api_usage"}.issubset(g_tables)
        assert "route_legs" not in g_tables

    # Проверяем маппинг исторических участников PARTICIPANTS в trip_members
    with create_global_session() as g_db:
        members = (
            g_db.query(TripMember)
            .filter(TripMember.trip_slug == "slovakia-2026")
            .order_by(TripMember.user_id.asc())
            .all()
        )
        assert len(members) == 2
        assert members[0].display_name_alias == "Марина"
        assert members[0].role == "owner"
        assert members[1].display_name_alias == "Дима"
        assert members[1].role == "editor"

        marina_acc = g_db.query(UserAccount).filter(UserAccount.email == "marina@example.com").one()
        assert marina_acc.is_approved is True

    # Проверяем обратную совместимость slovakia-2026 (trip_mode = 'roadtrip', map_provider = 'leaflet')
    with create_session_for_trip("slovakia-2026") as t_db:
        settings = t_db.query(TripSettings).one()
        assert settings.trip_mode == "roadtrip"
        assert settings.map_provider == "leaflet"

        # Авто-бэкфилл 8 дней (24.10.2026 — 31.10.2026)
        days = t_db.query(TripDay).order_by(TripDay.day_number.asc()).all()
        assert len(days) == 8
        assert days[0].trip_date == "2026-10-24"
        assert days[-1].trip_date == "2026-10-31"

        # Проверка сохранности мест, копирования .md в ai_story и маппинга place_categories
        castle = t_db.query(Place).filter(Place.slug == "d1_bojnice_castle").one()
        assert castle.user_review == "Потрясающий парк!"
        assert castle.visit_status == "visited"
        assert castle.ai_story is not None and "Сказочный замок XII века" in castle.ai_story
        assert castle.locked_fields_json == "[]"

        cats = {
            (c.place_id, c.category, c.is_primary)
            for c in t_db.query(PlaceCategory).all()
        }
        assert (castle.id, "sight", True) in cats
        koliba = t_db.query(Place).filter(Place.slug == "food_koliba").one()
        assert (koliba.id, "food_meal", True) in cats

        # Проверка бэкфилла paid_by_user_id в расходах по имени "Марина"
        exp = t_db.query(Expense).one()
        assert exp.amount_base == 32.0
        assert exp.paid_by_user_id == members[0].user_id

    # Идемпотентность: изменяем ai_story в БД и повторно вызываем мигратор — ручные/новые данные и .bak не портятся
    bak_mtime = trip_bak.stat().st_mtime_ns
    with create_session_for_trip("slovakia-2026") as t_db:
        castle = t_db.query(Place).filter(Place.slug == "d1_bojnice_castle").one()
        castle.ai_story = "Обновленный рассказ v2"
        castle.user_notes = "Личная заметка пользователя (неприкосновенна)"
        t_db.commit()

    migrate_global_db(global_engine)
    migrate_trip_db(
        trip_engine,
        trip_dir=isolated_data_root / "slovakia-2026",
        global_engine=global_engine,
    )

    assert trip_bak.stat().st_mtime_ns == bak_mtime
    with create_session_for_trip("slovakia-2026") as t_db:
        castle = t_db.query(Place).filter(Place.slug == "d1_bojnice_castle").one()
        assert castle.ai_story == "Обновленный рассказ v2"
        assert castle.user_notes == "Личная заметка пользователя (неприкосновенна)"
        assert t_db.query(TripDay).count() == 8


@pytest.mark.asyncio
async def test_new_city_trip_defaults_and_relational_v2_graph():
    """Проверяет, что новые поездки v2 создаются с `trip_mode='city'`, `map_provider='google'` и полным графом таблиц."""
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/api/trips",
            json={
                "name": "Неаполь 2027",
                "slug": "naples-2027",
                "base_city_name": "Napoli",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2027-04-10",
                "end_date": "2027-04-13",
            },
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["trip_mode"] == "city"
        assert body["map_provider"] == "google"
        assert body["timezone"] == "Europe/Rome"
        assert body["base_city_name"] == "Napoli"

    # Проверяем работу связок Booking -> TripDay -> DayStop -> RouteLeg -> Ticket в trip.db
    with create_session_for_trip("naples-2027") as db:
        days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
        assert len(days) == 4

        hotel = Booking(
            booking_type="accommodation",
            status="confirmed",
            source="gmail",
            title="Atelier Inès Napoli",
            lat=40.8565,
            lng=14.2543,
            start_datetime="2027-04-10T15:00",
            end_datetime="2027-04-13T10:00",
        )
        museum = Place(
            slug="museo_archeologico",
            name="Национальный археологический музей",
            lat=40.8534,
            lng=14.2505,
            environment="indoor",
            user_notes="Не пропустить мозаику Александра",
        )
        db.add_all([hotel, museum])
        db.flush()

        db.add_all(
            [
                PlaceCategory(place_id=museum.id, category="sight", is_primary=True),
                PlaceCategory(place_id=museum.id, category="entertainment", is_primary=False),
            ]
        )

        stop_a = DayStop(
            day_id=days[0].id,
            booking_id=hotel.id,
            order_index=0,
            stop_role="anchor_start",
            planned_duration_min=0,
        )
        stop_b = DayStop(
            day_id=days[0].id,
            place_id=museum.id,
            order_index=1,
            stop_role="visit",
            planned_duration_min=120,
        )
        db.add_all([stop_a, stop_b])
        db.flush()

        leg = RouteLeg(
            day_id=days[0].id,
            from_stop_id=stop_a.id,
            to_stop_id=stop_b.id,
            transport_mode="walk",
            duration_min=11,
            distance_m=750,
            elevation_gain_m=18,
        )
        ticket = Ticket(
            place_id=museum.id,
            status="purchased",
            slot_date="2027-04-10",
            slot_time="10:30",
            cost_amount=22.0,
            qr_payload="MANN-2027-QR-998877",
        )
        db.add_all([leg, ticket])
        db.commit()

        assert db.query(RouteLeg).count() == 1
        assert db.query(Ticket).one().qr_payload == "MANN-2027-QR-998877"


@pytest.mark.asyncio
async def test_quota_guard_cache_hit_and_hard_cap_429(monkeypatch: pytest.MonkeyPatch):
    """Проверяет, что Quota Guard отдает кэш без списания лимита и жестко блокирует Google API (HTTP 429) при исчерпании квоты."""
    monkeypatch.setenv("GOOGLE_PLACES_DAILY_LIMIT", "2")
    external_calls: list[str] = []

    async def fake_google_places_call(place_key: str) -> dict[str, str]:
        external_calls.append(place_key)
        return {"place_id": place_key, "status": "OK"}

    with create_session_for_trip("quota-test-trip") as trip_db:
        # Вызов 1: промах кэша -> инкремент счетчика (1/2)
        res1, cached1 = await execute_with_quota_guard(
            trip_db=trip_db,
            api_name="places",
            cache_key="places:ChIJ_1",
            fetcher=lambda: fake_google_places_call("ChIJ_1"),
            usage_date="2027-04-10",
        )
        assert cached1 is False
        assert res1["place_id"] == "ChIJ_1"
        assert len(external_calls) == 1

        # Повторный запрос того же ключа: попадание в google_api_cache -> счетчик НЕ растет (остается 1/2)
        res1_again, cached1_again = await execute_with_quota_guard(
            trip_db=trip_db,
            api_name="places",
            cache_key="places:ChIJ_1",
            fetcher=lambda: fake_google_places_call("ChIJ_1"),
            usage_date="2027-04-10",
        )
        assert cached1_again is True
        assert res1_again == res1
        assert len(external_calls) == 1

        # Вызов 2 (новый ключ): промах кэша -> инкремент счетчика (2/2 — лимит исчерпан)
        _, cached2 = await execute_with_quota_guard(
            trip_db=trip_db,
            api_name="places",
            cache_key="places:ChIJ_2",
            fetcher=lambda: fake_google_places_call("ChIJ_2"),
            usage_date="2027-04-10",
        )
        assert cached2 is False
        assert len(external_calls) == 2

        snapshot = get_daily_quota_snapshot(usage_date="2027-04-10")
        assert snapshot["places"] == {"used": 2, "limit": 2, "remaining": 0}

        # Вызов 3 (новый ключ сверх лимита): выбрасывает QuotaExceededError (429), fetcher НЕ вызывается!
        with pytest.raises(QuotaExceededError) as exc_info:
            await execute_with_quota_guard(
                trip_db=trip_db,
                api_name="places",
                cache_key="places:ChIJ_3",
                fetcher=lambda: fake_google_places_call("ChIJ_3"),
                usage_date="2027-04-10",
            )
        assert exc_info.value.status_code == 429
        assert len(external_calls) == 2  # Сервер Google не был вызван

        # При этом уже закэшированный ключ ChIJ_1 продолжает отдаваться даже при исчерпанной дневной квоте!
        still_cached, from_cache = await execute_with_quota_guard(
            trip_db=trip_db,
            api_name="places",
            cache_key="places:ChIJ_1",
            fetcher=lambda: fake_google_places_call("ChIJ_1"),
            usage_date="2027-04-10",
        )
        assert from_cache is True
        assert still_cached["place_id"] == "ChIJ_1"
        assert len(external_calls) == 2


def test_locked_fields_protection_and_multicategory_enrichment_matrix():
    """Проверяет защиту ручных правок в `merge_logistics_respecting_locks` и приоритеты мультикатегорий."""
    initial = PlaceLogistics(
        weekly_hours={
            "mon": [
                TimeIntervalWindow(open_time="09:00", close_time="13:30"),
                TimeIntervalWindow(open_time="16:00", close_time="20:00"),
            ]
        },
        last_entry_offset_min=30,
        adult_ticket_price="15 €",
    )

    # 1. Пользователь вручную меняет last_entry_offset_min на 60 мин -> поле попадает в locked_fields
    after_manual, locks = merge_logistics_respecting_locks(
        existing_logistics=initial,
        incoming_logistics={"last_entry_offset_min": 60},
        locked_fields=[],
        manual_edit=True,
    )
    assert after_manual.last_entry_offset_min == 60
    assert locks == ["last_entry_offset_min"]

    # 2. ИИ-агент присылает обновление (пытается вернуть last_entry_offset_min=20 и обновить цену до 18 €)
    after_ai, locks_after_ai = merge_logistics_respecting_locks(
        existing_logistics=after_manual,
        incoming_logistics={
            "last_entry_offset_min": 20,
            "adult_ticket_price": "18 €",
            "closed_weekdays": ["tue"],
        },
        locked_fields=locks,
        manual_edit=False,
    )
    # Заблокированное поле сохранило пользовательское значение 60, незаблокированные — обновились
    assert after_ai.last_entry_offset_min == 60
    assert after_ai.adult_ticket_price == "18 €"
    assert after_ai.closed_weekdays == ["tue"]
    assert len(after_ai.weekly_hours["mon"]) == 2
    assert locks_after_ai == ["last_entry_offset_min"]

    # 3. Проверка матрицы мультикатегорий: старинное кафе ["food_snack", "sight"] наследует высокий приоритет sight
    snack_only = resolve_combined_enrichment_policy(["food_snack"], in_day_plan=True)
    assert snack_only["logistics_agent"] is False
    assert snack_only["ai_story"] is False

    historic_cafe = resolve_combined_enrichment_policy(["food_snack", "sight"], in_day_plan=True)
    assert historic_cafe["google_places"] is True
    assert historic_cafe["logistics_agent"] is True
    assert historic_cafe["ai_tips"] is True
    assert historic_cafe["ai_story"] is True
