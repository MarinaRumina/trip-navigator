"""Сервис автоматической подстановки якорного жилья первым и последним пунктом дня (`anchor_start` / `anchor_end`).

Обеспечивает:
1. Поиск или безопасное создание объекта `Place` (`accommodation`) для подтвержденной брони жилья `Booking`
   (`booking_type == 'accommodation'`, `status == 'confirmed'`).
2. Гарантированное присутствие:
   - утреннего отеля первым пунктом дня (`order_index = 0`, `stop_role = 'anchor_start'`), если задан `TripDay.start_booking_id` с типом `accommodation` (включая утро дня выезда и утро дня переезда);
   - вечернего отеля ночевки последним пунктом дня (`stop_role = 'anchor_end'`), если задан `TripDay.end_booking_id` с типом `accommodation` (в финальный день вылета домой, когда `end_booking_id` — обратный рейс или `None`, вечерний отель НЕ ставится).
3. Уважение ручного удаления якоря пользователем через флаги `TripDay.suppress_start_anchor` / `suppress_end_anchor`
   с возможностью восстановления при кнопке «Очистить день» или новой синхронизации броней.
4. Вычисление позиции вставки новых точек в день строго ПЕРЕД вечерним якорем отеля (`anchor_end`).
"""

import json
from typing import Optional
from sqlalchemy.orm import Session

from app.models import Booking, DayStop, Place, TripDay, TripSettings
from app.services.booking_dedup_and_places import _fuzzy_similarity
from app.services.kml_importer import haversine_meters, slugify
from app.services.place_layers import (
    map_v2_category_to_legacy_layer,
    sync_place_categories_in_db,
)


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

    # 1. Приоритетный поиск среди не удаленных точек по google_place_id, близости < 150 м и совпадению названия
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

    # 2. Если точки для этого подтвержденного отеля еще нет в places — создаем локально за 0 API вызовов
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
        google_place_id=booking.google_place_id,
        name=place_title,
        address=booking.address,
        lat=lat_val,
        lng=lng_val,
        day_number=0,
        sort_order=len(all_places) + 1,
        layer_category=map_v2_category_to_legacy_layer("accommodation"),
        is_optional=True,
        is_active_in_route=False,
        status="planned",
        visit_status="unvisited",
        planned_duration_min=0,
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
        categories=["accommodation"],
        primary_category="accommodation",
    )
    return created


def _does_stop_match_hotel(stop: DayStop, hotel_booking: Booking, hotel_place: Optional[Place]) -> bool:
    """Проверяет, представляет ли данная остановка `DayStop` указанную бронь жилья."""
    if stop.booking_id is not None and stop.booking_id == hotel_booking.id:
        return True
    if hotel_place is not None and stop.place_id is not None and stop.place_id == hotel_place.id:
        return True
    return False


