"""Сервис живого погодного радара по точкам маршрута на базе бесплатного API Open-Meteo.

Обеспечивает:
- Запрос почасового прогноза (`temperature_2m`, `precipitation_probability`, `precipitation`, `weather_code`, `wind_speed_10m`)
  из Open-Meteo (`https://api.open-meteo.com/v1/forecast`).
- Двухуровневое кэширование (в памяти процесса + таблица `WeatherCache` в SQLite) на 30 минут
  по округленным координатам `(round(lat, 2), round(lng, 2))` и дате `YYYY-MM-DD`.
- Определение погоды строго на расчетный час прибытия (`ETA`) в каждую активную точку маршрута дня
  с поддержкой режимов `trip_date` (на дату поездки) и `today` (погода сегодня).
- Честную классификацию интенсивности осадков (`слабый дождь`, `умеренный дождь`, `сильный ливень` в `мм/ч`)
  без ложных тревог при низкой вероятности (`< 25%` и `< 0.2 мм/ч`).
"""

from datetime import date, datetime
import json
import math
import re
from typing import Any
import httpx
from sqlalchemy.orm import Session

from app.config import OPEN_METEO_FORECAST_URL
from app.models import Place, TripSettings, WeatherCache, utc_now
from app.schemas import DayWeatherResponse, StopWeatherSchema
from app.services.day_briefing_resolver import (
    build_unified_day_plan_for_weather_and_briefing,
    purge_foreign_weather_cache_entries,
    resolve_day_reference_coordinates,
    resolve_trip_timezone_obj,
)

WEATHER_CACHE_TTL_SECONDS = 30 * 60  # 30 минут

# In-memory кэш: ключ -> (timestamp_utc, hourly_dict)
_WEATHER_MEM_CACHE: dict[str, tuple[datetime, dict[str, list[Any]]]] = {}

INDOOR_OR_COVERED_KEYWORDS = (
    "пещер",
    "jaskyňa",
    "jaskyna",
    "терм",
    "bešeňová",
    "besenova",
    "tatralandia",
    "aquapark",
    "музей",
    "múzeum",
    "галере",
    "колыб",
    "koliba",
    "ресторан",
    "кафе",
    "сыроварн",
    "салаш",
    "salaš",
    "отель",
    "hotel",
    "апартамент",
    "торговый центр",
    "супермаркет",
    "аэропорт",
    "edencars",
)


def clear_weather_memory_cache() -> None:
    """Очищает in-memory кэш погоды (используется в модульных тестах)."""
    _WEATHER_MEM_CACHE.clear()


def build_weather_cache_key(lat: float, lng: float, date_str: str) -> str:
    """Формирует ключ кэша по округленным координатам `(round(lat, 2), round(lng, 2))` и дате.

    Args:
        lat (float): Широта точки.
        lng (float): Долгота точки.
        date_str (str): Календарная дата в формате `'YYYY-MM-DD'`.

    Returns:
        str: Строковый ключ вида `'48.78:18.58:2026-10-24'`.
    """
    return f"{round(float(lat), 2):.2f}:{round(float(lng), 2):.2f}:{date_str}"


def map_wmo_weather_code(wmo_code: int) -> tuple[str, str]:
    """Преобразует код погоды WMO (`0..99`) в нормализованный тип и русскую подпись.

    Args:
        wmo_code (int): Числовой код погоды WMO из Open-Meteo.

    Returns:
        tuple[str, str]: Пара `(condition, condition_label)` из набора
        `('clear', 'cloudy', 'rain', 'snow', 'fog')`.
    """
    code = int(wmo_code)
    if code in (0, 1):
        return "clear", "Ясно"
    if code in (2, 3):
        return "cloudy", "Облачно"
    if code in (45, 48):
        return "fog", "Туман"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow", "Снег"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99):
        return "rain", "Дождь"
    return "cloudy", "Облачно"


