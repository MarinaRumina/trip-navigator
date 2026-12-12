"""Сервис автоматической подстановки якорных точек старта и финиша поездки/дня (`day_hotel_anchors.py`).

Обеспечивает универсальную (Geography-Agnostic) логистическую цепочку для `trip_mode == 'city'`:
1. Жилье (`accommodation`, `status == 'confirmed'`):
   - в обычные дни проживания первым (`anchor_start`) и последним (`anchor_end`) пунктами выступает отель;
   - в день переезда (`start_booking_id != end_booking_id`, оба `accommodation`) — утром выезд из Отеля 1, вечером заезд в Отель 2.
2. День прибытия (День 1 / дата подтвержденного `flight` | `train` | `ferry`, когда предыдущей ночевки в городе нет):
   - Первым пунктом (`order_index = 0`, `stop_role = 'anchor_start'`) ставится **Аэропорт / Вокзал прилета**
     с указанием номера рейса и терминала прибытия (если он есть в брони);
   - Если на дату прилета есть подтвержденная бронь аренды автомобиля (`car_rental`, `pickup_date == trip_date`),
     сразу после аэропорта (`order_index = 1`) ставится остановка **Получение авто** (`booking_id = car_rental.id`);
   - Последним пунктом дня (`stop_role = 'anchor_end'`) ставится вечернее жилье заселения.
3. День вылета / завершения поездки (дата обратного `flight` | `train` | `ferry`, когда вечерней ночевки в городе уже нет):
   - Первым пунктом (`order_index = 0`, `stop_role = 'anchor_start'`) ставится утреннее жилье выезда;
   - Если на дату вылета есть возврат арендованного автомобиля (`car_rental`, `dropoff_date == trip_date`),
     непосредственно ПЕРЕД аэропортом ставится остановка **Возврат авто** (`... -> Возврат авто -> Аэропорт (Терминал)`);
   - Последним пунктом (`stop_role = 'anchor_end'`) ставится **Аэропорт / Вокзал вылета** (с терминалом и временем рейса).
4. Уважение ручного удаления якорей пользователем через флаги `TripDay.suppress_start_anchor`, `suppress_end_anchor`
   и `suppress_car_rental_anchor` с восстановлением при кнопке «Очистить день» (`reset_suppression=True`).
"""

import json
import re
from typing import Optional
from sqlalchemy.orm import Session

from app.models import Booking, DayStop, Place, TripDay, TripSettings
from app.services.booking_dedup_and_places import _fuzzy_similarity
from app.services.kml_importer import haversine_meters, slugify
from app.services.place_layers import (
    map_v2_category_to_legacy_layer,
    sync_place_categories_in_db,
)

TRANSPORT_HUB_TYPES = {"flight", "train", "ferry"}
TERMINAL_EXTRACT_RE = re.compile(
    r"(?:Terminal|Терминал|טרמינל|Term\.?)\s*[:#\-]?\s*([A-ZА-Я0-9]{1,4})\b",
    re.IGNORECASE,
)


def extract_booking_terminal(booking: Optional[Booking]) -> Optional[str]:
    """Извлекает номер/букву терминала из явного поля `booking.terminal`, `raw_extracted_json`, `notes` или `address`."""
    if booking is None:
        return None

    explicit = (getattr(booking, "terminal", None) or "").strip()
    if explicit:
        cleaned = re.sub(
            r"^(?:Terminal|Терминал|טרמינל|Term\.?)\s*[:#\-]?\s*",
            "",
            explicit,
            flags=re.IGNORECASE,
        ).strip()
        return cleaned or explicit

    raw_json_str = getattr(booking, "raw_extracted_json", None)
    if raw_json_str:
        try:
            raw_obj = json.loads(raw_json_str)
            if isinstance(raw_obj, dict):
                for key in ("terminal", "arrival_terminal", "departure_terminal"):
                    val = str(raw_obj.get(key) or "").strip()
                    if val:
                        cleaned = re.sub(
                            r"^(?:Terminal|Терминал|טרמינל|Term\.?)\s*[:#\-]?\s*",
                            "",
                            val,
                            flags=re.IGNORECASE,
                        ).strip()
                        return cleaned or val
        except Exception:
            pass

    for candidate_text in (booking.notes, booking.address, booking.title):
        if not candidate_text:
            continue
        match = TERMINAL_EXTRACT_RE.search(str(candidate_text))
        if match:
            return match.group(1).upper()
    return None


