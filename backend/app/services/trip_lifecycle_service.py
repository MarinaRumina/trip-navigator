"""Сервис безопасного обновления параметров поездки, неразрушающей синхронизации `trip_days` и удаления поездки."""

from datetime import date, timedelta
import shutil
from typing import Any
from sqlalchemy.orm import Session

from app.config import get_data_root, sanitize_trip_slug
from app.database import create_global_session, evict_trip_engine
from app.models import DayStop, RouteLeg, TripDay, TripMember, TripSettings, UserAccount
from app.services.booking_sync_service import reconcile_accommodation_anchors_and_conflicts


def sync_trip_days_preserving_stops(
    db: Session,
    start_date_str: str,
    end_date_str: str,
    default_start_time: str | None = None,
) -> None:
    """Синхронизирует таблицу `trip_days` при изменении диапазона `start_date..end_date` БЕЗ потери `day_stops`.

    Логика:
    1. Строит новый календарный ряд дат `D_1 .. D_N` (`1 <= N <= 60`).
    2. Для существующих дней `1..N` обновляет `trip_date` (сохраняя их `id` и все привязанные `day_stops` / `route_legs`).
    3. Если поездка стала длиннее — создает недостающие записи `TripDay`.
    4. Если поездка стала короче (`old_count > N`) — переносит все `day_stops` из сокращенных хвостовых дней
       в конец последнего сохраненного дня `N` (чтобы ни одна точка маршрута не пропала!), удаляет старые `route_legs`
       сокращенных дней и затем удаляет лишние хвостовые записи `TripDay`.
    5. Перепривязывает подтвержденные брони отелей и рейсов (`start_booking_id` / `end_booking_id`) к новым датам.
    """
    try:
        s_dt = date.fromisoformat((start_date_str or "").strip()[:10])
        e_dt = date.fromisoformat((end_date_str or "").strip()[:10])
    except ValueError:
        return

    if e_dt < s_dt:
        e_dt = s_dt

    total_days = min((e_dt - s_dt).days + 1, 60)
    target_dates = [
        (idx + 1, (s_dt + timedelta(days=idx)).isoformat())
        for idx in range(total_days)
    ]

    existing_days = (
        db.query(TripDay)
        .order_by(TripDay.day_number.asc(), TripDay.id.asc())
        .all()
    )
    by_day_num = {d.day_number: d for d in existing_days}

    # 0. Сдвигаем старые trip_date на временные уникальные маркеры, чтобы исключить конфликт UNIQUE(trip_date) в SQLite при сдвиге дат
    for existing_d in existing_days:
        existing_d.trip_date = f"__shift_{existing_d.id}__"
    db.flush()

    # 1. Обновляем даты существующих номеров дней и создаем новые при расширении диапазона
    for day_num, iso_dt in target_dates:
        day_obj = by_day_num.get(day_num)
        if day_obj is not None:
            day_obj.trip_date = iso_dt
            if not day_obj.title or day_obj.title.startswith("День "):
                day_obj.title = f"День {day_num}"
        else:
            new_day = TripDay(
                day_number=day_num,
                trip_date=iso_dt,
                title=f"День {day_num}",
                day_start_time=default_start_time,
            )
            db.add(new_day)
            db.flush()
            by_day_num[day_num] = new_day

    # 2. Если диапазон сократился — спасаем day_stops из удаляемых дней в последний активный день N
    last_kept_day = by_day_num.get(total_days)
    trailing_days = [d for d in existing_days if d.day_number > total_days]
    if trailing_days and last_kept_day is not None:
        max_order_row = (
            db.query(DayStop)
            .filter(DayStop.day_id == last_kept_day.id)
            .order_by(DayStop.order_index.desc())
            .first()
        )
        next_order = (max_order_row.order_index + 1) if max_order_row else 0

        for old_day in trailing_days:
            # Удаляем попарные переходы сокращаемого дня перед переносом его остановок
            db.query(RouteLeg).filter(RouteLeg.day_id == old_day.id).delete(
                synchronize_session=False
            )
            orphan_stops = (
                db.query(DayStop)
                .filter(DayStop.day_id == old_day.id)
                .order_by(DayStop.order_index.asc(), DayStop.id.asc())
                .all()
            )
            for st in orphan_stops:
                if st.stop_role in ("anchor_start", "anchor_end") and st.booking_id and not st.place_id:
                    db.delete(st)
                else:
                    st.day_id = last_kept_day.id
                    st.order_index = next_order
                    next_order += 1
            db.flush()
            db.delete(old_day)

    db.commit()
    reconcile_accommodation_anchors_and_conflicts(db)