def classify_precipitation(
    precip_prob_pct: int,
    precip_mm: float,
    wmo_code: int,
    is_outdoor: bool = True,
) -> tuple[str, str, str, str | None]:
    """Классифицирует интенсивность осадков по вероятности (`%`), силе (`мм/ч`) и коду WMO.

    Правила классификации:
    1. Если `precip_prob_pct < 25` и `precip_mm < 0.2`: никаких предупреждений про дождь не выводится,
       даже если WMO-код указывал на слабую морось (нормализуется в `'cloudy'`).
    2. Если ожидаются осадки (`precip_prob_pct >= 25` или `precip_mm >= 0.2` при коде дождя/снега):
       формируется подпись для бейджа с вероятностью и силой явления:
       например, `'35% слабый дождь'`, `'65% умеренный дождь (1.8 мм)'` или `'85% сильный ливень (5.2 мм)'`.
    3. Предупреждение `rain_warning` генерируется ТОЛЬКО при реальной непогоде
       (`precip_prob_pct >= 45` или `precip_mm >= 1.0`) на открытой природной точке.

    Args:
        precip_prob_pct (int): Вероятность осадков в процентах (`0..100`).
        precip_mm (float): Интенсивность осадков в миллиметрах в час (`мм/ч`).
        wmo_code (int): Числовой код погоды WMO.
        is_outdoor (bool): Признак открытой природной локации.

    Returns:
        tuple[str, str, str, str | None]: Кортеж
        `(condition, condition_label, precip_intensity_label, rain_warning)`.
    """
    prob = max(0, min(100, int(precip_prob_pct)))
    mm = max(0.0, round(float(precip_mm), 1))
    cond_code, cond_label = map_wmo_weather_code(wmo_code)

    if prob < 25 and mm < 0.2:
        if cond_code in ("rain", "snow"):
            return "cloudy", "Облачно", "", None
        return cond_code, cond_label, "", None

    is_precip_expected = prob >= 25 or (cond_code in ("rain", "snow") and mm >= 0.2)
    if not is_precip_expected:
        return cond_code, cond_label, "", None

    is_snow = cond_code == "snow" or int(wmo_code) in (71, 73, 75, 77, 85, 86)
    if is_snow:
        cond_code = "snow"
        if mm >= 2.5:
            intensity_word = "сильный снегопад"
        elif mm >= 0.8:
            intensity_word = "умеренный снег"
        else:
            intensity_word = "слабый снег"
    else:
        cond_code = "rain"
        if mm >= 4.0 or int(wmo_code) in (65, 82, 95, 96, 99):
            intensity_word = "сильный ливень"
        elif mm >= 1.0 or int(wmo_code) in (63, 81) or (mm >= 0.5 and prob >= 60):
            intensity_word = "умеренный дождь"
        else:
            intensity_word = "слабый дождь"

    cond_label = intensity_word[:1].upper() + intensity_word[1:]
    if mm >= 0.5:
        badge_precip_label = f"{prob}% {intensity_word} ({mm:.1f} мм)"
    else:
        badge_precip_label = f"{prob}% {intensity_word}"

    rain_warn: str | None = None
    if is_outdoor and (prob >= 45 or mm >= 1.0):
        mm_suffix = f", ~{mm:.1f} мм/ч" if mm >= 0.2 else ""
        rain_warn = (
            f"{cond_label} (вероятность {prob}%{mm_suffix}) на открытой точке — "
            f"рекомендуем плащ-дождевик или крытую альтернативу (пещера, замок, термы)"
        )

    return cond_code, cond_label, badge_precip_label, rain_warn


def is_place_visited(place: Place | None) -> bool:
    """Проверяет, посещена ли уже точка маршрута (`status == 'visited'` или есть отметка чек-ина).

    Args:
        place (Place | None): ORM-объект точки маршрута.

    Returns:
        bool: `True`, если точка уже посещена группой.
    """
    if place is None:
        return False
    return bool(
        place.status == "visited"
        or getattr(place, "arrived_at", None) is not None
        or getattr(place, "actual_arrival", None) is not None
        or getattr(place, "visited_at", None) is not None
    )


def is_outdoor_natural_place(place: Place) -> bool:
    """Определяет, является ли точка открытой природной или панорамной локацией.

    Args:
        place (Place): ORM-объект точки маршрута.

    Returns:
        bool: `True`, если локация находится под открытым небом и чувствительна к осадкам.
    """
    env = (getattr(place, "environment", None) or "").strip().lower()
    if env == "outdoor":
        return True
    if env == "indoor":
        return False
    cat = (place.layer_category or "attraction").lower()
    if cat in ("snack", "meal", "food", "hotel", "shopping", "logistics", "parking", "waypoint"):
        return False
    n_low = (place.name or "").lower()
    if any(kw in n_low for kw in INDOOR_OR_COVERED_KEYWORDS):
        return False
    return True


