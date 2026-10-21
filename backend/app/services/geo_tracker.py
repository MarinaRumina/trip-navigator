"""Сервис мульти-девайс консенсуса GPS и детекции остановок (Stay-Point Cluster).

Реализует:
- Консенсус геопозиции группы по нескольким телефонам («Марина», «Дима», «Вика», «Светлана»)
  с приоритетом ручной коррекции (`is_manual_override`) и наименьшей погрешности (`accuracy_meters`).
- Алгоритм Stay-Point Cluster: обнаружение удержания координат в радиусе 250 метров
  на протяжении >= 4 минут (240 секунд).
- Сценарий А (Плановая точка <= 250 м): Автоматический Check-in (`status="visited"`, `arrived_at`)
  и автоматический Check-out при удалении > 400 м (`departed_at`, `actual_duration_min`).
- Сценарий Б (Незапланированная остановка): Строгая дедупликация в радиусе 350 метров
  по всем статусам `UnconfirmedStop` (`"pending"`, `"promoted_to_place"`, `"discarded"`) и `Place`
  до тех пор, пока группа не отъедет дальше 1 км (1000 м), плюс фильтрация АЗС через Nominatim.
"""

from datetime import datetime, timedelta
import re
from typing import Any
import httpx
from sqlalchemy.orm import Session

from app.config import NOMINATIM_BASE_URL
from app.models import DeviceLocation, GpsPing, Place, UnconfirmedStop, utc_now
from app.services.kml_importer import haversine_meters

STAY_CLUSTER_RADIUS_METERS = 250.0
DEDUP_STOP_RADIUS_METERS = 350.0
DEDUP_RESET_DISTANCE_METERS = 1000.0
STAY_CLUSTER_MIN_SECONDS = 240  # 4 минуты
DEPARTURE_RADIUS_METERS = 400.0

_ROAD_REF_RE = re.compile(r"^(?:[DIER]\d+[a-zA-Z]?|[I]{1,3}/\d+[a-zA-Z]?|\d{1,5}[a-zA-Z]?)$", re.IGNORECASE)


