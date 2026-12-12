"""Сервис семантической склейки (merge/dedup) броней Gmail/Calendar и автосинхронизации жилья и транспортных узлов с картой `places`.

Обеспечивает универсальную (Geography-Agnostic) дедупликацию внутри поездки:
1. По нормализованному коду брони / PNR (`confirmation_code`) в рамках совместимых дат;
2. Для авиарейсов, поездов и паромов (`flight` | `train` | `ferry`) — по нормализованному номеру рейса
   (`W4 6924` == `W46924`), либо по совпадению даты вылета и окна времени `±30 мин` (или склейке общего
   подтверждения `Wizz Air Flight` с `T00:00` и конкретного события `W4 6924` с точным временем и аэропортом);
3. Для жилья (`accommodation`) — по пересечению дат заезда/выезда в комбинации с близостью координат (`< 100 м`)
   или нечетким совпадением названия / адреса.
Также автоматически создает/обновляет точки в справочнике `places` для каждого подтвержденного жилья (`accommodation`)
и транспортного узла прилета/вылета (`transport`), экономно геокодируя адрес один раз через `google_maps_service` + `Quota Guard`.
"""

from datetime import date, timedelta
from difflib import SequenceMatcher
import json
import re
from typing import Any, Optional
from sqlalchemy.orm import Session

from app.models import Booking, DayStop, Place, PlaceCategory, TripDay, TripSettings
from app.services.google_maps_service import search_google_places_text
from app.services.kml_importer import haversine_meters, slugify
from app.services.place_layers import (
    map_v2_category_to_legacy_layer,
    sync_place_categories_in_db,
)
from app.services.quota_guard import QuotaExceededError
from app.services.routing import parse_hhmm_to_minutes

TRANSPORT_BOOKING_TYPES = {"flight", "train", "ferry"}
FLIGHT_OR_TRAIN_CODE_RE = re.compile(r"\b([A-Z0-9]{2})\s*[- ]?\s*(\d{2,4})\b", re.IGNORECASE)


def _extract_date(dt_str: Optional[str]) -> Optional[date]:
    if not dt_str or len(str(dt_str).strip()) < 10:
        return None
    try:
        return date.fromisoformat(str(dt_str).strip()[:10])
    except ValueError:
        return None


def _extract_time_minutes(dt_str: Optional[str]) -> Optional[int]:
    """Извлекает минуты от полуночи, если в ISO-строке указано реальное время (не заглушка `00:00` / `23:59`)."""
    raw = str(dt_str or "").strip()
    if "T" not in raw:
        return None
    hhmm = raw.split("T", 1)[1][:5]
    if not re.match(r"^\d{2}:\d{2}$", hhmm):
        return None
    if hhmm in ("00:00", "23:59"):
        return None
    return parse_hhmm_to_minutes(hhmm)


def normalize_flight_or_train_number(text: Optional[str]) -> Optional[str]:
    """Извлекает и нормализует номер рейса/поезда (`'W4 6924'` -> `'W46924'`, `'FR-1234'` -> `'FR1234'`)."""
    if not text:
        return None
    for match in FLIGHT_OR_TRAIN_CODE_RE.finditer(str(text)):
        prefix = match.group(1).upper()
        digits = match.group(2)
        # Исключаем годы 2024..2035 и даты
        full_num = f"{prefix}{digits}"
        if prefix.isdigit() and 2020 <= int(full_num[:4]) <= 2035:
            continue
        if any(ch.isalpha() for ch in prefix):
            return f"{prefix}{int(digits)}"
    return None


def _normalize_text_for_fuzzy(value: Optional[str]) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", (value or "").strip().lower(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip()


CANONICAL_NOISE_PHRASES_RE = re.compile(
    r"\b(?:"
    r"standard\s+tour|guided\s+tour|audio\s+guide|skip\s+the\s+line|priority\s+entry|"
    r"full\s+experience|timed\s+entry|entrance\s+ticket|entry\s+ticket|"
    r"visita\s+guidata|biglietto\s+d?\s*ingresso|ingresso|prenotazione|ordine|"
    r"museo|museum|galerie|gallery|музей|галерея|входной\s+билет|билет|экскурсия|стандартный\s+тур|"
    r"tickets?|admission|entry|tour|combo|pass"
    r")\b",
    re.IGNORECASE,
)


