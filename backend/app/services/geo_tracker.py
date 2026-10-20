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


async def reverse_geocode_nominatim(lat: float, lng: float) -> dict[str, Any]:
    """Выполняет обратное геокодирование координат через OpenStreetMap Nominatim.

    Определяет человекочитаемое название места и проверяет теги OSM на принадлежность
    к автозаправкам (`amenity=fuel`) или придорожным сервисам (`highway=services`).

    Args:
        lat (float): Широта точки.
        lng (float): Долгота точки.

    Returns:
        dict[str, Any]: Словарь `{"name": str, "is_ignored_poi": bool, "category": str, "type": str}`.
    """
    url = f"{NOMINATIM_BASE_URL}/reverse"
    params = {
        "lat": f"{lat:.6f}",
        "lon": f"{lng:.6f}",
        "format": "jsonv2",
        "accept-language": "ru",
    }
    headers = {"User-Agent": "TripPilot-Slovakia2026/1.0"}

    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(url, params=params, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            category = (data.get("category") or data.get("class") or "").lower()
            osm_type = (data.get("type") or "").lower()
            is_ignored = (category == "amenity" and osm_type == "fuel") or (
                category == "highway"
                and osm_type in ("services", "rest_area", "traffic_signals")
            )
            display_name = (
                data.get("name")
                or data.get("display_name", "").split(",")[0]
                or f"Остановка ({lat:.4f}, {lng:.4f})"
            )
            return {
                "name": display_name,
                "is_ignored_poi": is_ignored,
                "category": category,
                "type": osm_type,
            }
    except Exception:
        return {
            "name": f"Живописная остановка ({lat:.4f}, {lng:.4f})",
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
