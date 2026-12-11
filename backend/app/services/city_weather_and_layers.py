"""Сервис расписаний с сиестой, городской/выездной погоды (`>10 км` / `>300 м`), `Astral`, слоев Дня N и радара `nearby-now`.

Переиспользует существующие модули `weather_service.py` (`WeatherCache`), `elevation_walking.py` и `astral`,
реализуя контекстную фильтрацию объектов карты для выбранного дня поездки (`Plan`, `Active Options`, `Muted`, `Category Layers`)
и живой фильтр «Свободный час / Что открыто рядом сейчас».
"""

from datetime import date, datetime
import json
from typing import Any
from zoneinfo import ZoneInfo
from astral import Observer
from astral.sun import sun
from sqlalchemy.orm import Session

from app.models import DayStop, Place, PlaceCategory, TripDay, TripSettings, utc_now
from app.place_logistics_schemas import PlaceLogistics, TimeIntervalWindow
from app.services.elevation_walking import WALK_PATH_FACTOR, get_cached_elevation
from app.services.kml_importer import haversine_meters
from app.services.routing import minutes_to_hhmm, parse_hhmm_to_minutes
from app.services.weather_service import classify_precipitation, fetch_open_meteo_hourly

WEEKDAY_CODES: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
CITY_WEATHER_STRIP_HOURS: tuple[int, ...] = (9, 12, 15, 18, 21)
REMOTE_STOP_DISTANCE_THRESHOLD_M = 10_000.0  # > 10 км от базового города
REMOTE_STOP_ELEVATION_DELTA_M = 300.0  # > 300 м перепада высоты
OPTION_PRIMARY_CATEGORIES = {"sight", "viewpoint", "entertainment"}
TOGGLEABLE_LAYER_CATEGORIES: tuple[str, ...] = (
    "food_meal",
    "food_snack",
    "shopping",
    "transport",
    "accommodation",
    "toilet",
    "luggage",
    "road_pass",
)


def parse_place_logistics(place: Place) -> PlaceLogistics:
    """Извлекает `PlaceLogistics` из `place.logistics_json` с фоллбэком на `open_time`/`close_time`."""
    logistics = PlaceLogistics()
    if getattr(place, "logistics_json", None):
        try:
            raw = json.loads(place.logistics_json)
            if isinstance(raw, dict):
                logistics = PlaceLogistics.model_validate(raw)
        except Exception:
            logistics = PlaceLogistics()

    if (
        not logistics.weekly_hours
        and not logistics.closed_weekdays
        and place.open_time
        and place.close_time
        and ":" in place.open_time
        and ":" in place.close_time
    ):
        win = TimeIntervalWindow(open_time=place.open_time[:5], close_time=place.close_time[:5])
        logistics.weekly_hours = {wd: [win] for wd in WEEKDAY_CODES}
    return logistics


def weekday_code_for_date(date_str: str) -> str:
    """Возвращает трехбуквенный код дня недели (`mon`..`sun`) для даты `YYYY-MM-DD`."""
    try:
        return WEEKDAY_CODES[date.fromisoformat(date_str[:10]).weekday()]
    except ValueError:
        return "mon"


def is_place_closed_all_day(logistics: PlaceLogistics, weekday_code: str) -> bool:
    """Проверяет, закрыт ли объект весь выбранный день недели по `closed_weekdays` или `weekly_hours`."""
    if weekday_code in [d.lower() for d in logistics.closed_weekdays]:
        return True
    if logistics.weekly_hours and len(logistics.weekly_hours.get(weekday_code, [])) == 0:
        return True
    return False