def canonicalize_place_title(raw_title: Optional[str]) -> str:
    """Приводит название места/билета к каноническому виду без служебных суффиксов и билетных тегов."""
    s = (raw_title or "").strip()
    if not s:
        return ""
    # Отсекаем хвост после " - " / " — " / " | ", если слева остаётся осмысленное имя (>= 4 символов)
    for sep in (" - ", " — ", " – ", " | "):
        if sep in s:
            left = s.split(sep, 1)[0].strip()
            if len(left) >= 4:
                s = left
                break
    # Убираем скобочные пояснения
    s = re.sub(r"\([^)]*\)", " ", s)
    # Убираем билетные и языковые служебные слова
    s = CANONICAL_NOISE_PHRASES_RE.sub(" ", s)
    return _normalize_text_for_fuzzy(s)


def find_canonical_place_match(
    db: Session,
    name: str,
    local_name: Optional[str] = None,
    lat: Optional[float] = None,
    lng: Optional[float] = None,
    google_place_id: Optional[str] = None,
) -> Optional[Place]:
    """Находит существующую каноническую точку `Place` (`is_deleted == False`) по `google_place_id`,
    координатам (`< 350 м` с пересечением ключевых токенов) или каноническому названию без суффиксов.
    """
    active_places = (
        db.query(Place)
        .filter(Place.is_deleted.is_(False))
        .order_by(Place.id.asc())
        .all()
    )
    if google_place_id:
        for pl in active_places:
            if pl.google_place_id and pl.google_place_id == google_place_id:
                return pl

    canon_targets = [
        t
        for t in (canonicalize_place_title(name), canonicalize_place_title(local_name))
        if t and len(t) >= 3
    ]
    target_tokens: set[str] = set()
    for ct in canon_targets:
        target_tokens.update(tok for tok in ct.split() if len(tok) >= 3)

    if lat is not None and lng is not None:
        # 1. Точное совпадение координат (< 90 м)
        for pl in active_places:
            if haversine_meters(pl.lat, pl.lng, float(lat), float(lng)) <= 90.0:
                return pl
        # 2. Близость (< 350 м) + пересечение хотя бы одного значимого токена канонического имени
        if target_tokens:
            best_near: Optional[Place] = None
            best_near_dist = 999999.0
            for pl in active_places:
                d_m = haversine_meters(pl.lat, pl.lng, float(lat), float(lng))
                if d_m <= 350.0:
                    pl_canon = canonicalize_place_title(pl.name) + " " + canonicalize_place_title(pl.local_name)
                    pl_tokens = {tok for tok in pl_canon.split() if len(tok) >= 3}
                    if target_tokens & pl_tokens and d_m < best_near_dist:
                        best_near_dist = d_m
                        best_near = pl
            if best_near is not None:
                return best_near

    best_pl: Optional[Place] = None
    best_sim = 0.0
    for pl in active_places:
        pl_variants = [
            v
            for v in (
                canonicalize_place_title(pl.name),
                canonicalize_place_title(pl.local_name),
                _normalize_text_for_fuzzy(pl.name),
            )
            if v and len(v) >= 3
        ]
        for ct in canon_targets:
            for pv in pl_variants:
                sim = _fuzzy_similarity(ct, pv)
                if sim > best_sim:
                    best_sim = sim
                    best_pl = pl
    return best_pl if (best_pl is not None and best_sim >= 0.72) else None


def _fuzzy_similarity(a: Optional[str], b: Optional[str]) -> float:
    na = _normalize_text_for_fuzzy(a)
    nb = _normalize_text_for_fuzzy(b)
    if not na or not nb:
        return 0.0
    if na == nb or (len(na) >= 6 and na in nb) or (len(nb) >= 6 and nb in na):
        return 0.95
    tokens_a = {t for t in na.split() if len(t) >= 3}
    tokens_b = {t for t in nb.split() if len(t) >= 3}
    if tokens_a and tokens_b:
        overlap = len(tokens_a & tokens_b) / min(len(tokens_a), len(tokens_b))
        if overlap >= 0.65:
            return max(0.75, overlap)
    return SequenceMatcher(None, na, nb).ratio()


def _extract_airline_brand_tokens(text: Optional[str]) -> set[str]:
    low = _normalize_text_for_fuzzy(text)
    tokens = set(low.split())
    # Маппинг популярных IATA-префиксов в бренд авиакомпании/перевозчика для склейки GCal ("W4 6924") и Gmail ("Wizz Air Flight")
    code = normalize_flight_or_train_number(text)
    if code:
        iata_brand = {
            "W4": "wizz",
            "W6": "wizz",
            "W9": "wizz",
            "FR": "ryanair",
            "RK": "ryanair",
            "U2": "easyjet",
            "EC": "easyjet",
            "LY": "elal",
            "IZ": "arkia",
            "6H": "israir",
            "LH": "lufthansa",
            "TK": "turkish",
            "AF": "airfrance",
            "KL": "klm",
            "BA": "british",
            "AZ": "ita",
            "FRcc": "frecciarossa",
        }
        mapped = iata_brand.get(code[:2])
        if mapped:
            tokens.add(mapped)
    return {t for t in tokens if len(t) >= 3 and t not in {"flight", "train", "ferry", "to", "from", "the"}}


