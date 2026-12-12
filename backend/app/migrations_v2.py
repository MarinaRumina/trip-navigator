"""Идемпотентный мигратор схемы SQLite с версии v1 (Roadtrip) на v2.0 (City & Hybrid Edition).

Обеспечивает:
1. Безопасное создание резервной копии `.bak` после `PRAGMA wal_checkpoint(FULL)` при первом
   применении миграции v2 к существующему файлу базы данных (`users.db` или `trip.db`).
2. Миграцию глобальной БД `users.db` (`GlobalBase`):
   - расширение `user_accounts` колонками `google_refresh_token_enc` и `is_approved`;
   - создание таблиц `trip_members` и `google_api_usage`;
   - маппинг исторических участников `PARTICIPANTS` (`Марина`, `Дима`, `Вика`, `Светлана`)
     на аккаунты пользователей и поездку `slovakia-2026`.
3. Неразрушающую миграцию поездочной БД `trip.db` (`TripBase`):
   - расширение `trip_settings` с `DEFAULT 'roadtrip'` и `DEFAULT 'leaflet'` для существующих поездок;
   - расширение `places` изолированными полями v2 (`user_notes`, `logistics_json`,
     `locked_fields_json`, `ai_practical_tips`, `ai_story`) и однократное копирование
     контента `places/{slug}.md` в `ai_story`;
   - заполнение `place_categories` на основе `places.layer_category`;
   - авто-бэкфилл календаря дней `trip_days` по `start_date..end_date`;
   - расширение `expenses`, `device_locations` и `gps_pings` полями привязки к `user_id`.
"""

from datetime import date, timedelta
from pathlib import Path
import shutil
import sqlite3
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from app.config import DEFAULT_TRIP_SLUG, PARTICIPANTS
from app.models_v2 import GlobalBase, TripBase

# Маппинг существующих слоев v1 (`layer_category`) в справочник мультикатегорий v2 (`PlaceCategory`)
LEGACY_LAYER_TO_V2_CATEGORY: dict[str, str] = {
    "attraction": "sight",
    "main": "sight",
    "optional": "sight",
    "viewpoint": "viewpoint",
    "entertainment": "entertainment",
    "meal": "food_meal",
    "food": "food_meal",
    "snack": "food_snack",
    "shopping": "shopping",
    "parking": "transport",
    "logistics": "transport",
    "hotel": "accommodation",
    "waypoint": "road_pass",
}


def map_legacy_layer_to_v2_category(layer_category: str | None) -> str:
    """Преобразует строковый код слоя v1 (`layer_category`) в код категории ТЗ v2.0.

    Args:
        layer_category (str | None): Исходная категория точки из v1 (`attraction`, `meal`, `snack` и др.).

    Returns:
        str: Валидный код категории v2 (`sight`, `food_meal`, `food_snack`, `viewpoint` и др.).
    """
    raw = (layer_category or "attraction").strip().lower()
    return LEGACY_LAYER_TO_V2_CATEGORY.get(raw, "sight")


def _table_columns(conn: Connection, table_name: str) -> set[str]:
    """Возвращает множество имен колонок указанной таблицы в SQLite (или пустое множество, если таблицы нет)."""
    rows = conn.execute(text(f"PRAGMA table_info({table_name});")).fetchall()
    return {str(row[1]) for row in rows}


def checkpoint_and_backup_if_needed(db_path: Path, marker_table: str, marker_column: str) -> bool:
    """Выполняет `PRAGMA wal_checkpoint(FULL)` и создает резервную копию `<name>.db.v1.bak` перед первой миграцией v2.

    Бэкап создается только если файл БД уже существует на диске, не пуст, содержит `marker_table`,
    но в этой таблице еще отсутствует колонка `marker_column` (признак схемы v1 до миграции),
    и файл `.v1.bak` еще не был создан ранее.

    Args:
        db_path (Path): Абсолютный путь к файлу `.db`.
        marker_table (str): Имя существующей таблицы v1 (`user_accounts` или `trip_settings`).
        marker_column (str): Имя новой колонки v2 (`google_refresh_token_enc` или `trip_mode`).

    Returns:
        bool: `True`, если резервная копия была создана в рамках этого вызова, иначе `False`.
    """
    if not db_path.exists() or db_path.stat().st_size == 0:
        return False

    backup_path = db_path.with_name(f"{db_path.name}.v1.bak")
    if backup_path.exists():
        return False

    raw_conn = sqlite3.connect(str(db_path))
    try:
        cur = raw_conn.cursor()
        cols = [str(r[1]) for r in cur.execute(f"PRAGMA table_info({marker_table});").fetchall()]
        if not cols or marker_column in cols:
            return False
        cur.execute("PRAGMA wal_checkpoint(FULL);")
        raw_conn.commit()
    finally:
        raw_conn.close()

    shutil.copy2(db_path, backup_path)
    return True


