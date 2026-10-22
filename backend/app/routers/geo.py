"""Роутер FastAPI для GPS-трекинга, Stay-Point остановок, сохранения парковки и геопоиска.

Содержит эндпоинты:
- `POST /api/trips/{trip_slug}/gps-ping` — прием координат телефона и запуск Stay-Point детектора.
- `GET /api/trips/{trip_slug}/gps-state` — текущая позиция семьи, все телефоны, парковка и буфер остановок.
- `POST /api/trips/{trip_slug}/unconfirmed-stops/{stop_id}/promote` — превращение остановки в посещенную точку.
- `POST /api/trips/{trip_slug}/unconfirmed-stops/{stop_id}/discard` — отклонение случайной остановки.
- `POST /api/trips/{trip_slug}/parking` — сохранение пина «Где мы припарковались» с маршрутом пешком.
"""

from datetime import datetime, timedelta, timezone
import json
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import get_trip_dir
from app.database import get_db, log_audit
from app.models import DeviceLocation, Place, UnconfirmedStop, utc_now
from app.routers.places import serialize_place
from app.schemas import (
    GpsPingRequest,
    PlaceResponse,
    ReverseGeocodeResponse,
    UnconfirmedStopResponse,
)
from app.services.geo_tracker import (
    get_consensus_location,
    process_gps_ping,
    reverse_geocode_nominatim,
)
from app.services.kml_importer import slugify
from app.services.place_metadata import enrich_place_metadata


router = APIRouter(prefix="/api/trips/{trip_slug}", tags=["Geo & Tracking"])


@router.post("/gps-ping")
async def gps_ping_endpoint(
    trip_slug: str,
    payload: GpsPingRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Принимает GPS-пинг участника или ручную коррекцию и возвращает обновленный гео-статус.

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (GpsPingRequest): Координаты, точность и имя участника.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, Any]: Консенсусная геопозиция и события автоматического чекина/остановки.
    """
    return await process_gps_ping(
        db=db,
        user_name=payload.user_name,
        lat=payload.lat,
        lng=payload.lng,
        accuracy_meters=payload.accuracy_meters,
        is_manual_override=payload.is_manual_override,
        ping_time=payload.timestamp,
    )


@router.get("/gps-state")
def get_gps_state(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Возвращает консенсусную геопозицию группы, список всех телефонов, парковку и буфер остановок.

    Args:
        trip_slug (str): Идентификатор поездки.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, Any]: Состояние геопозиции группы и список `unconfirmed_stops`.
    """
    consensus = get_consensus_location(db)
    devices = db.query(DeviceLocation).all()
    pending_stops = (
        db.query(UnconfirmedStop)
        .filter(UnconfirmedStop.status == "pending")
        .order_by(UnconfirmedStop.started_at.desc())
        .all()
    )
    parking_place = (
        db.query(Place)
        .filter(Place.layer_category == "parking")
        .order_by(Place.updated_at.desc())
        .first()
    )

    return {
        "consensus": {
            "user_name": consensus.user_name,
            "lat": consensus.lat,
            "lng": consensus.lng,
            "accuracy_meters": consensus.accuracy_meters,
            "is_manual_override": consensus.is_manual_override,
            "updated_at": consensus.updated_at.isoformat() if consensus.updated_at else None,
        }
        if consensus
        else None,
        "devices": [
            {
                "user_name": d.user_name,
                "lat": d.lat,
                "lng": d.lng,
                "accuracy_meters": d.accuracy_meters,
                "is_manual_override": d.is_manual_override,
                "updated_at": d.updated_at.isoformat() if d.updated_at else None,
            }
            for d in devices
        ],
        "unconfirmed_stops": [
            UnconfirmedStopResponse.model_validate(s) for s in pending_stops
        ],
        "parking": serialize_place(parking_place) if parking_place else None,
    }


