"""Сервис синхронизации маршрутизации с правилами `context.md` (обход автобанов и выбор региональных трасс).

Выполняет:
- Парсинг раздела `1.1. ПРАВИЛА ПРОКЛАДКИ МАРШРУТА И ВЫБОРА ТРАСС` и флага `avoid_highways: true`
  из файла `data/trips/{trip_slug}/context.md`.
- Извлечение списка избегаемых автомагистралей (например, `D1`, `R1`) и приоритетных
  региональных дорог (`507`, `61`, `504`, `9`, `64`, `517`, `584`, `537`, `66`, `67`, `502`).
- Формирование путевых точек (via-points) региональных коридоров и запрос геометрии
  через Valhalla (`use_highways: 0.0`) или OSRM через региональные путевые точки,
  чтобы линия маршрута на карте шла по живописным региональным трассам, а не по автобану.
"""

from pathlib import Path
import re
from typing import Any
import httpx

from app.config import OSRM_BASE_URL
from app.models import Place

VALHALLA_ROUTE_URL = "https://valhalla1.openstreetmap.de/route"

# Коридорные путевые точки региональных дорог по коду трассы из context.md / KML waypoints.
# Используются только тогда, когда в context.md или точках дня явно указан номер соответствующей региональной трассы
# и включен режим обхода автобанов (avoid_highways: true).
REGIONAL_ROAD_CORRIDOR_ANCHORS: dict[str, list[tuple[float, float]]] = {
    # Трасса 504 / 61 (в обход D1 от Будмерице/Трнавы к Пьештянам через Вельке-Костоляны)
    "504": [
        (48.3955, 17.5995),  # Špačince / восток Трнавы
        (48.5085, 17.7242),  # Veľké Kostoľany (трасса 504)
        (48.5540, 17.7795),  # Veselé / Rakovice (трасса 504)
    ],
    # Трасса 507 (живописная дорога вдоль восточного берега реки Ваг: Пьештяны -> Бецков -> Тренчин)
    "507": [
        (48.5085, 17.7242),  # Подъезд к долине Вага в обход D1 (трасса 504 -> Пьештяны)
        (48.6224, 17.8682),  # Ducové / Moravany nad Váhom (трасса 507)
        (48.6591, 17.8797),  # Lúka / Hrádok (трасса 507)
        (48.7425, 17.8935),  # Hôrka nad Váhom / Kočovce (трасса 507 к Бецкову)
        (48.8425, 17.9890),  # Trenčianske Stankovce / Селец (трасса 507 от Бецкова к Тренчину)
    ],
    # Трасса 61 (параллельная региональная дорога долины Вага)
    "61": [
        (48.5085, 17.7242),
        (48.6591, 17.8797),
        (48.8425, 17.9890),
    ],
    # Трасса 9 / 516 (лесной переход от Тренчина к Бойнице)
    "9": [
        (48.7865, 18.1495),  # Motešice / Bobot (живописная лесная срезка к трассе 9)
    ],
}


def parse_context_routing_rules(
    trip_dir: Path | None,
    day_number: int | None = None,
) -> dict[str, Any]:
    """Парсит правила маршрутизации из `context.md` поездки.

    Ищет директивы:
    - `avoid_highways: true` или текстовые указания «в обход автобана», «избегать автобанов»;
    - названия избегаемых магистралей (`D1`, `R1` и др.);
    - номера приоритетных региональных дорог (`507`, `61`, `9`, `64`, `517`, `584`, `537`, `66`, `67`, `502`).

    Args:
        trip_dir (Path | None): Путь к директории поездки (`data/trips/{trip_slug}`).
        day_number (int | None): Номер рассчитываемого дня маршрута.

    Returns:
        dict[str, Any]: Словарь `{"avoid_highways": bool, "avoid_roads": list[str], "prefer_roads": list[str]}`.
    """
    result: dict[str, Any] = {
        "avoid_highways": False,
        "avoid_roads": [],
        "prefer_roads": [],
    }
    if trip_dir is None:
        return result

    context_path = trip_dir / "context.md"
    if not context_path.exists():
        return result

    try:
        text = context_path.read_text(encoding="utf-8")
    except Exception:
        return result

    low = text.lower()
    if (
        "avoid_highways: true" in low
        or "в обход скучного автобана" in low
        or "в обход автобана" in low
        or "по живописным региональным дорогам" in low
        or "правила прокладки маршрута" in low
    ):
        result["avoid_highways"] = True

    avoid_matches = re.findall(r"\b([DR]\d)\b", text)
    if avoid_matches:
        result["avoid_roads"] = sorted(list(set(avoid_matches)))

    road_nums = re.findall(
        r"(?:трасс[аыеу]|дорог[аиеу]|cesta)\s*[`\"«]?(\d{1,4})[`\"»]?",
        low,
    )
    backtick_nums = re.findall(r"`(\d{1,4})`", text)
    combined_roads: list[str] = []
    for rn in [*road_nums, *backtick_nums]:
        if rn in ("507", "504", "61", "9", "64", "517", "584", "537", "66", "67", "72", "502", "525", "51", "1774", "574"):
            if rn not in combined_roads:
                combined_roads.append(rn)

    # Если день 1 явно упоминает 507, гарантируем подключение коридора 504/507
    if day_number == 1 and "507" in combined_roads and "504" not in combined_roads:
        combined_roads.append("504")

    result["prefer_roads"] = combined_roads
    return result


