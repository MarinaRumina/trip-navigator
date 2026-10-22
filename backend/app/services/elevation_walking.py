"""Сервис расчета пеших переходов с учетом рельефа (Open-Meteo Elevation API) и темпа группы.

Реализует:
- Запрос высоты над уровнем моря ($H_1, H_2$) через бесплатный API
  `https://api.open-meteo.com/v1/elevation?latitude={lat1},{lat2}&longitude={lng1},{lng2}`
  с кэшированием в SQLite (`ElevationCache`) и оффлайн-фолбэком по высотам Словакии.
- Модифицированное правило Нейсмита для спокойного темпа группы (4 взрослых, включая участника 74 лет):
  * Базовая скорость по ровному рельефу: $3.5\\text{ км/ч}$ ($\\approx 58.33\\text{ м/мин}$).
  * Подъем в гору ($\\Delta H = H_2 - H_1 > 0$): $+2.5\\text{ минуты}$ на каждые $10\\text{ м}$ набора высоты.
  * Крутой спуск с горы ($\\Delta H < 0$, уклон $> 8\\%$): $+1.0\\text{ минута}$ на каждые $15\\text{ м}$ сброса высоты.
"""

from typing import Any
import httpx
from sqlalchemy.orm import Session

from app.database import create_session_for_trip
from app.models import ElevationCache, Place, utc_now
from app.services.kml_importer import haversine_meters

OPEN_METEO_ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"
BASE_WALK_SPEED_M_PER_MIN = 3500.0 / 60.0  # 3.5 км/ч (~58.33 м/мин)
WALK_PATH_FACTOR = 1.25
STEEP_DOWNHILL_GRADE_THRESHOLD = 0.08  # 8% уклон

_MEMORY_ELEVATION_CACHE: dict[str, float] = {}


def build_elevation_key(lat: float, lng: float) -> str:
    """Формирует строковый ключ кэша высоты с точностью до 4 знаков (~11 м)."""
    return f"{lat:.4f},{lng:.4f}"


def get_cached_elevation(db: Session | None, lat: float, lng: float) -> float | None:
    """Читает сохраненную высоту над уровнем моря из памяти или SQLite (`ElevationCache`)."""
    key = build_elevation_key(lat, lng)
    if key in _MEMORY_ELEVATION_CACHE:
        return _MEMORY_ELEVATION_CACHE[key]
    if db is None:
        return None
    row = db.query(ElevationCache).filter(ElevationCache.coord_key == key).first()
    if row is not None:
        val = float(row.elevation_m)
        _MEMORY_ELEVATION_CACHE[key] = val
        return val
    return None


def save_cached_elevation(
    db: Session | None, lat: float, lng: float, elevation_m: float
) -> None:
    """Сохраняет высоту точки над уровнем моря в память и таблицу `ElevationCache` (SQLite)."""
    key = build_elevation_key(lat, lng)
    val = float(elevation_m)
    _MEMORY_ELEVATION_CACHE[key] = val
    if db is None:
        return
    row = db.query(ElevationCache).filter(ElevationCache.coord_key == key).first()
    if not row:
        row = ElevationCache(
            coord_key=key,
            elevation_m=val,
            updated_at=utc_now(),
        )
        db.add(row)
    else:
        row.elevation_m = val
        row.updated_at = utc_now()
    db.commit()


async def fetch_pair_elevations(
    db: Session | None,
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
) -> tuple[float, float]:
    """Возвращает высоты $(H_1, H_2)$ в метрах над уровнем моря через кэш SQLite или Open-Meteo API.

    Args:
        db (Session | None): Сессия базы данных для кэширования.
        lat1 (float): Широта начальной точки.
        lng1 (float): Долгота начальной точки.
        lat2 (float): Широта конечной точки.
        lng2 (float): Долгота конечной точки.

    Returns:
        tuple[float, float]: Кортеж высот `(h1_meters, h2_meters)`.
    """
    h1 = get_cached_elevation(db, lat1, lng1)
    h2 = get_cached_elevation(db, lat2, lng2)
    if h1 is not None and h2 is not None:
        return h1, h2

    url = (
        f"{OPEN_METEO_ELEVATION_URL}"
        f"?latitude={lat1:.5f},{lat2:.5f}&longitude={lng1:.5f},{lng2:.5f}"
    )
    try:
        async with httpx.AsyncClient(timeout=3.5) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            elevs = data.get("elevation")
            if isinstance(elevs, list) and len(elevs) >= 2:
                val1 = float(elevs[0])
                val2 = float(elevs[1])
                save_cached_elevation(db, lat1, lng1, val1)
                save_cached_elevation(db, lat2, lng2, val2)
                return val1, val2
    except Exception:
        pass

    fallback_h = h1 if h1 is not None else (h2 if h2 is not None else 0.0)
    off1 = h1 if h1 is not None else fallback_h
    off2 = h2 if h2 is not None else fallback_h
    return off1, off2