def are_bookings_semantically_same(existing: Booking, candidate_data: dict[str, Any]) -> bool:
    """Проверяет, описывают ли существующая бронь и новый кандидат одно и то же реальное бронирование."""
    b_type = str(candidate_data.get("booking_type") or existing.booking_type or "other").strip().lower()
    if existing.booking_type != b_type:
        return False
    if existing.status == "cancelled" or str(candidate_data.get("status") or "confirmed") == "cancelled":
        return False

    ex_code = (existing.confirmation_code or "").strip().upper()
    cand_code = str(candidate_data.get("confirmation_code") or "").strip().upper()
    ex_start_d = _extract_date(existing.start_datetime)
    cand_start_d = _extract_date(str(candidate_data.get("start_datetime") or ""))

    # 1. Склейка по совпадающему коду бронирования (PNR)
    if ex_code and cand_code and ex_code == cand_code:
        if b_type == "accommodation":
            return True
        if ex_start_d and cand_start_d and ex_start_d == cand_start_d:
            ex_fn = normalize_flight_or_train_number(existing.title)
            cand_fn = normalize_flight_or_train_number(str(candidate_data.get("title") or ""))
            if ex_fn and cand_fn and ex_fn != cand_fn:
                return False
            return True

    # 2. Склейка авиарейсов / поездов / паромов
    if b_type in TRANSPORT_BOOKING_TYPES:
        if not ex_start_d or not cand_start_d or ex_start_d != cand_start_d:
            return False

        ex_fn = normalize_flight_or_train_number(f"{existing.title} {existing.notes or ''}")
        cand_fn = normalize_flight_or_train_number(
            f"{candidate_data.get('title') or ''} {candidate_data.get('notes') or ''}"
        )
        if ex_fn and cand_fn:
            return ex_fn == cand_fn

        ex_min = _extract_time_minutes(existing.start_datetime)
        cand_min = _extract_time_minutes(str(candidate_data.get("start_datetime") or ""))
        if ex_min is not None and cand_min is not None and abs(ex_min - cand_min) <= 30:
            return True

        # Случай: одно письмо — общее подтверждение в эту дату без точного времени (T00:00, "Wizz Air Flight"),
        # а второе — событие календаря с номером рейса ("W4 6924", T11:00) того же перевозчика
        if ex_min is None or cand_min is None:
            ex_brands = _extract_airline_brand_tokens(f"{existing.title} {existing.provider_name or ''}")
            cand_brands = _extract_airline_brand_tokens(
                f"{candidate_data.get('title') or ''} {candidate_data.get('provider_name') or ''}"
            )
            if (ex_brands & cand_brands) or _fuzzy_similarity(existing.title, str(candidate_data.get("title") or "")) >= 0.72:
                return True
        return False

        # 3. Склейка жилья (accommodation): пересечение дат + близость < 100 м ИЛИ нечеткое совпадение названия/адреса
    if b_type == "accommodation":
        if not ex_start_d or not cand_start_d:
            return False
        ex_end_d = _extract_date(existing.end_datetime) or (ex_start_d + timedelta(days=1))
        cand_end_d = _extract_date(str(candidate_data.get("end_datetime") or "")) or (cand_start_d + timedelta(days=1))
        dates_overlap = ex_start_d < cand_end_d and cand_start_d < ex_end_d
        if not dates_overlap and ex_start_d != cand_start_d:
            return False

        cand_lat = candidate_data.get("lat")
        cand_lng = candidate_data.get("lng")
        if (
            existing.lat is not None
            and existing.lng is not None
            and cand_lat is not None
            and cand_lng is not None
        ):
            try:
                if haversine_meters(existing.lat, existing.lng, float(cand_lat), float(cand_lng)) < 100.0:
                    return True
            except (TypeError, ValueError):
                pass

        title_sim = _fuzzy_similarity(existing.title, str(candidate_data.get("title") or ""))
        addr_sim = _fuzzy_similarity(existing.address, str(candidate_data.get("address") or ""))
        if title_sim >= 0.72 or addr_sim >= 0.78:
            return True

    # 4. Склейка аренды авто (car_rental): совпадающая дата получения + совпадение PNR / провайдера / названия
    if b_type == "car_rental":
        if ex_code and cand_code and ex_code == cand_code:
            return True
        if ex_start_d and cand_start_d and ex_start_d == cand_start_d:
            ex_prov = _normalize_text_for_fuzzy(f"{existing.provider_name or ''} {existing.title}")
            cand_prov = _normalize_text_for_fuzzy(
                f"{candidate_data.get('provider_name') or ''} {candidate_data.get('title') or ''}"
            )
            if _fuzzy_similarity(ex_prov, cand_prov) >= 0.7:
                return True

    return False


