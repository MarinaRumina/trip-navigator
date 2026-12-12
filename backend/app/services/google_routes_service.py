"""Экономичный клиент Google Routes API v2 (`computeRoutes`), Elevation API и генератор живой навигации.

Правила экономии бесплатных квот GCP:
1. Каждый запрос к Google Routes API проходит через `execute_with_quota_guard(api_name="routes")`:
   - `walk` -> `WALK`;
   - `transit` -> `TRANSIT`;
   - `taxi` -> `DRIVE` со строгим `routingPreference="TRAFFIC_UNAWARE"` (бесплатный базовый тир Essentials).
2. Минимальный заголовок `X-Goog-FieldMask`:
   - для `walk` и `taxi`: только `routes.duration,routes.distanceMeters,routes.polyline.encodedPolyline`;
   - для `transit`: `+routes.legs.steps.transitDetails`.
3. Стабильные ключи кэша `google_api_cache` (защита от сжигания квот при Drag-and-Drop сдвигах `ETA`):
   - для `walk` и `taxi`: только округленные до `5` знаков координаты и хэш `via`-точек (без времени выезда);
   - для `transit`: бакетирование времени отправления по 4 окнам суток (`morning`, `midday`, `evening`, `late_night`)
     и типу дня недели (`weekday`, `saturday`, `sunday`).
4. Расчет набора высоты `elevation_gain_m` на пеших сегментах (`walk`) переиспользует таблицу `elevation_cache`
   и `Place.elevation_m`, обращаясь к `quota_guard(api_name="elevation")` только при промахе локального кэша.
   При подъеме `> 60 м` формирует предупреждение `steep_climb`.
5. Офлайн/лимит-фоллбэк: при отсутствии `GOOGLE_MAPS_SERVER_API_KEY` или при `QuotaExceededError` рассчитывает
   резервную оценку через Haversine + рельеф без падения пересчета дня.
"""

from datetime import date, datetime, timezone
import hashlib
import os
from typing import Any
from urllib.parse import urlencode
import httpx
from sqlalchemy.orm import Session

from app.services.elevation_walking import (
    WALK_PATH_FACTOR,
    compute_walking_minutes_and_slope,
    get_cached_elevation,
    save_cached_elevation,
)
from app.services.google_maps_service import (
    _create_google_ipv4_client,
    get_google_server_api_key,
)
from app.services.kml_importer import haversine_meters
from app.services.quota_guard import (
    QuotaExceededError,
    execute_with_quota_guard,
    get_cached_google_response,
)

GOOGLE_ROUTES_COMPUTE_URL = "https://routes.googleapis.com/directions/v2:computeRoutes"
GOOGLE_ELEVATION_URL = "https://maps.googleapis.com/maps/api/elevation/json"
ROUTES_CACHE_TTL_SECONDS = 86400 * 14  # 14 суток
STEEP_CLIMB_THRESHOLD_M = 60

ROUTES_BASIC_FIELD_MASK = (
    "routes.duration,routes.distanceMeters,routes.polyline.encodedPolyline"
)
ROUTES_TRANSIT_FIELD_MASK = (
    "routes.duration,routes.distanceMeters,"
    "routes.polyline.encodedPolyline,routes.legs.steps.transitDetails"
)

_MODE_TO_GOOGLE_TRAVEL: dict[str, str] = {
    "walk": "WALK",
    "transit": "TRANSIT",
    "taxi": "DRIVE",
}


def encode_google_polyline(points: list[tuple[float, float]]) -> str:
    """Кодирует список координат `[(lat, lng), ...]` в стандартную строку Google Encoded Polyline."""
    result: list[str] = []
    prev_lat = 0
    prev_lng = 0
    for lat, lng in points:
        lat_e5 = int(round(lat * 1e5))
        lng_e5 = int(round(lng * 1e5))
        for delta in (lat_e5 - prev_lat, lng_e5 - prev_lng):
            val = ~(delta << 1) if delta < 0 else (delta << 1)
            while val >= 0x20:
                result.append(chr((0x20 | (val & 0x1F)) + 63))
                val >>= 5
            result.append(chr(val + 63))
        prev_lat, prev_lng = lat_e5, lng_e5
    return "".join(result)


