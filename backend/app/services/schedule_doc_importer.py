"""Сервис разбора и автораспределения расписания поездки по дням (`Preview -> Apply`) с безусловным приоритетом броней и билетов.

Ключевые архитектурные гарантии (Этап 9.1):
1. По-дневная структурная декомпозиция длинных путеводителей (`split_schedule_document_by_days`):
   - Вводная шапка документа до «Дня 1» («Базовая логистика», «Оплата транспорта Tap & Go», «Бытовой лайфхак»,
     таблицы билетов и «Логистика обратного вылета») НИКОГДА не превращается в точки карты или остановки Дня 1,
     а сохраняется как общая памятка поездки (`context.md` при применении).
   - Каждый день (`День 1..K`) разбирается отдельным компактным вызовом Gemini (исключая обрезку ответа LLM на больших файлах).
   - Примитивный построчный regex-фоллбэк, превращающий произвольные буллиты/цены/абзацы в `Place`, ПОЛНОСТЬЮ ЗАПРЕЩЕН.
2. Строгая фильтрация сущностей (`Place` vs `user_notes` vs `optional` vs отвергнутый отель):
   - `Place` — только реальный физический географический объект с собственным именем.
   - Пояснения («Как добраться:...», «Что смотреть:...», «Стоимость / 15 €», «Лайфхак:...») склеиваются строго в `user_notes` родительской точки.
   - Встроенные координаты `(lat, lng)` в тексте извлекаются напрямую за `0` вызовов геокодера и сразу матчатся с `places` в радиусе `< 85 м`.
   - Секции «Альтернативы / На случай дождя / Опционально» всегда получают `is_optional = True` (остаются в «Пуле опций»).
   - Отели из текста документа, конфликтующие с реально подтвержденной бронью `bookings` (`accommodation`, `status='confirmed'`) на эту ночь,
     автоматически отбрасываются как отвергнутый старый вариант.
3. Разделение ориентировочного времени прогулки и жестких билетных слотов (`fixed_time_slot`):
   - Ориентировочные тайминги прогулки (`14:30 · ...`, `15:30 · ...`, `16:50 · ...`) задают ТОЛЬКО хронологический `order_index`
     и подсказку в заметке (`walk_time_hint`), но НЕ записываются в `DayStop.fixed_time_slot`!
   - `DayStop.fixed_time_slot` ставится ТОЛЬКО при наличии купленного билета в БД (`tickets.status == 'purchased'`)
     или явной пометки в тексте о купленном билете/брони на фиксированный слот.
4. Строгий `Draft Leg Mode` (`allow_external_routes_api=False`) — `0` вызовов `routes.googleapis.com`.
"""

from dataclasses import dataclass
from datetime import date, timedelta
import json
from pathlib import Path
import re
from typing import Any
import uuid
from sqlalchemy.orm import Session

from app.config import NOMINATIM_BASE_URL
from app.models import (
    Booking,
    DayStop,
    Place,
    PlaceCategory,
    RouteLeg,
    Ticket,
    TripDay,
    TripSettings,
)
from app.place_logistics_schemas import VALID_V2_CATEGORIES
from app.services.booking_dedup_and_places import (
    _fuzzy_similarity,
    canonicalize_place_title,
)
from app.services.gemini_agent import ERROR_PREFIX, ask_ai_navigator_with_meta
from app.services.google_maps_service import search_google_places_text
from app.services.kml_importer import haversine_meters, slugify
from app.services.logistics_agent import extract_json_object
from app.services.osm_poi_fallback import (
    OSM_USER_AGENT,
    create_ipv4_async_client,
)
from app.services.place_layers import (
    map_v2_category_to_legacy_layer,
    sync_place_categories_in_db,
)
from app.services.quota_guard import QuotaExceededError
from app.services.routing import parse_hhmm_to_minutes
from app.services.schedule_section_splitter import (
    ScheduleDaySection,
    clean_extracted_place_name,
    extract_inline_coords,
    is_explicitly_booked_time_slot,
    is_junk_non_place_entity,
    split_schedule_document_by_days,
)
from app.services.schedule_source_readers import (
    ScheduleSourceError,
    extract_schedule_source_payload,
)
from app.services.timeline_engine import recalculate_city_day_timeline


@dataclass
class ActiveReservationLock:
    """Подтвержденная бронь или купленный входной билет, имеющие безусловный приоритет над текстовым планом."""

    lock_kind: str  # "ticket" | "booking"
    place_id: int | None
    title: str
    day_number: int
    trip_date: str
    slot_time: str | None


def _normalize_hhmm(raw: Any) -> str | None:
    """Приводит строку времени (`9:30`, `14.00`, `11:15`) к формату `HH:MM` либо возвращает `None`."""
    if not raw:
        return None
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\b", str(raw).strip())
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return f"{hh:02d}:{mm:02d}"
    return None


def _sanitize_category(raw_cat: Any) -> str:
    """Нормализует категорию из ответа LLM к допустимому коду `VALID_V2_CATEGORIES`."""
    val = str(raw_cat or "sight").strip().lower()
    aliases = {
        "restaurant": "food_meal",
        "meal": "food_meal",
        "food": "food_meal",
        "cafe": "food_snack",
        "bakery": "food_snack",
        "snack": "food_snack",
        "bar": "food_snack",
        "hotel": "accommodation",
        "lodging": "accommodation",
        "museum": "sight",
        "attraction": "sight",
        "station": "transport",
        "transit": "transport",
        "shop": "shopping",
        "market": "shopping",
    }
    mapped = aliases.get(val, val)
    return mapped if mapped in VALID_V2_CATEGORIES else "sight"


def _load_place_categories_map(db: Session) -> dict[int, list[str]]:
    rows = (
        db.query(PlaceCategory)
        .order_by(PlaceCategory.is_primary.desc(), PlaceCategory.category.asc())
        .all()
    )
    out: dict[int, list[str]] = {}
    for r in rows:
        out.setdefault(int(r.place_id), []).append(str(r.category))
    return out


def _collect_confirmed_accommodation_by_night(db: Session) -> dict[str, list[Booking]]:
    """Строит карту `{YYYY-MM-DD: [подтвержденные отели на эту ночь]}` для отсева отвергнутых в тексте вариантов ночлега."""
    stays = (
        db.query(Booking)
        .filter(Booking.booking_type == "accommodation", Booking.status == "confirmed")
        .all()
    )
    by_night: dict[str, list[Booking]] = {}
    for bk in stays:
        try:
            cin = date.fromisoformat((bk.start_datetime or "")[:10])
        except ValueError:
            continue
        try:
            cout = date.fromisoformat((bk.end_datetime or "")[:10])
        except ValueError:
            cout = cin + timedelta(days=1)
        if cout <= cin:
            cout = cin + timedelta(days=1)
        cur = cin
        while cur < cout:
            by_night.setdefault(cur.isoformat(), []).append(bk)
            cur += timedelta(days=1)
    return by_night


def _is_rejected_accommodation_for_day(
    category: str,
    item_name: str,
    item_local_name: str | None,
    item_coords: tuple[float, float] | None,
    day_trip_date: str | None,
    confirmed_stays_by_night: dict[str, list[Booking]],
) -> bool:
    """Возвращает `True`, если пункт расписания — отель/капсула ночлега, противоречащий подтвержденной брони `bookings` на эту дату."""
    name_low = f"{item_name} {item_local_name or ''}".lower()
    looks_like_lodging = category == "accommodation" or any(
        kw in name_low
        for kw in (
            "отель",
            "гостиниц",
            "хостел",
            "капсульн",
            "апартамент",
            "bed & boarding",
            "benbo",
            "capsule hotel",
            "apartments",
            "b&b",
        )
    )
    if not looks_like_lodging or not day_trip_date:
        return False

    active_stays = confirmed_stays_by_night.get(day_trip_date[:10], [])
    if not active_stays:
        return False

    for stay in active_stays:
        if _fuzzy_similarity(item_name, stay.title) >= 0.62:
            return False
        if item_local_name and _fuzzy_similarity(item_local_name, stay.title) >= 0.62:
            return False
        if (
            item_coords is not None
            and stay.lat is not None
            and stay.lng is not None
            and haversine_meters(item_coords[0], item_coords[1], float(stay.lat), float(stay.lng)) <= 220.0
        ):
            return False

    # На эту ночь уже есть ДРУГАЯ подтвержденная бронь жилья -> старый вариант из текста игнорируем!
    return True