def find_import_match_candidates(
    db: Session,
    candidate_data: dict[str, Any],
) -> list[Booking]:
    """Ищет существующие активные брони/билеты, пересекающиеся или совпадающие с импортируемым документом.

    Проверяет:
    1) совпадение кода брони (`confirmation_code`);
    2) для `event_ticket` — совпадение названия/места (даже на другое время или день);
    3) для транспорта (`flight` / `train` / `ferry`) — тот же номер рейса либо альтернативный рейс в окно ±2 дней того же направления;
    4) для жилья (`accommodation`) — пересечение ночей (`start_A < end_B and start_B < end_A`).
    """
    b_type = str(candidate_data.get("booking_type") or "other").strip().lower()
    cand_code = str(candidate_data.get("confirmation_code") or "").strip().upper()
    cand_title = str(candidate_data.get("title") or candidate_data.get("place_name") or "").strip()
    cand_start_d = _extract_date(str(candidate_data.get("start_datetime") or ""))
    cand_end_d = _extract_date(str(candidate_data.get("end_datetime") or "")) or (
        (cand_start_d + timedelta(days=1)) if cand_start_d else None
    )
    cand_orig = str(candidate_data.get("origin_code") or "").strip().upper()
    cand_dest = str(candidate_data.get("destination_code") or "").strip().upper()
    cand_fn = normalize_flight_or_train_number(cand_title)

    rows = (
        db.query(Booking)
        .filter(Booking.status != "cancelled")
        .order_by(Booking.start_datetime.asc(), Booking.id.asc())
        .all()
    )
    matches: list[Booking] = []

    for ex in rows:
        ex_code = (ex.confirmation_code or "").strip().upper()
        if cand_code and ex_code and cand_code == ex_code:
            matches.append(ex)
            continue

        if ex.booking_type != b_type:
            continue

        if b_type == "event_ticket":
            if cand_title and _fuzzy_similarity(ex.title, cand_title) >= 0.72:
                matches.append(ex)
                continue

        elif b_type in TRANSPORT_BOOKING_TYPES:
            ex_fn = normalize_flight_or_train_number(ex.title)
            if cand_fn and ex_fn and cand_fn == ex_fn:
                matches.append(ex)
                continue
            ex_d = _extract_date(ex.start_datetime)
            if cand_start_d and ex_d and abs((cand_start_d - ex_d).days) <= 2:
                ex_orig = (getattr(ex, "origin_code", None) or "").strip().upper()
                ex_dest = (getattr(ex, "destination_code", None) or "").strip().upper()
                if (
                    (cand_dest and ex_dest and cand_dest == ex_dest)
                    or (cand_orig and ex_orig and cand_orig == ex_orig)
                    or cand_start_d == ex_d
                ):
                    matches.append(ex)
                    continue

        elif b_type == "accommodation":
            ex_s = _extract_date(ex.start_datetime)
            ex_e = _extract_date(ex.end_datetime) or ((ex_s + timedelta(days=1)) if ex_s else None)
            if ex_s and ex_e and cand_start_d and cand_end_d:
                if cand_start_d < ex_e and ex_s < cand_end_d:
                    matches.append(ex)
                    continue

    return matches