@router.post("/unconfirmed-stops/{stop_id}/promote", response_model=PlaceResponse)
def promote_unconfirmed_stop(
    trip_slug: str,
    stop_id: int,
    payload: dict[str, Any] | None = None,
    db: Session = Depends(get_db),
) -> PlaceResponse:
    """Превращает обнаруженный 4+ минутный кластер остановки в посещенную точку маршрута.

    Создает запись `Place` (`is_unplanned=True`, `status="visited"`) и файл `places/{slug}.md`.

    Args:
        trip_slug (str): Идентификатор поездки.
        stop_id (int): ID записи в таблице `UnconfirmedStop`.
        payload (dict[str, Any] | None): Опциональные `name`, `day_number` и `user_name`.
        db (Session): Сессия базы данных поездки.

    Returns:
        PlaceResponse: Созданная посещенная точка маршрута.
    """
    stop = db.query(UnconfirmedStop).filter(UnconfirmedStop.id == stop_id).first()
    if not stop:
        raise HTTPException(status_code=404, detail="Незапланированная остановка не найдена")

    body = payload or {}
    name = body.get("name") or stop.suggested_name or "Живописная остановка"
    day_number = int(body.get("day_number", 1))
    user_name = body.get("user_name") or stop.detected_by_user or "Марина"

    base_slug = f"unplanned_{slugify(name)}"
    slug = base_slug
    existing_slugs = {p.slug for p in db.query(Place).all()}
    counter = 2
    while slug in existing_slugs:
        slug = f"{base_slug}_{counter}"
        counter += 1

    links = [
        {
            "title": "Открыть в Google Maps",
            "url": f"https://www.google.com/maps/search/?api=1&query={stop.lat},{stop.lng}",
        }
    ]
    new_place = Place(
        slug=slug,
        name=name,
        lat=stop.lat,
        lng=stop.lng,
        day_number=day_number,
        sort_order=99,
        layer_category="viewpoint",
        is_optional=True,
        status="visited",
        is_active_in_route=True,
        is_unplanned=True,
        arrived_at=stop.started_at,
        departed_at=stop.ended_at,
        actual_duration_min=stop.duration_min,
        external_links_json=json.dumps(links, ensure_ascii=False),
        created_by=user_name,
        updated_by=user_name,
    )
    stop.status = "promoted_to_place"
    db.add(new_place)
    db.commit()
    db.refresh(new_place)

    md_path = get_trip_dir(trip_slug) / "places" / f"{slug}.md"
    if not md_path.exists():
        md_path.write_text(
            f"# {name}\n\nНезапланированная остановка ({stop.duration_min} мин).\n",
            encoding="utf-8",
        )

    log_audit(db, user_name, "promote_stop", f"Остановка «{name}» сохранена в маршрут")
    return serialize_place(new_place)