def _build_deterministic_hourly_fallback(
    lat: float,
    lng: float,
    elevation_m: float | None = None,
    date_str: str | None = None,
) -> dict[str, list[Any]]:
    """Строит реалистичный почасовой профиль с учетом широты, месяца года и высотного градиента (-6.5°C / 1000 м) при офлайне.

    Args:
        lat (float): Широта точки.
        lng (float): Долгота точки.
        elevation_m (float | None): Высота над уровнем моря в метрах.
        date_str (str | None): Календарная дата `'YYYY-MM-DD'` для учета сезона.

    Returns:
        dict[str, list[Any]]: Списки `temperature_2m`, `precipitation_probability`,
        `precipitation`, `weather_code`, `wind_speed_10m` на 24 часа.
    """
    default_elev = 900.0 if (48.8 <= lat <= 49.4 and 18.8 <= lng <= 20.6) else 60.0
    elev = float(elevation_m) if elevation_m is not None else default_elev
    lapse_delta = -0.0065 * max(0.0, elev - 200.0)

    month = 10
    if date_str and len(date_str) >= 7:
        try:
            month = date.fromisoformat(date_str[:10]).month
        except ValueError:
            month = 10
    # Сезонная поправка (зимой прохладнее, летом теплее; южные широты вроде Неаполя 40.8° мягче зимой)
    seasonal_offset = 7.5 * math.cos((month - 7) * math.pi / 6.0)
    lat_base = 22.0 - max(0.0, abs(lat) - 35.0) * 0.65
    base_afternoon = lat_base + seasonal_offset * 0.55 + lapse_delta
    temps: list[float] = []
    precips: list[int] = []
    precip_mms: list[float] = []
    codes: list[int] = []
    winds: list[float] = []

    coord_seed = int(abs(round(lat * 100) + round(lng * 100))) % 5
    for h in range(24):
        diurnal = -4.0 * math.cos((h - 4) * math.pi / 12.0)
        t_val = round(base_afternoon + diurnal - 1.5, 1)
        temps.append(t_val)
        is_mountain_afternoon = elev >= 850.0 and 13 <= h <= 17 and coord_seed == 0
        p_prob = 55 if is_mountain_afternoon else (15 if 12 <= h <= 18 else 10)
        p_mm = 1.4 if is_mountain_afternoon else 0.0
        precips.append(p_prob)
        precip_mms.append(p_mm)
        codes.append(61 if p_prob >= 50 else (2 if 10 <= h <= 17 else 1))
        winds.append(round(10.0 + (elev / 250.0), 1))

    return {
        "temperature_2m": temps,
        "precipitation_probability": precips,
        "precipitation": precip_mms,
        "weather_code": codes,
        "wind_speed_10m": winds,
    }


async def fetch_open_meteo_hourly(
    db: Session | None,
    lat: float,
    lng: float,
    date_str: str,
    elevation_m: float | None = None,
) -> dict[str, list[Any]]:
    """Возвращает 24-часовой прогноз погоды Open-Meteo с кэшированием на 30 минут в памяти и SQLite.

    Args:
        db (Session | None): Сессия базы данных поездки для чтения/записи `WeatherCache`.
        lat (float): Широта точки.
        lng (float): Долгота точки.
        date_str (str): Календарная дата `'YYYY-MM-DD'`.
        elevation_m (float | None): Высота точки для оффлайн-фолбэка.

    Returns:
        dict[str, list[Any]]: Словарь почасовых массивов на 24 часа.
    """
    cache_key = build_weather_cache_key(lat, lng, date_str)
    now = utc_now()

    mem_hit = _WEATHER_MEM_CACHE.get(cache_key)
    if mem_hit is not None:
        cached_at, payload = mem_hit
        if (now - cached_at).total_seconds() <= WEATHER_CACHE_TTL_SECONDS:
            return payload

    if db is not None:
        row = db.query(WeatherCache).filter(WeatherCache.cache_key == cache_key).first()
        if row and row.updated_at and (now - row.updated_at).total_seconds() <= WEATHER_CACHE_TTL_SECONDS:
            try:
                parsed = json.loads(row.payload_json or "{}")
                if isinstance(parsed, dict) and len(parsed.get("temperature_2m", [])) >= 24:
                    _WEATHER_MEM_CACHE[cache_key] = (row.updated_at, parsed)
                    return parsed
            except Exception:
                pass

    r_lat, r_lng = round(float(lat), 2), round(float(lng), 2)
    url = (
        f"{OPEN_METEO_FORECAST_URL}?latitude={r_lat}&longitude={r_lng}"
        f"&hourly=temperature_2m,precipitation_probability,precipitation,weather_code,wind_speed_10m"
        f"&timezone=auto&start_date={date_str}&end_date={date_str}"
    )
    hourly_data: dict[str, list[Any]] | None = None
    try:
        async with httpx.AsyncClient(timeout=4.0) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            body = resp.json()
            raw_hourly = body.get("hourly") if isinstance(body, dict) else None
            if isinstance(raw_hourly, dict) and len(raw_hourly.get("temperature_2m", [])) >= 24:
                hourly_data = {
                    "temperature_2m": list(raw_hourly["temperature_2m"][:24]),
                    "precipitation_probability": list(
                        raw_hourly.get("precipitation_probability", [0] * 24)[:24]
                    ),
                    "precipitation": list(raw_hourly.get("precipitation", [0.0] * 24)[:24]),
                    "weather_code": list(raw_hourly.get("weather_code", [1] * 24)[:24]),
                    "wind_speed_10m": list(raw_hourly.get("wind_speed_10m", [10.0] * 24)[:24]),
                }
    except Exception:
        hourly_data = None

    if hourly_data is None:
        hourly_data = _build_deterministic_hourly_fallback(lat, lng, elevation_m, date_str=date_str)

    _WEATHER_MEM_CACHE[cache_key] = (now, hourly_data)
    if db is not None:
        try:
            row = db.query(WeatherCache).filter(WeatherCache.cache_key == cache_key).first()
            serialized = json.dumps(hourly_data, ensure_ascii=False)
            if row:
                row.payload_json = serialized
                row.updated_at = now
            else:
                db.add(WeatherCache(cache_key=cache_key, payload_json=serialized, updated_at=now))
            db.commit()
        except Exception:
            db.rollback()

    return hourly_data