def is_true_accommodation_change_day(
    start_booking: Optional[Booking],
    end_booking: Optional[Booking],
) -> bool:
    """Возвращает `True` ТОЛЬКО если утром и вечером стоят два РАЗНЫХ подтвержденных жилья (`accommodation`)."""
    if start_booking is None or end_booking is None:
        return False
    if start_booking.id == end_booking.id:
        return False
    return (
        start_booking.booking_type == "accommodation"
        and end_booking.booking_type == "accommodation"
    )


def _create_local_place_for_anchor(
    db: Session,
    all_places: list[Place],
    place_title: str,
    v2_category: str,
    lat_val: float,
    lng_val: float,
    address: Optional[str] = None,
    google_place_id: Optional[str] = None,
    duration_min: int = 0,
) -> Place:
    """Создает локальную запись `Place` в справочнике поездки за `0` платных вызовов API."""
    existing_slugs = {p.slug for p in all_places}
    base_slug = slugify(place_title)
    slug = base_slug
    idx = 2
    while slug in existing_slugs:
        slug = f"{base_slug}_{idx}"
        idx += 1

    links = [
        {
            "title": "Открыть в Google Maps",
            "url": f"https://www.google.com/maps/search/?api=1&query={lat_val},{lng_val}",
        }
    ]
    created = Place(
        slug=slug,
        google_place_id=google_place_id,
        name=place_title,
        address=address,
        lat=lat_val,
        lng=lng_val,
        day_number=0,
        sort_order=len(all_places) + 1,
        layer_category=map_v2_category_to_legacy_layer(v2_category),
        is_optional=True,
        is_active_in_route=False,
        status="planned",
        visit_status="unvisited",
        planned_duration_min=duration_min,
        source="booking_sync",
        external_links_json=json.dumps(links, ensure_ascii=False),
        created_by="Booking Sync",
        updated_by="Booking Sync",
    )
    db.add(created)
    db.flush()
    sync_place_categories_in_db(
        db=db,
        place_id=created.id,
        categories=[v2_category],
        primary_category=v2_category,
    )
    all_places.append(created)
    return created


def resolve_or_create_place_for_accommodation_booking(
    db: Session,
    booking: Booking,
) -> Optional[Place]:
    """Находит существующую точку `Place` подтвержденного отеля на карте или создает её без платных запросов."""
    if booking.booking_type != "accommodation" or booking.status != "confirmed":
        return None

    all_places = db.query(Place).order_by(Place.id.asc()).all()
    place_title = (booking.title or "").strip()
    if not place_title:
        return None

    best_match: Optional[Place] = None
    best_score = 0.0

    for pl in all_places:
        if getattr(pl, "is_deleted", False):
            continue
        if booking.google_place_id and pl.google_place_id and booking.google_place_id == pl.google_place_id:
            return pl
        if booking.lat is not None and booking.lng is not None:
            dist_m = haversine_meters(pl.lat, pl.lng, float(booking.lat), float(booking.lng))
            sim = _fuzzy_similarity(pl.name, place_title)
            if dist_m <= 120.0 and (sim >= 0.45 or pl.layer_category == "hotel"):
                return pl
        sim_name = _fuzzy_similarity(pl.name, place_title)
        if sim_name > best_score:
            best_score = sim_name
            best_match = pl

    if best_match is not None and best_score >= 0.72:
        return best_match

    settings = db.query(TripSettings).first()
    lat_val = (
        float(booking.lat)
        if booking.lat is not None
        else (float(settings.base_lat) if settings and settings.base_lat is not None else None)
    )
    lng_val = (
        float(booking.lng)
        if booking.lng is not None
        else (float(settings.base_lng) if settings and settings.base_lng is not None else None)
    )
    if lat_val is None or lng_val is None:
        return None

    return _create_local_place_for_anchor(
        db=db,
        all_places=all_places,
        place_title=place_title,
        v2_category="accommodation",
        lat_val=lat_val,
        lng_val=lng_val,
        address=booking.address,
        google_place_id=booking.google_place_id,
        duration_min=0,
    )