def format_nominatim_place_description(
    data: dict[str, Any], lat: float, lng: float
) -> dict[str, str]:
    """Форматирует ответ Nominatim `/reverse` в понятное человеку описание места с категорией.

    Никогда не возвращает голые цифры вроде `"1753"` или просто номер дома:
    - Для дорог и трасс возвращает: `"Дорога / Трасса № 1753 (в районе Cimenná)"` или `"Автобан D1 (участок возле Тренчина)"`.
    - Для зданий и адресов возвращает: `"Адрес: ул. Главная 12, Бойнице"`.
    - Для POI (замки, костелы, кафе, площади, фонтаны, ТЦ, музеи, смотровые) добавляет префикс категории:
      `"Достопримечательность / Замок: Бецков (Beckov)"`, `"Кафе / Ресторан: Koliba (Бойнице)"` и т.д.

    Args:
        data (dict[str, Any]): Сырой JSON-ответ от Nominatim `/reverse`.
        lat (float): Широта точки.
        lng (float): Долгота точки.

    Returns:
        dict[str, str]: Словарь с ключами `formatted_title`, `place_type_label`, `category`, `type`.
    """
    category = str(data.get("category") or data.get("class") or "").lower().strip()
    osm_type = str(data.get("type") or "").lower().strip()
    addresstype = str(data.get("addresstype") or "").lower().strip()
    raw_name = str(data.get("name") or "").strip()
    addr = data.get("address") if isinstance(data.get("address"), dict) else {}
    extratags = data.get("extratags") if isinstance(data.get("extratags"), dict) else {}

    locality = (
        addr.get("city")
        or addr.get("town")
        or addr.get("village")
        or addr.get("municipality")
        or addr.get("hamlet")
        or addr.get("suburb")
        or addr.get("county")
        or ""
    ).strip()
    road = (
        addr.get("road")
        or addr.get("pedestrian")
        or addr.get("footway")
        or addr.get("path")
        or ""
    ).strip()
    house_number = str(addr.get("house_number") or "").strip()
    road_ref = str(extratags.get("ref") or addr.get("road_reference") or "").strip()

    candidate_road_code = raw_name or road or road_ref
    is_bare_road_number = bool(
        candidate_road_code and _ROAD_REF_RE.match(candidate_road_code)
    )

    # 1. Дорога / Трасса / Автомагистраль (или голый номер дороги вроде "1753")
    if (
        category == "highway"
        or addresstype == "road"
        or (is_bare_road_number and not house_number and category not in ("amenity", "tourism", "historic", "shop"))
    ):
        if osm_type in ("motorway", "trunk") or candidate_road_code.upper().startswith(("D", "R", "E")):
            place_type_label = "Автомагистраль / Трасса"
            road_title = f"Автобан {candidate_road_code}" if candidate_road_code else "Автомагистраль"
        elif is_bare_road_number or candidate_road_code.isdigit():
            place_type_label = "Дорога / Трасса"
            road_title = f"Дорога / Трасса № {candidate_road_code}"
        elif road and not house_number:
            place_type_label = "Дорога / Улица"
            road_title = f"Улица / Дорога: {road}"
        else:
            place_type_label = "Дорога / Трасса"
            road_title = f"Дорога / Трасса: {candidate_road_code or f'{lat:.3f}, {lng:.3f}'}"

        if locality and locality.lower() not in road_title.lower():
            formatted_title = f"{road_title} (в районе {locality})"
        else:
            formatted_title = road_title

        return {
            "formatted_title": formatted_title,
            "place_type_label": place_type_label,
            "category": category,
            "type": osm_type,
        }

    # 2. Определение категории конкретного места / POI (сначала по точному osm_type/category, затем по ключевым словам)
    poi_label = ""
    name_low = raw_name.lower()
    if osm_type in ("restaurant", "cafe", "fast_food", "bar", "pub", "biergarten", "food_court", "ice_cream"):
        poi_label = "Кафе / Ресторан"
    elif osm_type in ("castle", "fort", "palace", "ruins"):
        poi_label = "Достопримечательность / Замок"
    elif osm_type in ("place_of_worship", "church", "cathedral", "chapel", "monastery"):
        poi_label = "Костел / Храм"
    elif osm_type in ("townhall", "square", "public_building", "courthouse"):
        poi_label = "Площадь / Ратуша"
    elif osm_type in ("fountain", "monument", "memorial", "statue", "artwork"):
        poi_label = "Фонтан / Памятник"
    elif category == "shop" or osm_type in ("mall", "supermarket", "department_store", "marketplace", "convenience"):
        poi_label = "Торговый центр / Магазин"
    elif osm_type in ("museum", "gallery", "arts_centre"):
        poi_label = "Музей / Галерея"
    elif osm_type in ("viewpoint", "peak", "waterfall", "cave_entrance", "park", "garden", "nature_reserve", "spring"):
        poi_label = "Смотровая / Природа"
    elif osm_type in ("hotel", "guest_house", "hostel", "motel", "chalet", "apartment"):
        poi_label = "Отель / Ночлег"
    elif osm_type == "parking":
        poi_label = "Парковка"
    elif any(w in name_low for w in ("koliba", "колыба", "salaš", "салаш", "kaviareň", "кафе", "ресторан", "bistro")):
        poi_label = "Кафе / Ресторан"
    elif any(w in name_low for w in ("костел", "kostol", "chrám", "церковь", "собор", "каплица", "synag")):
        poi_label = "Костел / Храм"
    elif any(w in name_low for w in ("námestie", "площадь", "radnica", "ратуша", "мэрия")):
        poi_label = "Площадь / Ратуша"
    elif any(w in name_low for w in ("фонтан", "fontána", "памятник", "монумент")):
        poi_label = "Фонтан / Памятник"
    elif re.search(r"\b(?:замок|град|hrad|zámok|крепость)\b", name_low):
        poi_label = "Достопримечательность / Замок"
    elif category in ("tourism", "historic", "leisure", "amenity") and raw_name and not raw_name.isdigit():
        poi_label = "Достопримечательность"

    if poi_label and raw_name and not raw_name.isdigit():
        suffix = f" ({locality})" if locality and locality.lower() not in raw_name.lower() else ""
        return {
            "formatted_title": f"{poi_label}: {raw_name}{suffix}",
            "place_type_label": poi_label,
            "category": category,
            "type": osm_type,
        }

    # 3. Здание / Номер дома / Полный адрес
    if house_number or road or category == "building" or addresstype in ("building", "house", "place"):
        place_type_label = "Адрес"
        if road and house_number:
            street_part = f"{road} {house_number}"
        elif road:
            street_part = road
        elif house_number and locality:
            street_part = f"д. {house_number}"
        else:
            street_part = raw_name if (raw_name and not raw_name.isdigit()) else ""

        if street_part and locality and locality.lower() not in street_part.lower():
            formatted_title = f"Адрес: {street_part}, {locality}"
        elif street_part:
            formatted_title = f"Адрес: {street_part}"
        elif locality:
            formatted_title = f"Населенный пункт: {locality}"
            place_type_label = "Населенный пункт"
        else:
            formatted_title = f"Точка на карте ({lat:.3f}, {lng:.3f})"
            place_type_label = "Координаты"

        return {
            "formatted_title": formatted_title,
            "place_type_label": place_type_label,
            "category": category,
            "type": osm_type,
        }

    # 4. Населенный пункт, деревня или общий топоним
    fallback_title = raw_name if (raw_name and not raw_name.isdigit()) else locality
    if not fallback_title:
        first_chunk = str(data.get("display_name") or "").split(",")[0].strip()
        if first_chunk and not first_chunk.isdigit():
            fallback_title = first_chunk

    if fallback_title:
        place_type_label = "Населенный пункт" if locality else "Локация"
        return {
            "formatted_title": f"{place_type_label}: {fallback_title}",
            "place_type_label": place_type_label,
            "category": category,
            "type": osm_type,
        }

    return {
        "formatted_title": f"Точка на карте ({lat:.3f}, {lng:.3f})",
        "place_type_label": "Координаты",
        "category": category,
        "type": osm_type,
    }


