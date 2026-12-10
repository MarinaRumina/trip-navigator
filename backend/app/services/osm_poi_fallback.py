"""Бесплатный резервный резолвер метаданных POI по координатам через OpenStreetMap (Overpass + Nominatim) с кэшем в SQLite.

Зачем нужен:
- Если серверный ключ Google Places API не задан, исчерпал дневную квоту или отклонил запрос с `HTTP 403` (IP/Referrer restriction),
  и браузерный SDK `window.google.maps.places` также недоступен или ограничен, карточка точки на карте не должна оставаться пустой.
- Ищет ближайший именованный объект (заведение, музей, станцию, отель, магазин) в радиусе 30 м через Overpass API
  и дополняет адресом через Nominatim Reverse, сохраняя результат в `google_api_cache` на 30 дней без расхода платных квот.
"""

from datetime import datetime, timedelta, timezone
import json
import re
from typing import Any
import httpx
from sqlalchemy.orm import Session

from app.config import NOMINATIM_BASE_URL
from app.models import GoogleApiCache
from app.place_logistics_schemas import PlaceLogistics, TimeIntervalWindow
from app.services.kml_importer import haversine_meters

OVERPASS_INTERPRETER_URL = "https://overpass-api.de/api/interpreter"
OSM_POI_CACHE_TTL_SECONDS = 86400 * 30
OSM_USER_AGENT = "TripPilot/2.0 (personal travel planner; osm fallback)"

_OSM_WD_INDEX: dict[str, int] = {
    "mo": 0,
    "tu": 1,
    "we": 2,
    "th": 3,
    "fr": 4,
    "sa": 5,
    "su": 6,
}
_ORDERED_WD_CODES: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def create_ipv4_async_client(timeout: float = 8.0) -> httpx.AsyncClient:
    """Создает `httpx.AsyncClient` с принудительным IPv4-транспортом (`local_address='0.0.0.0'`)."""
    transport = httpx.AsyncHTTPTransport(local_address="0.0.0.0")
    return httpx.AsyncClient(timeout=timeout, transport=transport)


def infer_category_from_osm_tags(tags: dict[str, Any]) -> str:
    """Определяет категорию TripPilot v2 по тегам OpenStreetMap (`amenity`, `tourism`, `shop`, `railway`, `highway`)."""
    amenity = str(tags.get("amenity") or "").lower()
    tourism = str(tags.get("tourism") or "").lower()
    shop = str(tags.get("shop") or "").lower()
    railway = str(tags.get("railway") or "").lower()
    public_tr = str(tags.get("public_transport") or "").lower()
    aeroway = str(tags.get("aeroway") or "").lower()

    if tourism in ("hotel", "hostel", "guest_house", "apartment", "motel", "chalet"):
        return "accommodation"
    if amenity == "toilets":
        return "toilet"
    if amenity in ("cafe", "fast_food", "ice_cream", "bar", "pub") or shop in (
        "bakery",
        "pastry",
        "coffee",
        "confectionery",
    ):
        return "food_snack"
    if amenity in ("restaurant", "food_court", "biergarten"):
        return "food_meal"
    if (
        railway in ("station", "halt", "tram_stop", "subway_entrance", "funicular")
        or public_tr in ("station", "platform", "stop_position")
        or amenity in ("bus_station", "ferry_terminal", "parking", "taxi")
        or aeroway in ("aerodrome", "terminal")
    ):
        return "transport"
    if shop:
        return "shopping"
    if amenity in ("theatre", "cinema", "nightclub", "arts_centre", "casino") or tourism == "theme_park":
        return "entertainment"
    if tourism == "viewpoint":
        return "viewpoint"
    return "sight"


