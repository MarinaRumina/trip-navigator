"""Сервис обработки входных билетов из Gmail: скачивание вложений в `Ticket Vault`, сопоставление с `places` и автовставка в слот дня."""

import base64
from datetime import date
from email.utils import parsedate_to_datetime
import json
from pathlib import Path
import re
from typing import Any, Optional
import httpx
from sqlalchemy.orm import Session

from app.models import DayStop, Place, Ticket, TripDay, TripSettings
from app.services.booking_dedup_and_places import _fuzzy_similarity
from app.services.google_maps_service import search_google_places_text
from app.services.kml_importer import haversine_meters, slugify
from app.services.place_layers import (
    map_v2_category_to_legacy_layer,
    sync_place_categories_in_db,
)
from app.services.qr_ticket_service import (
    ALLOWED_TICKET_EXTENSIONS,
    sync_ticket_with_expense,
    validate_and_store_ticket_file,
)
from app.services.quota_guard import QuotaExceededError
from app.services.routing import parse_hhmm_to_minutes

GMAIL_MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"


def collect_gmail_attachment_descriptors(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """Рекурсивно находит в MIME-дереве письма Gmail все вложения билетов (`PDF`, `PNG`, `JPG`, `WEBP`)."""
    attachments: list[dict[str, Any]] = []

    def _walk(part: dict[str, Any]) -> None:
        filename = str(part.get("filename") or "").strip()
        mime = str(part.get("mimeType") or "").strip().lower()
        body = part.get("body") or {}
        att_id = body.get("attachmentId")
        inline_data = body.get("data")

        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        is_ticket_media = ext in ALLOWED_TICKET_EXTENSIONS or any(
            m in mime for m in ("application/pdf", "image/png", "image/jpeg", "image/webp")
        )
        if is_ticket_media and (att_id or inline_data):
            attachments.append(
                {
                    "filename": filename or f"ticket.{ext or 'pdf'}",
                    "mime_type": mime,
                    "attachment_id": str(att_id) if att_id else None,
                    "inline_data": str(inline_data) if inline_data else None,
                }
            )
        for sub in part.get("parts") or []:
            if isinstance(sub, dict):
                _walk(sub)

    _walk(payload)
    # Ставим PDF-файлы первыми по приоритету перед встроенными картинками логотипов
    attachments.sort(key=lambda a: (0 if a["filename"].lower().endswith(".pdf") else 1))
    return attachments


async def download_gmail_attachment_bytes(
    access_token: str,
    message_id: str,
    descriptor: dict[str, Any],
) -> Optional[bytes]:
    """Скачивает и декодирует байты вложения письма Gmail (из `inline_data` или эндпоинта `attachments/{id}`)."""
    b64_data = descriptor.get("inline_data")
    if not b64_data and descriptor.get("attachment_id"):
        att_id = descriptor["attachment_id"]
        url = f"{GMAIL_MESSAGES_URL}/{message_id}/attachments/{att_id}"
        headers = {"Authorization": f"Bearer {access_token}"}
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code < 400:
                    b64_data = (resp.json() or {}).get("data")
        except Exception:
            b64_data = None

    if not b64_data or not isinstance(b64_data, str):
        return None
    padding = "=" * ((4 - len(b64_data) % 4) % 4)
    try:
        return base64.urlsafe_b64decode(b64_data + padding)
    except Exception:
        return None


def parse_email_payment_date(date_header: Optional[str]) -> date:
    """Извлекает дату покупки билета (`payment_date`) из заголовка `Date` письма Gmail."""
    if date_header and date_header.strip():
        try:
            return parsedate_to_datetime(date_header.strip()).date()
        except Exception:
            pass
    return date.today()


def _extract_slot_date_and_time(
    parsed: dict[str, Any],
) -> tuple[Optional[str], Optional[str]]:
    """Извлекает дату визита `YYYY-MM-DD` и точный слот входа `HH:MM` из ответа ИИ-парсера."""
    raw_dt = str(parsed.get("slot_date") or parsed.get("start_datetime") or "").strip()
    slot_date: Optional[str] = None
    if len(raw_dt) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}", raw_dt[:10]):
        slot_date = raw_dt[:10]

    slot_time = str(parsed.get("slot_time") or "").strip()[:5]
    if not re.match(r"^\d{2}:\d{2}$", slot_time) and "T" in raw_dt:
        cand_time = raw_dt.split("T", 1)[1][:5]
        if re.match(r"^\d{2}:\d{2}$", cand_time) and cand_time not in ("00:00", "23:59"):
            slot_time = cand_time

    if not re.match(r"^\d{2}:\d{2}$", slot_time):
        slot_time = None
    return slot_date, slot_time