def _collect_reservation_locks(
    db: Session,
    days_by_date: dict[str, TripDay],
    places_by_id: dict[int, Place],
) -> tuple[dict[int, ActiveReservationLock], list[ActiveReservationLock]]:
    """Собирает все купленные билеты и подтвержденные входные/событийные брони, попадающие в календарь поездки."""
    locks_by_place_id: dict[int, ActiveReservationLock] = {}
    all_locks: list[ActiveReservationLock] = []

    purchased_tickets = (
        db.query(Ticket)
        .filter(Ticket.status == "purchased", Ticket.slot_date.isnot(None))
        .all()
    )
    for tk in purchased_tickets:
        s_date = (tk.slot_date or "").strip()[:10]
        t_day = days_by_date.get(s_date)
        if not t_day:
            continue
        pl = places_by_id.get(int(tk.place_id))
        if pl is not None and getattr(pl, "is_deleted", False):
            continue
        lock = ActiveReservationLock(
            lock_kind="ticket",
            place_id=int(tk.place_id),
            title=pl.name if pl else f"Билет #{tk.id}",
            day_number=int(t_day.day_number),
            trip_date=s_date,
            slot_time=_normalize_hhmm(tk.slot_time),
        )
        locks_by_place_id[int(tk.place_id)] = lock
        all_locks.append(lock)

    confirmed_bookings = (
        db.query(Booking)
        .filter(
            Booking.status == "confirmed",
            Booking.booking_type.in_(("event_ticket", "other")),
        )
        .all()
    )
    for bk in confirmed_bookings:
        s_date = (bk.start_datetime or "").strip()[:10]
        t_day = days_by_date.get(s_date)
        if not t_day:
            continue
        s_time: str | None = None
        if bk.start_datetime and "T" in bk.start_datetime:
            cand_t = _normalize_hhmm(bk.start_datetime.split("T", 1)[1][:5])
            if cand_t not in ("00:00", "23:59"):
                s_time = cand_t

        matched_pid: int | None = None
        for pl in places_by_id.values():
            if getattr(pl, "is_deleted", False):
                continue
            if bk.google_place_id and pl.google_place_id == bk.google_place_id:
                matched_pid = pl.id
                break
            if (
                bk.lat is not None
                and bk.lng is not None
                and haversine_meters(pl.lat, pl.lng, float(bk.lat), float(bk.lng)) <= 85.0
            ):
                matched_pid = pl.id
                break
            if max(
                _fuzzy_similarity(pl.name, bk.title),
                _fuzzy_similarity(pl.local_name or "", bk.title),
            ) >= 0.76:
                matched_pid = pl.id
                break

        if matched_pid is not None and matched_pid in locks_by_place_id:
            continue

        canon_title = canonicalize_place_title(bk.title)
        if any(
            lk.trip_date == s_date
            and lk.slot_time == s_time
            and canonicalize_place_title(lk.title) == canon_title
            for lk in all_locks
        ):
            continue

        lock = ActiveReservationLock(
            lock_kind="booking",
            place_id=matched_pid,
            title=bk.title,
            day_number=int(t_day.day_number),
            trip_date=s_date,
            slot_time=s_time,
        )
        if matched_pid is not None:
            locks_by_place_id[matched_pid] = lock
        all_locks.append(lock)

    return locks_by_place_id, all_locks


def _match_existing_place_by_coords_or_name(
    item_name: str,
    item_local_name: str | None,
    item_coords: tuple[float, float] | None,
    places_by_id: dict[int, Place],
) -> Place | None:
    """Находит точку среди уже существующих `places` (сначала по близости координат `< 85 м`, затем по нечеткому имени)."""
    if item_coords is not None:
        nearest_pl: Place | None = None
        nearest_dist = 999999.0
        for pl in places_by_id.values():
            d = haversine_meters(pl.lat, pl.lng, item_coords[0], item_coords[1])
            if d <= 85.0 and d < nearest_dist:
                nearest_dist = d
                nearest_pl = pl
        if nearest_pl is not None:
            return nearest_pl

    best_pl: Place | None = None
    best_sim = 0.0
    targets = [t for t in (item_name, item_local_name) if t and len(t.strip()) >= 3]
    for pl in places_by_id.values():
        existing_variants = [v for v in (pl.name, pl.local_name) if v and len(v.strip()) >= 3]
        for t in targets:
            for ev in existing_variants:
                sim = _fuzzy_similarity(t, ev)
                if sim > best_sim:
                    best_sim = sim
                    best_pl = pl
    return best_pl if (best_pl is not None and best_sim >= 0.75) else None


def _match_lock_for_item(
    matched_place_id: int | None,
    item_name: str,
    item_local_name: str | None,
    locks_by_place_id: dict[int, ActiveReservationLock],
    all_locks: list[ActiveReservationLock],
) -> ActiveReservationLock | None:
    """Проверяет, действует ли на данный пункт расписания подтвержденная бронь или купленный билет."""
    if matched_place_id is not None and matched_place_id in locks_by_place_id:
        return locks_by_place_id[matched_place_id]

    for lk in all_locks:
        for cand in (item_name, item_local_name):
            if cand and len(cand.strip()) >= 4 and _fuzzy_similarity(cand, lk.title) >= 0.74:
                return lk
    return None