@router.post("/unconfirmed-stops/{stop_id}/discard")
def discard_unconfirmed_stop(
    trip_slug: str,
    stop_id: int,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Отклоняет обнаруженную остановку (`status="discarded"`), скрывая её из баннера.

    Args:
        trip_slug (str): Идентификатор поездки.
        stop_id (int): ID остановки.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, str]: Подтверждение отклонения.
    """
    stop = db.query(UnconfirmedStop).filter(UnconfirmedStop.id == stop_id).first()
    if not stop:
        raise HTTPException(status_code=404, detail="Остановка не найдена")
    stop.status = "discarded"
    db.commit()
    return {"status": "discarded"}


@router.post("/parking", response_model=PlaceResponse)
def save_parking_pin(
    trip_slug: str,
    payload: dict[str, Any],
    db: Session = Depends(get_db),
) -> PlaceResponse:
    """Сохраняет или обновляет пин парковки автомобиля («Где мы припарковались»).

    Добавляет прямую ссылку на пешеходный маршрут обратно к автомобилю («Пешком к машине»).

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (dict[str, Any]): Словарь с `lat`, `lng`, `note`, `user_name`.
        db (Session): Сессия БД поездки.

    Returns:
        PlaceResponse: Сохраненная точка парковки.
    """
    lat = float(payload["lat"])
    lng = float(payload["lng"])
    note = payload.get("note") or "Парковка автомобиля"
    user_name = payload.get("user_name") or "Марина"
    duration_min_raw = payload.get("duration_min")
    paid_until_raw = payload.get("paid_until")

    now_ts = utc_now()
    paid_until_dt: datetime | None = None
    if isinstance(paid_until_raw, str) and paid_until_raw.strip():
        try:
            parsed_dt = datetime.fromisoformat(paid_until_raw.replace("Z", "+00:00"))
            if parsed_dt.tzinfo is not None:
                parsed_dt = parsed_dt.astimezone(timezone.utc).replace(tzinfo=None)
            paid_until_dt = parsed_dt
        except Exception:
            paid_until_dt = None
    elif isinstance(duration_min_raw, (int, float)) and int(duration_min_raw) > 0:
        paid_until_dt = now_ts + timedelta(minutes=int(duration_min_raw))

    walking_links = [
        {
            "title": "Пешком к машине (Google Maps)",
            "url": f"https://www.google.com/maps/dir/?api=1&destination={lat},{lng}&travelmode=walking",
        },
        {
            "title": "Пешком к машине (Mapy.cz)",
            "url": f"https://mapy.cz/turisticka?x={lng}&y={lat}&z=17",
        },
    ]

    parking = db.query(Place).filter(Place.layer_category == "parking").first()
    if not parking:
        parking = Place(
            slug="active_parking_pin",
            name=f"Парковка: {note}",
            lat=lat,
            lng=lng,
            day_number=0,
            sort_order=0,
            layer_category="parking",
            status="visited",
            is_active_in_route=False,
            is_unplanned=True,
            arrived_at=now_ts,
            departed_at=paid_until_dt,
            planned_duration_min=int(duration_min_raw) if isinstance(duration_min_raw, (int, float)) and int(duration_min_raw) > 0 else 0,
            user_review=note,
            external_links_json=json.dumps(walking_links, ensure_ascii=False),
            created_by=user_name,
            updated_by=user_name,
        )
        db.add(parking)
    else:
        parking.name = f"Парковка: {note}"
        parking.lat = lat
        parking.lng = lng
        parking.arrived_at = now_ts
        parking.departed_at = paid_until_dt
        parking.planned_duration_min = int(duration_min_raw) if isinstance(duration_min_raw, (int, float)) and int(duration_min_raw) > 0 else 0
        parking.user_review = note
        parking.external_links_json = json.dumps(walking_links, ensure_ascii=False)
        parking.updated_by = user_name
        parking.updated_at = now_ts

    db.commit()
    db.refresh(parking)
    log_audit(db, user_name, "save_parking", f"Сохранена парковка ({lat:.5f}, {lng:.5f})")
    return serialize_place(parking)


@router.get("/reverse-geocode", response_model=ReverseGeocodeResponse)
async def reverse_geocode_point_endpoint(
    trip_slug: str,
    lat: float,
    lng: float,
) -> ReverseGeocodeResponse:
    """Выполняет быстрое обратное геокодирование координат клика на карте через Nominatim (`/reverse`).

    Дополнительно обогащает найденный объект ориентировочным рейтингом Google (`★ 4.8`),
    количеством отзывов, ценовой категорией (`€–€€€`) и рекомендуемым слоем (`suggested_layer_category`).

    Args:
        trip_slug (str): Идентификатор поездки.
        lat (float): Широта выбранной точки.
        lng (float): Долгота выбранной точки.

    Returns:
        ReverseGeocodeResponse: Найденное форматированное название объекта/дороги/адреса и его метаданные.
    """
    _ = trip_slug
    info = await reverse_geocode_nominatim(lat, lng)
    formatted_title = str(info.get("formatted_title") or info.get("name") or "").strip()
    if not formatted_title or formatted_title.startswith("Живописная остановка ("):
        formatted_title = f"Точка на карте ({lat:.3f}, {lng:.3f})"
    place_type_label = str(info.get("place_type_label") or "Локация").strip()
    category = str(info.get("category") or "").lower()
    osm_type = str(info.get("type") or "").lower()

    suggested_layer = "attraction"
    if osm_type in ("parking", "parking_space") or "парковк" in formatted_title.lower():
        suggested_layer = "parking"
    elif osm_type in ("viewpoint", "peak") or "смотров" in place_type_label.lower():
        suggested_layer = "viewpoint"
    elif osm_type in ("cafe", "bakery", "ice_cream", "fast_food") or "кафе" in place_type_label.lower():
        suggested_layer = "snack"
    elif osm_type in ("restaurant", "pub", "biergarten") or "ресторан" in place_type_label.lower():
        suggested_layer = "meal"
    elif osm_type in ("hotel", "guest_house", "chalet", "apartments", "hostel"):
        suggested_layer = "hotel"
    elif osm_type in ("theme_park", "water_park", "spa", "zoo"):
        suggested_layer = "entertainment"
    elif category == "highway" or "дорога" in place_type_label.lower():
        suggested_layer = "waypoint"

    meta = enrich_place_metadata(
        name=formatted_title,
        layer_category=suggested_layer,
        lat=lat,
        lng=lng,
    )

    return ReverseGeocodeResponse(
        name=formatted_title,
        formatted_title=formatted_title,
        place_type_label=place_type_label,
        lat=lat,
        lng=lng,
        category=category,
        type=osm_type,
        suggested_layer_category=suggested_layer,
        rating=float(meta["rating"]) if meta["rating"] is not None else None,
        reviews_count=int(meta["reviews_count"]) if meta["reviews_count"] is not None else None,
        price_level=str(meta["price_level"]) if meta["price_level"] else None,
        has_wc=bool(meta.get("has_wc", False)),
        has_coffee=bool(meta.get("has_coffee", False)),
    )