async def match_or_create_place_for_ticket(
    db: Session,
    parsed: dict[str, Any],
    allow_external_places_api: bool = True,
) -> Place:
    """Находит существующий объект в `places` (по `google_place_id`, координатам или `name`/`local_name`) либо создает его."""
    settings = db.query(TripSettings).first()
    base_lat = float(settings.base_lat) if settings and settings.base_lat is not None else 41.9028
    base_lng = float(settings.base_lng) if settings and settings.base_lng is not None else 12.4964
    base_city = settings.base_city_name if settings else None

    venue_name = str(
        parsed.get("place_name") or parsed.get("venue_name") or parsed.get("title") or "Входной билет"
    ).strip()
    local_alt_name = str(parsed.get("local_name") or "").strip()
    gpid = str(parsed.get("google_place_id") or "").strip() or None
    cand_lat: Optional[float] = None
    cand_lng: Optional[float] = None
    if parsed.get("lat") is not None and parsed.get("lng") is not None:
        try:
            cand_lat = float(parsed["lat"])
            cand_lng = float(parsed["lng"])
        except (TypeError, ValueError):
            cand_lat, cand_lng = None, None

    all_db_places = db.query(Place).all()
    all_places = [p for p in all_db_places if not getattr(p, "is_deleted", False)]

    # 1. Прямой поиск среди уже добавленных мест поездки (по google_place_id, близости или name/local_name)
    best_place: Optional[Place] = None
    best_score = 0.0
    for pl in all_places:
        if gpid and pl.google_place_id and pl.google_place_id == gpid:
            return pl
        if cand_lat is not None and cand_lng is not None:
            if haversine_meters(pl.lat, pl.lng, cand_lat, cand_lng) <= 90.0:
                return pl

        candidates_names = [
            pl.name,
            getattr(pl, "local_name", None),
            getattr(pl, "address", None),
        ]
        target_names = [venue_name, local_alt_name, str(parsed.get("address") or "").strip()]
        for target_n in target_names:
            if not target_n or len(target_n) < 4:
                continue
            for existing_n in candidates_names:
                if not existing_n:
                    continue
                sim = _fuzzy_similarity(existing_n, target_n)
                if sim > best_score:
                    best_score = sim
                    best_place = pl

    if best_place is not None and best_score >= 0.72:
        return best_place

    # 2. Если в БД не нашли по тексту — пробуем один раз подтянуть координаты и google_place_id из кэша / Places API,
    #    и проверяем повторно по google_place_id и координатам (это склеивает русское и локальное название одного музея!)
    addr_val = str(parsed.get("address") or "").strip() or None
    if allow_external_places_api and (cand_lat is None or cand_lng is None):
        query_str = f"{venue_name} {addr_val or base_city or ''}".strip()
        try:
            results = await search_google_places_text(
                trip_db=db,
                text_query=query_str,
                lat_bias=base_lat,
                lng_bias=base_lng,
                radius_m=30_000.0,
                max_results=1,
            )
        except QuotaExceededError:
            results = []
        except Exception:
            results = []

        if results:
            top = results[0]
            if top.get("google_place_id"):
                gpid = str(top["google_place_id"])
            if top.get("lat") is not None and top.get("lng") is not None:
                cand_lat = float(top["lat"])
                cand_lng = float(top["lng"])
            addr_val = addr_val or top.get("address")

            for pl in all_places:
                if gpid and pl.google_place_id and pl.google_place_id == gpid:
                    return pl
                if cand_lat is not None and cand_lng is not None:
                    if haversine_meters(pl.lat, pl.lng, cand_lat, cand_lng) <= 90.0:
                        return pl

    final_lat = cand_lat if cand_lat is not None else base_lat
    final_lng = cand_lng if cand_lng is not None else base_lng

    existing_slugs = {p.slug for p in all_db_places}
    base_slug = slugify(venue_name)
    slug = base_slug
    idx = 2
    while slug in existing_slugs:
        slug = f"{base_slug}_{idx}"
        idx += 1

    links = [
        {
            "title": "Открыть в Google Maps",
            "url": f"https://www.google.com/maps/search/?api=1&query={final_lat},{final_lng}",
        }
    ]
    new_place = Place(
        slug=slug,
        google_place_id=gpid,
        name=venue_name,
        local_name=local_alt_name or None,
        address=addr_val,
        lat=final_lat,
        lng=final_lng,
        day_number=0,
        sort_order=len(all_places) + 1,
        layer_category=map_v2_category_to_legacy_layer("sight"),
        is_optional=True,
        is_active_in_route=False,
        status="planned",
        visit_status="unvisited",
        planned_duration_min=None,
        source="ticket_sync",
        external_links_json=json.dumps(links, ensure_ascii=False),
        created_by="Gmail Ticket Sync",
        updated_by="Gmail Ticket Sync",
    )
    db.add(new_place)
    db.flush()
    sync_place_categories_in_db(
        db=db,
        place_id=new_place.id,
        categories=["sight"],
        primary_category="sight",
    )
    return new_place


