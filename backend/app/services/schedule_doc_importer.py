"""Сервис разбора и автораспределения расписания поездки по дням (`Preview -> Apply`) с безусловным приоритетом броней и билетов.

Поддерживает:
- Входные источники: произвольный текст, `.txt`, `.md`, `.docx` (`word/document.xml`), `.pdf` (текст + мультимодальный `inline_document`)
  и публичные ссылки Google Docs / Google Drive (`export?format=txt`).
- Кросс-языковой матчинг с уже загруженными `places` поездки (передача компактного каталога мест в Gemini, `0` лишних запросов Places API).
- Дозагрузку отсутствующих точек с однократным геокодированием через кэш `google_maps_service` (`Quota Guard`) или бесплатный Nominatim OSM,
  сохранение авторских советов из документа в `user_notes` и оставление опциональных/альтернативных мест в «Пуле опций».
- Безусловный приоритет купленных билетов (`tickets.status == 'purchased'`) и подтвержденных броней (`bookings.status == 'confirmed'`):
  * Сценарий А (Конфликт дня): точка остается / закрепляется в дне билета на `fixed_time_slot = slot_time`, а в дне из документа
    записывается информационная пометка в `TripDay.schedule_warnings_json` с кнопками скрытия или повторного посещения.
  * Сценарий Б (Конфликт времени в том же дне): сохраняется `fixed_time_slot` из билета с хронологической вставкой и пометкой.
- Строгий `Draft Leg Mode` (`allow_external_routes_api=False`) — `0` вызовов `routes.googleapis.com` при распределении по дням.
"""

from dataclasses import dataclass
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
    Ticket,
    TripDay,
    TripSettings,
)
from app.place_logistics_schemas import VALID_V2_CATEGORIES
from app.services.booking_dedup_and_places import _fuzzy_similarity
from app.services.booking_sync_service import normalize_flexible_date_str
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
        "museum": "sight",
        "attraction": "sight",
        "station": "transport",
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