def apply_trip_settings_patch(
    db: Session,
    settings: TripSettings,
    patch_data: dict[str, Any],
) -> TripSettings:
    """Применяет изменения параметров поездки (`name`, город/координаты/timezone, даты, валюта, режим) и синхронизирует `trip_days`."""
    dates_changed = False

    if "name" in patch_data and patch_data["name"] is not None:
        clean_name = str(patch_data["name"]).strip()
        if clean_name:
            settings.name = clean_name

    if "trip_mode" in patch_data and patch_data["trip_mode"] in ("city", "roadtrip"):
        settings.trip_mode = str(patch_data["trip_mode"])

    if "map_provider" in patch_data and patch_data["map_provider"] in ("google", "leaflet"):
        settings.map_provider = str(patch_data["map_provider"])

    if "base_city_name" in patch_data:
        val = patch_data["base_city_name"]
        settings.base_city_name = str(val).strip() if val and str(val).strip() else None

    if "base_lat" in patch_data:
        settings.base_lat = (
            float(patch_data["base_lat"]) if patch_data["base_lat"] is not None else None
        )

    if "base_lng" in patch_data:
        settings.base_lng = (
            float(patch_data["base_lng"]) if patch_data["base_lng"] is not None else None
        )

    if "timezone" in patch_data and patch_data["timezone"]:
        tz_clean = str(patch_data["timezone"]).strip()
        if tz_clean:
            settings.timezone = tz_clean

    if "base_currency" in patch_data and patch_data["base_currency"]:
        cur_clean = str(patch_data["base_currency"]).strip().upper()
        if cur_clean:
            settings.base_currency = cur_clean

    if "start_date" in patch_data and patch_data["start_date"]:
        s_clean = str(patch_data["start_date"]).strip()[:10]
        if s_clean and s_clean != settings.start_date:
            settings.start_date = s_clean
            dates_changed = True

    if "end_date" in patch_data and patch_data["end_date"]:
        e_clean = str(patch_data["end_date"]).strip()[:10]
        if e_clean and e_clean != settings.end_date:
            settings.end_date = e_clean
            dates_changed = True

    if settings.end_date < settings.start_date:
        settings.end_date = settings.start_date
        dates_changed = True

    if "google_saved_list_url" in patch_data:
        u_val = patch_data["google_saved_list_url"]
        settings.google_saved_list_url = (
            str(u_val).strip() if u_val and str(u_val).strip() else None
        )

    db.commit()
    db.refresh(settings)

    if dates_changed:
        default_st = None if getattr(settings, "trip_mode", "city") == "city" else "09:00"
        sync_trip_days_preserving_stops(
            db=db,
            start_date_str=settings.start_date,
            end_date_str=settings.end_date,
            default_start_time=default_st,
        )
        db.refresh(settings)

    return settings


def delete_trip_completely(trip_slug: str) -> dict[str, Any]:
    """Полностью удаляет папку поездки `data/trips/{trip_slug}`, очищает кэш SQLite Engine и её записи в `trip_members`."""
    safe_slug = sanitize_trip_slug(trip_slug)
    trip_dir = get_data_root() / safe_slug

    evict_trip_engine(safe_slug)
    existed_on_disk = trip_dir.exists()
    if existed_on_disk:
        shutil.rmtree(trip_dir)

    removed_members = 0
    with create_global_session() as g_db:
        removed_members = (
            g_db.query(TripMember)
            .filter(TripMember.trip_slug == safe_slug)
            .delete(synchronize_session=False)
        )
        affected_users = (
            g_db.query(UserAccount)
            .filter(UserAccount.active_trip_slug == safe_slug)
            .all()
        )
        for u in affected_users:
            u.active_trip_slug = None
        g_db.commit()

    return {
        "status": "deleted",
        "slug": safe_slug,
        "existed_on_disk": existed_on_disk,
        "removed_members_count": int(removed_members or 0),
    }