def insert_or_update_ticket_stop_in_trip_day(
    db: Session,
    place: Place,
    slot_date: Optional[str],
    slot_time: Optional[str],
) -> Optional[DayStop]:
    """Находит `TripDay` с `trip_date == slot_date` и хронологически вставляет (или обновляет) остановку на `fixed_time_slot`."""
    if not slot_date:
        return None
    trip_day = db.query(TripDay).filter(TripDay.trip_date == slot_date.strip()).first()
    if not trip_day:
        return None

    from app.services.day_hotel_anchors import (
        compute_default_insert_index_before_end_anchor,
        ensure_day_accommodation_anchor_stops,
    )

    day_stops = ensure_day_accommodation_anchor_stops(
        db, trip_day, reset_suppression=False
    )
    # Если это место уже стоит в плане этого дня (без другого конфликтующего слота) — привязываем слот к нему
    existing_same_place = next(
        (
            st
            for st in day_stops
            if st.place_id == place.id
            and st.stop_role not in ("anchor_start", "anchor_end")
            and (not st.fixed_time_slot or st.fixed_time_slot == slot_time)
        ),
        None,
    )
    if existing_same_place is not None:
        if slot_time:
            existing_same_place.fixed_time_slot = slot_time
        db.flush()
        return existing_same_place

    # Вычисляем хронологическую позицию среди существующих точек с fixed_time_slot (всегда ПЕРЕД вечерним отелем anchor_end!)
    insert_idx = compute_default_insert_index_before_end_anchor(day_stops)
    if slot_time:
        target_min = parse_hhmm_to_minutes(slot_time)
        for pos, st in enumerate(day_stops):
            if st.stop_role == "anchor_end":
                insert_idx = pos
                break
            if st.fixed_time_slot and ":" in st.fixed_time_slot:
                if parse_hhmm_to_minutes(st.fixed_time_slot) > target_min:
                    insert_idx = pos
                    break

    for st in day_stops:
        if st.order_index >= insert_idx:
            st.order_index += 1

    created_stop = DayStop(
        day_id=trip_day.id,
        place_id=place.id,
        order_index=insert_idx,
        stop_role="visit",
        planned_duration_min=None,
        fixed_time_slot=slot_time,
    )
    db.add(created_stop)
    db.flush()
    return created_stop