async def reverse_geocode_nominatim(lat: float, lng: float) -> dict[str, Any]:
    """Выполняет обратное геокодирование координат через OpenStreetMap Nominatim.

    Определяет человекочитаемое название места (с категорией/типом объекта) и проверяет
    теги OSM на принадлежность к автозаправкам (`amenity=fuel`) или сервисам (`highway=services`).

    Args:
        lat (float): Широта точки.
        lng (float): Долгота точки.

    Returns:
        dict[str, Any]: Словарь `{"name": str, "formatted_title": str, "place_type_label": str, "is_ignored_poi": bool, "category": str, "type": str}`.
    """
    url = f"{NOMINATIM_BASE_URL}/reverse"
    params = {
        "lat": f"{lat:.6f}",
        "lon": f"{lng:.6f}",
        "format": "jsonv2",
        "extratags": "1",
        "namedetails": "1",
        "zoom": "18",
        "accept-language": "ru,sk",
    }
    headers = {"User-Agent": "TripPilot-Slovakia2026/1.0"}

    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            formatted = format_nominatim_place_description(data, lat, lng)
            category = formatted["category"]
            osm_type = formatted["type"]
            is_ignored = (category == "amenity" and osm_type == "fuel") or (
                category == "highway"
                and osm_type in ("services", "rest_area", "traffic_signals")
            )
            return {
                "name": formatted["formatted_title"],
                "formatted_title": formatted["formatted_title"],
                "place_type_label": formatted["place_type_label"],
                "is_ignored_poi": is_ignored,
                "category": category,
                "type": osm_type,
            }
    except Exception:
        fallback = f"Точка на карте ({lat:.3f}, {lng:.3f})"
        return {
            "name": fallback,
            "formatted_title": fallback,
            "place_type_label": "Координаты",
            "is_ignored_poi": False,
            "category": "",
            "type": "",
        }