def migrate_global_db(engine: Engine) -> None:
    """Идемпотентно мигрирует глобальную базу пользователей `users.db` (`GlobalBase`) до схемы v2.0.

    - Добавляет `google_refresh_token_enc` и `is_approved` в `user_accounts`.
    - Создает таблицы `trip_members` и `google_api_usage`.
    - Автоматически связывает существующие аккаунты пользователей (и имена из `PARTICIPANTS`)
      с поездкой `slovakia-2026` через `trip_members.display_name_alias`.

    Args:
        engine (Engine): Настроенный SQLAlchemy Engine для `users.db`.
    """
    GlobalBase.metadata.create_all(bind=engine)

    with engine.begin() as conn:
        user_cols = _table_columns(conn, "user_accounts")
        if user_cols:
            if "google_refresh_token_enc" not in user_cols:
                conn.execute(text("ALTER TABLE user_accounts ADD COLUMN google_refresh_token_enc TEXT;"))
            if "is_approved" not in user_cols:
                conn.execute(
                    text("ALTER TABLE user_accounts ADD COLUMN is_approved BOOLEAN NOT NULL DEFAULT 1;")
                )

        # Авто-привязка уже зарегистрированных пользователей к их активной поездке и историческим именам PARTICIPANTS
        users = conn.execute(
            text("SELECT id, name, email, active_trip_slug FROM user_accounts ORDER BY id ASC;")
        ).fetchall()
        for idx, u_row in enumerate(users):
            uid = int(u_row[0])
            uname = str(u_row[1] or "").strip()
            uemail = str(u_row[2] or "").strip().lower()
            target_slug = str(u_row[3] or DEFAULT_TRIP_SLUG).strip() or DEFAULT_TRIP_SLUG

            alias: str | None = None
            for part_name in PARTICIPANTS:
                if part_name.lower() in uname.lower():
                    alias = part_name
                    break
            if alias is None and "marina" in uemail:
                alias = "Марина"
            elif alias is None and idx == 0 and len(users) == 1:
                alias = PARTICIPANTS[0]

            role = "owner" if idx == 0 or alias == "Марина" else "editor"
            conn.execute(
                text(
                    "INSERT OR IGNORE INTO trip_members "
                    "(trip_slug, user_id, role, display_name_alias, joined_at) "
                    "VALUES (:slug, :uid, :role, :alias, CURRENT_TIMESTAMP);"
                ),
                {"slug": target_slug, "uid": uid, "role": role, "alias": alias},
            )
            if target_slug != DEFAULT_TRIP_SLUG:
                conn.execute(
                    text(
                        "INSERT OR IGNORE INTO trip_members "
                        "(trip_slug, user_id, role, display_name_alias, joined_at) "
                        "VALUES (:slug, :uid, :role, :alias, CURRENT_TIMESTAMP);"
                    ),
                    {"slug": DEFAULT_TRIP_SLUG, "uid": uid, "role": role, "alias": alias},
                )


def resolve_participant_alias_map(global_engine: Engine, trip_slug: str) -> dict[str, int]:
    """Возвращает словарь `{историческое_имя_участника: user_id}` для указанной поездки из `trip_members`.

    Позволяет сопоставить строковые поля `created_by` / `user_name` (`Марина`, `Дима`, `Вика`, `Светлана`)
    с реальными `user_id` из глобальной таблицы `user_accounts`.

    Args:
        global_engine (Engine): Движок глобальной БД `users.db`.
        trip_slug (str): Строковый идентификатор поездки.

    Returns:
        dict[str, int]: Маппинг имени участника на целочисленный `user_id`.
    """
    mapping: dict[str, int] = {}
    with global_engine.connect() as conn:
        if not _table_columns(conn, "trip_members"):
            return mapping
        rows = conn.execute(
            text(
                "SELECT tm.user_id, tm.display_name_alias, ua.name "
                "FROM trip_members tm "
                "JOIN user_accounts ua ON ua.id = tm.user_id "
                "WHERE tm.trip_slug = :slug;"
            ),
            {"slug": trip_slug},
        ).fetchall()
        for uid, alias, uname in rows:
            if alias:
                mapping[str(alias)] = int(uid)
            if uname:
                mapping[str(uname)] = int(uid)
    return mapping