def _extract_hour_from_eta_label(eta_str: str | None, fallback_hour: int = 12) -> int:
    """Извлекает час суток (`0..23`) из строки времени (`'14:30'`, `'после 13:15'`, `'~11:00'`, `'до 16:00'`)."""
    if not eta_str:
        return max(0, min(23, int(fallback_hour)))
    match = re.search(r"(\d{1,2}):(\d{2})", str(eta_str))
    if match:
        return max(0, min(23, int(match.group(1))))
    return max(0, min(23, int(fallback_hour)))


async def get_day_weather_forecast(
    db: Session,
    day_number: int,
    start_time: str = "09:00",
    date_mode: str = "trip_date",
) -> DayWeatherResponse:
    """Формирует полный прогноз погоды по реальным остановкам дня (`day_stops` в City v2 или `Place` в Roadtrip) строго по координатам поездки.

    Поддерживает два режима даты (`date_mode`):
    - `'trip_date'` — прогноз на календарную дату дня маршрута (например, `2026-12-14`).
    - `'today'` — живая погода сегодня в регионе поездки по тем же точкам дня.

    Никогда не подставляет зашитые координаты другой страны: если в дне еще нет остановок,
    берет координаты активной брони жилья/аэропорта, медианные координаты точек поездки или базового города.
    """
    from app.services.city_weather_and_layers import compute_city_daylight_times

    settings = db.query(TripSettings).first()
    plan = await build_unified_day_plan_for_weather_and_briefing(
        db=db,
        day_number=day_number,
        start_time=start_time,
    )
    trip_date = plan["trip_date"]
    trip_date_str = plan["trip_date_str"]
    route_res = plan["route_res"]
    places_by_id: dict[int, Place] = plan["places_by_id"]
    visited_keys: set[int] = plan["visited_stop_keys"]
    stop_coords: list[tuple[float, float]] = plan["stop_coords"]

    ref_lat, ref_lng = await resolve_day_reference_coordinates(
        db=db,
        day_number=day_number,
        trip_date_str=trip_date_str,
        day_stop_coords=stop_coords,
    )
    purge_foreign_weather_cache_entries(
        db=db,
        valid_coords=[*stop_coords, (ref_lat, ref_lng)],
    )

    trip_tz = resolve_trip_timezone_obj(settings, fallback_coords=(ref_lat, ref_lng))
    normalized_mode = "today" if str(date_mode).strip().lower() == "today" else "trip_date"
    target_date = datetime.now(trip_tz).date() if normalized_mode == "today" else trip_date
    date_str = target_date.isoformat()
    now_hour = datetime.now(trip_tz).hour

    stop_forecasts: list[StopWeatherSchema] = []
    elevations: list[float] = []

    for stop in route_res.stops:
        pl = places_by_id.get(stop.place_id)
        elev = getattr(pl, "elevation_m", None) if pl else None
        if elev is not None:
            elevations.append(float(elev))

        eta_hour = _extract_hour_from_eta_label(stop.eta, fallback_hour=now_hour)
        hourly = await fetch_open_meteo_hourly(db, stop.lat, stop.lng, date_str, elev)
        temp_c = round(float(hourly["temperature_2m"][eta_hour]))
        precip_pct = int(hourly.get("precipitation_probability", [0] * 24)[eta_hour] or 0)
        precip_list = hourly.get("precipitation") or [0.0] * 24
        precip_mm = round(float(precip_list[eta_hour] or 0.0), 1)
        wmo = int(hourly["weather_code"][eta_hour] or 1)
        wind_kmh = round(float(hourly["wind_speed_10m"][eta_hour] or 0.0), 1)
        outdoor = is_outdoor_natural_place(pl) if pl else False

        cond_code, cond_label, precip_intensity_label, rain_warn = classify_precipitation(
            precip_prob_pct=precip_pct,
            precip_mm=precip_mm,
            wmo_code=wmo,
            is_outdoor=outdoor,
        )

        stop_forecasts.append(
            StopWeatherSchema(
                place_id=stop.place_id,
                name=stop.name,
                lat=stop.lat,
                lng=stop.lng,
                eta=stop.eta,
                etd=stop.etd,
                hour=eta_hour,
                temp_c=temp_c,
                precip_prob_pct=precip_pct,
                precip_mm=precip_mm,
                precip_intensity_label=precip_intensity_label,
                wind_speed_kmh=wind_kmh,
                condition=cond_code,
                condition_label=cond_label,
                is_outdoor=outdoor,
                is_visited=(stop.place_id in visited_keys) or is_place_visited(pl),
                rain_warning=rain_warn,
            )
        )

    # Синхронизируем карточки Утро / День / Вечер с часами городской шкалы city_weather_and_layers.py (9ч / 15ч / 21ч в City v2)
    afternoon_hr = 15 if plan["is_city_mode"] else 14
    evening_hr = 21 if plan["is_city_mode"] else 19

    if stop_forecasts:
        first_hourly = await fetch_open_meteo_hourly(
            db, stop_forecasts[0].lat, stop_forecasts[0].lng, date_str
        )
        last_hourly = await fetch_open_meteo_hourly(
            db, stop_forecasts[-1].lat, stop_forecasts[-1].lng, date_str
        )
        morning_t = round(float(first_hourly["temperature_2m"][9]))
        afternoon_t = round(float(first_hourly["temperature_2m"][afternoon_hr]))
        evening_t = round(float(last_hourly["temperature_2m"][evening_hr]))
        all_day_temps = [s.temp_c for s in stop_forecasts] + [morning_t, afternoon_t, evening_t]
        min_t, max_t = min(all_day_temps), max(all_day_temps)
        max_p = max(s.precip_prob_pct for s in stop_forecasts)
        max_mm = max(s.precip_mm for s in stop_forecasts)
        dom_cond = (
            "rain"
            if any(s.condition == "rain" for s in stop_forecasts)
            else stop_forecasts[len(stop_forecasts) // 2].condition
        )
    else:
        ref_hourly = await fetch_open_meteo_hourly(db, ref_lat, ref_lng, date_str)
        morning_t = round(float(ref_hourly["temperature_2m"][9]))
        afternoon_t = round(float(ref_hourly["temperature_2m"][afternoon_hr]))
        evening_t = round(float(ref_hourly["temperature_2m"][evening_hr]))
        min_t = min(morning_t, afternoon_t, evening_t)
        max_t = max(morning_t, afternoon_t, evening_t)
        max_p = int(max(ref_hourly["precipitation_probability"][9:22] or [0]))
        max_mm = round(float(max((ref_hourly.get("precipitation") or [0.0] * 24)[9:22] or [0.0])), 1)
        wmo_mid = int((ref_hourly.get("weather_code") or [1] * 24)[afternoon_hr] or 1)
        dom_cond, _ = map_wmo_weather_code(wmo_mid)

    if elevations and (max(elevations) - min(elevations) >= 350):
        elev_note = (
            f"Перепад высот на маршруте: от {int(min(elevations))} м до {int(max(elevations))} м "
            f"(в горах прохладнее на {max(2, round((max(elevations) - min(elevations)) * 0.0065))}°C)"
        )
    else:
        elev_note = f"Температура в течение дня: от {min_t:+d}°C до {max_t:+d}°C"

    daylight = compute_city_daylight_times(ref_lat, ref_lng, date_str, trip_tz.key)
    sunset_hhmm = daylight["sunset_time"]

    return DayWeatherResponse(
        day_number=day_number,
        date_str=date_str,
        trip_date_str=trip_date_str,
        date_mode=normalized_mode,
        sunset_time=sunset_hhmm,
        min_temp_c=min_t,
        max_temp_c=max_t,
        max_precip_prob_pct=max_p,
        max_precip_mm=max_mm,
        dominant_condition=dom_cond,
        morning_temp_c=morning_t,
        afternoon_temp_c=afternoon_t,
        evening_temp_c=evening_t,
        elevation_delta_note=elev_note,
        stops=stop_forecasts,
    )