def get_consensus_location(db: Session) -> DeviceLocation | None:
    """Вычисляет согласованную (консенсусную) геопозицию семьи по данным всех устройств.

    Args:
        db (Session): Активная сессия БД поездки.

    Returns:
        DeviceLocation | None: Лучшая геопозиция группы или `None`, если пингов еще нет.
    """
    devices = db.query(DeviceLocation).all()
    if not devices:
        return None

    newest_time = max(d.updated_at for d in devices if d.updated_at)
    fresh_cutoff = newest_time - timedelta(minutes=15)
    fresh_devices = [
        d for d in devices if d.updated_at and d.updated_at >= fresh_cutoff
    ]

    manual_overrides = [d for d in fresh_devices if d.is_manual_override]
    if manual_overrides:
        return max(manual_overrides, key=lambda d: d.updated_at)

    return min(
        fresh_devices or devices,
        key=lambda d: (d.accuracy_meters, -d.updated_at.timestamp()),
    )


def _has_moved_beyond_reset_radius(
    db: Session, stop: UnconfirmedStop, current_time: datetime
) -> bool:
    """Проверяет, отъезжала ли группа дальше 1 км от остановки после `stop.ended_at`.

    Args:
        db (Session): Сессия БД поездки.
        stop (UnconfirmedStop): Ранее зафиксированная остановка.
        current_time (datetime): Время текущего пинга.

    Returns:
        bool: `True`, если после `stop.ended_at` был зафиксирован пинг дальше 1000 м.
    """
    if not stop.ended_at or current_time <= stop.ended_at:
        return False
    pings_after = (
        db.query(GpsPing)
        .filter(
            GpsPing.timestamp > stop.ended_at,
            GpsPing.timestamp <= current_time,
        )
        .all()
    )
    return any(
        haversine_meters(p.lat, p.lng, stop.lat, stop.lng)
        > DEDUP_RESET_DISTANCE_METERS
        for p in pings_after
    )