def _backfill_trip_days_from_settings(conn: Connection) -> None:
    """Автоматически заполняет таблицу `trip_days` календарными днями `start_date..end_date`, если она пуста."""
    settings_row = conn.execute(
        text("SELECT start_date, end_date, trip_mode FROM trip_settings LIMIT 1;")
    ).fetchone()
    if not settings_row:
        return

    existing_count = conn.execute(text("SELECT COUNT(*) FROM trip_days;")).scalar() or 0
    if int(existing_count) > 0:
        return

    start_str, end_str, trip_mode = settings_row[0], settings_row[1], settings_row[2]
    try:
        start_dt = date.fromisoformat(str(start_str))
        end_dt = date.fromisoformat(str(end_str))
    except ValueError:
        return

    if end_dt < start_dt:
        end_dt = start_dt

    total_days = min((end_dt - start_dt).days + 1, 60)
    default_start_time = "09:00" if str(trip_mode) == "roadtrip" else None
    for offset in range(total_days):
        day_num = offset + 1
        cur_date = (start_dt + timedelta(days=offset)).isoformat()
        conn.execute(
            text(
                "INSERT OR IGNORE INTO trip_days "
                "(day_number, trip_date, title, day_start_time, schedule_warnings_json, suppress_start_anchor, suppress_end_anchor, suppress_car_rental_anchor, suppress_arrival_checkin_anchor) "
                "VALUES (:dnum, :tdate, :title, :stime, '[]', 0, 0, 0, 0);"
            ),
            {
                "dnum": day_num,
                "tdate": cur_date,
                "title": f"День {day_num}",
                "stime": default_start_time,
            },
        )


