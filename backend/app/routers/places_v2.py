"""Модульный роутер и хелперы мест v2.0 (мультикатегории, изоляция 4 блоков, Google Search и ForceEnrich).

Содержит:
- Хелперы сериализации и ручного обновления `logistics_json` с автоматической блокировкой ключей
  в `locked_fields_json` (`verification_source = 'user_manual'`).
- Эндпоинт `GET /api/trips/{trip_slug}/places/google-search` — экономичный поиск в Google Places API (New)
  с защитой `Quota Guard` и минимальным заголовком `X-Goog-FieldMask`.
- Эндпоинт `POST /api/trips/{trip_slug}/places/{place_id}/enrich` (`ForceEnrichRequest`) — принудительное
  ИИ-обогащение расписания, ограничений, `ai_practical_tips` и `ai_story` для абсолютно любой точки
  (включая чистые транзитные `via`-узлы, перевалы, лестницы и станции электричек/фуникулеров).
"""

import json
from typing import Any
import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.config import get_trip_dir
from app.database import create_session_for_trip, get_db, log_audit
from app.models import Place, PlaceCategory, TripSettings
from app.place_logistics_schemas import (
    ForceEnrichRequest,
    PlaceCategoryBadgeSchema,
    PlaceLogistics,
    merge_logistics_respecting_locks,
)
from app.schemas import PlaceResponse
from app.schemas_v2 import GoogleListSyncRequest
from app.services.google_list_sync import sync_google_saved_list_to_trip
from app.services.google_maps_service import (
    autocomplete_google_places,
    fetch_google_place_details,
    search_google_places_text,
)
from app.services.logistics_agent import run_place_enrichment_pipeline
from app.services.osm_poi_fallback import fetch_osm_poi_fallback
from app.services.place_layers import sync_place_categories_in_db
from app.services.quota_guard import QuotaExceededError

router = APIRouter(prefix="/api/trips/{trip_slug}/places", tags=["Places V2"])


def extract_place_v2_response_fields(
    db: Session | None, place: Place
) -> dict[str, Any]:
    """Извлекает десериализованные поля модели v2 (`categories`, `logistics`, `locked_fields` и 4 блока) для `PlaceResponse`."""
    cat_badges: list[PlaceCategoryBadgeSchema] = []
    if db is not None and place.id is not None:
        rows = (
            db.query(PlaceCategory)
            .filter(PlaceCategory.place_id == place.id)
            .order_by(PlaceCategory.is_primary.desc(), PlaceCategory.category.asc())
            .all()
        )
        cat_badges = [
            PlaceCategoryBadgeSchema(
                category=r.category,  # type: ignore[arg-type]
                is_primary=bool(r.is_primary),
            )
            for r in rows
        ]

    try:
        raw_log = (
            json.loads(place.logistics_json)
            if getattr(place, "logistics_json", None)
            else {}
        )
        logistics_obj = PlaceLogistics.model_validate(
            raw_log if isinstance(raw_log, dict) else {}
        )
    except Exception:
        logistics_obj = PlaceLogistics()

    try:
        raw_locks = json.loads(getattr(place, "locked_fields_json", None) or "[]")
        locked_list = [str(k) for k in raw_locks if isinstance(k, str)]
    except Exception:
        locked_list = []

    return {
        "google_place_id": getattr(place, "google_place_id", None),
        "local_name": getattr(place, "local_name", None),
        "address": getattr(place, "address", None),
        "environment": getattr(place, "environment", None) or "mixed",
        "categories": cat_badges,
        "visit_status": getattr(place, "visit_status", None) or "unvisited",
        "official_website": getattr(place, "official_website", None),
        "google_maps_url": getattr(place, "google_maps_url", None),
        "photo_url": getattr(place, "photo_url", None),
        "user_notes": getattr(place, "user_notes", None),
        "logistics": logistics_obj,
        "locked_fields": locked_list,
        "ai_practical_tips": getattr(place, "ai_practical_tips", None),
        "ai_story": getattr(place, "ai_story", None),
        "verification_source": getattr(place, "verification_source", None) or "none",
        "ai_verified_at": getattr(place, "ai_verified_at", None),
        "source": getattr(place, "source", None) or "manual",
    }