def describe_booking_differences(
    existing: Booking,
    candidate_data: dict[str, Any],
) -> list[str]:
    """Возвращает человекочитаемый список отличий между существующей бронью и новым вариантом."""
    diffs: list[str] = []
    ex_dt = (existing.start_datetime or "").strip()
    cand_dt = str(candidate_data.get("start_datetime") or "").strip()
    if cand_dt and ex_dt != cand_dt:
        diffs.append(f"Начало: {ex_dt or '—'} -> {cand_dt}")

    ex_end = (existing.end_datetime or "").strip()
    cand_end = str(candidate_data.get("end_datetime") or "").strip()
    if cand_end and ex_end != cand_end:
        diffs.append(f"Окончание: {ex_end or '—'} -> {cand_end}")

    ex_title = (existing.title or "").strip()
    cand_title = str(candidate_data.get("title") or "").strip()
    if cand_title and ex_title.lower() != cand_title.lower():
        diffs.append(f"Название: {ex_title} -> {cand_title}")

    ex_route = f"{getattr(existing, 'origin_code', None) or ''}->{getattr(existing, 'destination_code', None) or ''}"
    cand_route = f"{str(candidate_data.get('origin_code') or '').upper()}->{str(candidate_data.get('destination_code') or '').upper()}"
    if cand_route != "->" and ex_route != cand_route:
        diffs.append(f"Маршрут: {ex_route if ex_route != '->' else '—'} -> {cand_route}")

    ex_code = (existing.confirmation_code or "").strip().upper()
    cand_code = str(candidate_data.get("confirmation_code") or "").strip().upper()
    if cand_code and ex_code != cand_code:
        diffs.append(f"Код брони: {ex_code or '—'} -> {cand_code}")

    return diffs


def merge_booking_fields_into_existing(target: Booking, incoming: dict[str, Any]) -> Booking:
    """Обогащает существующую запись `Booking` более точными полями из дублирующего источника (Gmail + Calendar)."""
    inc_title = str(incoming.get("title") or "").strip()
    if inc_title:
        target_fn = normalize_flight_or_train_number(target.title)
        inc_fn = normalize_flight_or_train_number(inc_title)
        # Предпочитаем название с конкретным номером рейса или более содержательное название
        if (inc_fn and not target_fn) or (
            not target_fn and len(inc_title) > len(target.title or "")
        ):
            target.title = inc_title

    if not target.confirmation_code and incoming.get("confirmation_code"):
        target.confirmation_code = str(incoming["confirmation_code"]).strip()
    if not target.provider_name and incoming.get("provider_name"):
        target.provider_name = str(incoming["provider_name"]).strip()
    if incoming.get("address") and (
        not target.address or len(str(incoming["address"]).strip()) > len(target.address)
    ):
        target.address = str(incoming["address"]).strip()

    if target.lat is None and incoming.get("lat") is not None:
        try:
            target.lat = float(incoming["lat"])
            target.lng = float(incoming["lng"])
        except (TypeError, ValueError):
            pass

    if not target.google_place_id and incoming.get("google_place_id"):
        target.google_place_id = str(incoming["google_place_id"]).strip()
    if not getattr(target, "terminal", None) and incoming.get("terminal"):
        target.terminal = str(incoming["terminal"]).strip()
    for route_field in ("origin_city", "origin_code", "destination_city", "destination_code"):
        if not getattr(target, route_field, None) and incoming.get(route_field):
            val = str(incoming[route_field]).strip()
            setattr(target, route_field, val.upper() if route_field.endswith("_code") else val)
    for time_field in ("checkin_time", "checkout_time"):
        if not getattr(target, time_field, None) and incoming.get(time_field):
            setattr(target, time_field, str(incoming[time_field]).strip())
    if getattr(target, "quantity", None) is None and incoming.get("quantity") is not None:
        try:
            target.quantity = int(incoming["quantity"])
        except (TypeError, ValueError):
            pass
    if not getattr(target, "pickup_location", None) and incoming.get("pickup_location"):
        target.pickup_location = str(incoming["pickup_location"]).strip()
    if not getattr(target, "dropoff_location", None) and incoming.get("dropoff_location"):
        target.dropoff_location = str(incoming["dropoff_location"]).strip()
    if getattr(target, "dropoff_lat", None) is None and incoming.get("dropoff_lat") is not None:
        try:
            target.dropoff_lat = float(incoming["dropoff_lat"])
            target.dropoff_lng = float(incoming["dropoff_lng"])
        except (TypeError, ValueError):
            pass

    # Предпочитаем точные даты и часы check-in / check-out из письма бронирования (Gmail / ваучера)
    # перед цельнодневными датами T00:00 из Google Calendar, НО никогда не затираем реальное время (T10:15) заглушкой T00:00!
    inc_source = str(incoming.get("source") or "").strip().lower()
    inc_start = str(incoming.get("start_datetime") or "").strip()
    if inc_start:
        inc_start_has_time = _extract_time_minutes(inc_start) is not None
        target_start_has_time = _extract_time_minutes(target.start_datetime) is not None
        if inc_start_has_time and (not target_start_has_time or target.source == "gcal"):
            target.start_datetime = inc_start
        elif (
            not target_start_has_time
            and target.source == "gcal"
            and inc_source
            and inc_source != "gcal"
        ):
            target.start_datetime = inc_start

    inc_end = str(incoming.get("end_datetime") or "").strip()
    if inc_end:
        target_end_d = _extract_date(target.end_datetime)
        inc_end_d = _extract_date(inc_end)
        inc_has_time = _extract_time_minutes(inc_end) is not None
        target_has_time = _extract_time_minutes(target.end_datetime) is not None

        if not target.end_datetime:
            target.end_datetime = inc_end
        elif inc_has_time and (not target_has_time or target.source == "gcal"):
            # Точный check-out с часами из письма/ваучера всегда приоритетнее all-day T00:00 из календаря
            target.end_datetime = inc_end
        elif (
            not target_has_time
            and target.source == "gcal"
            and inc_source
            and inc_source != "gcal"
        ):
            target.end_datetime = inc_end
        elif (
            target.booking_type == "accommodation"
            and target_end_d
            and inc_end_d
            and not target_has_time
            and inc_source != "gcal"
            and (target_end_d - inc_end_d).days == 1
        ):
            target.end_datetime = inc_end

    if inc_source and inc_source != "gcal" and target.source == "gcal":
        target.source = inc_source

    if target.price_amount is None and incoming.get("price_amount") is not None:
        try:
            target.price_amount = round(float(incoming["price_amount"]), 2)
        except (TypeError, ValueError):
            pass
    if incoming.get("price_currency") and not target.price_currency:
        target.price_currency = str(incoming["price_currency"]).strip().upper()
    if not target.attachment_path and incoming.get("attachment_path"):
        target.attachment_path = str(incoming["attachment_path"]).strip()
    if incoming.get("notes") and str(incoming["notes"]).strip():
        inc_note = str(incoming["notes"]).strip()
        if not target.notes:
            target.notes = inc_note
        elif inc_note not in target.notes:
            target.notes = f"{target.notes} | {inc_note}"[:1000]

    return target