def _relax_not_null_on_flexible_timeline_columns(conn: Connection) -> None:
    """Идемпотентно снимает ограничение `NOT NULL` со столбцов `trip_days.day_start_time` и `day_stops.planned_duration_min` в существующих SQLite БД."""
    td_info = conn.execute(text("PRAGMA table_info(trip_days);")).fetchall()
    # В PRAGMA table_info индекс 3 — это флаг notnull (1 == NOT NULL)
    if any(str(r[1]) == "day_start_time" and int(r[3] or 0) == 1 for r in td_info):
        has_sched_col = any(str(r[1]) == "schedule_warnings_json" for r in td_info)
        has_sup_start = any(str(r[1]) == "suppress_start_anchor" for r in td_info)
        has_sup_end = any(str(r[1]) == "suppress_end_anchor" for r in td_info)
        has_sup_car = any(str(r[1]) == "suppress_car_rental_anchor" for r in td_info)
        has_sup_checkin = any(str(r[1]) == "suppress_arrival_checkin_anchor" for r in td_info)
        sched_select_expr = "COALESCE(schedule_warnings_json, '[]')" if has_sched_col else "'[]'"
        sup_start_expr = "COALESCE(suppress_start_anchor, 0)" if has_sup_start else "0"
        sup_end_expr = "COALESCE(suppress_end_anchor, 0)" if has_sup_end else "0"
        sup_car_expr = "COALESCE(suppress_car_rental_anchor, 0)" if has_sup_car else "0"
        sup_checkin_expr = "COALESCE(suppress_arrival_checkin_anchor, 0)" if has_sup_checkin else "0"
        conn.execute(text("PRAGMA foreign_keys=OFF;"))
        conn.execute(
            text(
                "CREATE TABLE trip_days_v7_tmp ("
                "id INTEGER NOT NULL PRIMARY KEY, "
                "day_number INTEGER NOT NULL, "
                "trip_date VARCHAR NOT NULL, "
                "title VARCHAR, "
                "day_start_time VARCHAR, "
                "start_booking_id INTEGER REFERENCES bookings(id) ON DELETE SET NULL, "
                "end_booking_id INTEGER REFERENCES bookings(id) ON DELETE SET NULL, "
                "weather_cache_json TEXT, "
                "weather_updated_at DATETIME, "
                "schedule_warnings_json TEXT NOT NULL DEFAULT '[]', "
                "suppress_start_anchor BOOLEAN NOT NULL DEFAULT 0, "
                "suppress_end_anchor BOOLEAN NOT NULL DEFAULT 0, "
                "suppress_car_rental_anchor BOOLEAN NOT NULL DEFAULT 0, "
                "suppress_arrival_checkin_anchor BOOLEAN NOT NULL DEFAULT 0, "
                "CONSTRAINT uq_trip_days_day_number UNIQUE (day_number), "
                "CONSTRAINT uq_trip_days_trip_date UNIQUE (trip_date)"
                ");"
            )
        )
        conn.execute(
            text(
                "INSERT INTO trip_days_v7_tmp "
                "(id, day_number, trip_date, title, day_start_time, start_booking_id, end_booking_id, weather_cache_json, weather_updated_at, schedule_warnings_json, suppress_start_anchor, suppress_end_anchor, suppress_car_rental_anchor, suppress_arrival_checkin_anchor) "
                f"SELECT id, day_number, trip_date, title, day_start_time, start_booking_id, end_booking_id, weather_cache_json, weather_updated_at, {sched_select_expr}, {sup_start_expr}, {sup_end_expr}, {sup_car_expr}, {sup_checkin_expr} "
                "FROM trip_days;"
            )
        )
        conn.execute(text("DROP TABLE trip_days;"))
        conn.execute(text("ALTER TABLE trip_days_v7_tmp RENAME TO trip_days;"))
        conn.execute(text("PRAGMA foreign_keys=ON;"))

    ds_info = conn.execute(text("PRAGMA table_info(day_stops);")).fetchall()
    if any(str(r[1]) == "planned_duration_min" and int(r[3] or 0) == 1 for r in ds_info):
        conn.execute(text("PRAGMA foreign_keys=OFF;"))
        conn.execute(
            text(
                "CREATE TABLE day_stops_v7_tmp ("
                "id INTEGER NOT NULL PRIMARY KEY, "
                "day_id INTEGER NOT NULL REFERENCES trip_days(id) ON DELETE CASCADE, "
                "place_id INTEGER REFERENCES places(id) ON DELETE CASCADE, "
                "booking_id INTEGER REFERENCES bookings(id) ON DELETE CASCADE, "
                "order_index INTEGER NOT NULL DEFAULT 0, "
                "stop_role VARCHAR NOT NULL DEFAULT 'visit', "
                "planned_duration_min INTEGER, "
                "fixed_time_slot VARCHAR, "
                "calculated_eta VARCHAR, "
                "calculated_etd VARCHAR, "
                "local_weather_json TEXT, "
                "validation_warnings_json TEXT NOT NULL DEFAULT '[]'"
                ");"
            )
        )
        conn.execute(
            text(
                "INSERT INTO day_stops_v7_tmp "
                "(id, day_id, place_id, booking_id, order_index, stop_role, planned_duration_min, fixed_time_slot, calculated_eta, calculated_etd, local_weather_json, validation_warnings_json) "
                "SELECT id, day_id, place_id, booking_id, order_index, stop_role, planned_duration_min, fixed_time_slot, calculated_eta, calculated_etd, local_weather_json, validation_warnings_json "
                "FROM day_stops;"
            )
        )
        conn.execute(text("DROP TABLE day_stops;"))
        conn.execute(text("ALTER TABLE day_stops_v7_tmp RENAME TO day_stops;"))
        conn.execute(text("PRAGMA foreign_keys=ON;"))


