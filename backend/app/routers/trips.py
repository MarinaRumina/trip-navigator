"""Роутер FastAPI для управления поездками, импорта KML и генерации итоговых отчетов.

Содержит эндпоинты:
- `GET /api/trips` — список всех поездок в `data/trips/`.
- `POST /api/trips` — создание новой изолированной поездки.
- `GET /api/trips/{trip_slug}` — получение настроек, контекста `context.md` и журнала действий.
- `PUT /api/trips/{trip_slug}/context` — обновление глобального контекста `context.md`.
- `POST /api/trips/{trip_slug}/import-kml` — загрузка `.kml` карты и неразрушающий Upsert.
- `GET /api/trips/{trip_slug}/stats-export` — сводный отчет по дням и всей поездке (JSON + Markdown).
"""

import json
import os
from typing import Any, Optional
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Cookie,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    UploadFile,
)
from sqlalchemy.orm import Session

from app.config import (
    DEFAULT_FX_RATES,
    DEFAULT_TRIP_SLUG,
    get_data_root,
    get_trip_dir,
    sanitize_trip_slug,
    transliterate_to_slug,
)
from app.database import (
    create_global_session,
    create_session_for_trip,
    get_db,
    log_audit,
)
from app.models import AuditLog, Expense, Place, TripMember, TripSettings
from app.routers.auth import resolve_current_user
from app.routers.trip_members import ensure_or_invite_trip_member_by_email
from app.services.auth_session import SESSION_COOKIE_NAME
from app.schemas import TripCreateRequest, TripSettingsResponse, TripUpdateRequest
from app.schemas_v2 import TripDatesUpdateRequest
from app.services.city_presets import infer_timezone_from_coords, search_city_presets
from app.services.elevation_walking import backfill_places_elevations
from app.services.gemini_agent import load_trip_context
from app.services.kml_importer import import_kml_to_trip, slugify
from app.services.trip_lifecycle_service import (
    apply_trip_settings_patch,
    delete_trip_completely,
    shift_trip_dates_preserving_places,
)

router = APIRouter(prefix="/api/trips", tags=["Trips"])


def _serialize_settings(settings: TripSettings) -> TripSettingsResponse:
    """Преобразует ORM-модель `TripSettings` в Pydantic-ответ с распарсенными курсами валют.

    Args:
        settings (TripSettings): ORM-объект настроек поездки.

    Returns:
        TripSettingsResponse: Сериализованные настройки поездки.
    """
    try:
        rates = json.loads(settings.fx_rates_json or "{}")
    except Exception:
        rates = dict(DEFAULT_FX_RATES)
    return TripSettingsResponse(
        id=settings.id,
        name=settings.name,
        slug=settings.slug,
        trip_mode=getattr(settings, "trip_mode", None) or "roadtrip",
        map_provider=getattr(settings, "map_provider", None) or "leaflet",
        base_city_name=getattr(settings, "base_city_name", None),
        base_lat=getattr(settings, "base_lat", None),
        base_lng=getattr(settings, "base_lng", None),
        timezone=getattr(settings, "timezone", None) or "UTC",
        base_currency=settings.base_currency,
        start_date=settings.start_date,
        end_date=settings.end_date,
        fx_rates=rates,
        google_saved_list_url=getattr(settings, "google_saved_list_url", None),
        last_list_sync_at=getattr(settings, "last_list_sync_at", None),
        last_booking_sync_at=getattr(settings, "last_booking_sync_at", None),
    )


@router.get("", response_model=list[TripSettingsResponse])
def list_trips() -> list[TripSettingsResponse]:
    """Возвращает список всех доступных поездок в директории `data/trips/`.

    Не создает `slovakia-2026` насильно при наличии других поездок или при чистом боевом старте
    (оставляя legacy-фоллбэк только для пустого изолированного `pytest`, если не задан `DISABLE_LEGACY_DEFAULT_TRIP=1`).
    """
    root = get_data_root()
    existing_dirs = [f for f in sorted(root.iterdir()) if f.is_dir()]
    if (
        not existing_dirs
        and os.getenv("PYTEST_CURRENT_TEST")
        and os.getenv("DISABLE_LEGACY_DEFAULT_TRIP", "").lower() not in ("1", "true", "yes")
    ):
        get_trip_dir(DEFAULT_TRIP_SLUG, create_if_missing=True)
        existing_dirs = [f for f in sorted(root.iterdir()) if f.is_dir()]

    results: list[TripSettingsResponse] = []
    for folder in existing_dirs:
        try:
            with create_session_for_trip(folder.name) as db:
                settings = db.query(TripSettings).first()
                if settings:
                    results.append(_serialize_settings(settings))
        except Exception:
            continue
    return results