def evaluate_visit_against_schedule(
    logistics: PlaceLogistics,
    weekday_code: str,
    eta_min: int,
    etd_min: int,
) -> list[dict[str, Any]]:
    """Проверяет интервал посещения `[eta_min, etd_min]` на выходные, сиесту, `last_entry` и нехватку времени."""
    if is_place_closed_all_day(logistics, weekday_code):
        return [
            {
                "code": "closed_day",
                "message": f"Объект закрыт в этот день недели ({weekday_code})",
            }
        ]

    windows = logistics.weekly_hours.get(weekday_code) or []
    if not windows:
        return []

    parsed_wins = sorted(
        (parse_hhmm_to_minutes(w.open_time), parse_hhmm_to_minutes(w.close_time), w)
        for w in windows
    )
    offset = max(0, int(logistics.last_entry_offset_min or 0))

    # Если интервал целиком укладывается хотя бы в одно открытое окно с соблюдением last_entry — конфликтов нет
    for open_m, close_m, _w in parsed_wins:
        last_entry_m = close_m - offset
        if open_m <= eta_min <= last_entry_m and etd_min <= close_m:
            return []

    warnings: list[dict[str, Any]] = []

    # 1. Проверка попадания в дневной перерыв на сиесту (между двумя окнами работы)
    if len(parsed_wins) >= 2:
        for i in range(len(parsed_wins) - 1):
            siesta_start = parsed_wins[i][1]
            siesta_end = parsed_wins[i + 1][0]
            if siesta_start < siesta_end and eta_min < siesta_end and etd_min > siesta_start:
                warnings.append(
                    {
                        "code": "siesta_overlap",
                        "siesta_window": f"{minutes_to_hhmm(siesta_start)}-{minutes_to_hhmm(siesta_end)}",
                        "deadline_min": siesta_start,
                        "message": (
                            f"Посещение попадает на дневной перерыв / сиесту "
                            f"({minutes_to_hhmm(siesta_start)}–{minutes_to_hhmm(siesta_end)})"
                        ),
                    }
                )
                return warnings

    # 2. Проверка опоздания к последнему входу (last_entry) или закрытию в релевантном окне
    target_open, target_close, _ = parsed_wins[-1]
    for open_m, close_m, _w in parsed_wins:
        if eta_min <= close_m:
            target_open, target_close = open_m, close_m
            break

    last_entry_m = target_close - offset
    if eta_min < target_open:
        warnings.append(
            {
                "code": "closed_day",
                "opens_at": minutes_to_hhmm(target_open),
                "message": f"Прибытие ({minutes_to_hhmm(eta_min)}) раньше открытия ({minutes_to_hhmm(target_open)})",
            }
        )
    elif eta_min > last_entry_m:
        warnings.append(
            {
                "code": "missed_last_entry",
                "last_entry_time": minutes_to_hhmm(last_entry_m),
                "close_time": minutes_to_hhmm(target_close),
                "deadline_min": last_entry_m,
                "late_by_min": eta_min - last_entry_m,
                "message": (
                    f"Опоздание к последнему входу: прибытие в {minutes_to_hhmm(eta_min)}, "
                    f"последний вход в {minutes_to_hhmm(last_entry_m)} (закрытие в {minutes_to_hhmm(target_close)})"
                ),
            }
        )
    elif etd_min > target_close:
        warnings.append(
            {
                "code": "insufficient_visit_time",
                "close_time": minutes_to_hhmm(target_close),
                "deadline_min": target_close - max(0, etd_min - eta_min),
                "message": (
                    f"Не хватает времени на осмотр до закрытия: выход в {minutes_to_hhmm(etd_min)}, "
                    f"объект закрывается в {minutes_to_hhmm(target_close)}"
                ),
            }
        )
    return warnings


def is_place_open_at_instant(logistics: PlaceLogistics, weekday_code: str, now_min: int) -> bool:
    """Проверяет, открыто ли место прямо сейчас (`now_min`), не находится ли оно в сиесте и не прошел ли `last_entry`."""
    if is_place_closed_all_day(logistics, weekday_code):
        return False
    windows = logistics.weekly_hours.get(weekday_code) or []
    if not windows:
        return True
    offset = max(0, int(logistics.last_entry_offset_min or 0))
    for w in windows:
        o_m = parse_hhmm_to_minutes(w.open_time)
        c_m = parse_hhmm_to_minutes(w.close_time)
        if o_m <= now_min <= (c_m - offset):
            return True
    return False