def bucket_transit_departure_window(trip_date_str: str | None, departure_hhmm: str | None) -> str:
    """Группирует дату и время отправления `transit` в стабильный бакет `{day_kind}:{time_window}`.

    Окна времени суток:
    - `morning`: `06:00` – `10:59`
    - `midday`: `11:00` – `16:59`
    - `evening`: `17:00` – `21:59`
    - `late_night`: `22:00` – `05:59`
    """
    day_kind = "weekday"
    if trip_date_str:
        try:
            wd = date.fromisoformat(trip_date_str[:10]).weekday()
            if wd == 5:
                day_kind = "saturday"
            elif wd == 6:
                day_kind = "sunday"
        except ValueError:
            day_kind = "weekday"

    hour = 10
    if departure_hhmm and ":" in departure_hhmm:
        try:
            hour = int(departure_hhmm.strip().split(":")[0]) % 24
        except ValueError:
            hour = 10

    if 6 <= hour < 11:
        window = "morning"
    elif 11 <= hour < 17:
        window = "midday"
    elif 17 <= hour < 22:
        window = "evening"
    else:
        window = "late_night"
    return f"{day_kind}:{window}"


def build_route_leg_cache_key(
    transport_mode: str,
    origin: tuple[float, float],
    destination: tuple[float, float],
    via_coords: list[tuple[float, float]] | None = None,
    trip_date_str: str | None = None,
    departure_hhmm: str | None = None,
) -> str:
    """Строит экономичный ключ кэша `google_api_cache` с округлением координат до 5 знаков и бакетированием `transit`."""
    mode = (transport_mode or "walk").strip().lower()
    o_part = f"{origin[0]:.5f},{origin[1]:.5f}"
    d_part = f"{destination[0]:.5f},{destination[1]:.5f}"
    via_list = via_coords or []
    if via_list:
        via_raw = "|".join(f"{lat:.5f},{lng:.5f}" for lat, lng in via_list)
        via_sig = hashlib.sha256(via_raw.encode("utf-8")).hexdigest()[:12]
    else:
        via_sig = "none"

    base_key = f"routes:{mode}:{o_part}->{d_part}:via={via_sig}"
    if mode == "transit":
        bucket = bucket_transit_departure_window(trip_date_str, departure_hhmm)
        return f"{base_key}:{bucket}"
    return base_key


def _parse_google_duration_seconds(raw_dur: Any) -> int:
    """Парсит строку длительности Google Routes (`'785s'`) в целые секунды."""
    if isinstance(raw_dur, (int, float)):
        return max(0, int(raw_dur))
    s = str(raw_dur or "").strip().rstrip("s")
    try:
        return max(0, int(round(float(s))))
    except ValueError:
        return 0


def _extract_transit_summary(route_obj: dict[str, Any]) -> dict[str, Any]:
    """Извлекает компактное описание линий метро/фуникулера/поезда из `routes.legs.steps.transitDetails`."""
    lines: list[dict[str, Any]] = []
    for leg in route_obj.get("legs") or []:
        for step in (leg or {}).get("steps") or []:
            td = (step or {}).get("transitDetails")
            if not isinstance(td, dict):
                continue
            line_info = td.get("transitLine") or {}
            vehicle = (line_info.get("vehicle") or {}).get("type") or "TRANSIT"
            short_name = line_info.get("nameShort") or line_info.get("name") or vehicle
            stop_det = td.get("stopDetails") or {}
            dep_stop = ((stop_det.get("departureStop") or {}).get("name")) or ""
            arr_stop = ((stop_det.get("arrivalStop") or {}).get("name")) or ""
            lines.append(
                {
                    "line": str(short_name),
                    "vehicle_type": str(vehicle),
                    "from_stop": str(dep_stop),
                    "to_stop": str(arr_stop),
                    "headsign": str(td.get("headsign") or ""),
                    "stop_count": int(td.get("stopCount") or 0),
                }
            )
    return {"lines": lines}