def _format_clean_hub_place_name(booking: Booking, settings: Optional[TripSettings]) -> str:
    """Формирует понятное название аэропорта/вокзала (с приоритетом города/кода самой брони перед `base_city_name`)."""
    dest_city = (getattr(booking, "destination_city", None) or "").strip()
    dest_code = (getattr(booking, "destination_code", None) or "").strip()
    orig_city = (getattr(booking, "origin_city", None) or "").strip()
    orig_code = (getattr(booking, "origin_code", None) or "").strip()
    base_city = (settings.base_city_name if settings else None) or ""

    # Если прилет/прибытие задано явно (например, Рим FCO при базовом городе Неаполь) — берем его, не подменяя базовым городом!
    hub_city_hint = dest_city or orig_city
    if dest_code and dest_city:
        hub_city_hint = f"{dest_city} ({dest_code})"
    elif dest_code:
        hub_city_hint = dest_code

    raw = (booking.address or hub_city_hint or base_city or booking.title or "Транспортный узел").strip()
    low = raw.lower()
    has_hub_word = any(
        w in low
        for w in (
            "airport",
            "aeroporto",
            "аэропорт",
            "station",
            "stazione",
            "вокзал",
            "port",
            "porto",
            "порт",
            "נמל",
        )
    )
    if has_hub_word:
        return raw
    if booking.booking_type == "flight":
        return f"Аэропорт {raw}"
    if booking.booking_type == "train":
        return f"Вокзал {raw}"
    if booking.booking_type == "ferry":
        return f"Порт {raw}"
    return raw


def resolve_or_create_place_for_transport_hub(
    db: Session,
    booking: Booking,
) -> Optional[Place]:
    """Находит или создает точку `Place` аэропорта/вокзала для подтвержденного рейса/поезда за `0` платных вызовов."""
    if booking.booking_type not in TRANSPORT_HUB_TYPES or booking.status != "confirmed":
        return None

    settings = db.query(TripSettings).first()
    all_places = db.query(Place).order_by(Place.id.asc()).all()
    desired_hub_name = _format_clean_hub_place_name(booking, settings)

    for pl in all_places:
        if getattr(pl, "is_deleted", False):
            continue
        if booking.google_place_id and pl.google_place_id and booking.google_place_id == pl.google_place_id:
            # Если ранее точка аэропорта называлась просто именем города ("Неаполь") — уточняем имя до аэропорта
            if settings and settings.base_city_name and pl.name.strip().lower() == settings.base_city_name.strip().lower():
                pl.name = desired_hub_name
            return pl
        if booking.lat is not None and booking.lng is not None:
            dist_m = haversine_meters(pl.lat, pl.lng, float(booking.lat), float(booking.lng))
            if dist_m <= 220.0 and pl.layer_category in ("logistics", "transport", "attraction"):
                if settings and settings.base_city_name and pl.name.strip().lower() == settings.base_city_name.strip().lower():
                    pl.name = desired_hub_name
                return pl

    for pl in all_places:
        if getattr(pl, "is_deleted", False):
            continue
        if _fuzzy_similarity(pl.name, desired_hub_name) >= 0.78:
            return pl
        dest_c = (getattr(booking, "destination_city", None) or "").strip()
        dest_cd = (getattr(booking, "destination_code", None) or "").strip().upper()
        if dest_cd and dest_cd in pl.name.upper() and pl.layer_category in ("logistics", "transport", "attraction"):
            return pl
        if dest_c and _fuzzy_similarity(pl.name, f"Аэропорт {dest_c}") >= 0.78:
            return pl

    lat_val = (
        float(booking.lat)
        if booking.lat is not None
        else (float(settings.base_lat) if settings and settings.base_lat is not None else None)
    )
    lng_val = (
        float(booking.lng)
        if booking.lng is not None
        else (float(settings.base_lng) if settings and settings.base_lng is not None else None)
    )
    if lat_val is None or lng_val is None:
        return None

    return _create_local_place_for_anchor(
        db=db,
        all_places=all_places,
        place_title=desired_hub_name,
        v2_category="transport",
        lat_val=lat_val,
        lng_val=lng_val,
        address=booking.address,
        google_place_id=booking.google_place_id,
        duration_min=0,
    )


def resolve_or_create_place_for_car_rental(
    db: Session,
    booking: Booking,
    is_dropoff: bool = False,
    fallback_hub_place: Optional[Place] = None,
) -> Optional[Place]:
    """Находит или создает точку получения (`is_dropoff=False`) или возврата (`is_dropoff=True`) арендованного автомобиля."""
    if booking.booking_type != "car_rental" or booking.status != "confirmed":
        return None

    settings = db.query(TripSettings).first()
    all_places = db.query(Place).order_by(Place.id.asc()).all()

    provider = (booking.provider_name or booking.title or "Аренда авто").strip()
    loc_text = (
        (getattr(booking, "dropoff_location", None) if is_dropoff else getattr(booking, "pickup_location", None))
        or booking.address
        or ""
    ).strip()

    action_prefix = "Возврат авто" if is_dropoff else "Получение авто"
    label = f"{action_prefix}: {provider}" + (f" ({loc_text})" if loc_text and loc_text.lower() not in provider.lower() else "")

    target_lat: Optional[float] = None
    target_lng: Optional[float] = None
    if is_dropoff and getattr(booking, "dropoff_lat", None) is not None and getattr(booking, "dropoff_lng", None) is not None:
        target_lat = float(booking.dropoff_lat)
        target_lng = float(booking.dropoff_lng)
    elif booking.lat is not None and booking.lng is not None:
        target_lat = float(booking.lat)
        target_lng = float(booking.lng)
    elif fallback_hub_place is not None:
        target_lat = float(fallback_hub_place.lat)
        target_lng = float(fallback_hub_place.lng)
    elif settings and settings.base_lat is not None and settings.base_lng is not None:
        target_lat = float(settings.base_lat)
        target_lng = float(settings.base_lng)

    if target_lat is None or target_lng is None:
        return None

    for pl in all_places:
        if getattr(pl, "is_deleted", False):
            continue
        if _fuzzy_similarity(pl.name, label) >= 0.88:
            return pl

    return _create_local_place_for_anchor(
        db=db,
        all_places=all_places,
        place_title=label,
        v2_category="transport",
        lat_val=target_lat,
        lng_val=target_lng,
        address=loc_text or booking.address,
        duration_min=20,
    )


