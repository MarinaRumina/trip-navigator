"""Роутер FastAPI для управления точками маршрута (`Place`), их `.md` гидами и фотографиями.

Обеспечивает:
- Получение списка всех локаций поездки с фильтрацией по дню или категории.
- Добавление новых точек (включая Unplanned точки с карты с авто-генерацией гида Gemini).
- Обновление чекбоксов маршрута (`is_active_in_route`), статусов (`visited`, `skipped`, `postponed`),
  причин пропуска (`skip_reason`), таймингов прибытия/выезда и отзывов.
- Прямое чтение и редактирование Markdown-файлов `data/trips/{trip_slug}/places/{slug}.md`.
- Загрузку пользовательских фотографий в `data/trips/{trip_slug}/uploads/`.
"""

import json
import time
from typing import Any
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
)
from sqlalchemy.orm import Session

from app.config import get_trip_dir
from app.database import create_session_for_trip, get_db, log_audit
from app.models import Place, PlaceLayer, TripSettings, utc_now
from app.place_logistics_schemas import (
    PlaceLogistics,
    merge_logistics_respecting_locks,
    resolve_combined_enrichment_policy,
)
from app.routers.places_v2 import (
    apply_manual_v2_patch_to_place,
    enrich_place_v2_background,
    extract_place_v2_response_fields,
)
from app.schemas import (
    ExternalLinkSchema,
    PlaceCreateRequest,
    PlaceGuideUpdateRequest,
    PlaceLayerCreateRequest,
    PlaceLayerResponse,
    PlaceResponse,
    PlaceUpdateRequest,
)
from app.services.elevation_walking import (
    backfill_places_elevations,
    get_cached_elevation,
)
from app.services.gemini_agent import (
    ERROR_PREFIX,
    ask_ai_navigator_with_meta,
    load_trip_context,
)
from app.services.geo_insert import (
    find_optimal_insertion_for_day,
    insert_place_after_anchor,
    normalize_day_sort_orders,
    shift_day_sort_orders_for_insertion,
    unloop_day_route_2opt,
)
from app.services.geo_tracker import reverse_geocode_nominatim
from app.services.kml_importer import slugify
from app.services.place_context import build_place_guide_prompt
from app.services.place_layers import (
    get_layer_by_slug,
    map_v2_category_to_legacy_layer,
    seed_place_layers,
    sync_place_categories_in_db,
)
from app.services.place_metadata import enrich_place_metadata, parse_ai_guide_metadata
from app.routers.route_groups import route_groups_router, sync_route_groups_for_day


router = APIRouter(prefix="/api/trips/{trip_slug}/places", tags=["Places"])
layers_router = APIRouter(prefix="/api/trips/{trip_slug}/layers", tags=["Place Layers"])
__all__ = ["layers_router", "route_groups_router", "router", "serialize_place"]