async def resolve_points_elevations(
    trip_db: Session,
    coords_with_known_elev: list[tuple[float, float, float | None]],
    allow_external_api: bool = False,
) -> list[float]:
    """Возвращает высоты для цепочки точек из `Place.elevation_m` и `elevation_cache`; в Google Elevation идет только при `allow_external_api=True`."""
    resolved: list[float | None] = []
    missing_indices: list[int] = []

    for idx, (lat, lng, known_h) in enumerate(coords_with_known_elev):
        if known_h is not None:
            resolved.append(float(known_h))
            continue
        cached_h = get_cached_elevation(trip_db, lat, lng)
        if cached_h is not None:
            resolved.append(cached_h)
        else:
            resolved.append(None)
            missing_indices.append(idx)

    if not missing_indices:
        return [float(h or 0.0) for h in resolved]

    pts_to_query = [(coords_with_known_elev[i][0], coords_with_known_elev[i][1]) for i in missing_indices]
    loc_param = "|".join(f"{lat:.5f},{lng:.5f}" for lat, lng in pts_to_query)
    cache_key = "elevation:" + hashlib.sha256(loc_param.encode("utf-8")).hexdigest()[:20]

    cached_elev_list = get_cached_google_response(trip_db, cache_key)
    if isinstance(cached_elev_list, list) and len(cached_elev_list) == len(missing_indices):
        for pos, target_idx in enumerate(missing_indices):
            lat, lng, _ = coords_with_known_elev[target_idx]
            val_h = float(cached_elev_list[pos])
            resolved[target_idx] = val_h
            save_cached_elevation(trip_db, lat, lng, val_h)
        return [float(h if h is not None else 0.0) for h in resolved]

    if not allow_external_api:
        return [float(h if h is not None else 0.0) for h in resolved]

    api_key = get_google_server_api_key()
    if api_key:
        async def _fetch_google_elevation() -> list[float]:
            async with _create_google_ipv4_client(timeout=6.0) as http_client:
                resp = await http_client.get(
                    GOOGLE_ELEVATION_URL,
                    params={"locations": loc_param, "key": api_key},
                )
                resp.raise_for_status()
                results = (resp.json() or {}).get("results") or []
                return [float(item.get("elevation", 0.0)) for item in results if isinstance(item, dict)]

        try:
            elev_list, _ = await execute_with_quota_guard(
                trip_db=trip_db,
                api_name="elevation",
                cache_key=cache_key,
                fetcher=_fetch_google_elevation,
                ttl_seconds=86400 * 90,
            )
            if isinstance(elev_list, list) and len(elev_list) == len(missing_indices):
                for pos, target_idx in enumerate(missing_indices):
                    lat, lng, _ = coords_with_known_elev[target_idx]
                    val_h = float(elev_list[pos])
                    resolved[target_idx] = val_h
                    save_cached_elevation(trip_db, lat, lng, val_h)
        except QuotaExceededError:
            pass
        except Exception:
            pass

    return [float(h if h is not None else 0.0) for h in resolved]