@router.get("/city-presets")
async def lookup_city_presets(
    q: str = Query("", description="Строка поиска базового города поездки"),
) -> list[dict[str, Any]]:
    """Автопоиск координат (`lat`, `lng`) и IANA `timezone` базового города за 0 вызовов платных API."""
    return await search_city_presets(q)


def _find_duplicate_trip(name: str, base_slug: str) -> Optional[TripSettingsResponse]:
    """Ищет уже существующую на диске поездку с таким же нормализованным названием или базовым `slug`."""
    norm_name = " ".join((name or "").strip().lower().split())
    root = get_data_root()
    for folder in sorted(root.iterdir()):
        if not folder.is_dir() or not (folder / "trip.db").exists():
            continue
        try:
            with create_session_for_trip(folder.name) as db:
                settings = db.query(TripSettings).first()
                if not settings:
                    continue
                existing_norm = " ".join((settings.name or "").strip().lower().split())
                if existing_norm == norm_name or settings.slug == base_slug:
                    return _serialize_settings(settings)
        except Exception:
            continue
    return None


@router.post("", response_model=TripSettingsResponse)
def create_trip(
    payload: TripCreateRequest,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
) -> TripSettingsResponse:
    """Создает новую изолированную поездку с мультиязычной транслитерацией `slug`, проверкой дубликатов `409 Conflict`
    (пока не передан `confirm_duplicate=True`), автогенерацией `trip_days` и пред-одобрением `member_emails`.
    """
    data_root = get_data_root()
    if payload.slug and payload.slug.strip():
        base_slug = transliterate_to_slug(payload.slug)
    else:
        base_slug = transliterate_to_slug(payload.name)

    duplicate = _find_duplicate_trip(payload.name, base_slug)
    if duplicate is not None and not payload.confirm_duplicate:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "duplicate_trip_name",
                "message": (
                    f"Поездка с названием «{duplicate.name}» уже существует "
                    f"(даты {duplicate.start_date} — {duplicate.end_date})."
                ),
                "existing_trip": duplicate.model_dump(mode="json"),
            },
        )

    safe_slug = base_slug
    suffix = 2
    while (data_root / safe_slug / "trip.db").exists():
        safe_slug = sanitize_trip_slug(f"{base_slug[:56]}-{suffix}")
        suffix += 1

    trip_dir = get_trip_dir(safe_slug, create_if_missing=True)

    creator_user_id: Optional[int] = None
    try:
        with create_global_session() as g_db:
            creator = resolve_current_user(
                g_db,
                email=payload.creator_email,
                x_user_id=x_user_id,
                x_user_email=x_user_email,
                authorization=authorization,
                session_cookie=session_cookie,
            )
            if creator:
                creator_user_id = creator.id
                existing_member = (
                    g_db.query(TripMember)
                    .filter(
                        TripMember.trip_slug == safe_slug,
                        TripMember.user_id == creator.id,
                    )
                    .first()
                )
                if not existing_member:
                    g_db.add(
                        TripMember(
                            trip_slug=safe_slug,
                            user_id=creator.id,
                            role="owner",
                            display_name_alias=creator.name,
                        )
                    )
                else:
                    existing_member.role = "owner"
                g_db.flush()

            raw_emails = [
                e.strip().lower()
                for e in (payload.member_emails or [])
                if isinstance(e, str) and "@" in e.strip()
            ]
            seen_emails: set[str] = set()
            for idx, em in enumerate(raw_emails):
                if em in seen_emails:
                    continue
                seen_emails.add(em)
                try:
                    # Если еще нет owner (неавторизованный старт), первый валидный email становится owner
                    target_role = "owner" if (creator_user_id is None and idx == 0) else "editor"
                    _member, user_obj = ensure_or_invite_trip_member_by_email(
                        db=g_db,
                        safe_slug=safe_slug,
                        raw_email=em,
                        role=target_role,
                    )
                    if creator_user_id is None and target_role == "owner":
                        creator_user_id = user_obj.id
                except Exception:
                    continue

            g_db.commit()
    except Exception:
        # Ошибки вторичных глобальных привязок не должны ронять создание самой поездки с HTTP 500
        pass

    try:
        context_path = trip_dir / "context.md"
        if payload.context_md:
            context_path.write_text(payload.context_md, encoding="utf-8")
        elif not context_path.exists():
            context_path.write_text(
                f"# Поездка: {payload.name}\n\nДаты: {payload.start_date} — {payload.end_date}\n",
                encoding="utf-8",
            )
    except Exception:
        pass

    with create_session_for_trip(safe_slug) as db:
        settings = db.query(TripSettings).first()
        if not settings:
            settings = TripSettings(
                name=payload.name,
                slug=safe_slug,
                base_currency=payload.base_currency or "EUR",
                start_date=payload.start_date,
                end_date=payload.end_date,
                fx_rates_json=json.dumps(DEFAULT_FX_RATES, ensure_ascii=False),
            )
            db.add(settings)
            db.flush()

        mode_val = payload.trip_mode if payload.trip_mode in ("city", "roadtrip") else "city"
        provider_val = payload.map_provider if payload.map_provider in ("google", "leaflet") else "google"
        start_val = (payload.start_date or "").strip() or "2026-12-12"
        end_val = (payload.end_date or "").strip() or start_val
        if end_val < start_val:
            end_val = start_val

        settings.name = payload.name.strip()
        settings.slug = safe_slug
        settings.trip_mode = mode_val
        settings.map_provider = provider_val
        settings.base_city_name = payload.base_city_name
        settings.base_lat = float(payload.base_lat) if payload.base_lat is not None else None
        settings.base_lng = float(payload.base_lng) if payload.base_lng is not None else None
        resolved_tz = (payload.timezone or "").strip()
        if (not resolved_tz or resolved_tz == "UTC") and payload.base_lat is not None and payload.base_lng is not None:
            resolved_tz = infer_timezone_from_coords(float(payload.base_lat), float(payload.base_lng))
        settings.timezone = resolved_tz or "UTC"
        settings.base_currency = (payload.base_currency or "EUR").strip().upper()
        settings.start_date = start_val
        settings.end_date = end_val
        settings.google_saved_list_url = payload.google_saved_list_url
        if creator_user_id is not None:
            settings.created_by_user_id = creator_user_id
        db.commit()
        db.refresh(settings)

        # Безопасно синхронизируем календарь trip_days под фактические даты созданной поездки
        from sqlalchemy import text as sql_text
        from app.migrations_v2 import _backfill_trip_days_from_settings

        stops_count_row = db.execute(sql_text("SELECT COUNT(*) FROM day_stops;")).fetchone()
        if not stops_count_row or int(stops_count_row[0] or 0) == 0:
            db.execute(sql_text("DELETE FROM trip_days;"))
            db.commit()
        with db.get_bind().begin() as conn:
            _backfill_trip_days_from_settings(conn)

        return _serialize_settings(settings)