def _backfill_places_categories_and_stories(conn: Connection, trip_dir: Path) -> None:
    """Заполняет `place_categories`, синхронизирует `visit_status` и однократно копирует `.md` гиды в `ai_story`."""
    places_rows = conn.execute(
        text("SELECT id, slug, layer_category, status, ai_story FROM places;")
    ).fetchall()
    places_dir = trip_dir / "places"

    for row in places_rows:
        place_id = int(row[0])
        slug = str(row[1] or "")
        layer_cat = str(row[2] or "attraction")
        legacy_status = str(row[3] or "planned")
        current_story = row[4]

        # 1. Инициализация первичной мультикатегории в place_categories
        has_cat = conn.execute(
            text("SELECT 1 FROM place_categories WHERE place_id = :pid LIMIT 1;"),
            {"pid": place_id},
        ).fetchone()
        if not has_cat:
            v2_cat = map_legacy_layer_to_v2_category(layer_cat)
            conn.execute(
                text(
                    "INSERT OR IGNORE INTO place_categories (place_id, category, is_primary) "
                    "VALUES (:pid, :cat, 1);"
                ),
                {"pid": place_id, "cat": v2_cat},
            )

        # 2. Синхронизация глобального статуса посещения visit_status из старого поля status
        if legacy_status in ("visited", "skipped"):
            conn.execute(
                text(
                    "UPDATE places SET visit_status = :vstat "
                    "WHERE id = :pid AND (visit_status IS NULL OR visit_status = 'unvisited');"
                ),
                {"vstat": legacy_status, "pid": place_id},
            )

        # 3. Однократное копирование текста из places/{slug}.md в изолированное поле ai_story
        if current_story is None and slug:
            md_path = places_dir / f"{slug}.md"
            if md_path.exists():
                md_content = md_path.read_text(encoding="utf-8").strip()
                if md_content:
                    conn.execute(
                        text("UPDATE places SET ai_story = :story WHERE id = :pid AND ai_story IS NULL;"),
                        {"story": md_content, "pid": place_id},
                    )