def _collect_reservation_locks(
    db: Session,
    days_by_date: dict[str, TripDay],
    places_by_id: dict[int, Place],
) -> tuple[dict[int, ActiveReservationLock], list[ActiveReservationLock]]:
    """Собирает все купленные билеты и подтвержденные входные/событийные брони, попадающие в календарь поездки."""
    locks_by_place_id: dict[int, ActiveReservationLock] = {}
    all_locks: list[ActiveReservationLock] = []

    # 1. Купленные билеты из Ticket Vault (наивысший приоритет)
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

    # 2. Подтвержденные брони событий/музеев/экскурсий из таблицы bookings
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
            if bk.google_place_id and pl.google_place_id == bk.google_place_id:
                matched_pid = pl.id
                break
            if (
                bk.lat is not None
                and bk.lng is not None
                and haversine_meters(pl.lat, pl.lng, float(bk.lat), float(bk.lng)) <= 80.0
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


def _match_place_locally_if_missed_by_llm(
    item_name: str,
    item_local_name: str | None,
    places_by_id: dict[int, Place],
) -> Place | None:
    """Резервное нечеткое сопоставление по `name` / `local_name`, если LLM не проставил `matched_place_id`."""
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
    return best_pl if (best_pl is not None and best_sim >= 0.76) else None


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
            if cand and len(cand.strip()) >= 4 and _fuzzy_similarity(cand, lk.title) >= 0.75:
                return lk
    return None


async def _parse_schedule_items_with_llm(
    trip_dir: Path,
    extracted_text: str,
    inline_doc: tuple[str, bytes] | None,
    trip_days: list[TripDay],
    places: list[Place],
    cat_map: dict[int, list[str]],
    base_city_name: str | None,
) -> list[dict[str, Any]]:
    """Разбирает текст/PDF расписания через Gemini с передачей календаря дней и справочника уже загруженных мест поездки."""
    days_catalog = [
        {"day_number": int(d.day_number), "trip_date": d.trip_date}
        for d in trip_days
    ]
    places_catalog = [
        {
            "id": int(p.id),
            "name": p.name,
            "local_name": p.local_name or "",
            "categories": cat_map.get(int(p.id), ["sight"]),
        }
        for p in places[:250]
    ]

    system_ctx = (
        "Ты — точный мультиязычный парсер туристических расписаний и маршрутных листов в любой стране мира. "
        "Твоя задача — извлечь все упомянутые локации (достопримечательности, музеи, смотровые, кафе, рестораны, станции, прогулочные зоны), "
        "привязать их к номеру дня поездки (1..K) и сопоставить с уже существующими точками поездки на любом языке "
        "(например, русское, английское, ивритское или локальное название одного и того же места в списке EXISTING_PLACES). "
        "Отвечай СТРОГО валидным JSON-объектом без пояснений вне JSON."
    )

    prompt = (
        f"Базовый регион/город поездки: {base_city_name or 'не указан'}.\n"
        f"КАЛЕНДАРЬ ДНЕЙ ПОЕЗДКИ (TRIP_DAYS):\n{json.dumps(days_catalog, ensure_ascii=False)}\n\n"
        f"СПРАВОЧНИК УЖЕ ЗАГРУЖЕННЫХ МЕСТ ПОЕЗДКИ (EXISTING_PLACES):\n{json.dumps(places_catalog, ensure_ascii=False)}\n\n"
        "Правила извлечения:\n"
        "1. Сопоставь каждый день из документа с `day_number` (по заголовкам 'День 1', 'Day 2', календарной дате или порядку дней). "
        "Если пункт явно помечен как запасной/опциональный/альтернатива ('если останется время', 'альтернатива', 'опционально', 'резерв') "
        "или перечислен вне конкретных дней в общем списке идей — поставь `is_optional: true` (для общего списка без дня `day_number: null`).\n"
        "2. КРОСС-ЯЗЫКОВОЙ МАТЧИНГ: если пункт документа смыслово или фонетически соответствует объекту из EXISTING_PLACES "
        "(даже если в документе название на русском/иврите/английском, а в EXISTING_PLACES — на языке страны), обязательно укажи его целочисленный `matched_place_id`!\n"
        "3. Если места точно нет в EXISTING_PLACES — поставь `matched_place_id: null`, укажи читаемое `name`, а в `local_name` — каноническое международное/местное название для точного геокодирования.\n"
        "4. Если в документе для места указано конкретное время ('10:30', 'в 14:00') — запиши его в `requested_time` в формате 'HH:MM', иначе `null`.\n"
        "5. Авторские комментарии, советы что заказать/посмотреть из документа кратко сохрани в `notes`.\n"
        "6. Не включай абстрактные действия без места ('отдых', 'прогулка', 'сборы чемодана', 'завтрак дома').\n"
        "7. Выбери `category` строго из списка: sight, entertainment, viewpoint, food_meal, food_snack, shopping, accommodation, road_pass, transport, luggage, toilet.\n\n"
        "Верни JSON строго такой структуры:\n"
        "{\n"
        '  "items": [\n'
        "    {\n"
        '      "day_number": 1,\n'
        '      "name": "Название из документа",\n'
        '      "local_name": "Местное или английское название",\n'
        '      "matched_place_id": 12,\n'
        '      "requested_time": "10:00",\n'
        '      "is_optional": false,\n'
        '      "category": "sight",\n'
        '      "notes": "Авторский комментарий из документа"\n'
        "    }\n"
        "  ]\n"
        "}\n\n"
        f"ТЕКСТ РАСПИСАНИЯ:\n{extracted_text[:20000]}"
    )

    ai_resp = await ask_ai_navigator_with_meta(
        prompt=prompt,
        system_context=system_ctx,
        use_google_search=False,
        expect_json=True,
        inline_document=inline_doc,
    )

    if not ai_resp.is_error and not ai_resp.text.startswith(ERROR_PREFIX):
        parsed = extract_json_object(ai_resp.text)
        if isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
            return [x for x in parsed["items"] if isinstance(x, dict)]

    # Детерминированный локальный фоллбэк-парсер по заголовкам «День N / Day N / Дата», если ключи LLM недоступны
    fallback_items = _deterministic_fallback_schedule_parse(
        extracted_text=extracted_text,
        trip_days=trip_days,
        places=places,
    )
    if fallback_items:
        return fallback_items

    raise ScheduleSourceError(
        "Не удалось распознать пункты маршрута в загруженном расписании. Проверьте текст документа."
    )


def _deterministic_fallback_schedule_parse(
    extracted_text: str,
    trip_days: list[TripDay],
    places: list[Place],
) -> list[dict[str, Any]]:
    """Резервный парсер расписания без LLM по маркерам `День N` / `Day N` / датам и строкам пунктов."""
    if not extracted_text.strip() or not trip_days:
        return []

    date_to_day_num = {d.trip_date: int(d.day_number) for d in trip_days}
    valid_day_nums = {int(d.day_number) for d in trip_days}
    places_by_id = {int(p.id): p for p in places}

    current_day: int | None = int(trip_days[0].day_number)
    items: list[dict[str, Any]] = []

    day_header_re = re.compile(
        r"^\s*(?:#+\s*)?(?:день|day|יום)\s*(\d{1,2})\b", re.IGNORECASE
    )
    bullet_re = re.compile(r"^\s*(?:[-•*–—]|\d+[.)])\s*(.+)$")

    for raw_line in extracted_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        m_day = day_header_re.match(line)
        if m_day:
            d_num = int(m_day.group(1))
            if d_num in valid_day_nums:
                current_day = d_num
            continue

        norm_d = normalize_flexible_date_str(line)
        if norm_d and norm_d in date_to_day_num and len(line) <= 32:
            current_day = date_to_day_num[norm_d]
            continue

        m_b = bullet_re.match(line)
        candidate_line = m_b.group(1).strip() if m_b else (line if len(line) <= 120 else "")
        if not candidate_line or len(candidate_line) < 3:
            continue

        req_time = _normalize_hhmm(candidate_line)
        cleaned = re.sub(r"^\s*\d{1,2}[:.]\d{2}\s*(?:[-–—]\s*\d{1,2}[:.]\d{2})?\s*[-–—:]?\s*", "", candidate_line).strip()
        is_opt = bool(
            re.search(r"\b(опциональн|альтернатив|запасн|optional|if time)\w*", cleaned, re.I)
        )
        notes = None
        if "—" in cleaned or " - " in cleaned:
            sep = "—" if "—" in cleaned else " - "
            head, tail = cleaned.split(sep, 1)
            if len(head.strip()) >= 3:
                cleaned = head.strip()
                notes = tail.strip() or None

        cleaned = re.sub(r"\((?:опциональн|альтернатив|optional)[^)]*\)", "", cleaned, flags=re.I).strip()
        if len(cleaned) < 3:
            continue

        matched = _match_place_locally_if_missed_by_llm(cleaned, None, places_by_id)
        items.append(
            {
                "day_number": current_day,
                "name": cleaned,
                "local_name": None,
                "matched_place_id": matched.id if matched else None,
                "requested_time": req_time,
                "is_optional": is_opt,
                "category": "sight",
                "notes": notes,
            }
        )
    return items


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

    locks_by_place_id, all_locks = _collect_reservation_locks(
        db=db,
        days_by_date=days_by_date,
        places_by_id=places_by_id,
    )

    raw_items = await _parse_schedule_items_with_llm(
        trip_dir=trip_dir,
        extracted_text=extracted_text,
        inline_doc=inline_doc,
        trip_days=trip_days,
        places=all_places,
        cat_map=cat_map,
        base_city_name=base_city_name,
    )

    normalized_items: list[dict[str, Any]] = []
    booking_overrides: list[dict[str, Any]] = []
    matched_existing_ids: set[int] = set()
    new_places_keys: set[str] = set()
    optional_count = 0

    for idx, raw in enumerate(raw_items):
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        local_name = str(raw.get("local_name") or "").strip() or None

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
        req_time = _normalize_hhmm(raw.get("requested_time"))
        category = _sanitize_category(raw.get("category"))
        notes = str(raw.get("notes") or "").strip() or None

        matched_pid: int | None = None
        if raw.get("matched_place_id") is not None:
            try:
                cand_pid = int(raw["matched_place_id"])
                if cand_pid in places_by_id:
                    matched_pid = cand_pid
            except (TypeError, ValueError):
                matched_pid = None

        if matched_pid is None:
            fallback_match = _match_place_locally_if_missed_by_llm(
                name, local_name, places_by_id
            )
            if fallback_match is not None:
                matched_pid = fallback_match.id

        matched_place = places_by_id.get(matched_pid) if matched_pid else None
        display_title = matched_place.name if matched_place else name

        if matched_pid is not None:
            matched_existing_ids.add(matched_pid)
        else:
            new_places_keys.add((local_name or name).lower())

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
            matched_existing_ids.add(matched_pid)

        effective_day_num = None if is_optional else doc_day_num
        effective_slot_time = req_time
        override_kind: str | None = None
        override_message: str | None = None

        if lock is not None:
            is_optional = False
            if doc_day_num is not None and doc_day_num != lock.day_number:
                # Сценарий А: Конфликт дня — безусловный приоритет у купленного билета / подтвержденной брони
                effective_day_num = lock.day_number
                effective_slot_time = lock.slot_time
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
                # Сценарий Б: День совпадает (или в документе день не был указан), фиксируем точный слот из билета
                effective_day_num = lock.day_number
                if lock.slot_time and req_time != lock.slot_time:
                    effective_slot_time = lock.slot_time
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
                else:
                    effective_slot_time = lock.slot_time or req_time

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
                "doc_day_number": doc_day_num,
                "target_day_number": effective_day_num,
                "requested_time": req_time,
                "fixed_time_slot": effective_slot_time if (lock and lock.slot_time) else req_time,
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
            "В загруженном документе не найдено ни одной локации для распределения по дням."
        )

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
        "total_items_count": len(normalized_items),
        "matched_existing_count": len(matched_existing_ids),
        "new_places_to_create_count": len(new_places_keys),
        "optional_pool_count": optional_count,
        "booking_overrides_count": len(booking_overrides),
        "booking_overrides": booking_overrides,
        "days_preview": days_preview,
        "items": normalized_items,
    }