async def _parse_single_day_section_with_llm(
    section: ScheduleDaySection,
    places_catalog: list[dict[str, Any]],
    embedded_catalog: list[dict[str, Any]],
    confirmed_stays_summary: list[str],
    base_city_name: str | None,
    inline_doc: tuple[str, bytes] | None = None,
) -> list[dict[str, Any]]:
    """Разбирает СТРОГО ОДНУ секцию дня отдельным компактным вызовом Gemini без обрезки токенов и без мусорных подпунктов."""
    system_ctx = (
        "Ты — строгий географический экстрактор точек маршрута для туристического планировщика. "
        "Твоя задача — из текста ОДНОГО конкретного дня выделить ТОЛЬКО реальные физические географические локации с собственным именем "
        "(музей, церковь, дворец, площадь, парк, смотровая, кафе, ресторан, пекарня, рынок, станция метро/фуникулера/электрички, остановка шаттла). "
        "КАТЕГОРИЧЕСКИ ЗАПРЕЩЕНО создавать отдельные элементы `items` из:\n"
        "- подпунктов 'Как добраться:...', 'Что смотреть:...', 'Лайфхак:...', 'Рядом:...', 'Пересадка:...', 'Обратно в центр:...';\n"
        "- цен и билетных пометок ('15 €', 'В кассах на входе', 'Купить заранее');\n"
        "- бытовых действий ('Выход из дома', 'Выписка из квартиры', 'Забрать чемоданы', 'Обед и отдых дома');\n"
        "- общих заголовков прогулок ('Вечерний маршрут по огням...', 'Открытые дворики квартала...').\n"
        "Все пояснения ('Как добраться', 'Что смотреть', цена, советы, адрес) ОБЯЗАНЫ быть склеены в текстовое поле `notes` той локации, к которой они относятся! "
        "Отвечай СТРОГО валидным JSON-объектом."
    )

    embedded_hint = (
        f"ВСТРОЕННЫЙ JSON-СПРАВОЧНИК ИЗ ДОКУМЕНТА:\n{json.dumps(embedded_catalog[:120], ensure_ascii=False)}\n\n"
        if embedded_catalog
        else ""
    )
    stays_hint = (
        f"ПОДТВЕРЖДЕННОЕ ЖИЛЬЕ ПОЕЗДКИ (не создавай отвергнутые текстовые отели!): {'; '.join(confirmed_stays_summary)}\n"
        if confirmed_stays_summary
        else ""
    )

    prompt = (
        f"Базовый регион/город: {base_city_name or 'не указан'}.\n"
        f"ЦЕЛЕВОЙ ДЕНЬ: День {section.day_number} (дата {section.trip_date}).\n"
        f"{stays_hint}"
        f"СПРАВОЧНИК УЖЕ СУЩЕСТВУЮЩИХ НА КАРТЕ МЕСТ (EXISTING_PLACES):\n{json.dumps(places_catalog, ensure_ascii=False)}\n\n"
        f"{embedded_hint}"
        "Правила разбора секции этого дня:\n"
        "1. Верни массив физических точек ТОЛЬКО этого дня в точном хронологическом порядке прогулки.\n"
        "2. КРОСС-ЯЗЫКОВОЙ МАТЧИНГ: если место в тексте (например на русском) соответствует объекту из EXISTING_PLACES (на местном или английском языке) — обязательно укажи его `matched_place_id`!\n"
        "3. КООРДИНАТЫ В ТЕКСТЕ: если рядом с местом в тексте указаны координаты вроде `(40.8453, 14.2508)` — верни их числами в `lat` и `lng`.\n"
        "4. ВРЕМЯ ПРОГУЛКИ vs БИЛЕТНЫЙ СЛОТ:\n"
        "   - Обычное ориентировочное время маршрута ('14:30 · Остановка...', '15:30 · Комплекс...', '19:00 · Ужин') запиши в `walk_time_hint` ('HH:MM') и поставь `is_booked_slot: false`!\n"
        "   - Поле `is_booked_slot: true` ставь ТОЛЬКО если в тексте прямо сказано, что на это время куплен билет / оформлена бронь фиксированного слота входа.\n"
        "5. АЛЬТЕРНАТИВЫ / НА СЛУЧАЙ ДОЖДЯ: любые точки из блока 'Альтернативы', 'На случай дождя', 'Опционально', 'Вместо...' помечай `is_optional: true`.\n"
        "6. Склей все подпункты 'Как добраться', 'Что смотреть', стоимость и советы под этой точкой в поле `notes`.\n"
        "7. Выбери `category` строго из: sight, entertainment, viewpoint, food_meal, food_snack, shopping, accommodation, road_pass, transport, luggage, toilet.\n\n"
        "Формат ответа СТРОГО JSON:\n"
        "{\n"
        '  "items": [\n'
        "    {\n"
        f'      "day_number": {section.day_number},\n'
        '      "name": "Чистое название локации (без времени, цен и координат)",\n'
        '      "local_name": "Оригинальное название на языке страны",\n'
        '      "matched_place_id": 50,\n'
        '      "lat": 40.8453,\n'
        '      "lng": 14.2508,\n'
        '      "walk_time_hint": "15:30",\n'
        '      "is_booked_slot": false,\n'
        '      "is_optional": false,\n'
        '      "category": "sight",\n'
        '      "notes": "Как добраться: ... Что смотреть: ... Билет: ..."\n'
        "    }\n"
        "  ]\n"
        "}\n\n"
        f"ТЕКСТ СЕКЦИИ ДНЯ {section.day_number} ({section.trip_date}):\n{section.raw_text[:14000]}"
    )

    ai_resp = await ask_ai_navigator_with_meta(
        prompt=prompt,
        system_context=system_ctx,
        use_google_search=False,
        expect_json=True,
        inline_document=inline_doc,
    )
    if ai_resp.is_error or ai_resp.text.startswith(ERROR_PREFIX):
        raise ScheduleSourceError(
            f"ИИ-парсер не смог обработать секцию Дня {section.day_number}: {ai_resp.text[:220]}"
        )

    parsed = extract_json_object(ai_resp.text)
    if not isinstance(parsed, dict) or not isinstance(parsed.get("items"), list):
        raise ScheduleSourceError(
            f"Некорректный JSON-ответ парсера при разборе Дня {section.day_number}. Попробуйте повторить разбор."
        )

    result_items: list[dict[str, Any]] = []
    for raw in parsed["items"]:
        if not isinstance(raw, dict):
            continue
        item_copy = dict(raw)
        if item_copy.get("day_number") is None:
            item_copy["day_number"] = section.day_number
        result_items.append(item_copy)
    return result_items


def _parse_coordinate_anchored_day_section_without_llm(
    section: ScheduleDaySection,
    places_by_id: dict[int, Place],
) -> list[dict[str, Any]]:
    """Безопасный структурный разбор ТОЛЬКО явно размеченных координатами `(lat, lng)` пунктов (с приклейкой подпунктов в `notes`), если LLM недоступен.

    В отличие от запрещенного построчного regex-фоллбэка, НИКОГДА не создает точки из произвольных буллитов,
    цен или абзацев без явного географического якоря `(lat, lng)`.
    """
    items: list[dict[str, Any]] = []
    in_optional_block = False
    current_item: dict[str, Any] | None = None

    from app.services.schedule_section_splitter import (
        OPTIONAL_SUBSECTION_HEADER_RE,
        SUBPOINT_NOTE_PREFIX_RE,
    )

    for raw_line in section.raw_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if OPTIONAL_SUBSECTION_HEADER_RE.match(stripped):
            in_optional_block = True
            current_item = None
            continue

        # Подпункты ("Как добраться:", "Что смотреть:", цены) всегда приклеиваются к текущей родительской точке!
        if SUBPOINT_NOTE_PREFIX_RE.match(stripped) or is_junk_non_place_entity(stripped):
            if current_item is not None and stripped != section.header_line.strip():
                prev_n = current_item.get("notes") or ""
                current_item["notes"] = f"{prev_n}\n{stripped}".strip()
            continue

        coords = extract_inline_coords(stripped)
        if coords is None:
            if current_item is not None and stripped.startswith(("-", "•", "*", "·")):
                prev_n = current_item.get("notes") or ""
                current_item["notes"] = f"{prev_n}\n{stripped}".strip()
            continue

        head_part = stripped.split("(")[0].strip() if "(" in stripped else stripped
        clean_title = clean_extracted_place_name(head_part)
        if not clean_title or is_junk_non_place_entity(clean_title):
            continue

        walk_t = _normalize_hhmm(stripped[:16])
        is_opt = in_optional_block or bool(
            re.search(r"\b(альтернатив|опциональн|на\s+случай\s+дождя|optional)\w*", stripped, re.I)
        )
        cat = "transport" if "[транспорт]" in stripped.lower() else "sight"
        matched_pl = _match_existing_place_by_coords_or_name(
            clean_title, None, coords, places_by_id
        )
        current_item = {
            "day_number": section.day_number,
            "name": clean_title,
            "local_name": None,
            "matched_place_id": matched_pl.id if matched_pl else None,
            "lat": coords[0],
            "lng": coords[1],
            "walk_time_hint": walk_t,
            "is_booked_slot": is_explicitly_booked_time_slot(False, True, stripped),
            "is_optional": is_opt,
            "category": cat,
            "notes": stripped,
        }
        items.append(current_item)

    return items