def apply_manual_v2_patch_to_place(
    db: Session,
    place: Place,
    update_data: dict[str, Any],
) -> None:
    """Обрабатывает мультикатегории, ручную правку `logistics` (с блокировкой ключей) и синхронизацию статусов."""
    categories = update_data.pop("categories", None)
    primary_category = update_data.pop("primary_category", None)
    incoming_logistics = update_data.pop("logistics", None)
    unlock_fields = update_data.pop("unlock_fields", None)

    if categories is not None:
        _rows, synced_layer = sync_place_categories_in_db(
            db=db,
            place_id=place.id,
            categories=categories,
            primary_category=primary_category,
            fallback_layer_category=place.layer_category,
        )
        if synced_layer and "layer_category" not in update_data:
            place.layer_category = synced_layer
    elif "layer_category" in update_data and update_data["layer_category"]:
        # Если в режиме roadtrip обновили одиночный layer_category — синхронизируем первичную категорию
        from app.migrations_v2 import map_legacy_layer_to_v2_category

        v2_code = map_legacy_layer_to_v2_category(str(update_data["layer_category"]))
        sync_place_categories_in_db(
            db=db,
            place_id=place.id,
            categories=[v2_code],
            primary_category=v2_code,
        )

    try:
        current_locks = set(json.loads(place.locked_fields_json or "[]"))
    except Exception:
        current_locks = set()

    if isinstance(unlock_fields, list):
        for field_key in unlock_fields:
            current_locks.discard(str(field_key))

    if isinstance(incoming_logistics, dict):
        try:
            existing_log = (
                json.loads(place.logistics_json) if place.logistics_json else {}
            )
        except Exception:
            existing_log = {}

        merged_log, updated_locks = merge_logistics_respecting_locks(
            existing_logistics=existing_log,
            incoming_logistics=incoming_logistics,
            locked_fields=current_locks,
            manual_edit=True,
        )
        place.logistics_json = json.dumps(merged_log.model_dump(), ensure_ascii=False)
        place.locked_fields_json = json.dumps(updated_locks, ensure_ascii=False)
        place.verification_source = "user_manual"
    elif unlock_fields is not None:
        place.locked_fields_json = json.dumps(sorted(current_locks), ensure_ascii=False)

    from app.models import TripDay

    visited_day_num = update_data.pop("visited_on_day_number", None)
    if visited_day_num is not None:
        day_obj = db.query(TripDay).filter(TripDay.day_number == int(visited_day_num)).first()
        if day_obj:
            place.visited_on_day_id = day_obj.id

    # Двусторонняя синхронизация status (v1) <-> visit_status (v2)
    if "visit_status" in update_data and update_data["visit_status"] in ("visited", "skipped", "unvisited"):
        v_stat = update_data["visit_status"]
        if "status" not in update_data:
            place.status = "planned" if v_stat == "unvisited" else v_stat
    elif "status" in update_data and update_data["status"] in ("visited", "skipped", "planned"):
        s_val = update_data["status"]
        place.visit_status = "unvisited" if s_val == "planned" else s_val


async def enrich_place_v2_background(
    trip_slug: str,
    place_id: int,
    policy: dict[str, bool],
) -> None:
    """Фоновая задача автоматического обогащения созданного места строго по матрице `policy`."""
    if not any(policy.values()):
        return
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    with create_session_for_trip(trip_slug) as bg_db:
        place = bg_db.query(Place).filter(Place.id == place_id).first()
        if not place:
            return
        await run_place_enrichment_pipeline(
            db=bg_db,
            trip_dir=trip_dir,
            place=place,
            fetch_google_places=bool(policy.get("google_places", False)),
            enrich_logistics=bool(policy.get("logistics_agent", False)),
            enrich_practical_tips=bool(policy.get("ai_tips", False)),
            enrich_story=bool(policy.get("ai_story", False)),
            allow_quota_error_propagate=False,
        )