def compute_city_daylight_times(
    lat: float,
    lng: float,
    date_str: str,
    timezone_name: str = "UTC",
) -> dict[str, str]:
    """Рассчитывает точное время заката (`sunset_time`) и гражданских сумерек (`dusk_time`) через `Astral`."""
    try:
        tz = ZoneInfo(timezone_name or "UTC")
    except Exception:
        tz = ZoneInfo("UTC")
    try:
        target_d = date.fromisoformat(date_str[:10])
        obs = Observer(latitude=float(lat), longitude=float(lng))
        s = sun(obs, date=target_d, tzinfo=tz)
        return {
            "sunrise_time": s["sunrise"].strftime("%H:%M"),
            "sunset_time": s["sunset"].strftime("%H:%M"),
            "dusk_time": s["dusk"].strftime("%H:%M"),
        }
    except Exception:
        return {"sunrise_time": "06:45", "sunset_time": "18:30", "dusk_time": "19:00"}


def extract_hour_weather_point(
    hourly: dict[str, list[Any]],
    hour: int,
    is_outdoor: bool = True,
) -> dict[str, Any]:
    """Извлекает погодный срез на конкретный час суток (`0..23`) из 24-часового массива Open-Meteo."""
    h = max(0, min(23, int(hour)))
    temps = hourly.get("temperature_2m") or [18.0] * 24
    probs = hourly.get("precipitation_probability") or [10] * 24
    mms = hourly.get("precipitation") or [0.0] * 24
    codes = hourly.get("weather_code") or [1] * 24
    winds = hourly.get("wind_speed_10m") or [8.0] * 24

    t_val = float(temps[h]) if h < len(temps) else 18.0
    p_prob = int(probs[h]) if h < len(probs) else 10
    p_mm = float(mms[h]) if h < len(mms) else 0.0
    w_code = int(codes[h]) if h < len(codes) else 1
    wind_val = float(winds[h]) if h < len(winds) else 8.0

    cond, cond_label, precip_badge, rain_warn = classify_precipitation(
        precip_prob_pct=p_prob,
        precip_mm=p_mm,
        wmo_code=w_code,
        is_outdoor=is_outdoor,
    )
    return {
        "hour": h,
        "time": f"{h:02d}:00",
        "temp_c": round(t_val, 1),
        "precip_prob_pct": p_prob,
        "precip_mm": round(p_mm, 1),
        "wind_speed_kmh": round(wind_val, 1),
        "condition": cond,
        "condition_label": cond_label,
        "precip_badge": precip_badge,
        "rain_warning": rain_warn,
    }


async def get_base_city_weather_and_daylight(
    db: Session,
    settings: TripSettings | None,
    trip_day: TripDay,
    fallback_coords: tuple[float, float] = (48.2082, 16.3738),
) -> tuple[dict[str, Any], dict[str, list[Any]], tuple[float, float], float]:
    """Возвращает почасовую шкалу базового города + закат `Astral`, а также сырой 24ч массив и высоту базы."""
    first_place = None
    if not settings or settings.base_lat is None or settings.base_lng is None:
        first_place = db.query(Place).order_by(Place.id.asc()).first()
    base_lat = (
        float(settings.base_lat)
        if settings and settings.base_lat is not None
        else (float(first_place.lat) if first_place else fallback_coords[0])
    )
    base_lng = (
        float(settings.base_lng)
        if settings and settings.base_lng is not None
        else (float(first_place.lng) if first_place else fallback_coords[1])
    )
    tz_name = (settings.timezone if settings and settings.timezone else "UTC")
    base_elev = get_cached_elevation(db, base_lat, base_lng) or 30.0

    hourly = await fetch_open_meteo_hourly(
        db=db,
        lat=base_lat,
        lng=base_lng,
        date_str=trip_day.trip_date,
        elevation_m=base_elev,
    )
    daylight = compute_city_daylight_times(base_lat, base_lng, trip_day.trip_date, tz_name)
    strip = [extract_hour_weather_point(hourly, hr, is_outdoor=True) for hr in CITY_WEATHER_STRIP_HOURS]
    has_daytime_storm = any(
        pt["precip_prob_pct"] >= 50 or pt["precip_mm"] >= 1.5
        for pt in strip
    )
    summary = {
        "date": trip_day.trip_date,
        "base_city_name": settings.base_city_name if settings else None,
        "base_lat": base_lat,
        "base_lng": base_lng,
        **daylight,
        "hourly_strip": strip,
        "has_daytime_rain_risk": has_daytime_storm,
    }
    trip_day.weather_cache_json = json.dumps(summary, ensure_ascii=False)
    trip_day.weather_updated_at = utc_now()
    return summary, hourly, (base_lat, base_lng), base_elev