async def _parse_schedule_document_by_day_sections(
    extracted_text: str,
    inline_doc: tuple[str, bytes] | None,
    trip_days: list[TripDay],
    places: list[Place],
    cat_map: dict[int, list[str]],
    confirmed_stays_summary: list[str],
    base_city_name: str | None,
) -> tuple[list[dict[str, Any]], str]:
    """Разбивает документ на дни и обрабатывает каждый день изолированным вызовом Gemini."""
    structured = split_schedule_document_by_days(extracted_text, trip_days)
    places_by_id = {int(p.id): p for p in places}
    places_catalog = [
        {
            "id": int(p.id),
            "name": p.name,
            "local_name": p.local_name or "",
            "lat": round(float(p.lat), 5),
            "lng": round(float(p.lng), 5),
            "categories": cat_map.get(int(p.id), ["sight"]),
        }
        for p in places[:220]
    ]

    sections = structured.day_sections
    if not sections and inline_doc is not None and trip_days:
        days_list_hint = ", ".join(f"День {d.day_number} ({d.trip_date})" for d in trip_days)
        sections = [
            ScheduleDaySection(
                day_number=int(trip_days[0].day_number),
                trip_date=trip_days[0].trip_date,
                header_line=f"Дни поездки: {days_list_hint}",
                raw_text=extracted_text or f"Извлеки расписание с прикрепленного изображения/скриншота и распредели по дням: {days_list_hint}.",
            )
        ]

    all_extracted: list[dict[str, Any]] = []
    last_llm_err: ScheduleSourceError | None = None

    for idx, sec in enumerate(sections):
        try:
            sec_items = await _parse_single_day_section_with_llm(
                section=sec,
                places_catalog=places_catalog,
                embedded_catalog=structured.embedded_places_catalog,
                confirmed_stays_summary=confirmed_stays_summary,
                base_city_name=base_city_name,
                inline_document_arg=(inline_doc if idx == 0 else None),
            ) if False else await _parse_single_day_section_with_llm(
                section=sec,
                places_catalog=places_catalog,
                embedded_catalog=structured.embedded_places_catalog,
                confirmed_stays_summary=confirmed_stays_summary,
                base_city_name=base_city_name,
                inline_doc=(inline_doc if idx == 0 else None),
            )
            all_extracted.extend(sec_items)
        except ScheduleSourceError as llm_err:
            last_llm_err = llm_err
            coord_anchored = _parse_coordinate_anchored_day_section_without_llm(
                sec, places_by_id
            )
            all_extracted.extend(coord_anchored)

    if not all_extracted and structured.embedded_places_catalog:
        for emb in structured.embedded_places_catalog:
            all_extracted.append(
                {
                    "day_number": emb.get("day_number") or emb.get("day"),
                    "name": emb.get("name") or emb.get("title"),
                    "local_name": emb.get("local_name"),
                    "lat": emb.get("lat"),
                    "lng": emb.get("lng"),
                    "is_optional": bool(emb.get("is_optional", False)),
                    "category": emb.get("category") or "sight",
                    "notes": emb.get("notes") or emb.get("description"),
                }
            )

    if not all_extracted and last_llm_err is not None:
        raise last_llm_err

    return all_extracted, structured.intro_logistics_notes