def select_corridor_via_points(
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    prefer_roads: list[str],
    day_waypoints: list[Place] | None = None,
    haversine_fn=None,
) -> list[tuple[float, float]]:
    """Подбирает промежуточные точки региональных дорог, лежащие строго по ходу движения между `(lat1, lng1)` и `(lat2, lng2)`.

    Args:
        lat1 (float): Широта старта сегмента.
        lng1 (float): Долгота старта сегмента.
        lat2 (float): Широта финиша сегмента.
        lng2 (float): Долгота финиша сегмента.
        prefer_roads (list[str]): Список приоритетных региональных трасс из `context.md` или `waypoint`.
        day_waypoints (list[Place] | None): Путевые точки (`waypoint`) текущего дня.
        haversine_fn: Функция расчета расстояния в метрах.

    Returns:
        list[tuple[float, float]]: Упорядоченный список промежуточных координат `(lat, lng)`.
    """
    if haversine_fn is None:
        return []

    direct_m = haversine_fn(lat1, lng1, lat2, lng2)
    if direct_m < 8000.0:
        return []

    candidates: list[tuple[float, float]] = []
    for road_code in prefer_roads:
        for pt in REGIONAL_ROAD_CORRIDOR_ANCHORS.get(road_code, []):
            if pt not in candidates:
                candidates.append(pt)

    if day_waypoints:
        for wp in day_waypoints:
            pt = (wp.lat, wp.lng)
            if pt not in candidates:
                candidates.append(pt)

    selected: list[tuple[float, float, float]] = []
    min_lat, max_lat = min(lat1, lat2) - 0.02, max(lat1, lat2) + 0.02
    min_lng, max_lng = min(lng1, lng2) - 0.02, max(lng1, lng2) + 0.02

    for c_lat, c_lng in candidates:
        if not (min_lat <= c_lat <= max_lat and min_lng <= c_lng <= max_lng):
            continue
        d1 = haversine_fn(lat1, lng1, c_lat, c_lng)
        d2 = haversine_fn(c_lat, c_lng, lat2, lng2)
        if d1 < 1500.0 or d2 < 1500.0:
            continue
        # Точка должна лежать в разумном коридоре (крюк не более 28% от прямой дистанции)
        if (d1 + d2) <= direct_m * 1.28:
            selected.append((d1, c_lat, c_lng))

    selected.sort(key=lambda x: x[0])
    return [(lat, lng) for _, lat, lng in selected]


async def fetch_osrm_subchain(
    chain_coords: list[tuple[float, float]],
) -> tuple[int, float, list[list[float]]] | None:
    """Запрашивает у OSRM единый дорожный маршрут через цепочку координат `chain_coords` (с промежуточными точками региональной трассы).

    Args:
        chain_coords (list[tuple[float, float]]): Список координат `[(lat1, lng1), ...via..., (lat2, lng2)]`.

    Returns:
        tuple[int, float, list[list[float]]] | None: `(drive_min, distance_km, step_pts)` или `None`.
    """
    if len(chain_coords) < 2:
        return None

    coord_str = ";".join(f"{lng:.6f},{lat:.6f}" for lat, lng in chain_coords)
    url = (
        f"{OSRM_BASE_URL}/route/v1/driving/{coord_str}"
        "?overview=full&geometries=geojson&steps=true"
    )
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            if data.get("code") == "Ok" and data.get("routes"):
                route = data["routes"][0]
                dist_m = float(route.get("distance", 0.0))
                dur_s = float(route.get("duration", 0.0))
                drive_min = max(1, round(dur_s / 60.0)) if dist_m >= 300.0 else 0
                dist_km = round(dist_m / 1000.0, 2)
                raw_geom = route.get("geometry", {}).get("coordinates", [])
                step_pts = [[pt[1], pt[0]] for pt in raw_geom]
                if len(step_pts) >= 2:
                    return drive_min, dist_km, step_pts
    except Exception:
        pass
    return None