def migrate_trip_db(
    engine: Engine,
    trip_dir: Path,
    global_engine: Engine | None = None,
) -> None:
    """Идемпотентно мигрирует базу конкретной поездки `trip.db` (`TripBase`) до схемы v2.0.

    Гарантирует 100% обратную совместимость для существующих автопутешествий (`trip_mode = 'roadtrip'`,
    `map_provider = 'leaflet'`), создает таблицы сегментного маршрута, броней, билетов и кэша Google API,
    а также связывает расходы и GPS-локации с `user_id` при наличии глобального маппинга участников.

    Args:
        engine (Engine): Движок SQLAlchemy для `trip.db`.
        trip_dir (Path): Путь к директории поездки `data/trips/{trip_slug}`.
        global_engine (Engine | None): Опциональный движок `users.db` для бэкфилла `user_id` по именам участников.
    """
    (trip_dir / "tickets").mkdir(parents=True, exist_ok=True)
    TripBase.metadata.create_all(bind=engine)

    with engine.begin() as conn:
        # 1. Расширение trip_settings (существующие поездки получают roadtrip + leaflet)
        settings_cols = _table_columns(conn, "trip_settings")
        if settings_cols:
            settings_ddl = [
                ("trip_mode", "ALTER TABLE trip_settings ADD COLUMN trip_mode VARCHAR NOT NULL DEFAULT 'roadtrip';"),
                ("map_provider", "ALTER TABLE trip_settings ADD COLUMN map_provider VARCHAR NOT NULL DEFAULT 'leaflet';"),
                ("base_city_name", "ALTER TABLE trip_settings ADD COLUMN base_city_name VARCHAR;"),
                ("base_lat", "ALTER TABLE trip_settings ADD COLUMN base_lat FLOAT;"),
                ("base_lng", "ALTER TABLE trip_settings ADD COLUMN base_lng FLOAT;"),
                ("timezone", "ALTER TABLE trip_settings ADD COLUMN timezone VARCHAR NOT NULL DEFAULT 'Europe/Bratislava';"),
                ("google_saved_list_url", "ALTER TABLE trip_settings ADD COLUMN google_saved_list_url VARCHAR;"),
                ("last_list_sync_at", "ALTER TABLE trip_settings ADD COLUMN last_list_sync_at DATETIME;"),
                ("last_booking_sync_at", "ALTER TABLE trip_settings ADD COLUMN last_booking_sync_at DATETIME;"),
                ("created_by_user_id", "ALTER TABLE trip_settings ADD COLUMN created_by_user_id INTEGER;"),
                ("telegram_bot_token", "ALTER TABLE trip_settings ADD COLUMN telegram_bot_token VARCHAR DEFAULT '';"),
                ("telegram_chat_id", "ALTER TABLE trip_settings ADD COLUMN telegram_chat_id VARCHAR DEFAULT '';"),
                ("morning_briefing_time", "ALTER TABLE trip_settings ADD COLUMN morning_briefing_time VARCHAR NOT NULL DEFAULT '08:00';"),
                ("evening_briefing_enabled", "ALTER TABLE trip_settings ADD COLUMN evening_briefing_enabled BOOLEAN NOT NULL DEFAULT 0;"),
                ("evening_briefing_time", "ALTER TABLE trip_settings ADD COLUMN evening_briefing_time VARCHAR NOT NULL DEFAULT '20:00';"),
            ]
            for col_name, ddl in settings_ddl:
                if col_name not in settings_cols:
                    conn.execute(text(ddl))

        # 2. Расширение chat_messages
        chat_cols = _table_columns(conn, "chat_messages")
        if chat_cols and "model_used" not in chat_cols:
            conn.execute(text("ALTER TABLE chat_messages ADD COLUMN model_used VARCHAR;"))

        # 3. Неразрушающее расширение places (v1 + изолированные блоки v2)
        place_cols = _table_columns(conn, "places")
        if place_cols:
            places_ddl = [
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
                ("google_place_id", "ALTER TABLE places ADD COLUMN google_place_id VARCHAR;"),
                ("local_name", "ALTER TABLE places ADD COLUMN local_name VARCHAR;"),
                ("address", "ALTER TABLE places ADD COLUMN address VARCHAR;"),
                ("environment", "ALTER TABLE places ADD COLUMN environment VARCHAR NOT NULL DEFAULT 'mixed';"),
                ("official_website", "ALTER TABLE places ADD COLUMN official_website VARCHAR;"),
                ("google_maps_url", "ALTER TABLE places ADD COLUMN google_maps_url VARCHAR;"),
                ("photo_url", "ALTER TABLE places ADD COLUMN photo_url VARCHAR;"),
                ("user_notes", "ALTER TABLE places ADD COLUMN user_notes TEXT;"),
                ("logistics_json", "ALTER TABLE places ADD COLUMN logistics_json TEXT;"),
                ("locked_fields_json", "ALTER TABLE places ADD COLUMN locked_fields_json TEXT NOT NULL DEFAULT '[]';"),
                ("ai_practical_tips", "ALTER TABLE places ADD COLUMN ai_practical_tips TEXT;"),
                ("ai_story", "ALTER TABLE places ADD COLUMN ai_story TEXT;"),
                ("verification_source", "ALTER TABLE places ADD COLUMN verification_source VARCHAR NOT NULL DEFAULT 'none';"),
                ("ai_verified_at", "ALTER TABLE places ADD COLUMN ai_verified_at DATETIME;"),
                ("visit_status", "ALTER TABLE places ADD COLUMN visit_status VARCHAR NOT NULL DEFAULT 'unvisited';"),
                ("visited_on_day_id", "ALTER TABLE places ADD COLUMN visited_on_day_id INTEGER;"),
                ("source", "ALTER TABLE places ADD COLUMN source VARCHAR NOT NULL DEFAULT 'manual';"),
                ("is_deleted", "ALTER TABLE places ADD COLUMN is_deleted BOOLEAN NOT NULL DEFAULT 0;"),
            ]
            for col_name, ddl in places_ddl:
                if col_name not in place_cols:
                    conn.execute(text(ddl))

        # 4. Расширение expenses, device_locations и gps_pings под user_id и payment_date
        exp_cols = _table_columns(conn, "expenses")
        if exp_cols:
            if "paid_by_user_id" not in exp_cols:
                conn.execute(text("ALTER TABLE expenses ADD COLUMN paid_by_user_id INTEGER;"))
            if "split_members_json" not in exp_cols:
                conn.execute(
                    text("ALTER TABLE expenses ADD COLUMN split_members_json TEXT NOT NULL DEFAULT '[]';")
                )
            if "payment_date" not in exp_cols:
                conn.execute(text("ALTER TABLE expenses ADD COLUMN payment_date DATE;"))

        dev_cols = _table_columns(conn, "device_locations")
        if dev_cols and "user_id" not in dev_cols:
            conn.execute(text("ALTER TABLE device_locations ADD COLUMN user_id INTEGER;"))

        ping_cols = _table_columns(conn, "gps_pings")
        if ping_cols and "user_id" not in ping_cols:
            conn.execute(text("ALTER TABLE gps_pings ADD COLUMN user_id INTEGER;"))

        # 5. Расширение bookings (терминал, маршруты, чекин/чекаут, количество и локации аренды авто), снятие NOT NULL с day_start_time / planned_duration_min и бэкфилл
        bk_cols = _table_columns(conn, "bookings")
        if bk_cols:
            bookings_ddl = [
                ("terminal", "ALTER TABLE bookings ADD COLUMN terminal VARCHAR;"),
                ("origin_city", "ALTER TABLE bookings ADD COLUMN origin_city VARCHAR;"),
                ("origin_code", "ALTER TABLE bookings ADD COLUMN origin_code VARCHAR;"),
                ("destination_city", "ALTER TABLE bookings ADD COLUMN destination_city VARCHAR;"),
                ("destination_code", "ALTER TABLE bookings ADD COLUMN destination_code VARCHAR;"),
                ("pickup_location", "ALTER TABLE bookings ADD COLUMN pickup_location VARCHAR;"),
                ("dropoff_location", "ALTER TABLE bookings ADD COLUMN dropoff_location VARCHAR;"),
                ("dropoff_lat", "ALTER TABLE bookings ADD COLUMN dropoff_lat FLOAT;"),
                ("dropoff_lng", "ALTER TABLE bookings ADD COLUMN dropoff_lng FLOAT;"),
                ("checkin_time", "ALTER TABLE bookings ADD COLUMN checkin_time VARCHAR;"),
                ("checkout_time", "ALTER TABLE bookings ADD COLUMN checkout_time VARCHAR;"),
                ("quantity", "ALTER TABLE bookings ADD COLUMN quantity INTEGER;"),
            ]
            for col_name, ddl in bookings_ddl:
                if col_name not in bk_cols:
                    conn.execute(text(ddl))

        _relax_not_null_on_flexible_timeline_columns(conn)
        td_cols = _table_columns(conn, "trip_days")
        if td_cols:
            if "schedule_warnings_json" not in td_cols:
                conn.execute(
                    text(
                        "ALTER TABLE trip_days ADD COLUMN schedule_warnings_json TEXT NOT NULL DEFAULT '[]';"
                    )
                )
            if "suppress_start_anchor" not in td_cols:
                conn.execute(
                    text(
                        "ALTER TABLE trip_days ADD COLUMN suppress_start_anchor BOOLEAN NOT NULL DEFAULT 0;"
                    )
                )
            if "suppress_end_anchor" not in td_cols:
                conn.execute(
                    text(
                        "ALTER TABLE trip_days ADD COLUMN suppress_end_anchor BOOLEAN NOT NULL DEFAULT 0;"
                    )
                )
            if "suppress_car_rental_anchor" not in td_cols:
                conn.execute(
                    text(
                        "ALTER TABLE trip_days ADD COLUMN suppress_car_rental_anchor BOOLEAN NOT NULL DEFAULT 0;"
                    )
                )
            if "suppress_arrival_checkin_anchor" not in td_cols:
                conn.execute(
                    text(
                        "ALTER TABLE trip_days ADD COLUMN suppress_arrival_checkin_anchor BOOLEAN NOT NULL DEFAULT 0;"
                    )
                )
        _backfill_trip_days_from_settings(conn)
        _backfill_places_categories_and_stories(conn, trip_dir)

        # 6. Опциональный бэкфилл user_id по алиасам участников из users.db
        if global_engine is not None:
            alias_map = resolve_participant_alias_map(global_engine, trip_dir.name)
            for participant_name, uid in alias_map.items():
                conn.execute(
                    text(
                        "UPDATE expenses SET paid_by_user_id = :uid "
                        "WHERE created_by = :uname AND paid_by_user_id IS NULL;"
                    ),
                    {"uid": uid, "uname": participant_name},
                )
                conn.execute(
                    text(
                        "UPDATE device_locations SET user_id = :uid "
                        "WHERE user_name = :uname AND user_id IS NULL;"
                    ),
                    {"uid": uid, "uname": participant_name},
                )
                conn.execute(
                    text(
                        "UPDATE gps_pings SET user_id = :uid "
                        "WHERE user_name = :uname AND user_id IS NULL;"
                    ),
                    {"uid": uid, "uname": participant_name},
                )