@router.get("/google-search")
async def google_places_search_endpoint(
    trip_slug: str,
    q: str = Query(..., min_length=1, description="Поисковый запрос места или адреса"),
    lat: float | None = Query(None, description="Широта центра поиска"),
    lng: float | None = Query(None, description="Долгота центра поиска"),
    lang: str = Query("ru", description="Язык ответа (ru | he | en)"),
    limit: int = Query(5, ge=1, le=10),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Экономичный поиск мест через Google Places API (New) с защитой `Quota Guard` и минимальным `FieldMask`."""
    settings = db.query(TripSettings).first()
    bias_lat = lat if lat is not None else (settings.base_lat if settings else None)
    bias_lng = lng if lng is not None else (settings.base_lng if settings else None)

    results = await search_google_places_text(
        trip_db=db,
        text_query=q,
        lat_bias=bias_lat,
        lng_bias=bias_lng,
        language_code=lang,
        max_results=limit,
    )
    return {"query": q, "count": len(results), "results": results}


def _infer_v2_category_from_google_types(types_list: list[str]) -> str:
    """Определяет рекомендуемую категорию v2 по массиву `types` из Google Places API."""
    tset = {str(t).lower() for t in (types_list or [])}
    if tset & {"lodging", "hotel", "hostel", "guest_house", "resort_hotel"}:
        return "accommodation"
    if tset & {"cafe", "bakery", "ice_cream_shop", "coffee_shop", "bar"}:
        return "food_snack"
    if tset & {"restaurant", "meal_takeaway", "meal_delivery", "food"}:
        return "food_meal"
    if tset & {
        "train_station",
        "subway_station",
        "transit_station",
        "bus_station",
        "airport",
        "ferry_terminal",
        "light_rail_station",
        "parking",
    }:
        return "transport"
    if tset & {"shopping_mall", "store", "clothing_store", "supermarket", "market", "book_store"}:
        return "shopping"
    if tset & {"amusement_park", "night_club", "movie_theater", "spa", "performing_arts_theater"}:
        return "entertainment"
    return "sight"


@router.get("/google-details")
async def google_place_details_endpoint(
    trip_slug: str,
    google_place_id: str = Query(..., min_length=2, description="Идентификатор Google Place ID (с клика по POI на карте)"),
    lat: float | None = Query(None, description="Координата клика на карте"),
    lng: float | None = Query(None, description="Долгота клика на карте"),
    lang: str = Query("ru", description="Язык ответа (ru | he | en)"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Возвращает богатые детали нативного POI Google Maps (`Quota Guard` + 30-дневный кэш; честный код ошибки для клиентского SDK фоллбэка)."""
    _ = trip_slug
    clean_pid = google_place_id.strip()

    existing = (
        db.query(Place)
        .filter(Place.google_place_id == clean_pid)
        .first()
    )
    if existing is not None:
        from app.routers.places import serialize_place

        ser = serialize_place(existing, db=db)
        primary_cat = next(
            (c.category for c in (ser.categories or []) if c.is_primary),
            (ser.categories[0].category if ser.categories else "sight"),
        )
        return {
            "google_place_id": clean_pid,
            "name": existing.name,
            "local_name": existing.local_name,
            "address": existing.address,
            "lat": existing.lat,
            "lng": existing.lng,
            "official_website": existing.official_website,
            "google_maps_url": existing.google_maps_url
            or f"https://www.google.com/maps/place/?q=place_id:{clean_pid}",
            "rating": existing.rating,
            "user_rating_count": None,
            "open_now": None,
            "weekday_descriptions": [],
            "editorial_summary": existing.ai_practical_tips,
            "logistics": ser.logistics.model_dump() if ser.logistics else {},
            "types": [],
            "suggested_category": primary_cat,
            "existing_place_id": existing.id,
        }

    try:
        details = await fetch_google_place_details(
            trip_db=db,
            google_place_id=clean_pid,
            language_code=lang,
            include_rich_preview=True,
        )
    except TypeError:
        details = await fetch_google_place_details(
            trip_db=db,
            google_place_id=clean_pid,
            language_code=lang,
        )
    except QuotaExceededError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        status_code = exc.response.status_code
        err_body = ""
        try:
            err_json = exc.response.json()
            err_body = str((err_json.get("error") or {}).get("message") or "")
        except Exception:
            err_body = exc.response.text[:220]
        raise HTTPException(
            status_code=502 if status_code in (401, 403) else 422,
            detail=(
                f"Серверный ключ Google Places отклонил запрос Place Details (HTTP {status_code}"
                f"{': ' + err_body if err_body else ''}). Проверьте IP/API-ограничения ключа."
            ),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Сбой запроса деталей объекта в Google Places API: {exc}",
        ) from exc

    if details and details.get("name"):
        return {
            **details,
            "google_maps_url": details.get("google_maps_url")
            or f"https://www.google.com/maps/place/?q=place_id:{clean_pid}",
            "lat": details.get("lat") if details.get("lat") is not None else lat,
            "lng": details.get("lng") if details.get("lng") is not None else lng,
            "suggested_category": _infer_v2_category_from_google_types(details.get("types") or []),
            "data_source": "google_places",
            "existing_place_id": None,
        }

    raise HTTPException(
        status_code=503,
        detail="Серверный ключ GOOGLE_MAPS_SERVER_API_KEY не задан или не вернул данные объекта (используется браузерный Google Maps SDK)",
    )


@router.get("/osm-fallback")
async def osm_poi_fallback_endpoint(
    trip_slug: str,
    lat: float = Query(..., description="Широта точки клика на карте"),
    lng: float = Query(..., description="Долгота точки клика на карте"),
    google_place_id: str | None = Query(None, description="Опциональный Google Place ID с клика"),
    lang: str = Query("ru", description="Язык ответа (ru | he | en)"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Бесплатный резервный фоллбэк OpenStreetMap (Overpass 30 м + Nominatim с 30-дневным кэшем в SQLite) при недоступности Google Places."""
    _ = trip_slug
    osm_details = await fetch_osm_poi_fallback(
        trip_db=db,
        lat=lat,
        lng=lng,
        lang=lang,
        google_place_id=(google_place_id or "").strip() or None,
        radius_m=30,
    )
    if not osm_details or not osm_details.get("name"):
        raise HTTPException(
            status_code=404,
            detail="В радиусе 30 м не найдено именованных объектов OpenStreetMap",
        )
    return osm_details


@router.get("/autocomplete")
async def google_places_autocomplete_endpoint(
    trip_slug: str,
    q: str = Query(..., min_length=1, description="Префикс названия или адреса для Autocomplete"),
    session_token: str | None = Query(None, description="UUID сессии ввода для экономии квоты Google Places"),
    lat: float | None = Query(None, description="Широта центра поиска"),
    lng: float | None = Query(None, description="Долгота центра поиска"),
    lang: str = Query("ru", description="Язык подсказок (ru | he | en)"),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Живой поиск `Places Autocomplete` с поддержкой `session_token` и минимальной `X-Goog-FieldMask`."""
    _ = trip_slug
    settings = db.query(TripSettings).first()
    bias_lat = lat if lat is not None else (settings.base_lat if settings else None)
    bias_lng = lng if lng is not None else (settings.base_lng if settings else None)

    suggestions = await autocomplete_google_places(
        trip_db=db,
        input_text=q,
        session_token=session_token,
        lat_bias=bias_lat,
        lng_bias=bias_lng,
        language_code=lang,
    )
    return {
        "query": q,
        "session_token": session_token,
        "count": len(suggestions),
        "suggestions": suggestions,
    }


@router.post("/sync-google-list")
async def sync_google_saved_list_endpoint(
    trip_slug: str,
    payload: GoogleListSyncRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Дельта-импорт списка сохраненных мест Google Maps без перезаписи существующих `user_notes` и замков."""
    try:
        stats = await sync_google_saved_list_to_trip(
            db=db,
            trip_slug=trip_slug,
            list_url=payload.url,
            raw_override_payload=payload.raw_payload,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Не удалось синхронизировать список Google Maps: {exc}",
        ) from exc

    log_audit(
        db,
        "Google List Sync",
        "sync_google_list",
        f"Синхронизация списка Google Maps: добавлено {stats['created_count']}, пропущено существующих {stats['skipped_existing_count']}",
    )
    return stats


@router.post("/{place_id}/enrich", response_model=PlaceResponse)
async def force_enrich_place_endpoint(
    trip_slug: str,
    place_id: int,
    payload: ForceEnrichRequest | None = None,
    db: Session = Depends(get_db),
) -> PlaceResponse:
    """Принудительное ИИ-обогащение любой точки по нажатию кнопки пользователем (`ForceEnrichRequest`).

    Работает для АБСОЛЮТНО ЛЮБОГО узла маршрута — включая чистые транзитные `via`-точки, перевалы (`road_pass`),
    лестницы, камеры хранения и станции электричек/фуникулеров (`transport`), строго сохраняя `user_notes`
    и заблокированные вручную поля из `locked_fields_json`.
    """
    from app.routers.places import serialize_place

    place = db.query(Place).filter(Place.id == place_id).first()
    if not place:
        raise HTTPException(status_code=404, detail="Точка маршрута не найдена")

    req = payload or ForceEnrichRequest()
    if req.promote_via_to_place:
        existing_cats = (
            db.query(PlaceCategory).filter(PlaceCategory.place_id == place.id).count()
        )
        if existing_cats == 0:
            _rows, synced_layer = sync_place_categories_in_db(
                db=db,
                place_id=place.id,
                categories=["sight"],
                primary_category="sight",
            )
            if synced_layer:
                place.layer_category = synced_layer
            db.flush()

    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    model_used = await run_place_enrichment_pipeline(
        db=db,
        trip_dir=trip_dir,
        place=place,
        fetch_google_places=req.enrich_logistics,
        enrich_logistics=req.enrich_logistics,
        enrich_practical_tips=req.enrich_practical_tips,
        enrich_story=req.enrich_story,
        allow_quota_error_propagate=False,
    )

    log_audit(
        db,
        req.requested_by,
        "place_force_enrich",
        f"Принудительное ИИ-обогащение точки «{place.name}» ({model_used or 'ai'})",
    )
    resp = serialize_place(place, db=db)
    resp.model_used = model_used
    return resp