async def ingest_event_ticket_into_vault_and_day(
    db: Session,
    global_db: Session,
    trip_slug: str,
    trip_dir: Path,
    parsed: dict[str, Any],
    payment_date_val: date,
    attachment_file: Optional[tuple[str, str, bytes]] = None,
    paid_by_user_id: Optional[int] = None,
) -> Ticket:
    """Создает/обновляет купленный билет в `Ticket Vault`, сохраняет PDF/QR вложение, синхронизирует расход и вставляет в день."""
    place = await match_or_create_place_for_ticket(db, parsed)
    slot_date, slot_time = _extract_slot_date_and_time(parsed)

    cost_val: Optional[float] = None
    if parsed.get("price_amount") is not None:
        try:
            cost_val = round(float(parsed["price_amount"]), 2)
        except (TypeError, ValueError):
            cost_val = None
    curr_val = str(parsed.get("price_currency") or "EUR").strip().upper()
    code_note = str(parsed.get("confirmation_code") or "").strip()
    raw_ticket_codes = parsed.get("ticket_codes")
    ticket_codes_list = (
        [str(c).strip() for c in raw_ticket_codes if str(c).strip()]
        if isinstance(raw_ticket_codes, list)
        else []
    )
    qty_val: Optional[int] = None
    if parsed.get("quantity") is not None:
        try:
            q_num = int(parsed["quantity"])
            if q_num > 1:
                qty_val = q_num
        except (TypeError, ValueError):
            qty_val = None

    entry_rules = str(parsed.get("entry_rules") or "").strip()
    notes_raw = str(parsed.get("notes") or "").strip()
    note_parts: list[str] = []
    if code_note:
        note_parts.append(f"Заказ: {code_note}")
    if qty_val:
        note_parts.append(f"Билетов: {qty_val}")
    if ticket_codes_list:
        note_parts.append(f"Коды: {', '.join(ticket_codes_list)}")
    if entry_rules:
        note_parts.append(entry_rules)
    if notes_raw and notes_raw not in entry_rules:
        note_parts.append(notes_raw)
    full_notes = " • ".join(note_parts) or None
    qr_val = ", ".join(ticket_codes_list) if ticket_codes_list else (code_note or None)

    # Сохраняем важные правила входа с билета в ai_practical_tips объекта (не трогая user_notes!)
    if entry_rules:
        existing_tips = (getattr(place, "ai_practical_tips", None) or "").strip()
        if entry_rules.lower() not in existing_tips.lower():
            bullet = f"- Правило билета: {entry_rules}"
            place.ai_practical_tips = f"{bullet}\n{existing_tips}".strip() if existing_tips else bullet

    # Если в заказе было также извлечено явное поле payment_date с самого PDF — оно точнее даты пересылки
    raw_pay_dt = str(parsed.get("payment_date") or "").strip()
    if len(raw_pay_dt) >= 10 and re.match(r"^\d{4}-\d{2}-\d{2}$", raw_pay_dt[:10]):
        try:
            payment_date_val = date.fromisoformat(raw_pay_dt[:10])
        except ValueError:
            pass

    # Дедупликация билета в Ticket Vault по (place_id, slot_date, slot_time)
    existing_ticket = (
        db.query(Ticket)
        .filter(
            Ticket.place_id == place.id,
            Ticket.slot_date == slot_date,
            Ticket.slot_time == slot_time,
        )
        .first()
    )
    if existing_ticket is not None:
        ticket = existing_ticket
        ticket.status = "purchased"
        if cost_val and (not ticket.cost_amount or cost_val > ticket.cost_amount):
            ticket.cost_amount = cost_val
            ticket.cost_currency = curr_val
        if qr_val and not ticket.qr_payload:
            ticket.qr_payload = qr_val
        if full_notes:
            ticket.notes = full_notes
    else:
        ticket = Ticket(
            place_id=place.id,
            status="purchased",
            slot_date=slot_date,
            slot_time=slot_time,
            cost_amount=cost_val,
            cost_currency=curr_val,
            qr_payload=qr_val,
            notes=full_notes,
        )
        db.add(ticket)
        db.flush()

    if attachment_file is not None and not ticket.file_path:
        fname, mime_type, raw_bytes = attachment_file
        try:
            rel_path, _ = validate_and_store_ticket_file(
                trip_dir=trip_dir,
                ticket_id=ticket.id,
                original_filename=fname,
                content_type=mime_type,
                file_bytes=raw_bytes,
            )
            ticket.file_path = rel_path
        except Exception:
            pass

    if ticket.cost_amount and ticket.cost_amount > 0:
        sync_ticket_with_expense(
            db=db,
            global_db=global_db,
            trip_slug=trip_slug,
            ticket=ticket,
            place=place,
            payment_date_val=payment_date_val,
            paid_by_user_id=paid_by_user_id,
        )

    insert_or_update_ticket_stop_in_trip_day(
        db=db,
        place=place,
        slot_date=slot_date,
        slot_time=slot_time,
    )
    db.flush()
    return ticket