@layers_router.get("", response_model=list[PlaceLayerResponse])
def list_place_layers(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> list[PlaceLayerResponse]:
    """Возвращает все доступные слои/типы точек (`PlaceLayer`) поездки (системные и пользовательские).

    Args:
        trip_slug (str): Идентификатор поездки.
        db (Session): Сессия базы данных поездки.

    Returns:
        list[PlaceLayerResponse]: Список слоев маршрута.
    """
    _ = trip_slug
    seed_place_layers(db)
    layers = db.query(PlaceLayer).order_by(PlaceLayer.is_system.desc(), PlaceLayer.id.asc()).all()
    return [PlaceLayerResponse.model_validate(layer) for layer in layers]


@layers_router.post("", response_model=PlaceLayerResponse)
def create_place_layer(
    trip_slug: str,
    payload: PlaceLayerCreateRequest,
    db: Session = Depends(get_db),
) -> PlaceLayerResponse:
    """Создает новый пользовательский слой/тип точек (`PlaceLayer`) в базе данных поездки.

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (PlaceLayerCreateRequest): Название, иконка, цвет и дефолтные параметры слоя.
        db (Session): Сессия базы данных поездки.

    Returns:
        PlaceLayerResponse: Созданный слой точек.
    """
    _ = trip_slug
    seed_place_layers(db)
    raw_slug = payload.slug.strip() if payload.slug else slugify(payload.title_ru)
    base_slug = raw_slug or "custom_layer"
    slug = base_slug
    existing_slugs = {item.slug for item in db.query(PlaceLayer).all()}
    counter = 2
    while slug in existing_slugs:
        slug = f"{base_slug}_{counter}"
        counter += 1

    new_layer = PlaceLayer(
        slug=slug,
        title_ru=payload.title_ru.strip(),
        title_he=(payload.title_he or payload.title_ru).strip(),
        icon_name=payload.icon_name.strip() or "map-pin",
        color_hex=payload.color_hex.strip() or "#0d9488",
        default_duration_min=max(0, payload.default_duration_min),
        default_transport_mode=payload.default_transport_mode or "driving",
        is_system=False,
    )
    db.add(new_layer)
    db.commit()
    db.refresh(new_layer)
    log_audit(db, "Марина", "layer_create", f"Создан новый слой точек «{new_layer.title_ru}» ({new_layer.slug})")
    return PlaceLayerResponse.model_validate(new_layer)


def serialize_place(place: Place, db: Session | None = None) -> PlaceResponse:
    """Преобразует ORM-запись `Place` в схему `PlaceResponse` с десериализацией JSON-полей и мультикатегорий v2.

    Args:
        place (Place): ORM-объект точки маршрута.
        db (Session | None): Опциональная сессия БД (если не передана, берется `Session.object_session(place)`).

    Returns:
        PlaceResponse: Готовая Pydantic-модель для ответа API.
    """
    active_session = db or Session.object_session(place)
    try:
        raw_links = json.loads(place.external_links_json or "[]")
        links = [ExternalLinkSchema(**item) for item in raw_links]
    except Exception:
        links = []

    try:
        photos = json.loads(place.photos_json or "[]")
    except Exception:
        photos = []

    v2_fields = extract_place_v2_response_fields(active_session, place)

    return PlaceResponse(
        id=place.id,
        slug=place.slug,
        name=place.name,
        lat=place.lat,
        lng=place.lng,
        day_number=place.day_number,
        sort_order=place.sort_order,
        layer_category=place.layer_category,
        is_optional=bool(getattr(place, "is_optional", False)),
        branch_group=getattr(place, "branch_group", None),
        branch_option=getattr(place, "branch_option", None),
        transport_mode=getattr(place, "transport_mode", None) or "driving",
        linked_place_id=getattr(place, "linked_place_id", None),
        status=place.status,
        is_active_in_route=place.is_active_in_route,
        is_unplanned=place.is_unplanned,
        is_deleted=bool(getattr(place, "is_deleted", False)),
        skip_reason=place.skip_reason,
        postponed_from_day=place.postponed_from_day,
        postponed_to_day=place.postponed_to_day,
        open_time=place.open_time,
        close_time=place.close_time,
        requires_daylight=place.requires_daylight,
        planned_duration_min=place.planned_duration_min,
        external_links=links,
        arrived_at=place.arrived_at,
        departed_at=place.departed_at,
        actual_duration_min=place.actual_duration_min,
        elevation_m=getattr(place, "elevation_m", None),
        rating=place.rating,
        reviews_count=getattr(place, "reviews_count", None),
        price_level=getattr(place, "price_level", None),
        has_wc=bool(getattr(place, "has_wc", False)),
        has_coffee=bool(getattr(place, "has_coffee", False)),
        metadata_verified_at=getattr(place, "metadata_verified_at", None),
        user_review=place.user_review,
        photos=photos,
        force_keep_despite_conflict=place.force_keep_despite_conflict,
        created_by=place.created_by,
        updated_by=place.updated_by,
        updated_at=place.updated_at or utc_now(),
        **v2_fields,
    )


@router.get("", response_model=list[PlaceResponse])
def list_places(
    trip_slug: str,
    background_tasks: BackgroundTasks,
    day_number: int | None = None,
    include_deleted: bool = False,
    db: Session = Depends(get_db),
) -> list[PlaceResponse]:
    """Возвращает все точки маршрута поездки, отсортированные по дню и порядковому номеру.

    Если в базе есть точки без сохраненной высоты (`elevation_m is None`), запускает
    разовое фоновое заполнение высот через Open-Meteo Elevation API.

    Args:
        trip_slug (str): Идентификатор поездки.
        background_tasks (BackgroundTasks): Фоновый менеджер задач FastAPI.
        day_number (int | None): Опциональный фильтр по конкретному дню.
        include_deleted (bool): Включать ли мягко удаленные точки (`is_deleted == True`).
        db (Session): Сессия базы данных поездки.

    Returns:
        list[PlaceResponse]: Список точек маршрута.
    """
    query = db.query(Place)
    if not include_deleted:
        query = query.filter(Place.is_deleted.is_(False))
    if day_number is not None:
        query = query.filter(Place.day_number == day_number)
    places = query.order_by(Place.day_number.asc(), Place.sort_order.asc(), Place.id.asc()).all()
    if any(getattr(p, "elevation_m", None) is None for p in places):
        background_tasks.add_task(backfill_places_elevations, trip_slug)
    return [serialize_place(p) for p in places]


async def _generate_place_guide_background(trip_slug: str, place_id: int) -> None:
    """Асинхронно генерирует `.md` гид через ИИ в фоновой задаче `BackgroundTasks` после создания точки.

    Args:
        trip_slug (str): Идентификатор поездки.
        place_id (int): ID созданной точки маршрута.
    """
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    places_dir = trip_dir / "places"
    with create_session_for_trip(trip_slug) as bg_db:
        place = bg_db.query(Place).filter(Place.id == place_id).first()
        if not place:
            return
        sys_ctx = load_trip_context(trip_dir)
        guide_prompt, _verified_addr = await build_place_guide_prompt(
            db=bg_db,
            place=place,
            existing_md_text="",
            mode="generate",
        )
        ai_res = await ask_ai_navigator_with_meta(
            prompt=guide_prompt,
            system_context=sys_ctx,
            use_google_search=True,
        )
        if not ai_res.is_error and not ai_res.text.strip().startswith(ERROR_PREFIX):
            md_path = places_dir / f"{place.slug}.md"
            md_path.write_text(
                f"# {place.name}\n\n{ai_res.text}\n", encoding="utf-8"
            )
            place.ai_story = ai_res.text.strip()
            parsed_meta = parse_ai_guide_metadata(ai_res.text)
            changed = True
            if parsed_meta["rating"] is not None and place.rating is None:
                place.rating = float(parsed_meta["rating"])
                changed = True
            if parsed_meta["reviews_count"] is not None and place.reviews_count is None:
                place.reviews_count = int(parsed_meta["reviews_count"])
                changed = True
            if parsed_meta["price_level"] and not place.price_level:
                place.price_level = str(parsed_meta["price_level"])
                changed = True
            if changed:
                bg_db.commit()


@router.post("", response_model=PlaceResponse)
async def create_place(
    trip_slug: str,
    payload: PlaceCreateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> PlaceResponse:
    """Мгновенно (< 100 мс) создает новую точку маршрута в SQLite и базовый файл `places/{slug}.md`.

    Никогда не блокирует HTTP-ответ синхронным ожиданием Gemini API:
    сразу возвращает созданную точку на фронтенд, а при `payload.generate_ai_guide == True`
    ставит генерацию `.md` гида в асинхронную фоновую очередь `BackgroundTasks`.

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (PlaceCreateRequest): Данные новой точки.
        background_tasks (BackgroundTasks): Фоновый менеджер задач FastAPI.
        db (Session): Сессия БД поездки.

    Returns:
        PlaceResponse: Созданная точка маршрута.
    """
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    places_dir = trip_dir / "places"

    existing_slugs = {p.slug for p in db.query(Place).all()}
    base_slug = (
        f"d{payload.day_number}_{slugify(payload.name)}"
        if payload.day_number
        else slugify(payload.name)
    )
    slug = base_slug
    counter = 2
    while slug in existing_slugs:
        slug = f"{base_slug}_{counter}"
        counter += 1

    target_day = payload.day_number if payload.day_number is not None else 0
    anchored_insertion = False
    if payload.insert_after_place_id is not None and target_day > 0:
        anchored_order = insert_place_after_anchor(
            db,
            target_day,
            payload.insert_after_place_id,
            payload.lat,
            payload.lng,
        )
        if anchored_order is not None:
            sort_order = anchored_order
            anchored_insertion = True
        else:
            optimal = find_optimal_insertion_for_day(
                db, target_day, payload.lat, payload.lng
            )
            sort_order = optimal.sort_order
            shift_day_sort_orders_for_insertion(db, target_day, sort_order)
    elif payload.sort_order is None:
        if target_day > 0:
            optimal = find_optimal_insertion_for_day(
                db, target_day, payload.lat, payload.lng
            )
            sort_order = optimal.sort_order
            shift_day_sort_orders_for_insertion(db, target_day, sort_order)
        else:
            max_order_place = (
                db.query(Place)
                .filter(Place.day_number == target_day)
                .order_by(Place.sort_order.desc())
                .first()
            )
            sort_order = (max_order_place.sort_order + 1) if max_order_place else 1
    else:
        sort_order = payload.sort_order
        if target_day > 0:
            shift_day_sort_orders_for_insertion(db, target_day, sort_order)

    default_links = [
        {
            "title": "Открыть в Google Maps",
            "url": f"https://www.google.com/maps/search/?api=1&query={payload.lat},{payload.lng}",
        }
    ]

    initial_layer_category = payload.layer_category
    if payload.categories is not None:
        if len(payload.categories) == 0:
            initial_layer_category = "waypoint"
        else:
            prim = (
                payload.primary_category
                if payload.primary_category and payload.primary_category in payload.categories
                else payload.categories[0]
            )
            initial_layer_category = map_v2_category_to_legacy_layer(prim)

    layer_obj = get_layer_by_slug(db, initial_layer_category)
    transport_mode = payload.transport_mode
    if not transport_mode or (transport_mode == "driving" and layer_obj and layer_obj.default_transport_mode != "driving"):
        transport_mode = layer_obj.default_transport_mode if layer_obj else "driving"
    if initial_layer_category == "waypoint" and transport_mode == "driving":
        transport_mode = "pass_through"

    planned_duration_min = payload.planned_duration_min
    if initial_layer_category in ("parking", "waypoint", "hotel") and planned_duration_min == 60:
        planned_duration_min = 0
    elif layer_obj and planned_duration_min == 60 and layer_obj.default_duration_min != 60:
        planned_duration_min = layer_obj.default_duration_min

    enriched_meta = enrich_place_metadata(
        name=payload.name,
        layer_category=initial_layer_category,
        lat=payload.lat,
        lng=payload.lng,
    )
    rating_val = payload.rating if payload.rating is not None else enriched_meta["rating"]
    reviews_val = payload.reviews_count if payload.reviews_count is not None else enriched_meta["reviews_count"]
    price_val = payload.price_level if payload.price_level is not None else enriched_meta["price_level"]
    has_wc_val = (
        bool(payload.has_wc)
        if payload.has_wc is not None
        else bool(enriched_meta.get("has_wc", False))
    )
    has_coffee_val = (
        bool(payload.has_coffee)
        if payload.has_coffee is not None
        else bool(enriched_meta.get("has_coffee", False))
    )
    cached_elev = (
        payload.elevation_m
        if payload.elevation_m is not None
        else get_cached_elevation(db, payload.lat, payload.lng)
    )

    initial_logistics_json: str | None = None
    initial_locks_json = "[]"
    initial_verif_src = "none"
    seasonal_flag = False
    if isinstance(payload.logistics, dict) and payload.logistics:
        merged_log, init_locks = merge_logistics_respecting_locks(
            existing_logistics=PlaceLogistics(),
            incoming_logistics=payload.logistics,
            locked_fields=[],
            manual_edit=True,
        )
        initial_logistics_json = json.dumps(merged_log.model_dump(), ensure_ascii=False)
        initial_locks_json = json.dumps(init_locks, ensure_ascii=False)
        initial_verif_src = "user_manual"
        seasonal_flag = bool(merged_log.seasonal_or_gated)

    initial_visit_status = (
        payload.status if payload.status in ("visited", "skipped") else "unvisited"
    )

    place = Place(
        slug=slug,
        google_place_id=payload.google_place_id,
        name=payload.name,
        local_name=payload.local_name,
        address=payload.address,
        lat=payload.lat,
        lng=payload.lng,
        environment=payload.environment or "mixed",
        day_number=payload.day_number,
        sort_order=sort_order,
        layer_category=initial_layer_category,
        is_optional=payload.is_optional,
        branch_group=payload.branch_group,
        branch_option=payload.branch_option,
        transport_mode=transport_mode,
        linked_place_id=payload.linked_place_id,
        status=payload.status,
        visit_status=initial_visit_status,
        is_active_in_route=payload.is_active_in_route,
        is_unplanned=payload.is_unplanned,
        open_time=payload.open_time,
        close_time=payload.close_time,
        requires_daylight=payload.requires_daylight,
        planned_duration_min=planned_duration_min,
        official_website=payload.official_website,
        google_maps_url=payload.google_maps_url,
        photo_url=payload.photo_url,
        user_notes=payload.user_notes,
        logistics_json=initial_logistics_json,
        locked_fields_json=initial_locks_json,
        verification_source=initial_verif_src,
        source=payload.source or "manual",
        elevation_m=float(cached_elev) if cached_elev is not None else None,
        rating=float(rating_val) if rating_val is not None else None,
        reviews_count=int(reviews_val) if reviews_val is not None else None,
        price_level=str(price_val) if price_val else None,
        has_wc=has_wc_val,
        has_coffee=has_coffee_val,
        external_links_json=json.dumps(default_links, ensure_ascii=False),
        created_by=payload.created_by,
        updated_by=payload.created_by,
    )
    db.add(place)
    db.flush()

    cat_rows, synced_layer = sync_place_categories_in_db(
        db=db,
        place_id=place.id,
        categories=payload.categories,
        primary_category=payload.primary_category,
        fallback_layer_category=initial_layer_category,
    )
    if synced_layer and payload.categories is not None:
        place.layer_category = synced_layer

    if target_day > 0:
        normalize_day_sort_orders(db, target_day)
        if not anchored_insertion and payload.sort_order is None:
            unloop_day_route_2opt(db, target_day)
        sync_route_groups_for_day(db, day_number=target_day)
    db.commit()
    db.refresh(place)

    md_path = places_dir / f"{slug}.md"
    if not md_path.exists():
        md_path.write_text(
            f"# {payload.name}\n\nКоординаты: {payload.lat:.5f}, {payload.lng:.5f}\n",
            encoding="utf-8",
        )

    is_pure_map_pin = (payload.source or "").strip().lower() == "map_pin"
    if place.elevation_m is None and not is_pure_map_pin:
        background_tasks.add_task(backfill_places_elevations, trip_slug, [place.id])
    if payload.generate_ai_guide:
        background_tasks.add_task(_generate_place_guide_background, trip_slug, place.id)

    settings = db.query(TripSettings).first()
    trip_mode_val = getattr(settings, "trip_mode", "roadtrip") if settings else "roadtrip"
    should_auto_enrich = (
        payload.auto_enrich
        if payload.auto_enrich is not None
        else (trip_mode_val == "city" and not is_pure_map_pin)
    )
    if should_auto_enrich:
        assigned_codes = [r.category for r in cat_rows]
        in_plan = bool(target_day > 0 and payload.is_active_in_route)
        policy = resolve_combined_enrichment_policy(
            categories=assigned_codes,
            in_day_plan=in_plan,
            seasonal_or_gated=seasonal_flag,
        )
        if any(policy.values()):
            background_tasks.add_task(enrich_place_v2_background, trip_slug, place.id, policy)

    log_audit(
        db,
        payload.created_by,
        "place_create",
        f"Добавлена точка «{place.name}» (День {place.day_number or 0})",
    )
    return serialize_place(place, db=db)


async def _refresh_dragged_place_background(
    trip_slug: str, place_id: int, new_lat: float, new_lng: float
) -> None:
    """В фоне обновляет высоту над уровнем моря (`elevation_m`) и адрес перетащенной точки."""
    await backfill_places_elevations(trip_slug, [place_id])
    try:
        geo = await reverse_geocode_nominatim(new_lat, new_lng)
        resolved_title = geo.get("formatted_title") or geo.get("name")
        if resolved_title:
            with create_session_for_trip(trip_slug) as bg_db:
                pl = bg_db.query(Place).filter(Place.id == place_id).first()
                if pl and (
                    pl.layer_category == "waypoint"
                    or pl.name.startswith("Точка трассы")
                    or pl.name.startswith("Трасса:")
                    or pl.name.startswith("Точка на карте")
                ):
                    pl.name = (
                        f"Трасса: {resolved_title}"
                        if pl.layer_category == "waypoint"
                        and not resolved_title.startswith("Трасса")
                        else resolved_title
                    )
                    bg_db.commit()
    except Exception:
        pass


@router.patch("/{place_id}", response_model=PlaceResponse)
def update_place(
    trip_slug: str,
    place_id: int,
    payload: PlaceUpdateRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> PlaceResponse:
    """Обновляет поля точки маршрута (координаты после перетаскивания, чекбокс маршрута, пропуск, перенос).

    При изменении координат (`lat`, `lng`) запускает фоновое обновление высоты `elevation_m` и адреса.
    """
    place = db.query(Place).filter(Place.id == place_id).first()
    if not place:
        raise HTTPException(status_code=404, detail="Точка маршрута не найдена")

    update_data = payload.model_dump(exclude_unset=True)
    user_name = update_data.pop("updated_by", "Марина")
    coords_changed = (
        ("lat" in update_data and update_data["lat"] is not None and abs(float(update_data["lat"]) - place.lat) > 1e-6)
        or ("lng" in update_data and update_data["lng"] is not None and abs(float(update_data["lng"]) - place.lng) > 1e-6)
    )

    apply_manual_v2_patch_to_place(db, place, update_data)

    # При мягком удалении точки (is_deleted = True) убираем её из всех day_stops и пересчитываем затронутые дни
    soft_delete_requested = update_data.get("is_deleted") is True and not bool(getattr(place, "is_deleted", False))
    affected_day_ids: set[int] = set()
    if soft_delete_requested:
        from app.models import DayStop, LegViaPoint

        for st in db.query(DayStop).filter(DayStop.place_id == place.id).all():
            affected_day_ids.add(int(st.day_id))
            db.delete(st)
        for vp in db.query(LegViaPoint).filter(LegViaPoint.place_id == place.id).all():
            db.delete(vp)

    if "postponed_to_day" in update_data and update_data["postponed_to_day"] is not None:
        target_day = update_data["postponed_to_day"]
        if not place.postponed_from_day:
            place.postponed_from_day = place.day_number
        place.postponed_to_day = target_day
        place.day_number = target_day
        place.status = "postponed"
        place.is_active_in_route = True

    for field, val in update_data.items():
        setattr(place, field, val)

    if coords_changed and "elevation_m" not in update_data:
        cached_elev = get_cached_elevation(db, place.lat, place.lng)
        place.elevation_m = float(cached_elev) if cached_elev is not None else None
        background_tasks.add_task(
            _refresh_dragged_place_background,
            trip_slug,
            place.id,
            place.lat,
            place.lng,
        )

    if place.arrived_at and place.departed_at and place.departed_at >= place.arrived_at:
        place.actual_duration_min = max(
            1, int((place.departed_at - place.arrived_at).total_seconds() // 60)
        )

    place.updated_by = user_name
    place.updated_at = utc_now()
    db.flush()

    if affected_day_ids:
        from app.models import DayStop, TripDay
        from app.services.timeline_engine import _sync_adjacent_route_legs

        for d_id in affected_day_ids:
            d_obj = db.query(TripDay).filter(TripDay.id == d_id).first()
            if d_obj:
                rem_stops = (
                    db.query(DayStop)
                    .filter(DayStop.day_id == d_obj.id)
                    .order_by(DayStop.order_index.asc(), DayStop.id.asc())
                    .all()
                )
                for idx_s, s_row in enumerate(rem_stops):
                    s_row.order_index = idx_s
                _sync_adjacent_route_legs(db, d_obj, rem_stops)
        db.flush()

    if place.day_number and place.day_number > 0:
        if "postponed_to_day" in update_data:
            unloop_day_route_2opt(db, int(place.day_number))
        sync_route_groups_for_day(db, day_number=int(place.day_number))

    db.commit()
    db.refresh(place)

    log_audit(
        db,
        user_name,
        "place_update",
        f"Обновлена точка «{place.name}» (status={place.status}, active={place.is_active_in_route})",
    )
    return serialize_place(place, db=db)


@router.delete("/{place_id}")
def delete_place(
    trip_slug: str,
    place_id: int,
    deleted_by: str = "Марина",
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Удаляет точку маршрута из базы данных и пересчитывает `sort_order` оставшихся точек дня.

    Args:
        trip_slug (str): Идентификатор поездки.
        place_id (int): ID удаляемой точки.
        deleted_by (str): Имя участника, удалившего точку.
        db (Session): Сессия БД поездки.

    Returns:
        dict[str, Any]: Подтверждение удаления с `id` и `name`.
    """
    place = db.query(Place).filter(Place.id == place_id).first()
    if not place:
        raise HTTPException(status_code=404, detail="Точка маршрута не найдена")

    removed_name = place.name
    removed_day = place.day_number
    md_path = get_trip_dir(trip_slug, create_if_missing=False) / "places" / f"{place.slug}.md"
    if md_path.exists() and place.is_unplanned:
        md_path.unlink(missing_ok=True)

    db.delete(place)
    db.flush()
    if removed_day and removed_day > 0:
        normalize_day_sort_orders(db, removed_day)
    sync_route_groups_for_day(db, deleted_place_id=place_id)
    db.commit()

    log_audit(
        db,
        deleted_by,
        "place_delete",
        f"Удалена точка «{removed_name}» (День {removed_day or 0})",
    )
    return {"status": "deleted", "id": place_id, "name": removed_name}



@router.get("/{place_id}/guide")
def get_place_guide(
    trip_slug: str,
    place_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Читает содержимое файла гида `data/trips/{trip_slug}/places/{slug}.md`.

    Args:
        trip_slug (str): Идентификатор поездки.
        place_id (int): ID точки маршрута.
        db (Session): Сессия БД поездки.

    Returns:
        dict[str, Any]: Словарь с `slug` и текстом `markdown_content`.
    """
    place = db.query(Place).filter(Place.id == place_id).first()
    if not place:
        raise HTTPException(status_code=404, detail="Точка не найдена")

    md_path = get_trip_dir(trip_slug) / "places" / f"{place.slug}.md"
    content = md_path.read_text(encoding="utf-8") if md_path.exists() else ""
    return {"place_id": place.id, "slug": place.slug, "markdown_content": content}


@router.put("/{place_id}/guide")
def save_place_guide(
    trip_slug: str,
    place_id: int,
    payload: PlaceGuideUpdateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Сохраняет отредактированный вручную текст гида или дописывает заметку в `places/{slug}.md`.

    Args:
        trip_slug (str): Идентификатор поездки.
        place_id (int): ID точки маршрута.
        payload (PlaceGuideUpdateRequest): Новый Markdown-текст, имя автора и флаг `append`.
        db (Session): Сессия БД поездки.

    Returns:
        dict[str, Any]: Подтверждение сохранения и актуальный текст.
    """
    place = db.query(Place).filter(Place.id == place_id).first()
    if not place:
        raise HTTPException(status_code=404, detail="Точка не найдена")

    md_path = get_trip_dir(trip_slug) / "places" / f"{place.slug}.md"
    if payload.append:
        existing = md_path.read_text(encoding="utf-8") if md_path.exists() else f"# {place.name}\n"
        final_content = f"{existing.rstrip()}\n\n## Из беседы с ИИ-Штурманом\n\n{payload.markdown_content.strip()}\n"
    else:
        final_content = payload.markdown_content
    md_path.write_text(final_content, encoding="utf-8")
    log_audit(db, payload.updated_by, "guide_edit", f"Обновлен гид «{place.name}»")
    return {
        "status": "ok",
        "slug": place.slug,
        "markdown_content": final_content,
    }


@router.post("/{place_id}/photos", response_model=PlaceResponse)
async def upload_place_photo(
    trip_slug: str,
    place_id: int,
    file: UploadFile = File(...),
    uploaded_by: str = Form("Марина"),
    db: Session = Depends(get_db),
) -> PlaceResponse:
    """Сохраняет загруженную фотографию в `data/trips/{trip_slug}/uploads/` и привязывает к точке.

    Args:
        trip_slug (str): Идентификатор поездки.
        place_id (int): ID точки маршрута.
        file (UploadFile): Файл изображения.
        uploaded_by (str): Имя участника.
        db (Session): Сессия БД поездки.

    Returns:
        PlaceResponse: Обновленная точка со списком фотографий.
    """
    place = db.query(Place).filter(Place.id == place_id).first()
    if not place:
        raise HTTPException(status_code=404, detail="Точка не найдена")

    uploads_dir = get_trip_dir(trip_slug) / "uploads"
    ext = (file.filename or "photo.jpg").split(".")[-1].lower()
    if ext not in ("jpg", "jpeg", "png", "webp", "gif"):
        ext = "jpg"
    filename = f"{place.slug}_{int(time.time() * 1000)}.{ext}"
    target_path = uploads_dir / filename
    target_path.write_bytes(await file.read())

    try:
        photos = json.loads(place.photos_json or "[]")
    except Exception:
        photos = []
    photos.append(f"/uploads/{trip_slug}/{filename}")
    place.photos_json = json.dumps(photos, ensure_ascii=False)
    place.updated_by = uploaded_by
    db.commit()
    db.refresh(place)
    return serialize_place(place)