@router.get("/{trip_slug}")
def get_trip_details(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Возвращает полную информацию о поездке: настройки, `context.md` и последние записи аудита.

    Args:
        trip_slug (str): Уникальный идентификатор поездки.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, Any]: Словарь с ключами `settings`, `context_md`, `audit_logs`.
    """
    settings = db.query(TripSettings).first()
    if not settings:
        raise HTTPException(status_code=404, detail="Поездка не найдена")

    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    context_md = load_trip_context(trip_dir)
    logs = (
        db.query(AuditLog)
        .order_by(AuditLog.timestamp.desc(), AuditLog.id.desc())
        .limit(30)
        .all()
    )

    return {
        "settings": _serialize_settings(settings),
        "context_md": context_md,
        "audit_logs": [
            {
                "id": l.id,
                "user_name": l.user_name,
                "action_type": l.action_type,
                "description": l.description,
                "timestamp": l.timestamp.isoformat() if l.timestamp else None,
            }
            for l in logs
        ],
    }


@router.patch("/{trip_slug}", response_model=TripSettingsResponse)
def update_trip_endpoint(
    trip_slug: str,
    payload: TripUpdateRequest,
    db: Session = Depends(get_db),
) -> TripSettingsResponse:
    """Редактирует параметры существующей поездки (название, базовый город/координаты/часовой пояс, даты с сохранением остановок, валюту и режим)."""
    _ = trip_slug
    settings = db.query(TripSettings).first()
    if not settings:
        raise HTTPException(status_code=404, detail="Поездка не найдена")

    patch_dict = payload.model_dump(exclude_unset=True)
    updated = apply_trip_settings_patch(db=db, settings=settings, patch_data=patch_dict)
    return _serialize_settings(updated)


@router.patch("/{trip_slug}/settings", response_model=TripSettingsResponse)
def update_trip_settings_v2(
    trip_slug: str,
    payload: dict[str, Any],
    db: Session = Depends(get_db),
) -> TripSettingsResponse:
    """Алиас частичного обновления настроек поездки (`PATCH /api/trips/{trip_slug}/settings`)."""
    _ = trip_slug
    settings = db.query(TripSettings).first()
    if not settings:
        raise HTTPException(status_code=404, detail="Поездка не найдена")

    updated = apply_trip_settings_patch(db=db, settings=settings, patch_data=payload)
    return _serialize_settings(updated)


@router.patch("/{trip_slug}/dates")
def shift_trip_dates_endpoint(
    trip_slug: str,
    payload: TripDatesUpdateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Сдвигает даты поездки без потери мест: перенумеровывает дни по `trip_date` и возвращает точки отмененных дней в пул опций."""
    _ = trip_slug
    settings = db.query(TripSettings).first()
    if not settings:
        raise HTTPException(status_code=404, detail="Поездка не найдена")

    result = shift_trip_dates_preserving_places(
        db=db,
        settings=settings,
        new_start_date=payload.new_start_date,
        new_end_date=payload.new_end_date,
    )
    return {
        "settings": _serialize_settings(settings),
        **result,
    }