def deduplicate_existing_bookings_in_db(db: Session) -> int:
    """Склеивает и удаляет уже созданные ранее семантические дубли в таблице `bookings` поездки."""
    rows = (
        db.query(Booking)
        .filter(Booking.status != "cancelled")
        .order_by(Booking.id.asc())
        .all()
    )
    kept: list[Booking] = []
    removed_count = 0

    for bk in rows:
        bk_dict = {
            "source": bk.source,
            "booking_type": bk.booking_type,
            "status": bk.status,
            "title": bk.title,
            "confirmation_code": bk.confirmation_code,
            "provider_name": bk.provider_name,
            "address": bk.address,
            "lat": bk.lat,
            "lng": bk.lng,
            "google_place_id": bk.google_place_id,
            "terminal": getattr(bk, "terminal", None),
            "origin_city": getattr(bk, "origin_city", None),
            "origin_code": getattr(bk, "origin_code", None),
            "destination_city": getattr(bk, "destination_city", None),
            "destination_code": getattr(bk, "destination_code", None),
            "checkin_time": getattr(bk, "checkin_time", None),
            "checkout_time": getattr(bk, "checkout_time", None),
            "quantity": getattr(bk, "quantity", None),
            "pickup_location": getattr(bk, "pickup_location", None),
            "dropoff_location": getattr(bk, "dropoff_location", None),
            "dropoff_lat": getattr(bk, "dropoff_lat", None),
            "dropoff_lng": getattr(bk, "dropoff_lng", None),
            "start_datetime": bk.start_datetime,
            "end_datetime": bk.end_datetime,
            "price_amount": bk.price_amount,
            "price_currency": bk.price_currency,
            "attachment_path": bk.attachment_path,
            "notes": bk.notes,
        }
        matched_master = next(
            (m for m in kept if are_bookings_semantically_same(m, bk_dict)),
            None,
        )
        if matched_master is None:
            kept.append(bk)
            continue

        merge_booking_fields_into_existing(matched_master, bk_dict)
        # Перепривязываем внешние ссылки TripDay и DayStop со склеиваемого дубля на master-запись
        for day in db.query(TripDay).all():
            if day.start_booking_id == bk.id:
                day.start_booking_id = matched_master.id
            if day.end_booking_id == bk.id:
                day.end_booking_id = matched_master.id
        for st in db.query(DayStop).filter(DayStop.booking_id == bk.id).all():
            st.booking_id = matched_master.id

        db.delete(bk)
        removed_count += 1

    if removed_count > 0:
        db.commit()
    return removed_count


