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

from app.models import ElevationCache, utc_now
from app.services.kml_importer import haversine_meters

OPEN_METEO_ELEVATION_URL = "https://api.open-meteo.com/v1/elevation"
BASE_WALK_SPEED_M_PER_MIN = 3500.0 / 60.0  # 3.5 км/ч (~58.33 м/мин)
WALK_PATH_FACTOR = 1.25
STEEP_DOWNHILL_GRADE_THRESHOLD = 0.08  # 8% уклон

# Оффлайн-справочник известных высот (м над ур. моря) для ключевых парковок и замков Словакии
KNOWN_SLOVAKIA_ELEVATIONS: list[tuple[float, float, float]] = [
    (48.8912, 18.0465, 222.0),  # 1.5a Верхняя парковка Brezina (Тренчин)
    (48.8941, 18.0447, 264.0),  # 1.5 Тренчинский замок (+42 м)
    (48.8960, 18.0453, 211.0),  # 1.6 Центр Тренчина (-53 м от замка)
    (48.7779, 18.5767, 294.0),  # 1.9а Парковка Бойнице
    (48.7802, 18.5775, 322.0),  # 1.9б Замок Бойнице (+28 м)
    (48.7901, 17.8969, 202.0),  # 1.4а Парковка Бецков
    (48.7915, 17.8973, 245.0),  # 1.4 Замок Бецков (+43 м)
    (49.2593, 19.3594, 498.0),  # 3.1а Парковка Оравский град
    (49.2616, 19.3588, 562.0),  # 3.1 Оравский град (+64 м)
    (48.9985, 20.7703, 594.0),  # 4.3в Верхняя парковка Спишский Град
    (48.9994, 20.7675, 632.0),  # 4.3 Спишский Град (+38 м)
    (48.3951, 17.3324, 330.0),  # 7.2а Парковка Червени-Камень
    (48.3916, 17.3355, 344.0),  # 7.2 Замок Червени-Камень (+14 м)
    (48.1754, 16.9792, 144.0),  # 7.6а Парковка Девин
    (48.1739, 16.9781, 182.0),  # 7.6 Замок Девин (+38 м)
]


def build_elevation_key(lat: float, lng: float) -> str:
    """Формирует строковый ключ кэша высоты с точностью до 4 знаков (~11 м)."""
    return f"{lat:.4f},{lng:.4f}"


def _lookup_offline_elevation(lat: float, lng: float) -> float | None:
    """Ищет известную высоту точки в оффлайн-справочнике Словакии (в радиусе 180 м)."""
    for k_lat, k_lng, elev in KNOWN_SLOVAKIA_ELEVATIONS:
        if haversine_meters(lat, lng, k_lat, k_lng) <= 180.0:
            return elev
    return None


def get_cached_elevation(db: Session | None, lat: float, lng: float) -> float | None:
    """Читает сохраненную высоту над уровнем моря из SQLite (`ElevationCache`)."""
    if db is None:
        return None
    key = build_elevation_key(lat, lng)
    row = db.query(ElevationCache).filter(ElevationCache.coord_key == key).first()
    return float(row.elevation_m) if row else None


def save_cached_elevation(
    db: Session | None, lat: float, lng: float, elevation_m: float
) -> None:
    """Сохраняет высоту точки над уровнем моря в таблицу `ElevationCache` (SQLite)."""
    if db is None:
        return
    key = build_elevation_key(lat, lng)
    row = db.query(ElevationCache).filter(ElevationCache.coord_key == key).first()
    if not row:
        row = ElevationCache(
            coord_key=key,
            elevation_m=float(elevation_m),
            updated_at=utc_now(),
        )
        db.add(row)
    else:
        row.elevation_m = float(elevation_m)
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

    off1 = h1 if h1 is not None else (_lookup_offline_elevation(lat1, lng1) or 250.0)
    off2 = h2 if h2 is not None else (_lookup_offline_elevation(lat2, lng2) or 250.0)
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
        slope_warning = f"↗ Подъем +{elev_int} м"
    elif elev_int <= -5:
        slope_warning = f"↘ Спуск {elev_int} м"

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
) -> dict[str, Any]:
    """Полный расчет пешего перехода между двумя координатами с запросом высот Open-Meteo."""
    raw_hav_m = haversine_meters(lat1, lng1, lat2, lng2)
    walk_dist_m = raw_hav_m * WALK_PATH_FACTOR
    h1, h2 = await fetch_pair_elevations(db, lat1, lng1, lat2, lng2)
    return compute_walking_minutes_and_slope(walk_dist_m, h1, h2)