def _estimate_haversine_fallback_leg(
    mode: str,
    chain_coords: list[tuple[float, float]],
    elevations: list[float],
    source_tag: str = "haversine_fallback",
) -> dict[str, Any]:
    """Локальная геометрическая оценка перехода (`Haversine * 1.3` + `elevation_cache`) за 0 внешних запросов."""
    total_raw_m = 0.0
    pos_gain_m = 0
    walk_minutes_sum = 0

    for idx in range(len(chain_coords) - 1):
        lat1, lng1 = chain_coords[idx]
        lat2, lng2 = chain_coords[idx + 1]
        seg_raw = haversine_meters(lat1, lng1, lat2, lng2)
        total_raw_m += seg_raw
        h1 = elevations[idx] if idx < len(elevations) else 0.0
        h2 = elevations[idx + 1] if (idx + 1) < len(elevations) else 0.0
        if h2 > h1:
            pos_gain_m += int(round(h2 - h1))
        if mode == "walk":
            w_info = compute_walking_minutes_and_slope(seg_raw * 1.3, h1, h2)
            walk_minutes_sum += int(w_info["walk_min"])

    dist_m = int(round(total_raw_m * 1.3))

    if dist_m <= 15:
        travel_min = 0
    elif mode == "walk":
        travel_min = max(1, walk_minutes_sum)
    elif mode == "transit":
        if dist_m > 50_000:
            # Междугородний транзит (> 50 км, например прилет в другой город):
            # 45 мин (выход из аэропорта / дорога до вокзала / пересадка) + ~85 км/ч (~1416 м/мин)
            travel_min = max(60, int(round(dist_m / 1416.0)) + 45)
        else:
            # Городской транспорт: ~18 км/ч (300 м/мин) + 6 минут на подход/ожидание на платформе
            travel_min = max(4, int(round(dist_m / 300.0)) + 6)
    else:
        # Городское такси: ~24 км/ч (400 м/мин) + 3 минуты посадка
        travel_min = max(3, int(round(dist_m / 400.0)) + 3)

    return {
        "travel_duration_min": travel_min,
        "distance_m": dist_m,
        "elevation_gain_m": pos_gain_m if mode == "walk" else 0,
        "encoded_polyline": encode_google_polyline(chain_coords),
        "transit_details": {"lines": [], "estimation_source": source_tag}
        if mode == "transit"
        else {"estimation_source": source_tag},
        "estimation_source": source_tag,
    }