async def build_schedule_import_preview(
    db: Session,
    trip_dir: Path,
    raw_text: str | None = None,
    google_doc_url: str | None = None,
    file_name: str | None = None,
    file_bytes: bytes | None = None,
    content_type: str | None = None,
) -> dict[str, Any]:
    """Строит полный предпросмотр (`Preview`) автораспределения расписания по дням без записи в БД."""
    _ = trip_dir
    trip_days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    if not trip_days:
        raise ScheduleSourceError("В поездке еще не созданы календарные дни.")

    extracted_text, inline_doc, source_label = await extract_schedule_source_payload(
        raw_text=raw_text,
        google_doc_url=google_doc_url,
        file_name=file_name,
        file_bytes=file_bytes,
        content_type=content_type,
    )

    settings = db.query(TripSettings).first()
    base_city_name = settings.base_city_name if settings else None
    all_places = db.query(Place).order_by(Place.id.asc()).all()
    places_by_id = {int(p.id): p for p in all_places}
    cat_map = _load_place_categories_map(db)
    days_by_num = {int(d.day_number): d for d in trip_days}
    days_by_date = {d.trip_date: d for d in trip_days}

    confirmed_stays_by_night = _collect_confirmed_accommodation_by_night(db)
    confirmed_stays_summary = [
        f"{bk.title} ({bk.start_datetime[:10]}..{(bk.end_datetime or '')[:10]})"
        for bk in db.query(Booking)
        .filter(Booking.booking_type == "accommodation", Booking.status == "confirmed")
        .all()
    ]

    locks_by_place_id, all_locks = _collect_reservation_locks(
        db=db,
        days_by_date=days_by_date,
        places_by_id=places_by_id,
    )

    raw_items, intro_logistics_notes = await _parse_schedule_document_by_day_sections(
        extracted_text=extracted_text,
        inline_doc=inline_doc,
        trip_days=trip_days,
        places=all_places,
        cat_map=cat_map,
        confirmed_stays_summary=confirmed_stays_summary,
        base_city_name=base_city_name,
    )

    normalized_items: list[dict[str, Any]] = []
    booking_overrides: list[dict[str, Any]] = []
    matched_existing_ids: set[int] = set()
    new_places_keys: set[str] = set()
    optional_count = 0

    for idx, raw in enumerate(raw_items):
        raw_name_str = str(raw.get("name") or "").strip()
        if not raw_name_str or is_junk_non_place_entity(raw_name_str):
            # Если LLM все же выдал пояснительную фразу отдельным элементом — приклеиваем к предыдущей точке того же дня!
            if raw_name_str and normalized_items:
                prev_it = normalized_items[-1]
                prev_it["notes"] = _append_note_safely(prev_it.get("notes"), raw_name_str)
            continue

        inline_xy = extract_inline_coords(raw_name_str) or extract_inline_coords(
            str(raw.get("notes") or "")
        )
        explicit_lat = raw.get("lat")
        explicit_lng = raw.get("lng")
        item_coords: tuple[float, float] | None = None
        if explicit_lat is not None and explicit_lng is not None:
            try:
                lat_f, lng_f = float(explicit_lat), float(explicit_lng)
                if -90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0 and (abs(lat_f) >= 1.0 or abs(lng_f) >= 1.0):
                    item_coords = (lat_f, lng_f)
            except (TypeError, ValueError):
                item_coords = None
        if item_coords is None and inline_xy is not None:
            item_coords = inline_xy

        name = clean_extracted_place_name(raw_name_str)
        if not name or is_junk_non_place_entity(name):
            continue
        local_name = clean_extracted_place_name(str(raw.get("local_name") or "")) or None

        raw_day = raw.get("day_number")
        doc_day_num: int | None = None
        if raw_day is not None:
            try:
                cand_d = int(raw_day)
                if cand_d in days_by_num:
                    doc_day_num = cand_d
            except (TypeError, ValueError):
                doc_day_num = None

        is_optional = bool(raw.get("is_optional")) or (doc_day_num is None)
        walk_time_hint = _normalize_hhmm(
            raw.get("walk_time_hint") or raw.get("requested_time")
        )
        category = _sanitize_category(raw.get("category"))
        notes = str(raw.get("notes") or "").strip() or None

        day_trip_date = days_by_num[doc_day_num].trip_date if doc_day_num in days_by_num else None
        if _is_rejected_accommodation_for_day(
            category=category,
            item_name=name,
            item_local_name=local_name,
            item_coords=item_coords,
            day_trip_date=day_trip_date,
            confirmed_stays_by_night=confirmed_stays_by_night,
        ):
            # Отвергнутый в старом тексте вариант ночлега (когда на эту дату есть другая подтвержденная бронь жилья)
            continue

        if walk_time_hint:
            hint_prefix = f"Ориентир по времени в плане: ~{walk_time_hint}"
            notes = _append_note_safely(notes, hint_prefix)

        matched_pid: int | None = None
        if raw.get("matched_place_id") is not None:
            try:
                cand_pid = int(raw["matched_place_id"])
                if cand_pid in places_by_id:
                    matched_pid = cand_pid
            except (TypeError, ValueError):
                matched_pid = None

        if matched_pid is None:
            fallback_match = _match_existing_place_by_coords_or_name(
                name, local_name, item_coords, places_by_id
            )
            if fallback_match is not None:
                matched_pid = fallback_match.id

        matched_place = places_by_id.get(matched_pid) if matched_pid else None
        if matched_place is not None and getattr(matched_place, "is_deleted", False):
            # Мягко удаленную пользователем локацию не включаем в Preview и не воскрешаем
            continue
        display_title = matched_place.name if matched_place else name

        lock = _match_lock_for_item(
            matched_place_id=matched_pid,
            item_name=name,
            item_local_name=local_name,
            locks_by_place_id=locks_by_place_id,
            all_locks=all_locks,
        )
        if lock and matched_pid is None and lock.place_id in places_by_id:
            matched_pid = lock.place_id
            matched_place = places_by_id[matched_pid]
            display_title = matched_place.name

        if matched_pid is not None:
            matched_existing_ids.add(matched_pid)
        else:
            new_places_keys.add((local_name or name).lower())

        # Жесткий слот fixed_time_slot ставится ТОЛЬКО для купленных билетов / подтвержденных броней!
        explicit_booked = is_explicitly_booked_time_slot(
            has_db_lock=(lock is not None and bool(lock.slot_time)),
            llm_is_booked_flag=bool(raw.get("is_booked_slot")),
            notes_or_context=f"{raw_name_str} {notes or ''}",
        )

        effective_day_num = None if is_optional else doc_day_num
        fixed_slot_to_apply: str | None = walk_time_hint if explicit_booked else None
        override_kind: str | None = None
        override_message: str | None = None

        if lock is not None:
            is_optional = False
            if doc_day_num is not None and doc_day_num != lock.day_number:
                effective_day_num = lock.day_number
                fixed_slot_to_apply = lock.slot_time
                override_kind = "day_conflict"
                time_part = f" в {lock.slot_time}" if lock.slot_time else ""
                override_message = (
                    f"По загруженному расписанию здесь планировалось: «{display_title}», "
                    f"но по подтвержденной брони/билету визит закреплен за Днем {lock.day_number} "
                    f"({lock.trip_date}{time_part})"
                )
                booking_overrides.append(
                    {
                        "id": f"sched-ovr-{uuid.uuid4().hex[:10]}",
                        "kind": "day_conflict",
                        "place_id": matched_pid,
                        "place_name": display_title,
                        "doc_day_number": doc_day_num,
                        "locked_day_number": lock.day_number,
                        "locked_date": lock.trip_date,
                        "locked_slot_time": lock.slot_time,
                        "message": override_message,
                    }
                )
            else:
                effective_day_num = lock.day_number
                fixed_slot_to_apply = lock.slot_time
                if lock.slot_time and walk_time_hint and walk_time_hint != lock.slot_time:
                    override_kind = "time_locked"
                    override_message = (
                        f"«{display_title}»: время закреплено по купленному билету ({lock.slot_time})"
                    )
                    booking_overrides.append(
                        {
                            "id": f"sched-ovr-{uuid.uuid4().hex[:10]}",
                            "kind": "time_locked",
                            "place_id": matched_pid,
                            "place_name": display_title,
                            "doc_day_number": doc_day_num or lock.day_number,
                            "locked_day_number": lock.day_number,
                            "locked_date": lock.trip_date,
                            "locked_slot_time": lock.slot_time,
                            "message": override_message,
                        }
                    )

        if is_optional:
            optional_count += 1

        normalized_items.append(
            {
                "order": idx,
                "name": name,
                "display_title": display_title,
                "local_name": local_name,
                "matched_place_id": matched_pid,
                "is_new_place": matched_pid is None,
                "lat": item_coords[0] if item_coords else None,
                "lng": item_coords[1] if item_coords else None,
                "doc_day_number": doc_day_num,
                "target_day_number": effective_day_num,
                "requested_time": walk_time_hint,
                "fixed_time_slot": fixed_slot_to_apply,
                "is_locked_by_booking": lock is not None,
                "override_kind": override_kind,
                "override_message": override_message,
                "is_optional": is_optional,
                "category": category,
                "notes": notes,
            }
        )

    if not normalized_items:
        raise ScheduleSourceError(
            "В загруженном документе не найдено реальных географических локаций для распределения по дням."
        )

    day_titles_by_num: dict[int, str] = {}
    structured_preview_ref = split_schedule_document_by_days(extracted_text, trip_days)
    for sec in structured_preview_ref.day_sections:
        clean_h = re.sub(
            r"^\s*(?:#{1,4}\s*)?(?:\*{1,2})?(?:день|day|יום)\s*\d{1,2}\b(?:\s*\([^)]*\))?\s*[:\-–—.]?\s*",
            "",
            sec.header_line or "",
            flags=re.I,
        ).strip(" *#:-–—")
        if clean_h:
            day_titles_by_num[sec.day_number] = f"День {sec.day_number}: {clean_h[:90]}"

    days_preview: list[dict[str, Any]] = []
    for d in trip_days:
        d_num = int(d.day_number)
        day_items = [
            it
            for it in normalized_items
            if not it["is_optional"] and it["target_day_number"] == d_num
        ]
        day_notices = [
            ov
            for ov in booking_overrides
            if ov["doc_day_number"] == d_num
        ]
        days_preview.append(
            {
                "day_number": d_num,
                "trip_date": d.trip_date,
                "day_title": day_titles_by_num.get(d_num),
                "items_count": len(day_items),
                "existing_matched_count": sum(
                    1 for it in day_items if not it["is_new_place"]
                ),
                "new_places_count": sum(
                    1 for it in day_items if it["is_new_place"]
                ),
                "items": day_items,
                "notices": day_notices,
            }
        )

    return {
        "source_label": source_label,
        "intro_logistics_saved": bool(intro_logistics_notes),
        "intro_logistics_notes": intro_logistics_notes[:6000] if intro_logistics_notes else None,
        "total_items_count": len(normalized_items),
        "matched_existing_count": len(matched_existing_ids),
        "new_places_to_create_count": len(new_places_keys),
        "optional_pool_count": optional_count,
        "booking_overrides_count": len(booking_overrides),
        "booking_overrides": booking_overrides,
        "day_titles": {str(k): v for k, v in day_titles_by_num.items()},
        "days_preview": days_preview,
        "items": normalized_items,
    }