def format_anchor_stop_display_title(
    stop: DayStop,
    base_title: str,
    booking: Optional[Booking],
    trip_date_str: Optional[str] = None,
) -> str:
    """Формирует информативный заголовок остановки для аэропорта/вокзала (с рейсом и терминалом) или аренды авто."""
    if booking is None:
        return base_title

    if booking.booking_type in TRANSPORT_HUB_TYPES:
        terminal = extract_booking_terminal(booking)
        flight_label = (booking.title or "").strip()
        is_arrival = stop.stop_role == "anchor_start"
        is_departure = stop.stop_role == "anchor_end"

        if is_arrival or is_departure:
            direction_word = "Прилет" if booking.booking_type == "flight" else "Прибытие"
            if is_departure:
                direction_word = "Вылет" if booking.booking_type == "flight" else "Отправление"

            time_part = ""
            dt_raw = (booking.end_datetime if is_arrival else booking.start_datetime) or booking.start_datetime or ""
            if "T" in dt_raw:
                hhmm = dt_raw.split("T", 1)[1][:5]
                if re.match(r"^\d{2}:\d{2}$", hhmm) and hhmm not in ("00:00", "23:59"):
                    time_part = f" {hhmm}"

            details_parts: list[str] = []
            if flight_label and flight_label.lower() not in base_title.lower():
                details_parts.append(f"{direction_word} {flight_label}{time_part}")
            else:
                details_parts.append(f"{direction_word}{time_part}".strip())
            if terminal:
                details_parts.append(f"Терминал {terminal}")
            return f"{base_title} ({' • '.join(details_parts)})"

    if booking.booking_type == "car_rental":
        if base_title.startswith(("Получение авто", "Возврат авто")):
            return base_title
        pickup_d = (booking.start_datetime or "")[:10]
        dropoff_d = (booking.end_datetime or "")[:10]
        if trip_date_str and dropoff_d == trip_date_str and pickup_d != trip_date_str:
            return f"Возврат авто: {base_title}"
        if trip_date_str and pickup_d == trip_date_str:
            return f"Получение авто: {base_title}"

    return base_title


def _does_stop_match_booking_or_place(
    stop: DayStop,
    target_booking: Booking,
    target_place: Optional[Place],
) -> bool:
    """Проверяет, представляет ли остановка `DayStop` указанную бронь или связанную точку `Place`."""
    if stop.booking_id is not None and stop.booking_id == target_booking.id:
        return True
    if target_place is not None and stop.place_id is not None and stop.place_id == target_place.id:
        return True
    return False