def parse_osm_opening_hours(raw_oh: str | None) -> tuple[PlaceLogistics, list[str]]:
    """Парсит базовые строки `opening_hours` OpenStreetMap (`24/7`, `Mo-Sa 09:00-13:30,16:00-20:00; Su off`) в `PlaceLogistics`."""
    clean = (raw_oh or "").strip()
    if not clean:
        return PlaceLogistics(), []

    if clean == "24/7":
        full_win = [TimeIntervalWindow(open_time="00:00", close_time="23:59")]
        return (
            PlaceLogistics(
                weekly_hours={d: list(full_win) for d in _ORDERED_WD_CODES},
                closed_weekdays=[],
            ),
            ["Ежедневно: круглосуточно (24/7)"],
        )

    weekly: dict[str, list[TimeIntervalWindow]] = {d: [] for d in _ORDERED_WD_CODES}
    parsed_any = False

    for rule in clean.split(";"):
        part = rule.strip()
        if not part:
            continue
        m_rule = re.match(r"^([A-Za-z,\-\s]+)\s+(.+)$", part)
        if m_rule:
            days_spec = m_rule.group(1).strip().lower()
            times_spec = m_rule.group(2).strip()
        else:
            # Если дни не указаны (например просто "09:00-18:00"), применяем ко всем дням недели
            days_spec = "mo-su"
            times_spec = part

        target_days: set[str] = set()
        for token in days_spec.split(","):
            tok = token.strip()
            if "-" in tok:
                a, b = [x.strip()[:2] for x in tok.split("-", 1)]
                if a in _OSM_WD_INDEX and b in _OSM_WD_INDEX:
                    i1, i2 = _OSM_WD_INDEX[a], _OSM_WD_INDEX[b]
                    if i1 <= i2:
                        for idx in range(i1, i2 + 1):
                            target_days.add(_ORDERED_WD_CODES[idx])
                    else:
                        for idx in list(range(i1, 7)) + list(range(0, i2 + 1)):
                            target_days.add(_ORDERED_WD_CODES[idx])
            elif tok[:2] in _OSM_WD_INDEX:
                target_days.add(_ORDERED_WD_CODES[_OSM_WD_INDEX[tok[:2]]])

        if not target_days:
            continue

        if times_spec.lower() in ("off", "closed"):
            for d in target_days:
                weekly[d] = []
            parsed_any = True
            continue

        windows: list[TimeIntervalWindow] = []
        for win_m in re.finditer(r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", times_spec):
            t_open = win_m.group(1).zfill(5)
            t_close = "23:59" if win_m.group(2) == "24:00" else win_m.group(2).zfill(5)
            windows.append(TimeIntervalWindow(open_time=t_open, close_time=t_close))

        if windows:
            for d in target_days:
                weekly[d] = list(windows)
            parsed_any = True

    if not parsed_any:
        return PlaceLogistics(), [f"Часы работы (OSM): {clean}"]

    closed = [d for d in _ORDERED_WD_CODES if not weekly[d]]
    return PlaceLogistics(weekly_hours=weekly, closed_weekdays=closed), [
        f"Часы работы (OSM): {clean}"
    ]


def _format_osm_address(tags: dict[str, Any]) -> str | None:
    """Собирает читаемый адрес из тегов `addr:*` элемента OpenStreetMap."""
    street = str(tags.get("addr:street") or "").strip()
    house = str(tags.get("addr:housenumber") or "").strip()
    city = str(tags.get("addr:city") or tags.get("addr:town") or "").strip()
    parts = [p for p in (" ".join(x for x in (street, house) if x).strip(), city) if p]
    return ", ".join(parts) if parts else None


def _get_cached_osm(db: Session, cache_key: str) -> dict[str, Any] | None:
    row = db.query(GoogleApiCache).filter(GoogleApiCache.cache_key == cache_key).first()
    if not row:
        return None
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    if row.expires_at and row.expires_at < now:
        return None
    try:
        data = json.loads(row.response_json)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _save_cached_osm(db: Session, cache_key: str, payload: dict[str, Any]) -> None:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    exp = now + timedelta(seconds=OSM_POI_CACHE_TTL_SECONDS)
    serialized = json.dumps(payload, ensure_ascii=False)
    existing = db.query(GoogleApiCache).filter(GoogleApiCache.cache_key == cache_key).first()
    if existing:
        existing.response_json = serialized
        existing.expires_at = exp
    else:
        db.add(
            GoogleApiCache(
                cache_key=cache_key,
                api_name="osm_poi",
                response_json=serialized,
                expires_at=exp,
                created_at=now,
            )
        )
    db.commit()


async def fetch_osm_poi_fallback(
    trip_db: Session,
    lat: float,
    lng: float,
    lang: str = "ru",
    google_place_id: str | None = None,
    radius_m: int = 30,
) -> dict[str, Any] | None:
    """Ищет ближайший именованный объект OpenStreetMap в радиусе `radius_m` (30 м) вокруг `(lat, lng)` с кэшем в SQLite."""
    cache_key = f"osm:poi:{round(lat, 5)}:{round(lng, 5)}:{lang}"
    cached = _get_cached_osm(trip_db, cache_key)
    if cached:
        if google_place_id and not cached.get("google_place_id"):
            return {**cached, "google_place_id": google_place_id}
        return cached

    headers = {
        "User-Agent": OSM_USER_AGENT,
        "Accept-Language": f"{lang},en;q=0.8",
    }

    best_elem: dict[str, Any] | None = None
    best_dist = 999999.0

    # 1. Точный поиск именованных узлов и зданий в радиусе 30 м через Overpass API
    overpass_q = (
        f"[out:json][timeout:5];"
        f"(node(around:{int(radius_m)},{lat:.6f},{lng:.6f})[\"name\"];"
        f"way(around:{int(radius_m)},{lat:.6f},{lng:.6f})[\"name\"];);"
        f"out center tags 12;"
    )
    try:
        async with create_ipv4_async_client(timeout=5.5) as client:
            resp = await client.post(
                OVERPASS_INTERPRETER_URL,
                data={"data": overpass_q},
                headers=headers,
            )
            if resp.status_code == 200:
                elements = (resp.json() or {}).get("elements") or []
                for el in elements:
                    if not isinstance(el, dict):
                        continue
                    tags = el.get("tags") or {}
                    if not isinstance(tags, dict) or not tags.get("name"):
                        continue
                    # Отдаем предпочтение конкретным заведениям/достопримечательностям перед просто улицами (`highway=residential`)
                    is_street_only = bool(tags.get("highway")) and not any(
                        tags.get(k)
                        for k in ("amenity", "tourism", "shop", "historic", "railway", "public_transport", "leisure")
                    )
                    el_lat = el.get("lat") if el.get("lat") is not None else (el.get("center") or {}).get("lat")
                    el_lng = el.get("lon") if el.get("lon") is not None else (el.get("center") or {}).get("lon")
                    if el_lat is None or el_lng is None:
                        continue
                    d = haversine_meters(lat, lng, float(el_lat), float(el_lng))
                    effective_score = d + (120.0 if is_street_only else 0.0)
                    if effective_score < best_dist:
                        best_dist = effective_score
                        best_elem = {
                            "lat": float(el_lat),
                            "lng": float(el_lng),
                            "tags": tags,
                        }
    except Exception:
        best_elem = None

    # 2. Дополнительный / резервный запрос к Nominatim Reverse (дает точный форматированный адрес или имя здания)
    nominatim_data: dict[str, Any] = {}
    if best_elem is None or not _format_osm_address(best_elem["tags"]):
        try:
            async with create_ipv4_async_client(timeout=5.5) as client:
                n_resp = await client.get(
                    f"{NOMINATIM_BASE_URL.rstrip('/')}/reverse",
                    params={
                        "format": "jsonv2",
                        "lat": f"{lat:.6f}",
                        "lon": f"{lng:.6f}",
                        "zoom": "18",
                        "addressdetails": "1",
                        "extratags": "1",
                        "namedetails": "1",
                    },
                    headers=headers,
                )
                if n_resp.status_code == 200 and isinstance(n_resp.json(), dict):
                    nominatim_data = n_resp.json()
        except Exception:
            nominatim_data = {}

    tags: dict[str, Any] = dict(best_elem["tags"]) if best_elem else {}
    extra_tags = nominatim_data.get("extratags")
    if isinstance(extra_tags, dict):
        for k, v in extra_tags.items():
            tags.setdefault(k, v)

    name_details = nominatim_data.get("namedetails") if isinstance(nominatim_data.get("namedetails"), dict) else {}
    localized_name = (
        tags.get(f"name:{lang}")
        or name_details.get(f"name:{lang}")
        or tags.get("name")
        or nominatim_data.get("name")
        or ""
    )
    local_orig_name = tags.get("name") or name_details.get("name") or None
    clean_name = str(localized_name).strip()
    if not clean_name and nominatim_data.get("display_name"):
        clean_name = str(nominatim_data["display_name"]).split(",")[0].strip()

    if not clean_name:
        return None

    res_lat = float(best_elem["lat"]) if best_elem else float(nominatim_data.get("lat") or lat)
    res_lng = float(best_elem["lng"]) if best_elem else float(nominatim_data.get("lon") or lng)
    address = _format_osm_address(tags) or str(nominatim_data.get("display_name") or "").strip() or None
    website = (
        str(tags.get("website") or tags.get("contact:website") or tags.get("url") or "").strip()
        or None
    )
    raw_oh = str(tags.get("opening_hours") or "").strip() or None
    logistics, wd_descriptions = parse_osm_opening_hours(raw_oh)
    if website and not logistics.official_ticket_url:
        logistics.official_ticket_url = website

    category = infer_category_from_osm_tags(tags)
    if not category or category == "sight":
        nom_cat = str(nominatim_data.get("category") or "")
        nom_type = str(nominatim_data.get("type") or "")
        if nom_cat or nom_type:
            category = infer_category_from_osm_tags({nom_cat: nom_type, **tags})

    description = str(tags.get(f"description:{lang}") or tags.get("description") or "").strip() or None
    osm_types = [
        f"{k}:{tags[k]}"
        for k in ("amenity", "tourism", "shop", "historic", "railway", "public_transport")
        if tags.get(k)
    ]

    result: dict[str, Any] = {
        "google_place_id": google_place_id or "",
        "name": clean_name,
        "local_name": str(local_orig_name).strip() if local_orig_name and str(local_orig_name).strip() != clean_name else None,
        "address": address,
        "lat": res_lat,
        "lng": res_lng,
        "official_website": website,
        "google_maps_url": (
            f"https://www.google.com/maps/place/?q=place_id:{google_place_id}"
            if google_place_id
            else f"https://www.google.com/maps/search/?api=1&query={res_lat},{res_lng}"
        ),
        "rating": None,
        "user_rating_count": None,
        "open_now": None,
        "weekday_descriptions": wd_descriptions,
        "editorial_summary": description,
        "logistics": logistics.model_dump(),
        "types": osm_types,
        "suggested_category": category,
        "data_source": "openstreetmap",
        "existing_place_id": None,
    }
    _save_cached_osm(trip_db, cache_key, result)
    return result