async def compute_city_route_leg(
    trip_db: Session,
    transport_mode: str,
    origin: tuple[float, float, float | None],
    destination: tuple[float, float, float | None],
    via_points: list[dict[str, Any]] | None = None,
    trip_date_str: str | None = None,
    departure_hhmm: str | None = None,
    allow_external_routes_api: bool = False,
) -> dict[str, Any]:
    """Рассчитывает попарный переход `A -> B` с защитой квот `Draft Leg Mode` (`allow_external_routes_api=False` по умолчанию).

    - Если точный сегмент уже есть в `google_api_cache` — возвращает его бесплатно без обращения в сеть.
    - Если сегмента в кэше нет и `allow_external_routes_api=False` — мгновенно считает локальную оценку
      `Haversine * 1.3` + `elevation_cache` с пометкой `estimation_source = 'draft_haversine'` (0 запросов к Google).
    - Только при `allow_external_routes_api=True` обращается к `Google Routes API` и `Google Elevation API` через `Quota Guard`.
    """
    mode = (transport_mode or "walk").strip().lower()
    if mode not in _MODE_TO_GOOGLE_TRAVEL:
        mode = "walk"

    vias = via_points or []
    via_coords = [(float(v["lat"]), float(v["lng"])) for v in vias]
    via_pause_total = sum(max(0, int(v.get("pause_duration_min") or 0)) for v in vias)

    chain_with_elev: list[tuple[float, float, float | None]] = [
        (float(origin[0]), float(origin[1]), origin[2]),
        *[
            (float(v["lat"]), float(v["lng"]), v.get("elevation_m"))
            for v in vias
        ],
        (float(destination[0]), float(destination[1]), destination[2]),
    ]
    chain_coords = [(c[0], c[1]) for c in chain_with_elev]

    elevations: list[float] = [0.0] * len(chain_with_elev)
    elevation_gain_m = 0
    if mode == "walk":
        elevations = await resolve_points_elevations(
            trip_db,
            chain_with_elev,
            allow_external_api=allow_external_routes_api,
        )
        for i in range(len(elevations) - 1):
            if elevations[i + 1] > elevations[i]:
                elevation_gain_m += int(round(elevations[i + 1] - elevations[i]))

    cache_key = build_route_leg_cache_key(
        transport_mode=mode,
        origin=(origin[0], origin[1]),
        destination=(destination[0], destination[1]),
        via_coords=via_coords,
        trip_date_str=trip_date_str,
        departure_hhmm=departure_hhmm,
    )

    # 1. Бесплатная проверка существующего локального кэша Google Routes
    existing_cache = get_cached_google_response(trip_db, cache_key)
    core_result: dict[str, Any] | None = (
        dict(existing_cache) if isinstance(existing_cache, dict) else None
    )

    # 2. Черновой режим планирования: 0 обращений к внешним серверам Google
    if core_result is None and not allow_external_routes_api:
        core_result = _estimate_haversine_fallback_leg(
            mode, chain_coords, elevations, source_tag="draft_haversine"
        )

    # 3. Явный точный расчет (allow_external_routes_api=True): защищенный вызов Google Routes API
    api_key = get_google_server_api_key()
    if core_result is None and allow_external_routes_api and api_key:
        field_mask = ROUTES_TRANSIT_FIELD_MASK if mode == "transit" else ROUTES_BASIC_FIELD_MASK

        async def _call_google_routes() -> dict[str, Any]:
            headers = {
                "Content-Type": "application/json",
                "X-Goog-Api-Key": api_key,
                "X-Goog-FieldMask": field_mask,
            }
            body: dict[str, Any] = {
                "origin": {"location": {"latLng": {"latitude": origin[0], "longitude": origin[1]}}},
                "destination": {"location": {"latLng": {"latitude": destination[0], "longitude": destination[1]}}},
                "travelMode": _MODE_TO_GOOGLE_TRAVEL[mode],
            }
            if mode == "taxi":
                # Строго TRAFFIC_UNAWARE для бесплатного базового тира Routes Essentials
                body["routingPreference"] = "TRAFFIC_UNAWARE"
            if via_coords and mode != "transit":
                body["intermediates"] = [
                    {"location": {"latLng": {"latitude": lat, "longitude": lng}}}
                    for lat, lng in via_coords
                ]
            if mode == "transit" and trip_date_str:
                # Фиксируем репрезентативный час бакета, чтобы запрос соответствовал окну расписания
                bucket_hour_map = {"morning": "09:00", "midday": "13:00", "evening": "18:30", "late_night": "22:30"}
                b_win = bucket_transit_departure_window(trip_date_str, departure_hhmm).split(":")[-1]
                rep_hhmm = bucket_hour_map.get(b_win, "10:00")
                try:
                    dt_obj = datetime.fromisoformat(f"{trip_date_str[:10]}T{rep_hhmm}:00").replace(tzinfo=timezone.utc)
                    if dt_obj > datetime.now(timezone.utc):
                        body["departureTime"] = dt_obj.isoformat().replace("+00:00", "Z")
                except ValueError:
                    pass

            async with _create_google_ipv4_client(timeout=8.0) as http_client:
                resp = await http_client.post(GOOGLE_ROUTES_COMPUTE_URL, headers=headers, json=body)
                resp.raise_for_status()
                routes_arr = (resp.json() or {}).get("routes") or []
                if not routes_arr:
                    raise RuntimeError("Google Routes API вернул пустой массив routes")
                r0 = routes_arr[0]
                dur_sec = _parse_google_duration_seconds(r0.get("duration"))
                dist_m = int(r0.get("distanceMeters") or 0)
                poly = ((r0.get("polyline") or {}).get("encodedPolyline")) or encode_google_polyline(chain_coords)
                t_details = _extract_transit_summary(r0) if mode == "transit" else {}
                t_details["estimation_source"] = "google_routes"
                return {
                    "travel_duration_min": max(1, int(round(dur_sec / 60.0))) if dist_m > 15 else 0,
                    "distance_m": dist_m,
                    "encoded_polyline": str(poly),
                    "transit_details": t_details,
                    "estimation_source": "google_routes",
                }

        try:
            cached_or_fresh, _ = await execute_with_quota_guard(
                trip_db=trip_db,
                api_name="routes",
                cache_key=cache_key,
                fetcher=_call_google_routes,
                ttl_seconds=ROUTES_CACHE_TTL_SECONDS,
            )
            if isinstance(cached_or_fresh, dict):
                core_result = dict(cached_or_fresh)
        except (QuotaExceededError, Exception):
            core_result = None

    if core_result is None:
        core_result = _estimate_haversine_fallback_leg(
            mode, chain_coords, elevations, source_tag="haversine_fallback"
        )

    travel_min = int(core_result.get("travel_duration_min") or 0)
    # На крутом пешем подъеме учитываем дополнительное время по правилу Нейсмита, если Google дал плоскую оценку
    if mode == "walk" and elevation_gain_m > 0 and core_result.get("estimation_source") == "google_routes":
        climb_penalty = int(round((elevation_gain_m / 10.0) * 2.0))
        travel_min = max(travel_min, travel_min + climb_penalty // 2)

    leg_warnings: list[dict[str, Any]] = []
    if mode == "walk" and elevation_gain_m > STEEP_CLIMB_THRESHOLD_M:
        leg_warnings.append(
            {
                "code": "steep_climb",
                "elevation_gain_m": elevation_gain_m,
                "message": (
                    f"Крутой пеший подъем +{elevation_gain_m} м — проверьте возможность замены "
                    f"на фуникулер, общественный транспорт или такси"
                ),
            }
        )

    return {
        "duration_min": travel_min + via_pause_total,
        "travel_duration_min": travel_min,
        "via_pause_min": via_pause_total,
        "distance_m": int(core_result.get("distance_m") or 0),
        "elevation_gain_m": elevation_gain_m if mode == "walk" else 0,
        "encoded_polyline": str(core_result.get("encoded_polyline") or encode_google_polyline(chain_coords)),
        "transit_details": core_result.get("transit_details") or {},
        "leg_warnings": leg_warnings,
        "estimation_source": str(core_result.get("estimation_source") or "haversine_fallback"),
    }


def build_live_step_navigation_url(
    destination_lat: float,
    destination_lng: float,
    transport_mode: str = "walk",
    destination_google_place_id: str | None = None,
    via_coords: list[tuple[float, float]] | None = None,
    origin_gps: tuple[float, float] | None = None,
) -> str:
    """Формирует Deep Link живой навигации «Только следующий шаг» для Google Maps App.

    По умолчанию `origin` опускается (или берется из текущего GPS смартфона `origin_gps`, а НЕ из предыдущей точки плана),
    чтобы приложение Google Maps вело от фактического местоположения пользователя через все `leg_via_points`.
    """
    travel_map = {"walk": "walking", "transit": "transit", "taxi": "driving"}
    gm_mode = travel_map.get((transport_mode or "walk").lower(), "walking")

    params: dict[str, str] = {
        "api": "1",
        "destination": f"{destination_lat:.6f},{destination_lng:.6f}",
        "travelmode": gm_mode,
    }
    if origin_gps is not None:
        params["origin"] = f"{origin_gps[0]:.6f},{origin_gps[1]:.6f}"
    if destination_google_place_id and destination_google_place_id.strip():
        params["destination_place_id"] = destination_google_place_id.strip()
    if via_coords and gm_mode != "transit":
        params["waypoints"] = "|".join(f"{lat:.6f},{lng:.6f}" for lat, lng in via_coords)
    return f"https://www.google.com/maps/dir/?{urlencode(params)}"