def ensure_day_accommodation_anchor_stops(
    db: Session,
    trip_day: TripDay,
    reset_suppression: bool = False,
) -> list[DayStop]:
    """Гарантирует присутствие утреннего (`anchor_start`) и вечернего (`anchor_end`) жилья на краях маршрута дня.

    Правила:
    - Если `TripDay.start_booking_id` указывает на подтвержденный `accommodation` и `suppress_start_anchor == False`,
      первый пункт дня (`order_index = 0`) получает `stop_role = 'anchor_start'` с этим отелем (если первый пункт уже
      совпадает с этим отелем как `visit`, он аккуратно повышается до `anchor_start` без создания дубля!).
    - Если `TripDay.end_booking_id` указывает на подтвержденный `accommodation` и `suppress_end_anchor == False`,
      последний пункт дня получает `stop_role = 'anchor_end'` с вечерним отелем ночевки.
      Если в дне нет ни одной промежуточной точки (`middle`) и утренний отель совпадает с вечерним (`start_booking_id == end_booking_id`),
      второй подряд идентичный отель не дублируется, пока в день не добавят хотя бы одну точку прогулки — либо если в дне уже есть точки, стоят оба края (`Отель -> прогулка -> Отель`).
    - Если в финальный день вылета вечерней ночевки в городе нет (`end_booking_id` — рейс вылета или `None`),
      устаревший `anchor_end` удаляется и вечерний отель НЕ ставится.
    """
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

    morning_hotel_bk = (
        start_bk
        if (start_bk and start_bk.booking_type == "accommodation" and start_bk.status == "confirmed")
        else None
    )
    evening_hotel_bk = (
        end_bk
        if (end_bk and end_bk.booking_type == "accommodation" and end_bk.status == "confirmed")
        else None
    )

    morning_place = (
        resolve_or_create_place_for_accommodation_booking(db, morning_hotel_bk)
        if morning_hotel_bk is not None
        else None
    )
    evening_place = (
        morning_place
        if (
            evening_hotel_bk is not None
            and morning_hotel_bk is not None
            and evening_hotel_bk.id == morning_hotel_bk.id
        )
        else (
            resolve_or_create_place_for_accommodation_booking(db, evening_hotel_bk)
            if evening_hotel_bk is not None
            else None
        )
    )

    stops = (
        db.query(DayStop)
        .filter(DayStop.day_id == trip_day.id)
        .order_by(DayStop.order_index.asc(), DayStop.id.asc())
        .all()
    )

    start_anchor = next((s for s in stops if s.stop_role == "anchor_start"), None)
    end_anchor = next((s for s in stops if s.stop_role == "anchor_end"), None)
    middle = [s for s in stops if s.stop_role not in ("anchor_start", "anchor_end")]

    # 1. Обработка утреннего отеля (anchor_start)
    if morning_hotel_bk is None:
        if start_anchor is not None:
            db.delete(start_anchor)
            start_anchor = None
    elif not bool(getattr(trip_day, "suppress_start_anchor", False)):
        if start_anchor is not None:
            start_anchor.booking_id = morning_hotel_bk.id
            if morning_place is not None:
                start_anchor.place_id = morning_place.id
        elif middle and _does_stop_match_hotel(middle[0], morning_hotel_bk, morning_place) and not middle[0].fixed_time_slot:
            # Первая точка дня уже является этим отелем — повышаем её роль до anchor_start без дубля
            promoted = middle.pop(0)
            promoted.stop_role = "anchor_start"
            promoted.booking_id = morning_hotel_bk.id
            if morning_place is not None:
                promoted.place_id = morning_place.id
            promoted.planned_duration_min = None
            start_anchor = promoted
        else:
            start_anchor = DayStop(
                day_id=trip_day.id,
                place_id=morning_place.id if morning_place is not None else None,
                booking_id=morning_hotel_bk.id,
                order_index=0,
                stop_role="anchor_start",
                planned_duration_min=None,
                fixed_time_slot=None,
            )
            db.add(start_anchor)

    # 2. Обработка вечернего отеля ночевки (anchor_end)
    if evening_hotel_bk is None:
        # Финальный день вылета домой (вечерней ночевки нет): вечерний якорь НЕ должен стоять
        if end_anchor is not None:
            db.delete(end_anchor)
            end_anchor = None
    elif not bool(getattr(trip_day, "suppress_end_anchor", False)):
        if end_anchor is not None:
            end_anchor.booking_id = evening_hotel_bk.id
            if evening_place is not None:
                end_anchor.place_id = evening_place.id
        elif middle and _does_stop_match_hotel(middle[-1], evening_hotel_bk, evening_place) and not middle[-1].fixed_time_slot:
            # Последняя точка дня уже является этим вечерним отелем — повышаем её до anchor_end без дубля
            promoted_end = middle.pop(-1)
            promoted_end.stop_role = "anchor_end"
            promoted_end.booking_id = evening_hotel_bk.id
            if evening_place is not None:
                promoted_end.place_id = evening_place.id
            promoted_end.planned_duration_min = None
            end_anchor = promoted_end
        else:
            # Ставим вечерний отель ночевки последним пунктом дня (включая день смены отеля или день с прогулкой,
            # а также стартовую пару Утренний отель -> Вечерний отель для каждого дня с ночевкой)
            end_anchor = DayStop(
                day_id=trip_day.id,
                place_id=evening_place.id if evening_place is not None else None,
                booking_id=evening_hotel_bk.id,
                order_index=0,
                stop_role="anchor_end",
                planned_duration_min=None,
                fixed_time_slot=None,
            )
            db.add(end_anchor)

    db.flush()

    final_ordered: list[DayStop] = []
    if start_anchor is not None:
        final_ordered.append(start_anchor)
    final_ordered.extend(middle)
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
    """Синхронизирует утренние и вечерние якоря жилья во всех календарных днях городской поездки."""
    days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    for d in days:
        ensure_day_accommodation_anchor_stops(db, d, reset_suppression=reset_suppression)
    db.commit()


def compute_default_insert_index_before_end_anchor(existing_stops: list[DayStop]) -> int:
    """Возвращает позицию для добавления новой точки в день строго ПЕРЕД вечерним якорем отеля (`anchor_end`)."""
    for idx, st in enumerate(existing_stops):
        if st.stop_role == "anchor_end":
            return idx
    return len(existing_stops)