def ensure_day_accommodation_anchor_stops(
    db: Session,
    trip_day: TripDay,
    reset_suppression: bool = False,
) -> list[DayStop]:
    """Гарантирует присутствие стартовых/финишных якорей дня (Аэропорт / Аренда авто / Жилье) в правильном порядке."""
    settings = db.query(TripSettings).first()
    if settings and str(settings.trip_mode or "roadtrip") != "city":
        return (
            db.query(DayStop)
            .filter(DayStop.day_id == trip_day.id)
            .order_by(DayStop.order_index.asc(), DayStop.id.asc())
            .all()
        )

    if reset_suppression:
        trip_day.suppress_start_anchor = False
        trip_day.suppress_end_anchor = False
        trip_day.suppress_car_rental_anchor = False
        trip_day.suppress_arrival_checkin_anchor = False

    start_bk = (
        db.query(Booking).filter(Booking.id == trip_day.start_booking_id).first()
        if trip_day.start_booking_id
        else None
    )
    end_bk = (
        db.query(Booking).filter(Booking.id == trip_day.end_booking_id).first()
        if trip_day.end_booking_id
        else None
    )

    # Проверяем также прямые подтвержденные рейсы на дату дня (если start_booking_id еще не был пересчитан)
    if start_bk is not None and start_bk.booking_type == "accommodation" and trip_day.day_number == 1:
        cin_d = (start_bk.start_datetime or "")[:10]
        if cin_d == trip_day.trip_date:
            arrival_transport = (
                db.query(Booking)
                .filter(
                    Booking.status == "confirmed",
                    Booking.booking_type.in_(tuple(TRANSPORT_HUB_TYPES)),
                )
                .order_by(Booking.start_datetime.asc(), Booking.id.asc())
                .all()
            )
            matched_arr = next(
                (
                    b
                    for b in arrival_transport
                    if (b.start_datetime or "")[:10] == trip_day.trip_date
                    or (b.end_datetime or "")[:10] == trip_day.trip_date
                ),
                None,
            )
            if matched_arr is not None:
                trip_day.start_booking_id = matched_arr.id
                start_bk = matched_arr

    valid_start_bk = (
        start_bk
        if (
            start_bk is not None
            and start_bk.status == "confirmed"
            and start_bk.booking_type in ("accommodation", *TRANSPORT_HUB_TYPES)
        )
        else None
    )
    valid_end_bk = (
        end_bk
        if (
            end_bk is not None
            and end_bk.status == "confirmed"
            and end_bk.booking_type in ("accommodation", *TRANSPORT_HUB_TYPES)
        )
        else None
    )

    start_place: Optional[Place] = None
    if valid_start_bk is not None:
        if valid_start_bk.booking_type == "accommodation":
            start_place = resolve_or_create_place_for_accommodation_booking(db, valid_start_bk)
        else:
            start_place = resolve_or_create_place_for_transport_hub(db, valid_start_bk)

    end_place: Optional[Place] = None
    if valid_end_bk is not None:
        if valid_start_bk is not None and valid_end_bk.id == valid_start_bk.id:
            end_place = start_place
        elif valid_end_bk.booking_type == "accommodation":
            end_place = resolve_or_create_place_for_accommodation_booking(db, valid_end_bk)
        else:
            end_place = resolve_or_create_place_for_transport_hub(db, valid_end_bk)

    stops = (
        db.query(DayStop)
        .filter(DayStop.day_id == trip_day.id)
        .order_by(DayStop.order_index.asc(), DayStop.id.asc())
        .all()
    )

    start_anchor = next((s for s in stops if s.stop_role == "anchor_start"), None)
    end_anchor = next((s for s in stops if s.stop_role == "anchor_end"), None)
    middle = [s for s in stops if s.stop_role not in ("anchor_start", "anchor_end")]

    # 1. Стартовый якорь дня (anchor_start: Аэропорт прилета ИЛИ утренний отель)
    if valid_start_bk is None:
        if start_anchor is not None:
            db.delete(start_anchor)
            start_anchor = None
    elif not bool(getattr(trip_day, "suppress_start_anchor", False)):
        if start_anchor is not None:
            start_anchor.booking_id = valid_start_bk.id
            if start_place is not None:
                start_anchor.place_id = start_place.id
        elif middle and _does_stop_match_booking_or_place(middle[0], valid_start_bk, start_place) and not middle[0].fixed_time_slot:
            promoted = middle.pop(0)
            promoted.stop_role = "anchor_start"
            promoted.booking_id = valid_start_bk.id
            if start_place is not None:
                promoted.place_id = start_place.id
            promoted.planned_duration_min = None
            start_anchor = promoted
        else:
            start_anchor = DayStop(
                day_id=trip_day.id,
                place_id=start_place.id if start_place is not None else None,
                booking_id=valid_start_bk.id,
                order_index=0,
                stop_role="anchor_start",
                planned_duration_min=None,
                fixed_time_slot=None,
            )
            db.add(start_anchor)

    # 2. Финишный якорь дня (anchor_end: вечерний отель ночевки ИЛИ Аэропорт вылета)
    if valid_end_bk is None:
        if end_anchor is not None:
            db.delete(end_anchor)
            end_anchor = None
    elif not bool(getattr(trip_day, "suppress_end_anchor", False)):
        if end_anchor is not None:
            end_anchor.booking_id = valid_end_bk.id
            if end_place is not None:
                end_anchor.place_id = end_place.id
        elif middle and _does_stop_match_booking_or_place(middle[-1], valid_end_bk, end_place) and not middle[-1].fixed_time_slot:
            promoted_end = middle.pop(-1)
            promoted_end.stop_role = "anchor_end"
            promoted_end.booking_id = valid_end_bk.id
            if end_place is not None:
                promoted_end.place_id = end_place.id
            promoted_end.planned_duration_min = None
            end_anchor = promoted_end
        else:
            end_anchor = DayStop(
                day_id=trip_day.id,
                place_id=end_place.id if end_place is not None else None,
                booking_id=valid_end_bk.id,
                order_index=0,
                stop_role="anchor_end",
                planned_duration_min=None,
                fixed_time_slot=None,
            )
            db.add(end_anchor)

    # 3. Автоматические остановки аренды автомобиля (car_rental):
    # - Получение авто: сразу после аэропорта прилета (начало middle);
    # - Возврат авто: непосредственно перед аэропортом вылета (конец middle).
    car_rentals = (
        db.query(Booking)
        .filter(
            Booking.booking_type == "car_rental",
            Booking.status == "confirmed",
        )
        .order_by(Booking.start_datetime.asc(), Booking.id.asc())
        .all()
    )
    pickup_car_bk = next(
        (b for b in car_rentals if (b.start_datetime or "")[:10] == trip_day.trip_date),
        None,
    )
    dropoff_car_bk = next(
        (
            b
            for b in car_rentals
            if (b.end_datetime or "")[:10] == trip_day.trip_date
            and (b.end_datetime or "")[:10] != (b.start_datetime or "")[:10]
        ),
        None,
    )
    # Поддержка однодневной аренды (получение утром и возврат вечером в один день)
    if dropoff_car_bk is None:
        dropoff_car_bk = next(
            (
                b
                for b in car_rentals
                if (b.end_datetime or "")[:10] == trip_day.trip_date
                and valid_end_bk is not None
                and valid_end_bk.booking_type in TRANSPORT_HUB_TYPES
                and (b.start_datetime or "")[:10] != trip_day.trip_date
            ),
            None,
        )

    car_suppressed = bool(getattr(trip_day, "suppress_car_rental_anchor", False))

    pickup_stop: Optional[DayStop] = None
    if pickup_car_bk is not None and not car_suppressed:
        pickup_place = resolve_or_create_place_for_car_rental(
            db=db,
            booking=pickup_car_bk,
            is_dropoff=False,
            fallback_hub_place=start_place if (valid_start_bk and valid_start_bk.booking_type in TRANSPORT_HUB_TYPES) else None,
        )
        existing_pickup = next(
            (
                s
                for s in middle
                if _does_stop_match_booking_or_place(s, pickup_car_bk, pickup_place)
            ),
            None,
        )
        if existing_pickup is not None:
            middle.remove(existing_pickup)
            existing_pickup.booking_id = pickup_car_bk.id
            if pickup_place is not None:
                existing_pickup.place_id = pickup_place.id
            pickup_stop = existing_pickup
        elif pickup_place is not None:
            pickup_stop = DayStop(
                day_id=trip_day.id,
                place_id=pickup_place.id,
                booking_id=pickup_car_bk.id,
                order_index=0,
                stop_role="visit",
                planned_duration_min=25,
                fixed_time_slot=None,
            )
            db.add(pickup_stop)

    # 3б. Промежуточные междугородние переезды (поезд / автобус / паром) в день прилета
    # (например, прилет в аэропорт Рима FCO -> Поезд Roma Termini -> Napoli Centrale -> Отель в Неаполе).
    is_arrival_hub_to_hotel_day = (
        valid_start_bk is not None
        and valid_start_bk.booking_type in TRANSPORT_HUB_TYPES
        and valid_end_bk is not None
        and valid_end_bk.booking_type == "accommodation"
    )
    transit_transfer_stops: list[DayStop] = []
    if is_arrival_hub_to_hotel_day:
        transfer_bookings = (
            db.query(Booking)
            .filter(
                Booking.booking_type.in_(("train", "ferry")),
                Booking.status.in_(("confirmed", "draft")),
            )
            .order_by(Booking.start_datetime.asc(), Booking.id.asc())
            .all()
        )
        day_transfers = [
            tb
            for tb in transfer_bookings
            if (tb.start_datetime or "")[:10] == trip_day.trip_date
            and (valid_start_bk is None or tb.id != valid_start_bk.id)
            and (valid_end_bk is None or tb.id != valid_end_bk.id)
        ]
        all_places_cache = db.query(Place).order_by(Place.id.asc()).all()
        for tb in day_transfers:
            existing_tb_stops = [s for s in middle if s.booking_id == tb.id]
            for old_s in existing_tb_stops:
                middle.remove(old_s)
                transit_transfer_stops.append(old_s)
            if existing_tb_stops:
                continue

            orig_label = (
                getattr(tb, "pickup_location", None)
                or getattr(tb, "origin_city", None)
                or tb.address
                or tb.title
            )
            dest_label = (
                getattr(tb, "dropoff_location", None)
                or getattr(tb, "destination_city", None)
            )
            orig_lat = float(tb.lat) if tb.lat is not None else (float(start_place.lat) if start_place else None)
            orig_lng = float(tb.lng) if tb.lng is not None else (float(start_place.lng) if start_place else None)
            dest_lat = float(tb.dropoff_lat) if tb.dropoff_lat is not None else (float(end_place.lat) if end_place else None)
            dest_lng = float(tb.dropoff_lng) if tb.dropoff_lng is not None else (float(end_place.lng) if end_place else None)

            if orig_lat is not None and orig_lng is not None:
                orig_title = orig_label if any(w in orig_label.lower() for w in ("вокзал", "station", "stazione", "авто", "терминал")) else f"Вокзал/станция {orig_label}"
                orig_pl = _create_local_place_for_anchor(
                    db=db,
                    all_places=all_places_cache,
                    place_title=orig_title,
                    v2_category="transport",
                    lat_val=orig_lat,
                    lng_val=orig_lng,
                    duration_min=15,
                )
                st_orig = DayStop(
                    day_id=trip_day.id,
                    place_id=orig_pl.id,
                    booking_id=tb.id,
                    order_index=0,
                    stop_role="visit",
                    planned_duration_min=15,
                    fixed_time_slot=None,
                )
                db.add(st_orig)
                transit_transfer_stops.append(st_orig)

            if dest_label and dest_lat is not None and dest_lng is not None:
                dest_title = dest_label if any(w in dest_label.lower() for w in ("вокзал", "station", "stazione", "авто")) else f"Вокзал/станция {dest_label}"
                dest_pl = _create_local_place_for_anchor(
                    db=db,
                    all_places=all_places_cache,
                    place_title=dest_title,
                    v2_category="transport",
                    lat_val=dest_lat,
                    lng_val=dest_lng,
                    duration_min=10,
                )
                st_dest = DayStop(
                    day_id=trip_day.id,
                    place_id=dest_pl.id,
                    booking_id=tb.id,
                    order_index=0,
                    stop_role="visit",
                    planned_duration_min=10,
                    fixed_time_slot=None,
                )
                db.add(st_dest)
                transit_transfer_stops.append(st_dest)

    # 3в. Автоматический заезд в отель заселения сразу после Аэропорта прилета (и Получения авто / Транзитного переезда),
    # ПЕРЕД всеми дневными прогулочными точками (а вечером возвращение в этот же отель остается в anchor_end!):
    # - Без авто: Аэропорт -> Отель (Заселение) -> [прогулка] -> Отель (Ночевка);
    # - С авто:   Аэропорт -> Получение авто -> Отель (Заселение) -> [прогулка] -> Отель (Ночевка).
    # Если прогулочных точек в дне прилета пока вообще нет, промежуточный заезд не дублируется с конечным anchor_end,
    # пока в день не добавлена хотя бы одна точка прогулки!
    arrival_checkin_stop: Optional[DayStop] = None
    checkin_suppressed = bool(getattr(trip_day, "suppress_arrival_checkin_anchor", False))

    if is_arrival_hub_to_hotel_day and not checkin_suppressed:
        existing_checkin = next(
            (
                s
                for s in middle
                if _does_stop_match_booking_or_place(s, valid_end_bk, end_place)
            ),
            None,
        )
        other_walk_stops = [
            s
            for s in middle
            if not _does_stop_match_booking_or_place(s, valid_end_bk, end_place)
        ]
        if existing_checkin is not None:
            middle.remove(existing_checkin)
            if other_walk_stops or end_anchor is None:
                existing_checkin.booking_id = valid_end_bk.id
                existing_checkin.stop_role = "checkin_hotel"
                if end_place is not None:
                    existing_checkin.place_id = end_place.id
                arrival_checkin_stop = existing_checkin
            else:
                # В дне прилета не осталось ни одной точки прогулки — достаточно единого отеля в anchor_end
                db.delete(existing_checkin)
            # Удаляем возможные случайные дубли этого же отеля в самом начале middle без слота
            while (
                middle
                and _does_stop_match_booking_or_place(middle[0], valid_end_bk, end_place)
                and not middle[0].fixed_time_slot
            ):
                dup_st = middle.pop(0)
                db.delete(dup_st)
        elif other_walk_stops or end_anchor is None:
            arrival_checkin_stop = DayStop(
                day_id=trip_day.id,
                place_id=end_place.id if end_place is not None else None,
                booking_id=valid_end_bk.id,
                order_index=0,
                stop_role="checkin_hotel",
                planned_duration_min=None,
                fixed_time_slot=None,
            )
            db.add(arrival_checkin_stop)

    dropoff_stop: Optional[DayStop] = None
    if dropoff_car_bk is not None and not car_suppressed:
        dropoff_place = resolve_or_create_place_for_car_rental(
            db=db,
            booking=dropoff_car_bk,
            is_dropoff=True,
            fallback_hub_place=end_place if (valid_end_bk and valid_end_bk.booking_type in TRANSPORT_HUB_TYPES) else None,
        )
        existing_dropoff = next(
            (
                s
                for s in middle
                if _does_stop_match_booking_or_place(s, dropoff_car_bk, dropoff_place)
            ),
            None,
        )
        if existing_dropoff is not None:
            middle.remove(existing_dropoff)
            existing_dropoff.booking_id = dropoff_car_bk.id
            if dropoff_place is not None:
                existing_dropoff.place_id = dropoff_place.id
            dropoff_stop = existing_dropoff
        elif dropoff_place is not None:
            dropoff_stop = DayStop(
                day_id=trip_day.id,
                place_id=dropoff_place.id,
                booking_id=dropoff_car_bk.id,
                order_index=0,
                stop_role="visit",
                planned_duration_min=20,
                fixed_time_slot=None,
            )
            db.add(dropoff_stop)

    db.flush()

    final_ordered: list[DayStop] = []
    if start_anchor is not None:
        final_ordered.append(start_anchor)
    if pickup_stop is not None:
        final_ordered.append(pickup_stop)
    if transit_transfer_stops:
        final_ordered.extend(transit_transfer_stops)
    if arrival_checkin_stop is not None:
        final_ordered.append(arrival_checkin_stop)
    final_ordered.extend(middle)
    if dropoff_stop is not None:
        final_ordered.append(dropoff_stop)
    if end_anchor is not None:
        final_ordered.append(end_anchor)

    for idx, st in enumerate(final_ordered):
        st.order_index = idx
    db.flush()
    return final_ordered