async def _geocode_new_schedule_place(
    db: Session,
    search_name: str,
    base_city_name: str | None,
    base_lat: float,
    base_lng: float,
    explicit_coords: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Определяет координаты новой точки: если в тексте уже даны `(lat, lng)` — возвращает их за `0` сетевых запросов!"""
    if explicit_coords is not None:
        return {
            "lat": explicit_coords[0],
            "lng": explicit_coords[1],
            "google_place_id": None,
            "address": None,
            "official_website": None,
            "google_maps_url": f"https://www.google.com/maps/search/?api=1&query={explicit_coords[0]},{explicit_coords[1]}",
        }

    query_str = f"{search_name} {base_city_name or ''}".strip()
    try:
        g_results = await search_google_places_text(
            trip_db=db,
            text_query=query_str,
            lat_bias=base_lat,
            lng_bias=base_lng,
            radius_m=35_000.0,
            max_results=1,
        )
    except (QuotaExceededError, Exception):
        g_results = []

    if g_results:
        top = g_results[0]
        if top.get("lat") is not None and top.get("lng") is not None:
            return {
                "lat": float(top["lat"]),
                "lng": float(top["lng"]),
                "google_place_id": top.get("google_place_id") or None,
                "address": top.get("address") or None,
                "official_website": top.get("official_website") or None,
                "google_maps_url": top.get("google_maps_url") or None,
            }

    try:
        headers = {"User-Agent": OSM_USER_AGENT}
        async with create_ipv4_async_client(timeout=5.5) as client:
            resp = await client.get(
                f"{NOMINATIM_BASE_URL.rstrip('/')}/search",
                params={
                    "q": query_str,
                    "format": "jsonv2",
                    "limit": "1",
                },
                headers=headers,
            )
            if resp.status_code == 200 and isinstance(resp.json(), list) and resp.json():
                hit = resp.json()[0]
                if hit.get("lat") is not None and hit.get("lon") is not None:
                    return {
                        "lat": float(hit["lat"]),
                        "lng": float(hit["lon"]),
                        "google_place_id": None,
                        "address": str(hit.get("display_name") or "").strip() or None,
                        "official_website": None,
                        "google_maps_url": None,
                    }
    except Exception:
        pass

    return {
        "lat": base_lat,
        "lng": base_lng,
        "google_place_id": None,
        "address": None,
        "official_website": None,
        "google_maps_url": None,
    }


def _append_note_safely(existing_notes: str | None, new_note: str | None) -> str | None:
    """Аккуратно добавляет авторскую заметку из документа в `user_notes`, не затирая уже записанные комментарии пользователя."""
    clean_new = (new_note or "").strip()
    if not clean_new:
        return existing_notes
    cur = (existing_notes or "").strip()
    if not cur:
        return clean_new
    if clean_new.lower() in cur.lower():
        return cur
    return f"{cur}\n{clean_new}"


def _persist_intro_logistics_to_context_md(trip_dir: Path | None, intro_notes: str | None) -> None:
    """Сохраняет общие бытовые и транспортные советы из шапки документа в `context.md` поездки (а НЕ в точки Дня 1!)."""
    if trip_dir is None or not intro_notes or len(intro_notes.strip()) < 20:
        return
    ctx_path = trip_dir / "context.md"
    snippet = intro_notes.strip()[:4500]
    marker = "## Общая логистика и советы из загруженного расписания"
    existing = ctx_path.read_text(encoding="utf-8") if ctx_path.exists() else ""
    if snippet[:120] in existing:
        return
    if marker in existing:
        base_part = existing.split(marker)[0].rstrip()
        updated = f"{base_part}\n\n{marker}\n\n{snippet}\n"
    else:
        updated = f"{existing.rstrip()}\n\n{marker}\n\n{snippet}\n".lstrip()
    ctx_path.write_text(updated, encoding="utf-8")


async def apply_schedule_import_plan(
    db: Session,
    items: list[dict[str, Any]],
    apply_mode: str = "rebuild",
    trip_dir: Path | None = None,
    intro_logistics_notes: str | None = None,
    day_titles: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Применяет разобранный план расписания к `places`, `day_stops` и `TripDay.schedule_warnings_json` строго в `Draft Leg Mode` (`0` Routes API)."""
    if not items:
        raise ScheduleSourceError("Список пунктов для применения к маршруту пуст.")

    _persist_intro_logistics_to_context_md(trip_dir, intro_logistics_notes)

    mode = "rebuild" if apply_mode == "rebuild" else "append"
    settings = db.query(TripSettings).first()
    base_lat = float(settings.base_lat) if settings and settings.base_lat is not None else 41.9028
    base_lng = float(settings.base_lng) if settings and settings.base_lng is not None else 12.4964
    base_city_name = settings.base_city_name if settings else None

    trip_days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    days_by_num = {int(d.day_number): d for d in trip_days}
    days_by_date = {d.trip_date: d for d in trip_days}
    confirmed_stays_by_night = _collect_confirmed_accommodation_by_night(db)

    all_places = db.query(Place).all()
    places_by_id = {int(p.id): p for p in all_places}
    existing_slugs = {p.slug for p in all_places}

    locks_by_place_id, all_locks = _collect_reservation_locks(
        db=db,
        days_by_date=days_by_date,
        places_by_id=places_by_id,
    )

    created_places_count = 0
    matched_places_count = 0
    created_new_cache: dict[str, Place] = {}

    resolved_entries: list[dict[str, Any]] = []
    warnings_by_day_num: dict[int, list[dict[str, Any]]] = {d.day_number: [] for d in trip_days}

    for order_pos, raw in enumerate(items):
        raw_name = str(raw.get("name") or "").strip()
        if not raw_name or is_junk_non_place_entity(raw_name):
            continue
        name = clean_extracted_place_name(raw_name)
        if not name or is_junk_non_place_entity(name):
            continue
        local_name = clean_extracted_place_name(str(raw.get("local_name") or "")) or None
        category = _sanitize_category(raw.get("category"))
        notes = str(raw.get("notes") or "").strip() or None
        is_optional = bool(raw.get("is_optional"))
        walk_time_hint = _normalize_hhmm(raw.get("requested_time") or raw.get("walk_time_hint"))

        explicit_coords: tuple[float, float] | None = None
        if raw.get("lat") is not None and raw.get("lng") is not None:
            try:
                lat_f, lng_f = float(raw["lat"]), float(raw["lng"])
                if -90.0 <= lat_f <= 90.0 and -180.0 <= lng_f <= 180.0 and (abs(lat_f) >= 1.0 or abs(lng_f) >= 1.0):
                    explicit_coords = (lat_f, lng_f)
            except (TypeError, ValueError):
                explicit_coords = None
        if explicit_coords is None:
            explicit_coords = extract_inline_coords(f"{raw_name} {notes or ''}")

        doc_day_num: int | None = None
        if raw.get("doc_day_number") is not None:
            try:
                cand_d = int(raw["doc_day_number"])
                if cand_d in days_by_num:
                    doc_day_num = cand_d
            except (TypeError, ValueError):
                doc_day_num = None
        elif raw.get("target_day_number") is not None:
            try:
                cand_d = int(raw["target_day_number"])
                if cand_d in days_by_num:
                    doc_day_num = cand_d
            except (TypeError, ValueError):
                doc_day_num = None

        day_trip_date = days_by_num[doc_day_num].trip_date if doc_day_num in days_by_num else None
        if _is_rejected_accommodation_for_day(
            category=category,
            item_name=name,
            item_local_name=local_name,
            item_coords=explicit_coords,
            day_trip_date=day_trip_date,
            confirmed_stays_by_night=confirmed_stays_by_night,
        ):
            continue

        place: Place | None = None
        raw_pid = raw.get("matched_place_id")
        if raw_pid is not None:
            try:
                place = places_by_id.get(int(raw_pid))
            except (TypeError, ValueError):
                place = None

        if place is None:
            place = _match_existing_place_by_coords_or_name(
                name, local_name, explicit_coords, places_by_id
            )

        if place is not None:
            if getattr(place, "is_deleted", False):
                # Защита мягко удаленных пользователем мест: повторный импорт расписания не воскрешает и не добавляет их
                continue
            matched_places_count += 1
            if notes:
                if mode == "rebuild":
                    place.user_notes = notes
                else:
                    place.user_notes = _append_note_safely(place.user_notes, notes)
        else:
            dedup_key = (local_name or name).lower()
            if dedup_key in created_new_cache:
                place = created_new_cache[dedup_key]
                if notes:
                    if mode == "rebuild":
                        place.user_notes = notes
                    else:
                        place.user_notes = _append_note_safely(place.user_notes, notes)
            else:
                geo = await _geocode_new_schedule_place(
                    db=db,
                    search_name=local_name or name,
                    base_city_name=base_city_name,
                    base_lat=base_lat,
                    base_lng=base_lng,
                    explicit_coords=explicit_coords,
                )
                merged_existing = next(
                    (
                        p
                        for p in places_by_id.values()
                        if (geo["google_place_id"] and p.google_place_id == geo["google_place_id"])
                        or (
                            (explicit_coords is not None or geo["lat"] != base_lat)
                            and haversine_meters(p.lat, p.lng, geo["lat"], geo["lng"]) <= 75.0
                            and (
                                explicit_coords is not None
                                or _fuzzy_similarity(p.name, local_name or name) >= 0.55
                            )
                        )
                    ),
                    None,
                )
                if merged_existing is not None:
                    if getattr(merged_existing, "is_deleted", False):
                        continue
                    place = merged_existing
                    matched_places_count += 1
                    if notes:
                        place.user_notes = _append_note_safely(place.user_notes, notes)
                else:
                    base_slug = slugify(name)
                    slug = base_slug
                    s_idx = 2
                    while slug in existing_slugs:
                        slug = f"{base_slug}_{s_idx}"
                        s_idx += 1
                    existing_slugs.add(slug)

                    gmaps_url = geo["google_maps_url"] or (
                        f"https://www.google.com/maps/search/?api=1&query={geo['lat']},{geo['lng']}"
                    )
                    place = Place(
                        slug=slug,
                        google_place_id=geo["google_place_id"],
                        name=name,
                        local_name=local_name,
                        address=geo["address"],
                        lat=geo["lat"],
                        lng=geo["lng"],
                        official_website=geo["official_website"],
                        google_maps_url=gmaps_url,
                        day_number=0,
                        sort_order=len(places_by_id) + 1,
                        layer_category=map_v2_category_to_legacy_layer(category),
                        is_optional=True,
                        is_active_in_route=False,
                        status="planned",
                        visit_status="unvisited",
                        planned_duration_min=None,
                        user_notes=notes,
                        source="schedule_doc",
                        external_links_json=json.dumps(
                            [{"title": "Открыть в Google Maps", "url": gmaps_url}],
                            ensure_ascii=False,
                        ),
                        created_by="Schedule Importer",
                        updated_by="Schedule Importer",
                    )
                    db.add(place)
                    db.flush()
                    sync_place_categories_in_db(
                        db=db,
                        place_id=place.id,
                        categories=[category],
                        primary_category=category,
                    )
                    places_by_id[place.id] = place
                    created_new_cache[dedup_key] = place
                    created_places_count += 1

        lock = _match_lock_for_item(
            matched_place_id=place.id,
            item_name=name,
            item_local_name=local_name,
            locks_by_place_id=locks_by_place_id,
            all_locks=all_locks,
        )

        # Строго: fixed_time_slot передается ТОЛЬКО если он пришел как подтвержденный билетный слот (НЕ из walk_time_hint!)
        incoming_fixed_slot = _normalize_hhmm(raw.get("fixed_time_slot"))
        if incoming_fixed_slot and not is_explicitly_booked_time_slot(
            has_db_lock=(lock is not None and bool(lock.slot_time)),
            llm_is_booked_flag=bool(raw.get("is_booked_slot")) or bool(raw.get("is_locked_by_booking")),
            notes_or_context=f"{raw_name} {notes or ''}",
        ):
            incoming_fixed_slot = None

        target_day_num = None if is_optional else doc_day_num
        fixed_slot = incoming_fixed_slot

        if lock is not None:
            is_optional = False
            target_day_num = lock.day_number
            fixed_slot = lock.slot_time
            if doc_day_num is not None and doc_day_num != lock.day_number:
                time_part = f" в {lock.slot_time}" if lock.slot_time else ""
                warnings_by_day_num[doc_day_num].append(
                    {
                        "id": f"sched-ovr-{uuid.uuid4().hex[:10]}",
                        "kind": "day_conflict",
                        "place_id": place.id,
                        "place_name": place.name,
                        "doc_day_number": doc_day_num,
                        "locked_day_number": lock.day_number,
                        "locked_date": lock.trip_date,
                        "locked_slot_time": lock.slot_time,
                        "message": (
                            f"По загруженному расписанию здесь планировалось: «{place.name}», "
                            f"но по подтвержденной брони/билету визит закреплен за Днем {lock.day_number} "
                            f"({lock.trip_date}{time_part})"
                        ),
                    }
                )
            elif lock.slot_time and walk_time_hint and walk_time_hint != lock.slot_time:
                warnings_by_day_num[lock.day_number].append(
                    {
                        "id": f"sched-ovr-{uuid.uuid4().hex[:10]}",
                        "kind": "time_locked",
                        "place_id": place.id,
                        "place_name": place.name,
                        "doc_day_number": lock.day_number,
                        "locked_day_number": lock.day_number,
                        "locked_date": lock.trip_date,
                        "locked_slot_time": lock.slot_time,
                        "message": (
                            f"«{place.name}»: время закреплено по купленному билету ({lock.slot_time})"
                        ),
                    }
                )

        resolved_entries.append(
            {
                "doc_order": order_pos,
                "walk_time_hint": walk_time_hint,
                "place": place,
                "is_optional": is_optional,
                "target_day_number": target_day_num,
                "fixed_time_slot": fixed_slot,
                "is_locked_by_booking": lock is not None,
            }
        )

    # 2. В режиме `rebuild` полностью очищаем предыдущие черновые `day_stops` и старые `schedule_warnings_json`
    #    во ВСЕХ днях поездки, сохраняя только якорные брони и жесткие слоты реально купленных билетов!
    locked_place_day_pairs = {
        (lk.place_id, lk.day_number)
        for lk in all_locks
        if lk.place_id is not None
    }
    touched_days: set[int] = set()

    if mode == "rebuild":
        raw_titles = day_titles or {}
        for d_num, d_obj in days_by_num.items():
            d_obj.schedule_warnings_json = "[]"
            new_day_title = raw_titles.get(str(d_num)) or raw_titles.get(d_num)  # type: ignore[arg-type]
            d_obj.title = str(new_day_title).strip() if new_day_title else f"День {d_num}"
            existing_stops = db.query(DayStop).filter(DayStop.day_id == d_obj.id).all()
            for st in existing_stops:
                is_anchor = (
                    st.stop_role in ("anchor_start", "checkin_hotel", "anchor_end")
                    or st.booking_id is not None
                )
                is_ticket_locked = (
                    st.place_id is not None
                    and (st.place_id, d_num) in locked_place_day_pairs
                )
                if not is_anchor and not is_ticket_locked:
                    db.delete(st)
            touched_days.add(d_num)
        db.flush()

    # 3. Добавление точек по дням с сортировкой по ориентировочному времени прогулки (`walk_time_hint` / `fixed_time_slot`),
    #    но БЕЗ записи ориентировочного времени в `DayStop.fixed_time_slot`!
    assigned_stops_count = 0
    for d_num, d_obj in days_by_num.items():
        day_entries = [
            e
            for e in resolved_entries
            if not e["is_optional"] and e["target_day_number"] == d_num
        ]
        # Если в документе указаны ориентировочные часы прогулки (14:30, 15:30, 19:00), сортируем по ним хронологически
        day_entries.sort(
            key=lambda e: (
                0 if (e["fixed_time_slot"] or e["walk_time_hint"]) else 1,
                parse_hhmm_to_minutes(e["fixed_time_slot"] or e["walk_time_hint"] or "23:59"),
                e["doc_order"],
            )
        )
        if day_entries:
            touched_days.add(d_num)

        from app.services.day_hotel_anchors import (
            compute_default_insert_index_before_end_anchor,
            ensure_day_accommodation_anchor_stops,
        )

        current_stops = ensure_day_accommodation_anchor_stops(
            db, d_obj, reset_suppression=False
        )
        existing_by_place_id = {
            int(st.place_id): st
            for st in current_stops
            if st.place_id is not None and st.stop_role not in ("anchor_start", "anchor_end")
        }

        for entry in day_entries:
            pl: Place = entry["place"]
            slot_val: str | None = entry["fixed_time_slot"]
            stop_role = "meal" if pl.layer_category in ("meal", "snack") else "visit"

            # Если точка в расписании совпадает с утренним или вечерним якорным отелем этого дня — не дублируем её как visit
            if any(
                st.place_id == pl.id and st.stop_role in ("anchor_start", "anchor_end")
                for st in current_stops
            ):
                continue

            if pl.id in existing_by_place_id:
                ex_st = existing_by_place_id[pl.id]
                if entry["is_locked_by_booking"] and slot_val:
                    ex_st.fixed_time_slot = slot_val
                elif mode == "rebuild" and not entry["is_locked_by_booking"]:
                    ex_st.fixed_time_slot = slot_val
                continue

            insert_pos = compute_default_insert_index_before_end_anchor(current_stops)
            for st_shift in current_stops:
                if st_shift.order_index >= insert_pos:
                    st_shift.order_index += 1

            new_st = DayStop(
                day_id=d_obj.id,
                place_id=pl.id,
                order_index=insert_pos,
                stop_role=stop_role,
                planned_duration_min=None,
                fixed_time_slot=slot_val,
            )
            db.add(new_st)
            db.flush()
            current_stops.insert(insert_pos, new_st)
            existing_by_place_id[pl.id] = new_st
            assigned_stops_count += 1

        if len(current_stops) > 1 and any(st.fixed_time_slot for st in current_stops):
            current_stops = _reorder_preserving_chronological_fixed_slots(current_stops)
            for new_idx, st in enumerate(current_stops):
                st.order_index = new_idx
            db.flush()

        if warnings_by_day_num.get(d_num):
            touched_days.add(d_num)
            try:
                prev_warns = json.loads(d_obj.schedule_warnings_json or "[]")
                if not isinstance(prev_warns, list):
                    prev_warns = []
            except Exception:
                prev_warns = []
            existing_msgs = {str(w.get("message") or "") for w in prev_warns if isinstance(w, dict)}
            for w in warnings_by_day_num[d_num]:
                if w["message"] not in existing_msgs:
                    prev_warns.append(w)
                    existing_msgs.add(w["message"])
            d_obj.schedule_warnings_json = json.dumps(prev_warns, ensure_ascii=False)

    db.flush()

    for d_num in sorted(touched_days):
        await recalculate_city_day_timeline(
            db=db,
            trip_day=days_by_num[d_num],
            allow_external_routes_api=False,
        )

    db.commit()
    total_warnings = sum(len(v) for v in warnings_by_day_num.values())
    return {
        "apply_mode": mode,
        "assigned_stops_count": assigned_stops_count,
        "created_places_count": created_places_count,
        "matched_places_count": matched_places_count,
        "days_updated": sorted(touched_days),
        "booking_overrides_applied": total_warnings,
    }


def _reorder_preserving_chronological_fixed_slots(stops: list[DayStop]) -> list[DayStop]:
    """Упорядочивает остановки дня так, чтобы якорные `anchor_start`, `checkin_hotel` и `anchor_end` оставались на своих местах, а точки с `fixed_time_slot` шли строго по возрастанию времени."""
    anchors_start: list[DayStop] = []
    idx_cursor = 0
    while idx_cursor < len(stops) and (
        stops[idx_cursor].stop_role in ("anchor_start", "checkin_hotel")
        or (idx_cursor == 1 and stops[idx_cursor].booking_id is not None and stops[0].stop_role == "anchor_start")
    ):
        anchors_start.append(stops[idx_cursor])
        idx_cursor += 1
    tail = stops[idx_cursor:]
    anchors_end = [s for s in tail if s.stop_role == "anchor_end"]
    middle = [s for s in tail if s.stop_role != "anchor_end"]

    slotted = [s for s in middle if s.fixed_time_slot]
    slotted_sorted = sorted(
        slotted,
        key=lambda s: parse_hhmm_to_minutes(s.fixed_time_slot or "12:00"),
    )
    free_stops = [s for s in middle if not s.fixed_time_slot]

    slot_positions = [i for i, s in enumerate(middle) if s.fixed_time_slot]
    rebuilt_middle = list(middle)
    for pos, sl_stop in zip(slot_positions, slotted_sorted):
        rebuilt_middle[pos] = sl_stop

    if len(slotted_sorted) == 1 and free_stops:
        only_slot = slotted_sorted[0]
        slot_min = parse_hhmm_to_minutes(only_slot.fixed_time_slot or "12:00")
        if slot_min <= 10 * 60 + 30 and rebuilt_middle[-1].id == only_slot.id and len(rebuilt_middle) >= 2:
            rebuilt_middle.remove(only_slot)
            rebuilt_middle.insert(0, only_slot)

    return anchors_start + rebuilt_middle + anchors_end


def dismiss_day_schedule_warning(
    db: Session,
    trip_day: TripDay,
    warning_id: str,
) -> list[dict[str, Any]]:
    """Скрывает (удаляет) информационную пометку о переносе из `TripDay.schedule_warnings_json`."""
    try:
        current = json.loads(trip_day.schedule_warnings_json or "[]")
        if not isinstance(current, list):
            current = []
    except Exception:
        current = []

    filtered = [
        w
        for w in current
        if isinstance(w, dict) and str(w.get("id") or "") != warning_id
    ]
    trip_day.schedule_warnings_json = json.dumps(filtered, ensure_ascii=False)
    db.commit()
    return filtered


async def clear_city_day_stops(
    db: Session,
    trip_day: TripDay,
    keep_purchased_tickets: bool = True,
) -> int:
    """Очищает остановки выбранного дня (`day_stops`), сохраняя места в пуле опций и (опционально) купленные билетные слоты."""
    locked_place_ids: set[int] = set()
    if keep_purchased_tickets:
        tickets = (
            db.query(Ticket)
            .filter(
                Ticket.status == "purchased",
                Ticket.slot_date == trip_day.trip_date,
            )
            .all()
        )
        locked_place_ids = {int(t.place_id) for t in tickets if t.place_id is not None}

    stops = (
        db.query(DayStop)
        .filter(DayStop.day_id == trip_day.id)
        .order_by(DayStop.order_index.asc(), DayStop.id.asc())
        .all()
    )
    removed_count = 0
    remaining: list[DayStop] = []
    for st in stops:
        if st.stop_role in ("anchor_start", "anchor_end"):
            remaining.append(st)
            continue
        if keep_purchased_tickets and st.place_id is not None and st.place_id in locked_place_ids:
            remaining.append(st)
            continue
        db.delete(st)
        removed_count += 1

    for idx, st in enumerate(remaining):
        st.order_index = idx

    trip_day.schedule_warnings_json = "[]"
    db.flush()
    from app.services.day_hotel_anchors import ensure_day_accommodation_anchor_stops

    # При кнопке «Очистить день» восстанавливаем базовые якоря жилья этого дня (снимая флаги ручного подавления)
    ensure_day_accommodation_anchor_stops(db, trip_day, reset_suppression=True)
    await recalculate_city_day_timeline(db, trip_day, allow_external_routes_api=False)
    db.commit()
    return removed_count


async def reset_trip_schedule_import(
    db: Session,
    delete_imported_places: bool = True,
    keep_purchased_tickets: bool = True,
) -> dict[str, int]:
    """Сбрасывает последствия импорта расписания по всей поездке (очищает черновые `day_stops`, пометки и точки `source='schedule_doc'`)."""
    purchased_place_ids = {
        int(t.place_id)
        for t in db.query(Ticket).filter(Ticket.status == "purchased").all()
        if t.place_id is not None
    }
    days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    days_by_date = {d.trip_date: d for d in days}

    locked_pairs: set[tuple[int, int]] = set()
    if keep_purchased_tickets:
        for t in db.query(Ticket).filter(Ticket.status == "purchased").all():
            if t.place_id is not None and t.slot_date and t.slot_date[:10] in days_by_date:
                locked_pairs.add((int(t.place_id), int(days_by_date[t.slot_date[:10]].id)))

    removed_stops = 0
    for d in days:
        d.schedule_warnings_json = "[]"
        d.title = f"День {d.day_number}"
        d_stops = (
            db.query(DayStop)
            .filter(DayStop.day_id == d.id)
            .order_by(DayStop.order_index.asc(), DayStop.id.asc())
            .all()
        )
        kept_stops: list[DayStop] = []
        for st in d_stops:
            if st.stop_role in ("anchor_start", "anchor_end"):
                kept_stops.append(st)
                continue
            if keep_purchased_tickets and st.place_id is not None and (int(st.place_id), int(d.id)) in locked_pairs:
                kept_stops.append(st)
                continue
            db.delete(st)
            removed_stops += 1
        for idx, st in enumerate(kept_stops):
            st.order_index = idx
        db.flush()

    removed_places = 0
    if delete_imported_places:
        sched_places = db.query(Place).filter(Place.source == "schedule_doc").all()
        for pl in sched_places:
            if pl.id in purchased_place_ids:
                continue
            db.delete(pl)
            removed_places += 1
        db.flush()

    for d in days:
        await recalculate_city_day_timeline(db, d, allow_external_routes_api=False)

    db.commit()
    return {
        "removed_stops_count": removed_stops,
        "removed_places_count": removed_places,
    }