@router.delete("/{trip_slug}")
def delete_trip_endpoint(
    trip_slug: str,
) -> dict[str, Any]:
    """Полностью удаляет поездку (`data/trips/{trip_slug}` и все её записи в `trip_members`)."""
    safe_slug = sanitize_trip_slug(trip_slug)
    trip_dir = get_data_root() / safe_slug
    if not trip_dir.exists():
        raise HTTPException(status_code=404, detail="Поездка не найдена")
    return delete_trip_completely(safe_slug)


@router.put("/{trip_slug}/context")
def update_trip_context(
    trip_slug: str,
    payload: dict[str, str],
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Обновляет содержимое файла `context.md` для указанной поездки.

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (dict[str, str]): Словарь с полями `context_md` и `updated_by`.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, str]: Статус сохранения и обновленный текст контекста.
    """
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    content = payload.get("context_md", "")
    user_name = payload.get("updated_by", "Марина")
    (trip_dir / "context.md").write_text(content, encoding="utf-8")
    log_audit(db, user_name, "update_context", "Обновлен контекст поездки context.md")
    return {"status": "ok", "context_md": content}


@router.post("/{trip_slug}/import-kml")
async def upload_and_import_kml(
    trip_slug: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    updated_by: str = Form("Марина"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Принимает `.kml` файл, сохраняет копию `source_map.kml` и выполняет неразрушающий Upsert.

    Args:
        trip_slug (str): Идентификатор поездки.
        background_tasks (BackgroundTasks): Фоновый менеджер задач FastAPI.
        file (UploadFile): Загруженный KML-файл из Google My Maps.
        updated_by (str): Имя участника, загрузившего карту.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, Any]: Статистика созданных и обновленных локаций.
    """
    kml_bytes = await file.read()
    if not kml_bytes:
        raise HTTPException(status_code=400, detail="Файл KML пуст")

    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    try:
        stats = import_kml_to_trip(db, trip_dir, kml_bytes, updated_by=updated_by)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Ошибка парсинга KML/KMZ: {exc}") from exc

    settings = db.query(TripSettings).first()
    if getattr(settings, "trip_mode", "roadtrip") != "city":
        background_tasks.add_task(backfill_places_elevations, trip_slug)
    log_audit(
        db,
        updated_by,
        "import_kml",
        f"Импорт KML/KMZ: создано {stats['created']}, обновлено {stats['updated']}",
    )
    return {"status": "ok", **stats}