def ensure_all_trip_days_accommodation_anchors(
    db: Session,
    reset_suppression: bool = False,
) -> None:
    """Синхронизирует стартовые и финишные якоря (аэропорты, аренду авто и жилье) во всех днях городской поездки."""
    days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    for d in days:
        ensure_day_accommodation_anchor_stops(db, d, reset_suppression=reset_suppression)
    db.commit()


def compute_default_insert_index_before_end_anchor(
    existing_stops: list[DayStop],
    db: Optional[Session] = None,
) -> int:
    """Возвращает индекс для вставки новой дневной точки строго ПЕРЕД возвратом авто и финишным якорем (`anchor_end`)."""
    insert_pos = len(existing_stops)
    for idx, st in enumerate(existing_stops):
        if st.stop_role == "anchor_end":
            insert_pos = idx
            break

    # Если непосредственно перед финишным якорем (аэропортом вылета) стоит возврат арендованного авто —
    # вставляем пользовательские точки прогулки ПЕРЕД возвратом авто!
    if insert_pos > 0 and db is not None:
        prev_st = existing_stops[insert_pos - 1]
        if prev_st.booking_id is not None:
            prev_bk = db.query(Booking).filter(Booking.id == prev_st.booking_id).first()
            if prev_bk is not None and prev_bk.booking_type == "car_rental":
                # Проверяем, что это не пункт получения авто сразу после аэропорта прилета в начале дня
                is_pickup_at_start = insert_pos - 1 <= 1 and (
                    insert_pos - 1 == 0 or existing_stops[0].stop_role == "anchor_start"
                )
                end_is_transport = (
                    insert_pos < len(existing_stops)
                    and existing_stops[insert_pos].booking_id is not None
                    and (
                        db.query(Booking)
                        .filter(Booking.id == existing_stops[insert_pos].booking_id)
                        .first()
                        is not None
                    )
                )
                if end_is_transport or not is_pickup_at_start:
                    end_bk = (
                        db.query(Booking)
                        .filter(Booking.id == existing_stops[insert_pos].booking_id)
                        .first()
                        if insert_pos < len(existing_stops) and existing_stops[insert_pos].booking_id
                        else None
                    )
                    if end_bk is not None and end_bk.booking_type in TRANSPORT_HUB_TYPES:
                        insert_pos -= 1

    return insert_pos