def _derive_transport_hub_query(booking: Booking, base_city_name: Optional[str]) -> Optional[str]:
    """Формирует поисковый запрос для геокодирования аэропорта/вокзала прилета или вылета."""
    addr = (booking.address or "").strip()
    if addr and len(addr) >= 3:
        low = addr.lower()
        if any(w in low for w in ("airport", "aeroporto", "terminal", "station", "stazione", "centrale", "аэропорт", "вокзал", "נמל תעופה")):
            return addr
        # Если в адресе указан 3-буквенный IATA код (например "Naples NAP" или "Tel Aviv-Yafo TLV")
        if re.search(r"\b[A-Z]{3}\b", addr):
            return f"{addr} Airport" if booking.booking_type == "flight" else f"{addr} Station"
        return f"{addr} {'Airport' if booking.booking_type == 'flight' else 'Station'}"

    if base_city_name and booking.booking_type in ("flight", "train"):
        hub_word = "Airport" if booking.booking_type == "flight" else "Central Station"
        return f"{base_city_name} {hub_word}"
    return None


async def sync_confirmed_bookings_to_places(
    db: Session,
    allow_external_geocoding: bool = True,
) -> list[Place]:
    """Автоматически создает или обновляет точки `Place` на карте для подтвержденного жилья и транспортных узлов."""
    settings = db.query(TripSettings).first()
    base_lat = float(settings.base_lat) if settings and settings.base_lat is not None else None
    base_lng = float(settings.base_lng) if settings and settings.base_lng is not None else None
    base_city = settings.base_city_name if settings else None

    confirmed_bookings = (
        db.query(Booking)
        .filter(
            Booking.status == "confirmed",
            Booking.booking_type.in_(("accommodation", "flight", "train", "ferry", "car_rental")),
        )
        .order_by(Booking.start_datetime.asc(), Booking.id.asc())
        .all()
    )
    all_existing_places = db.query(Place).all()
    existing_slugs = {p.slug for p in all_existing_places}
    all_places = [p for p in all_existing_places if not getattr(p, "is_deleted", False)]
    synced_places: list[Place] = []

    for bk in confirmed_bookings:
        is_stay = bk.booking_type == "accommodation"
        v2_category = "accommodation" if is_stay else "transport"

        # Определяем название точки для карты
        if is_stay:
            place_title = bk.title.strip()
            search_query = f"{bk.title} {bk.address or base_city or ''}".strip()
        elif bk.booking_type == "car_rental":
            loc = (getattr(bk, "pickup_location", None) or bk.address or base_city or "").strip()
            prov = (bk.provider_name or bk.title or "Прокат авто").strip()
            place_title = f"Прокат авто: {prov}" if not loc else f"{prov} ({loc})"
            search_query = f"{prov} car rental {loc}".strip()
        else:
            hub_query = _derive_transport_hub_query(bk, base_city)
            if not hub_query and bk.lat is None:
                continue
            raw_hub_title = (bk.address or hub_query or bk.title).strip()
            low_hub = raw_hub_title.lower()
            has_hub_word = any(
                w in low_hub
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
            if not has_hub_word and bk.booking_type == "flight":
                place_title = f"Аэропорт {raw_hub_title}"
            elif not has_hub_word and bk.booking_type == "train":
                place_title = f"Вокзал {raw_hub_title}"
            else:
                place_title = raw_hub_title
            search_query = hub_query or place_title

        # Однократное экономное геокодирование через Quota Guard + google_api_cache, если координат еще нет
        if (bk.lat is None or bk.lng is None) and allow_external_geocoding and search_query:
            try:
                found = await search_google_places_text(
                    trip_db=db,
                    text_query=search_query,
                    lat_bias=base_lat,
                    lng_bias=base_lng,
                    radius_m=35_000.0,
                    max_results=1,
                )
            except QuotaExceededError:
                found = []
            except Exception:
                found = []

            if found:
                top = found[0]
                if top.get("lat") is not None and top.get("lng") is not None:
                    bk.lat = float(top["lat"])
                    bk.lng = float(top["lng"])
                if top.get("google_place_id") and not bk.google_place_id:
                    bk.google_place_id = str(top["google_place_id"])
                if top.get("address") and not bk.address:
                    bk.address = str(top["address"])
                if not is_stay and top.get("name"):
                    place_title = str(top["name"]).strip()

        # Ищем существующую точку в places по google_place_id, близости < 100 м или совпадению названия
        matched_place: Optional[Place] = None
        for pl in all_places:
            if bk.google_place_id and pl.google_place_id and pl.google_place_id == bk.google_place_id:
                matched_place = pl
                break
            if bk.lat is not None and bk.lng is not None:
                dist = haversine_meters(pl.lat, pl.lng, float(bk.lat), float(bk.lng))
                if dist < 100.0 and _fuzzy_similarity(pl.name, place_title) >= 0.55:
                    matched_place = pl
                    break
            if _fuzzy_similarity(pl.name, place_title) >= 0.78:
                matched_place = pl
                break

        # Если подтвержденная бронь жилья совпала с точкой из списка Google Maps / KML —
        # копируем её точные координаты с карты в саму бронь (вместо координат центра города)
        # и ОБЯЗАТЕЛЬНО переопределяем категорию на accommodation (удаляя дефолтный sight, но сохраняя user_notes!)
        if matched_place is not None:
            if is_stay:
                is_booking_at_city_center = (
                    base_lat is not None
                    and base_lng is not None
                    and bk.lat is not None
                    and bk.lng is not None
                    and haversine_meters(float(bk.lat), float(bk.lng), base_lat, base_lng) < 25.0
                )
                if bk.lat is None or bk.lng is None or is_booking_at_city_center:
                    bk.lat = float(matched_place.lat)
                    bk.lng = float(matched_place.lng)
                if matched_place.google_place_id and not bk.google_place_id:
                    bk.google_place_id = matched_place.google_place_id
                if bk.address and not matched_place.address:
                    matched_place.address = bk.address

                existing_cats = [
                    r.category
                    for r in db.query(PlaceCategory)
                    .filter(PlaceCategory.place_id == matched_place.id)
                    .all()
                ]
                # Удаляем ошибочно присвоенную при импорте дефолтную категорию sight/shopping/road_pass
                kept_secondary = [
                    c
                    for c in existing_cats
                    if c not in ("sight", "shopping", "road_pass", "accommodation")
                ]
                _, synced_layer = sync_place_categories_in_db(
                    db=db,
                    place_id=matched_place.id,
                    categories=["accommodation", *kept_secondary],
                    primary_category="accommodation",
                )
                if synced_layer:
                    matched_place.layer_category = synced_layer
            else:
                # Для транспортного узла гарантируем наличие категории transport
                existing_cats = [
                    r.category
                    for r in db.query(PlaceCategory)
                    .filter(PlaceCategory.place_id == matched_place.id)
                    .all()
                ]
                if "transport" not in existing_cats:
                    next_cats = ["transport", *[c for c in existing_cats if c != "sight"]]
                    _, synced_layer = sync_place_categories_in_db(
                        db=db,
                        place_id=matched_place.id,
                        categories=next_cats,
                        primary_category="transport",
                    )
                    if synced_layer:
                        matched_place.layer_category = synced_layer
            synced_places.append(matched_place)
            continue

        if bk.lat is None or bk.lng is None:
            if is_stay and base_lat is not None and base_lng is not None:
                bk.lat, bk.lng = base_lat, base_lng
            else:
                continue

        if matched_place is None:
            base_slug = slugify(place_title)
            slug = base_slug
            idx = 2
            while slug in existing_slugs:
                slug = f"{base_slug}_{idx}"
                idx += 1
            existing_slugs.add(slug)

            legacy_layer = map_v2_category_to_legacy_layer(v2_category)
            links = [
                {
                    "title": "Открыть в Google Maps",
                    "url": f"https://www.google.com/maps/search/?api=1&query={bk.lat},{bk.lng}",
                }
            ]
            matched_place = Place(
                slug=slug,
                google_place_id=bk.google_place_id,
                name=place_title,
                address=bk.address,
                lat=float(bk.lat),
                lng=float(bk.lng),
                day_number=0,
                sort_order=len(all_places) + 1,
                layer_category=legacy_layer,
                is_optional=True,
                is_active_in_route=False,
                status="planned",
                visit_status="unvisited",
                planned_duration_min=0 if is_stay else 30,
                source="booking_sync",
                external_links_json=json.dumps(links, ensure_ascii=False),
                created_by="Booking Sync",
                updated_by="Booking Sync",
            )
            db.add(matched_place)
            db.flush()
            sync_place_categories_in_db(
                db=db,
                place_id=matched_place.id,
                categories=[v2_category],
                primary_category=v2_category,
            )
            all_places.append(matched_place)

        synced_places.append(matched_place)

    db.commit()
    return synced_places