async def resolve_stop_weather_for_eta(
    db: Session,
    base_coords: tuple[float, float],
    base_elev_m: float,
    base_hourly: dict[str, list[Any]],
    stop_lat: float,
    stop_lng: float,
    stop_elev_m: float | None,
    date_str: str,
    eta_hhmm: str,
    is_outdoor: bool,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Определяет погоду на час `ETA`; для выездных точек (`>10 км` или `>300 м` высоты) подтягивает локальный прогноз."""
    dist_from_base_m = haversine_meters(base_coords[0], base_coords[1], stop_lat, stop_lng)
    eff_stop_elev = (
        float(stop_elev_m)
        if stop_elev_m is not None
        else (get_cached_elevation(db, stop_lat, stop_lng) or base_elev_m)
    )
    elev_delta_m = abs(eff_stop_elev - base_elev_m)
    eta_hour = parse_hhmm_to_minutes(eta_hhmm) // 60 if ":" in eta_hhmm else 12

    is_remote_excursion = (
        dist_from_base_m > REMOTE_STOP_DISTANCE_THRESHOLD_M
        or elev_delta_m > REMOTE_STOP_ELEVATION_DELTA_M
    )
    if is_remote_excursion:
        remote_hourly = await fetch_open_meteo_hourly(
            db=db,
            lat=stop_lat,
            lng=stop_lng,
            date_str=date_str,
            elevation_m=eff_stop_elev,
        )
        point_weather = extract_hour_weather_point(remote_hourly, eta_hour, is_outdoor=is_outdoor)
        point_weather["distance_from_base_km"] = round(dist_from_base_m / 1000.0, 1)
        point_weather["elevation_delta_m"] = int(round(eff_stop_elev - base_elev_m))
        point_weather["is_remote_excursion"] = True
        return point_weather, point_weather

    city_point = extract_hour_weather_point(base_hourly, eta_hour, is_outdoor=is_outdoor)
    city_point["is_remote_excursion"] = False
    return city_point, None


def load_trip_categories_map(db: Session) -> dict[int, list[str]]:
    """Загружает словарь `{place_id: [category_code, ...]}` (первичная категория идет первой)."""
    rows = (
        db.query(PlaceCategory)
        .order_by(PlaceCategory.is_primary.desc(), PlaceCategory.category.asc())
        .all()
    )
    cat_map: dict[int, list[str]] = {}
    for r in rows:
        cat_map.setdefault(r.place_id, []).append(r.category)
    return cat_map


def build_day_context_layers(
    db: Session,
    trip_day: TripDay,
    planned_place_ids: set[int],
    has_rain_risk: bool,
) -> dict[str, Any]:
    """Разделяет локации поездки на `active_options`, `muted_places`, `category_layers` и индекс `planned_days_by_place_id`.

    Не вырезает уже запланированные локации из `active_options`, чтобы любое жилье, транспорт, кафе или
    достопримечательность можно было добавить в маршрут одного или разных дней неограниченное число раз.
    """
    from app.routers.places import serialize_place

    _ = planned_place_ids
    all_places = (
        db.query(Place)
        .filter(Place.is_deleted.is_(False))
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    cat_map = load_trip_categories_map(db)
    all_days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    days_by_id = {d.id: d.day_number for d in all_days}
    wd_code = weekday_code_for_date(trip_day.trip_date)

    # Строим карту {place_id: [1, 3, ...]} — в каких днях поездки уже стоит каждая точка
    planned_days_by_place_id: dict[int, list[int]] = {}
    all_stops = db.query(DayStop).filter(DayStop.place_id.isnot(None)).all()
    for st in all_stops:
        d_num = days_by_id.get(st.day_id)
        if st.place_id is not None and d_num is not None:
            day_list = planned_days_by_place_id.setdefault(int(st.place_id), [])
            if d_num not in day_list:
                day_list.append(d_num)
    for pid in planned_days_by_place_id:
        planned_days_by_place_id[pid].sort()

    active_options: list[dict[str, Any]] = []
    muted_places: list[dict[str, Any]] = []
    category_layers: dict[str, list[dict[str, Any]]] = {k: [] for k in TOGGLEABLE_LAYER_CATEGORIES}

    for pl in all_places:
        cats = cat_map.get(pl.id, [])
        serialized = serialize_place(pl, db=db).model_dump(mode="json")

        for c_code in cats:
            if c_code in category_layers:
                category_layers[c_code].append(serialized)

        # Объекты проживания (accommodation) НЕ включаем в дефолтный слой музеев/достопримечательностей active_options —
        # для них есть собственные якорные пины отеля дня, слой жилья и умная кнопка «Отель» в шапке дня
        is_pure_accommodation = cats == ["accommodation"] or (
            "accommodation" in cats and not (set(cats) & OPTION_PRIMARY_CATEGORIES)
        )
        is_option_candidate = (
            not is_pure_accommodation
            and (bool(set(cats) & OPTION_PRIMARY_CATEGORIES) or ("transport" in cats))
        )
        logistics = parse_place_logistics(pl)

        # Проверка причин попадания в приглушенный слой (Muted / Inactive Layer)
        if pl.visit_status == "visited" or pl.status == "visited":
            visited_day_num = days_by_id.get(pl.visited_on_day_id or -1) or pl.day_number or 1
            muted_places.append(
                {
                    "place": serialized,
                    "reason_code": "already_visited",
                    "visited_day_number": visited_day_num,
                    "badge": f"Посещено (День {visited_day_num})",
                }
            )
            continue

        if is_place_closed_all_day(logistics, wd_code):
            muted_places.append(
                {
                    "place": serialized,
                    "reason_code": "closed_on_day",
                    "badge": "Закрыто по расписанию",
                }
            )
            continue

        is_outdoor_only = (getattr(pl, "environment", "mixed") or "mixed") == "outdoor"
        if has_rain_risk and (is_outdoor_only or logistics.seasonal_or_gated):
            muted_places.append(
                {
                    "place": serialized,
                    "reason_code": "weather_or_gated_closed",
                    "badge": "Дождь / Закрыт проход",
                }
            )
            continue

        if is_option_candidate and pl.visit_status == "unvisited":
            active_options.append(serialized)

    return {
        "active_options": active_options,
        "muted_places": muted_places,
        "category_layers": category_layers,
        "planned_days_by_place_id": planned_days_by_place_id,
    }


def find_nearby_open_now(
    db: Session,
    lat: float,
    lng: float,
    at_datetime_iso: str,
    max_walk_min: int = 15,
) -> list[dict[str, Any]]:
    """Радар «Свободный час / Что открыто рядом»: фильтрует не посещенные опции и еду/кофе в радиусе `max_walk_min`."""
    from app.routers.places import serialize_place

    try:
        dt = datetime.fromisoformat(at_datetime_iso.strip().replace("Z", "+00:00"))
    except ValueError:
        dt = datetime.now()

    wd_code = WEEKDAY_CODES[dt.weekday()]
    now_min = dt.hour * 60 + dt.minute
    # Комфортный городской шаг ~70 м/мин по уличной сетке (с учетом WALK_PATH_FACTOR = 1.25)
    walk_speed_m_per_min = 70.0

    cat_map = load_trip_categories_map(db)
    allowed_radar_cats = OPTION_PRIMARY_CATEGORIES | {"food_meal", "food_snack", "shopping"}

    matches: list[dict[str, Any]] = []
    for pl in db.query(Place).filter(Place.is_deleted.is_(False)).all():
        if pl.visit_status != "unvisited" or pl.status in ("visited", "skipped"):
            continue
        cats = set(cat_map.get(pl.id, []))
        if not (cats & allowed_radar_cats):
            continue

        raw_dist_m = haversine_meters(lat, lng, pl.lat, pl.lng)
        est_walk_dist_m = raw_dist_m * WALK_PATH_FACTOR
        est_walk_min = max(1, int(round(est_walk_dist_m / walk_speed_m_per_min)))
        if est_walk_min > max_walk_min:
            continue

        logistics = parse_place_logistics(pl)
        if not is_place_open_at_instant(logistics, wd_code, now_min):
            continue

        matches.append(
            {
                "place": serialize_place(pl, db=db).model_dump(mode="json"),
                "distance_m": int(round(est_walk_dist_m)),
                "walk_min": est_walk_min,
                "categories": sorted(cats),
            }
        )

    matches.sort(key=lambda item: (item["walk_min"], item["distance_m"]))
    return matches