def compute_walking_minutes_and_slope(
    distance_meters: float,
    h1_m: float,
    h2_m: float,
) -> dict[str, Any]:
    """Вычисляет время пешего перехода (мин), набор/сброс высоты и предупреждение об уклоне.

    Формула:
    - Базовая скорость: $3.5\\text{ км/ч}$ ($58.33\\text{ м/мин}$).
    - Подъем ($\\Delta H > 0$): $+2.5\\text{ мин}$ на каждые $10\\text{ м}$ набора высоты.
    - Крутой спуск ($\\Delta H < 0$, уклон $> 8\\%$): $+1.0\\text{ мин}$ на каждые $15\\text{ м}$ сброса высоты.

    Args:
        distance_meters (float): Протяженность пешего перехода в метрах.
        h1_m (float): Высота точки отправления в метрах.
        h2_m (float): Высота точки назначения в метрах.

    Returns:
        dict[str, Any]: Словарь с `walk_min`, `distance_km`, `elevation_gain_m`, `slope_warning`.
    """
    safe_dist_m = max(0.0, float(distance_meters))
    delta_h = float(h2_m) - float(h1_m)
    elev_int = int(round(delta_h))

    if safe_dist_m <= 10.0 and abs(delta_h) < 3.0:
        return {
            "walk_min": 0,
            "distance_km": round(safe_dist_m / 1000.0, 2),
            "elevation_gain_m": 0,
            "slope_warning": None,
        }

    base_min = safe_dist_m / BASE_WALK_SPEED_M_PER_MIN
    penalty_min = 0.0

    if delta_h > 0:
        penalty_min = (delta_h / 10.0) * 2.5
    elif delta_h < 0:
        grade = abs(delta_h) / max(safe_dist_m, 1.0)
        if grade > STEEP_DOWNHILL_GRADE_THRESHOLD:
            penalty_min = (abs(delta_h) / 15.0) * 1.0

    walk_min = max(1, int(round(base_min + penalty_min)))

    slope_warning: str | None = None
    if elev_int >= 5:
        slope_warning = f"Подъем +{elev_int} м"
    elif elev_int <= -5:
        slope_warning = f"Спуск {elev_int} м"

    return {
        "walk_min": walk_min,
        "distance_km": round(safe_dist_m / 1000.0, 2),
        "elevation_gain_m": elev_int,
        "slope_warning": slope_warning,
    }


async def calculate_walking_leg(
    db: Session | None,
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    h1_override: float | None = None,
    h2_override: float | None = None,
) -> dict[str, Any]:
    """Полный расчет пешего перехода между двумя координатами с приоритетом сохраненных высот из БД (`Place.elevation_m`)."""
    raw_hav_m = haversine_meters(lat1, lng1, lat2, lng2)
    walk_dist_m = raw_hav_m * WALK_PATH_FACTOR
    if h1_override is not None and h2_override is not None:
        return compute_walking_minutes_and_slope(
            walk_dist_m, float(h1_override), float(h2_override)
        )
    h1, h2 = await fetch_pair_elevations(db, lat1, lng1, lat2, lng2)
    return compute_walking_minutes_and_slope(
        walk_dist_m,
        float(h1_override) if h1_override is not None else h1,
        float(h2_override) if h2_override is not None else h2,
    )


async def backfill_places_elevations(
    trip_slug: str,
    place_ids: list[int] | None = None,
) -> int:
    """Пакетно заполняет и сохраняет высоты `Place.elevation_m` в БД для точек поездки.

    Если высота уже есть в `ElevationCache` или `_MEMORY_ELEVATION_CACHE`, записывает её сразу.
    Для остальных точек делает пакетный запрос (до 80 координат за раз) к Open-Meteo Elevation API.

    Args:
        trip_slug (str): Идентификатор поездки.
        place_ids (list[int] | None): Опциональный список конкретных ID точек (например, при создании или `dragend`).

    Returns:
        int: Количество точек, для которых была сохранена высота `elevation_m`.
    """
    updated_count = 0
    with create_session_for_trip(trip_slug) as db:
        query = db.query(Place)
        if place_ids:
            query = query.filter(Place.id.in_(place_ids))
        else:
            query = query.filter(Place.elevation_m.is_(None))
        places_to_fill = query.all()
        if not places_to_fill:
            return 0

        missing_network: list[Place] = []
        for pl in places_to_fill:
            cached = get_cached_elevation(db, pl.lat, pl.lng)
            if cached is not None:
                pl.elevation_m = float(cached)
                updated_count += 1
            else:
                missing_network.append(pl)

        if updated_count > 0:
            db.commit()

        batch_size = 80
        for start_i in range(0, len(missing_network), batch_size):
            batch = missing_network[start_i : start_i + batch_size]
            lats_str = ",".join(f"{p.lat:.5f}" for p in batch)
            lngs_str = ",".join(f"{p.lng:.5f}" for p in batch)
            url = f"{OPEN_METEO_ELEVATION_URL}?latitude={lats_str}&longitude={lngs_str}"
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.get(url)
                    resp.raise_for_status()
                    data = resp.json()
                    elevs = data.get("elevation")
                    if isinstance(elevs, list) and len(elevs) == len(batch):
                        for pl, elev_val in zip(batch, elevs):
                            if elev_val is not None:
                                val = float(elev_val)
                                pl.elevation_m = val
                                save_cached_elevation(db, pl.lat, pl.lng, val)
                                updated_count += 1
                        db.commit()
            except Exception:
                continue

    return updated_count