async def _geocode_new_schedule_place(
    db: Session,
    search_name: str,
    base_city_name: str | None,
    base_lat: float,
    base_lng: float,
) -> dict[str, Any]:
    """Однократно определяет координаты новой точки из документа (сначала кэш / `Quota Guard` Google Places, затем бесплатный Nominatim OSM)."""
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

    # Бесплатный фоллбэк через OpenStreetMap Nominatim Search (0 платных квот)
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


async def apply_schedule_import_plan(
    db: Session,
    items: list[dict[str, Any]],
    apply_mode: str = "append",
) -> dict[str, Any]:
    """Применяет разобранный план расписания к `places`, `day_stops` и `TripDay.schedule_warnings_json` строго в `Draft Leg Mode` (`0` Routes API)."""
    if not items:
        raise ScheduleSourceError("Список пунктов для применения к маршруту пуст.")

    mode = "rebuild" if apply_mode == "rebuild" else "append"
    settings = db.query(TripSettings).first()
    base_lat = float(settings.base_lat) if settings and settings.base_lat is not None else 41.9028
    base_lng = float(settings.base_lng) if settings and settings.base_lng is not None else 12.4964
    base_city_name = settings.base_city_name if settings else None

    trip_days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    days_by_num = {int(d.day_number): d for d in trip_days}
    days_by_date = {d.trip_date: d for d in trip_days}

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

    # 1. Резолв или однократное создание недостающих мест в справочнике `places`
    for raw in items:
        name = str(raw.get("name") or "").strip()
        if not name:
            continue
        local_name = str(raw.get("local_name") or "").strip() or None
        category = _sanitize_category(raw.get("category"))
        notes = str(raw.get("notes") or "").strip() or None
        is_optional = bool(raw.get("is_optional"))
        req_time = _normalize_hhmm(raw.get("requested_time"))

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

        place: Place | None = None
        raw_pid = raw.get("matched_place_id")
        if raw_pid is not None:
            try:
                place = places_by_id.get(int(raw_pid))
            except (TypeError, ValueError):
                place = None

        if place is None:
            place = _match_place_locally_if_missed_by_llm(name, local_name, places_by_id)

        if place is not None:
            matched_places_count += 1
            if notes:
                place.user_notes = _append_note_safely(place.user_notes, notes)
        else:
            dedup_key = (local_name or name).lower()
            if dedup_key in created_new_cache:
                place = created_new_cache[dedup_key]
                if notes:
                    place.user_notes = _append_note_safely(place.user_notes, notes)
            else:
                geo = await _geocode_new_schedule_place(
                    db=db,
                    search_name=local_name or name,
                    base_city_name=base_city_name,
                    base_lat=base_lat,
                    base_lng=base_lng,
                )
                # Если геокодер вернул google_place_id или координаты уже существующей в БД точки — склеиваем!
                merged_existing = next(
                    (
                        p
                        for p in places_by_id.values()
                        if (geo["google_place_id"] and p.google_place_id == geo["google_place_id"])
                        or (
                            geo["lat"] != base_lat
                            and haversine_meters(p.lat, p.lng, geo["lat"], geo["lng"]) <= 45.0
                            and _fuzzy_similarity(p.name, local_name or name) >= 0.55
                        )
                    ),
                    None,
                )
                if merged_existing is not None:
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

        # Повторно проверяем замок подтвержденной брони / купленного билета для реального place.id
        lock = _match_lock_for_item(
            matched_place_id=place.id,
            item_name=name,
            item_local_name=local_name,
            locks_by_place_id=locks_by_place_id,
            all_locks=all_locks,
        )

        target_day_num = None if is_optional else doc_day_num
        fixed_slot = req_time

        if lock is not None:
            is_optional = False
            target_day_num = lock.day_number
            fixed_slot = lock.slot_time or req_time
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
            elif lock.slot_time and req_time != lock.slot_time:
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
                "place": place,
                "is_optional": is_optional,
                "target_day_number": target_day_num,
                "fixed_time_slot": fixed_slot,
                "is_locked_by_booking": lock is not None,
            }
        )

    # 2. Если выбран режим `rebuild`, очищаем в затрагиваемых днях только обычные незаблокированные точки,
    #    строго сохраняя якорные брони и все купленные билеты!
    locked_place_day_pairs = {
        (lk.place_id, lk.day_number)
        for lk in all_locks
        if lk.place_id is not None
    }
    touched_days: set[int] = set()

    if mode == "rebuild":
        days_with_doc_items = {
            int(e["target_day_number"])
            for e in resolved_entries
            if not e["is_optional"] and e["target_day_number"] in days_by_num
        }
        for d_num in days_with_doc_items:
            d_obj = days_by_num[d_num]
            existing_stops = db.query(DayStop).filter(DayStop.day_id == d_obj.id).all()
            for st in existing_stops:
                is_anchor = st.stop_role in ("anchor_start", "anchor_end") or st.booking_id is not None
                is_ticket_locked = (
                    st.place_id is not None
                    and (st.place_id, d_num) in locked_place_day_pairs
                )
                if not is_anchor and not is_ticket_locked:
                    db.delete(st)
            touched_days.add(d_num)
        db.flush()

    # 3. Добавление точек по дням в хронологическом порядке (с защитой купленных fixed_time_slot)
    assigned_stops_count = 0
    for d_num, d_obj in days_by_num.items():
        day_entries = [
            e
            for e in resolved_entries
            if not e["is_optional"] and e["target_day_number"] == d_num
        ]
        if day_entries:
            touched_days.add(d_num)

        current_stops = (
            db.query(DayStop)
            .filter(DayStop.day_id == d_obj.id)
            .order_by(DayStop.order_index.asc(), DayStop.id.asc())
            .all()
        )
        existing_by_place_id = {
            int(st.place_id): st for st in current_stops if st.place_id is not None
        }

        for entry in day_entries:
            pl: Place = entry["place"]
            slot_val: str | None = entry["fixed_time_slot"]
            stop_role = (
                "meal"
                if pl.layer_category in ("meal", "snack")
                else "visit"
            )
            if pl.id in existing_by_place_id:
                ex_st = existing_by_place_id[pl.id]
                if slot_val and (entry["is_locked_by_booking"] or not ex_st.fixed_time_slot):
                    ex_st.fixed_time_slot = slot_val
                continue

            new_st = DayStop(
                day_id=d_obj.id,
                place_id=pl.id,
                order_index=len(current_stops),
                stop_role=stop_role,
                planned_duration_min=None,
                fixed_time_slot=slot_val,
            )
            db.add(new_st)
            db.flush()
            current_stops.append(new_st)
            existing_by_place_id[pl.id] = new_st
            assigned_stops_count += 1

        # Гарантируем, что все точки с fixed_time_slot в этом дне упорядочены хронологически относительно друг друга
        if len(current_stops) > 1 and any(st.fixed_time_slot for st in current_stops):
            current_stops = _reorder_preserving_chronological_fixed_slots(current_stops)
            for new_idx, st in enumerate(current_stops):
                st.order_index = new_idx
            db.flush()

        # Сохраняем информационные пометки о приоритете броней в `TripDay.schedule_warnings_json`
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

    # 4. Пересчет таймлайнов всех затронутых дней СТРОГО в черновом режиме (`allow_external_routes_api=False` -> 0 вызовов Routes API!)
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
    """Упорядочивает остановки дня так, чтобы якорные `anchor_start`/`anchor_end` оставались по краям, а точки с `fixed_time_slot` шли строго по возрастанию времени."""
    anchors_start = [s for s in stops if s.stop_role == "anchor_start"]
    anchors_end = [s for s in stops if s.stop_role == "anchor_end"]
    middle = [s for s in stops if s.stop_role not in ("anchor_start", "anchor_end")]

    slotted = [s for s in middle if s.fixed_time_slot]
    if len(slotted) <= 1 and not (slotted and middle and not middle[0].fixed_time_slot):
        # Если только один слот и нет инверсий — все равно аккуратно ставим ранний утренний слот в начало, если он <= 10:30
        pass

    slotted_sorted = sorted(
        slotted,
        key=lambda s: parse_hhmm_to_minutes(s.fixed_time_slot or "12:00"),
    )
    free_stops = [s for s in middle if not s.fixed_time_slot]

    # Сохраняем относительный порядок свободных точек, но точки со слотом гарантированно идут по возрастанию времени
    slot_positions = [i for i, s in enumerate(middle) if s.fixed_time_slot]
    rebuilt_middle = list(middle)
    for pos, sl_stop in zip(slot_positions, slotted_sorted):
        rebuilt_middle[pos] = sl_stop

    # Если утренний билет (например 09:00..10:30) оказался в хвосте после нескольких свободных точек — поднимаем его ближе к началу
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