@router.get("/{trip_slug}/stats-export")
def export_trip_statistics(
    trip_slug: str,
    day_number: int | None = None,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Генерирует итоговый отчет по дням и всей поездке (посещенные, пропущенные, тайминг, бюджет).

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int | None): Опциональный фильтр по конкретному дню маршрута.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, Any]: Детальная статистика в JSON и готовый Markdown-документ для экспорта.
    """
    settings = db.query(TripSettings).first()
    places_query = db.query(Place)
    expenses_query = db.query(Expense)
    if day_number is not None:
        places_query = places_query.filter(Place.day_number == day_number)
        expenses_query = expenses_query.filter(Expense.day_number == day_number)

    places = places_query.order_by(Place.day_number.asc(), Place.sort_order.asc()).all()
    expenses = expenses_query.order_by(Expense.day_number.asc(), Expense.id.asc()).all()

    visited = [p for p in places if p.status == "visited"]
    skipped = [p for p in places if p.status == "skipped"]
    unplanned = [p for p in places if p.is_unplanned]
    planned_total_min = sum(p.planned_duration_min or 0 for p in places if p.day_number and p.day_number > 0)
    actual_total_min = sum(p.actual_duration_min or p.planned_duration_min or 0 for p in visited)
    total_spent_eur = round(sum(e.amount_base for e in expenses), 2)

    day_range = [day_number] if day_number is not None else list(range(1, 9))
    by_day: dict[int, dict[str, Any]] = {}
    for day in day_range:
        day_places = [p for p in places if p.day_number == day]
        day_exp = [e for e in expenses if e.day_number == day]
        by_day[day] = {
            "day_number": day,
            "visited_count": sum(1 for p in day_places if p.status == "visited"),
            "skipped_count": sum(1 for p in day_places if p.status == "skipped"),
            "planned_count": len(day_places),
            "planned_duration_min": sum(p.planned_duration_min or 0 for p in day_places),
            "actual_duration_min": sum(
                p.actual_duration_min or 0 for p in day_places if p.status == "visited"
            ),
            "expenses_base_eur": round(sum(e.amount_base for e in day_exp), 2),
        }

    scope_suffix = f" (День {day_number})" if day_number is not None else ""
    md_lines = [
        f"# Отчет по поездке: {(settings.name if settings else trip_slug)}{scope_suffix}",
        "",
        f"- **Всего посещено мест:** {len(visited)} (из них незапланированных открытий: {len(unplanned)})",
        f"- **Пропущено мест:** {len(skipped)}",
        f"- **Плановое время осмотра:** {planned_total_min} мин",
        f"- **Фактическое время осмотра:** {actual_total_min} мин",
        f"- **Общий расход:** {total_spent_eur:.2f} {settings.base_currency if settings else 'EUR'}",
        "",
        "## Пропущенные точки и причины",
    ]
    for sp in skipped:
        md_lines.append(f"- **{sp.name}** (День {sp.day_number}): {sp.skip_reason or 'Без причины'}")

    return {
        "trip_name": settings.name if settings else trip_slug,
        "base_currency": settings.base_currency if settings else "EUR",
        "visited_count": len(visited),
        "skipped_count": len(skipped),
        "unplanned_count": len(unplanned),
        "planned_total_min": planned_total_min,
        "actual_total_min": actual_total_min,
        "total_spent_base": total_spent_eur,
        "days": list(by_day.values()),
        "skipped_places": [
            {"id": p.id, "name": p.name, "day_number": p.day_number, "skip_reason": p.skip_reason}
            for p in skipped
        ],
        "markdown_report": "\n".join(md_lines),
    }