async def process_gps_ping(
    db: Session,
    user_name: str,
    lat: float,
    lng: float,
    accuracy_meters: float = 15.0,
    is_manual_override: bool = False,
    ping_time: datetime | None = None,
) -> dict[str, Any]:
    """Обрабатывает входящий GPS-пинг, обновляет консенсус и дедуплицирует Stay-Point кластеры.

    Если в радиусе 350 м уже есть `Place` или `UnconfirmedStop` в любом статусе
    (`"pending"`, `"promoted_to_place"`, `"discarded"`) и группа не уезжала дальше 1 км,
    дубликат не создается ни с одного устройства.

    Args:
        db (Session): Сессия БД поездки.
        user_name (str): Имя участника.
        lat (float): Широта.
        lng (float): Долгота.
        accuracy_meters (float): Погрешность GPS в метрах.
        is_manual_override (bool): Признак ручной корректировки позиции.
        ping_time (datetime | None): Время фиксации пинга.

    Returns:
        dict[str, Any]: Результат обработки с консенсусом и событиями чекина/остановок.
    """
    now = (ping_time or utc_now()).replace(tzinfo=None)

    dev = (
        db.query(DeviceLocation)
        .filter(DeviceLocation.user_name == user_name)
        .first()
    )
    if not dev:
        dev = DeviceLocation(
            user_name=user_name,
            lat=lat,
            lng=lng,
            accuracy_meters=accuracy_meters,
            is_manual_override=is_manual_override,
            updated_at=now,
        )
        db.add(dev)
    else:
        dev.lat = lat
        dev.lng = lng
        dev.accuracy_meters = accuracy_meters
        dev.is_manual_override = is_manual_override
        dev.updated_at = now

    db.add(
        GpsPing(
            user_name=user_name,
            lat=lat,
            lng=lng,
            accuracy_meters=accuracy_meters,
            timestamp=now,
        )
    )
    db.flush()

    checked_out_places: list[int] = []
    active_visits = (
        db.query(Place)
        .filter(
            Place.status == "visited",
            Place.arrived_at.isnot(None),
            Place.departed_at.is_(None),
        )
        .all()
    )
    for place in active_visits:
        dist = haversine_meters(lat, lng, place.lat, place.lng)
        if dist > DEPARTURE_RADIUS_METERS and now > place.arrived_at:
            place.departed_at = now
            place.actual_duration_min = max(
                1, int((now - place.arrived_at).total_seconds() // 60)
            )
            checked_out_places.append(place.id)

    window_start = now - timedelta(minutes=60)
    recent_pings = (
        db.query(GpsPing)
        .filter(GpsPing.user_name == user_name, GpsPing.timestamp >= window_start)
        .order_by(GpsPing.timestamp.desc())
        .all()
    )

    cluster_pings: list[GpsPing] = []
    for p in recent_pings:
        if haversine_meters(lat, lng, p.lat, p.lng) <= STAY_CLUSTER_RADIUS_METERS:
            cluster_pings.append(p)
        else:
            break

    auto_checked_in_place: Place | None = None
    unconfirmed_stop: UnconfirmedStop | None = None

    if len(cluster_pings) >= 2:
        earliest_ping = cluster_pings[-1]
        duration_sec = (now - earliest_ping.timestamp).total_seconds()
        if duration_sec >= STAY_CLUSTER_MIN_SECONDS:
            cluster_lat = sum(x.lat for x in cluster_pings) / len(cluster_pings)
            cluster_lng = sum(x.lng for x in cluster_pings) / len(cluster_pings)
            duration_min = max(4, int(duration_sec // 60))

            all_places = db.query(Place).all()
            matched_place_250 = next(
                (
                    pl
                    for pl in all_places
                    if haversine_meters(cluster_lat, cluster_lng, pl.lat, pl.lng)
                    <= STAY_CLUSTER_RADIUS_METERS
                ),
                None,
            )
            any_place_within_350 = any(
                haversine_meters(cluster_lat, cluster_lng, pl.lat, pl.lng)
                <= DEDUP_STOP_RADIUS_METERS
                for pl in all_places
            )

            if matched_place_250:
                if (
                    matched_place_250.status != "visited"
                    or matched_place_250.arrived_at is None
                ):
                    matched_place_250.status = "visited"
                    matched_place_250.arrived_at = earliest_ping.timestamp
                    matched_place_250.departed_at = None
                    matched_place_250.updated_by = user_name
                    auto_checked_in_place = matched_place_250
            elif not any_place_within_350:
                all_stops = (
                    db.query(UnconfirmedStop)
                    .order_by(UnconfirmedStop.ended_at.desc(), UnconfirmedStop.id.desc())
                    .all()
                )
                nearby_stop = next(
                    (
                        s
                        for s in all_stops
                        if haversine_meters(cluster_lat, cluster_lng, s.lat, s.lng)
                        <= DEDUP_STOP_RADIUS_METERS
                    ),
                    None,
                )

                if nearby_stop and not _has_moved_beyond_reset_radius(
                    db, nearby_stop, now
                ):
                    nearby_stop.ended_at = now
                    nearby_stop.duration_min = max(
                        nearby_stop.duration_min,
                        int((now - nearby_stop.started_at).total_seconds() // 60),
                    )
                    if nearby_stop.status == "pending":
                        unconfirmed_stop = nearby_stop
                else:
                    geo_info = await reverse_geocode_nominatim(cluster_lat, cluster_lng)
                    if not geo_info.get("is_ignored_poi", False):
                        unconfirmed_stop = UnconfirmedStop(
                            lat=cluster_lat,
                            lng=cluster_lng,
                            started_at=earliest_ping.timestamp,
                            ended_at=now,
                            duration_min=duration_min,
                            suggested_name=geo_info.get("name"),
                            status="pending",
                            detected_by_user=user_name,
                        )
                        db.add(unconfirmed_stop)

    db.commit()
    consensus = get_consensus_location(db)

    return {
        "consensus": {
            "user_name": consensus.user_name,
            "lat": consensus.lat,
            "lng": consensus.lng,
            "accuracy_meters": consensus.accuracy_meters,
            "is_manual_override": consensus.is_manual_override,
        }
        if consensus
        else None,
        "auto_checked_in_place_id": auto_checked_in_place.id
        if auto_checked_in_place
        else None,
        "auto_checked_in_place_name": auto_checked_in_place.name
        if auto_checked_in_place
        else None,
        "checked_out_place_ids": checked_out_places,
        "unconfirmed_stop_id": unconfirmed_stop.id if unconfirmed_stop else None,
    }
