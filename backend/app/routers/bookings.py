"""Модульный роутер управления подтвержденными бронями (`bookings`: отели, рейсы, поезда, паромы).

Эндпоинты:
- `GET /api/trips/{trip_slug}/bookings` — список всех броней, привязка к дням и текущие конфликты черновиков.
- `POST /api/trips/{trip_slug}/bookings` — ручное создание брони + авто-расстановка `start_booking_id`/`end_booking_id`.
- `PATCH /api/trips/{trip_slug}/bookings/{booking_id}` — частичное обновление брони (вкл. смену статуса `draft -> cancelled`).
- `DELETE /api/trips/{trip_slug}/bookings/{booking_id}` — удаление брони и пересчет привязки к дням.
- `POST /api/trips/{trip_slug}/bookings/sync-google` — автоимпорт из Google Calendar и Gmail по зашифрованному
  `google_refresh_token_enc` с жесткой дедупликацией `(source, source_message_id)` до вызова Gemini.
- `POST /api/trips/{trip_slug}/bookings/import-document` — парсинг пересланного текста письма или PDF-ваучера.
"""

from datetime import date, timedelta
import hashlib
import json
import time
from typing import Any, Optional
from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    File,
    Form,
    Header,
    HTTPException,
    UploadFile,
)
from sqlalchemy.orm import Session

from app.config import get_trip_dir
from app.database import get_db, get_global_db, log_audit
from app.models import Booking, DayStop, Expense, Place, Ticket, TripDay, TripSettings, utc_now
from app.routers.auth import resolve_current_user
from app.services.auth_session import SESSION_COOKIE_NAME
from app.schemas_v2 import (
    BookingCreateRequest,
    BookingImportResolveRequest,
    BookingResponse,
)
from app.services.booking_dedup_and_places import (
    are_bookings_semantically_same,
    deduplicate_existing_bookings_in_db,
    describe_booking_differences,
    find_canonical_place_match,
    find_import_match_candidates,
    merge_booking_fields_into_existing,
    sync_confirmed_bookings_to_places,
)
from app.services.booking_sync_service import (
    extract_text_from_pdf_bytes,
    fetch_calendar_candidate_items,
    fetch_gmail_candidate_items,
    is_booking_already_imported,
    parse_booking_via_ai,
    reconcile_accommodation_anchors_and_conflicts,
    refresh_google_access_token,
)
from app.services.gmail_ticket_importer import ingest_event_ticket_into_vault_and_day
from app.services.oauth_crypto import decrypt_refresh_token
from app.services.qr_ticket_service import (
    sync_ticket_fixed_time_slot,
    sync_ticket_with_expense,
)
from app.services.schedule_source_readers import _detect_image_mime
from app.services.timeline_engine import recalculate_city_day_timeline

router = APIRouter(prefix="/api/trips/{trip_slug}/bookings", tags=["Bookings"])

VALID_BOOKING_TYPES = {"accommodation", "flight", "train", "ferry", "car_rental", "event_ticket", "other"}
VALID_BOOKING_STATUSES = {"confirmed", "draft", "cancelled"}


def _save_parsed_booking(
    db: Session,
    parsed: dict[str, Any],
    source: str,
    source_message_id: str | None = None,
    attachment_path: str | None = None,
) -> Booking:
    """Создает ORM-запись `Booking` из валидированного словаря ИИ-парсера."""
    b_type = str(parsed.get("booking_type") or "other").strip().lower()
    if b_type not in VALID_BOOKING_TYPES:
        b_type = "other"
    b_status = str(parsed.get("status") or "confirmed").strip().lower()
    if b_status not in VALID_BOOKING_STATUSES:
        b_status = "confirmed"

    price_val: float | None = None
    if parsed.get("price_amount") is not None:
        try:
            price_val = round(float(parsed["price_amount"]), 2)
        except (TypeError, ValueError):
            price_val = None

    lat_val: float | None = None
    lng_val: float | None = None
    if parsed.get("lat") is not None and parsed.get("lng") is not None:
        try:
            lat_val = float(parsed["lat"])
            lng_val = float(parsed["lng"])
        except (TypeError, ValueError):
            lat_val, lng_val = None, None

    dropoff_lat_val: float | None = None
    dropoff_lng_val: float | None = None
    if parsed.get("dropoff_lat") is not None and parsed.get("dropoff_lng") is not None:
        try:
            dropoff_lat_val = float(parsed["dropoff_lat"])
            dropoff_lng_val = float(parsed["dropoff_lng"])
        except (TypeError, ValueError):
            dropoff_lat_val, dropoff_lng_val = None, None

    record = Booking(
        booking_type=b_type,
        status=b_status,
        source=source,
        source_message_id=source_message_id,
        title=str(parsed["title"]).strip(),
        confirmation_code=str(parsed.get("confirmation_code") or "").strip() or None,
        provider_name=str(parsed.get("provider_name") or "").strip() or None,
        address=str(parsed.get("address") or parsed.get("pickup_location") or "").strip() or None,
        lat=lat_val,
        lng=lng_val,
        google_place_id=str(parsed.get("google_place_id") or "").strip() or None,
        terminal=str(parsed.get("terminal") or "").strip() or None,
        origin_city=str(parsed.get("origin_city") or "").strip() or None,
        origin_code=str(parsed.get("origin_code") or "").strip().upper()[:12] or None,
        destination_city=str(parsed.get("destination_city") or "").strip() or None,
        destination_code=str(parsed.get("destination_code") or "").strip().upper()[:12] or None,
        pickup_location=str(parsed.get("pickup_location") or "").strip() or None,
        dropoff_location=str(parsed.get("dropoff_location") or "").strip() or None,
        dropoff_lat=dropoff_lat_val,
        dropoff_lng=dropoff_lng_val,
        start_datetime=str(parsed["start_datetime"]).strip(),
        end_datetime=str(parsed.get("end_datetime") or "").strip() or None,
        checkin_time=str(parsed.get("checkin_time") or "").strip() or None,
        checkout_time=str(parsed.get("checkout_time") or "").strip() or None,
        quantity=int(parsed["quantity"]) if parsed.get("quantity") is not None else None,
        price_amount=price_val,
        price_currency=str(parsed.get("price_currency") or "EUR").strip().upper(),
        attachment_path=attachment_path,
        external_url=str(parsed.get("external_url") or "").strip() or None,
        raw_extracted_json=json.dumps(parsed, ensure_ascii=False),
        notes=str(parsed.get("notes") or "").strip() or None,
    )
    db.add(record)
    db.flush()
    return record


def _upsert_or_merge_parsed_booking(
    db: Session,
    parsed: dict[str, Any],
    source: str,
    source_message_id: str | None = None,
    attachment_path: str | None = None,
) -> tuple[Booking, bool]:
    """Сохраняет новую бронь или семантически склеивает её с уже существующей записью из Gmail/Calendar."""
    existing_rows = (
        db.query(Booking)
        .filter(Booking.status != "cancelled")
        .order_by(Booking.id.asc())
        .all()
    )
    enriched_payload = dict(parsed)
    enriched_payload.setdefault("source", source)
    if attachment_path and not enriched_payload.get("attachment_path"):
        enriched_payload["attachment_path"] = attachment_path

    matched = next(
        (row for row in existing_rows if are_bookings_semantically_same(row, enriched_payload)),
        None,
    )
    if matched is not None:
        merge_booking_fields_into_existing(matched, enriched_payload)
        db.flush()
        return matched, True

    created = _save_parsed_booking(
        db=db,
        parsed=parsed,
        source=source,
        source_message_id=source_message_id,
        attachment_path=attachment_path,
    )
    return created, False


def _extend_trip_dates_for_booking(db: Session, booking: Booking) -> bool:
    """Автоматически расширяет `TripSettings.start_date..end_date` и `trip_days`, если бронь выходит за текущие даты."""
    settings = db.query(TripSettings).first()
    if not settings or not settings.start_date or not settings.end_date:
        return False
    try:
        trip_start = date.fromisoformat(settings.start_date[:10])
        trip_end = date.fromisoformat(settings.end_date[:10])
    except ValueError:
        return False

    cand_dates: list[date] = []
    for raw_dt in (booking.start_datetime, booking.end_datetime):
        if raw_dt and len(raw_dt) >= 10:
            try:
                cand_dates.append(date.fromisoformat(raw_dt[:10]))
            except ValueError:
                pass
    if not cand_dates:
        return False

    new_start = min([trip_start, *cand_dates])
    new_end = max([trip_end, *cand_dates])
    if not ((new_start < trip_start or new_end > trip_end) and (new_end - new_start).days <= 60):
        return False

    settings.start_date = new_start.isoformat()
    settings.end_date = new_end.isoformat()
    existing_days = db.query(TripDay).all()
    days_by_date = {d.trip_date: d for d in existing_days}
    total_span = (new_end - new_start).days + 1
    default_stime = "09:00" if settings.trip_mode == "roadtrip" else None
    for offset in range(total_span):
        cur_d = (new_start + timedelta(days=offset)).isoformat()
        if cur_d not in days_by_date:
            new_td = TripDay(
                day_number=offset + 1,
                trip_date=cur_d,
                title=f"День {offset + 1}",
                day_start_time=default_stime,
                schedule_warnings_json="[]",
            )
            db.add(new_td)
            days_by_date[cur_d] = new_td
    db.flush()
    for idx_d, cur_d in enumerate(sorted(days_by_date.keys()), start=1):
        days_by_date[cur_d].day_number = idx_d
        if days_by_date[cur_d].title and days_by_date[cur_d].title.startswith("День "):
            days_by_date[cur_d].title = f"День {idx_d}"
    return True


def _day_anchors_snapshot(db: Session) -> list[dict[str, Any]]:
    """Возвращает текущую карту привязки `start_booking_id` / `end_booking_id` по дням поездки."""
    days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    return [
        {
            "day_number": d.day_number,
            "trip_date": d.trip_date,
            "start_booking_id": d.start_booking_id,
            "end_booking_id": d.end_booking_id,
        }
        for d in days
    ]


@router.get("")
def list_bookings(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Возвращает все брони поездки, привязку якорных отелей/рейсов к дням и активные конфликты черновиков."""
    _ = trip_slug
    conflicts = reconcile_accommodation_anchors_and_conflicts(db)
    items = db.query(Booking).order_by(Booking.start_datetime.asc(), Booking.id.asc()).all()
    return {
        "items": [BookingResponse.model_validate(b) for b in items],
        "day_anchors": _day_anchors_snapshot(db),
        "conflicts": conflicts,
    }


@router.post("/deduplicate")
async def deduplicate_trip_bookings_endpoint(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Принудительно склеивает накопленные дубли броней и синхронизирует жилье/узлы со справочником мест карты."""
    _ = trip_slug
    merged_count = deduplicate_existing_bookings_in_db(db)
    await sync_confirmed_bookings_to_places(db)
    conflicts = reconcile_accommodation_anchors_and_conflicts(db)
    items = db.query(Booking).order_by(Booking.start_datetime.asc(), Booking.id.asc()).all()
    return {
        "status": "ok",
        "merged_duplicates_count": merged_count,
        "items": [BookingResponse.model_validate(b) for b in items],
        "day_anchors": _day_anchors_snapshot(db),
        "conflicts": conflicts,
    }


@router.post("")
async def create_booking_manual(
    trip_slug: str,
    payload: BookingCreateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Создает бронь вручную (с семантической дедупликацией), синхронизирует точки на карте и проверяет конфликты."""
    if payload.source_message_id and is_booking_already_imported(
        db, payload.source, payload.source_message_id
    ):
        existing = (
            db.query(Booking)
            .filter(
                Booking.source == payload.source,
                Booking.source_message_id == payload.source_message_id,
            )
            .first()
        )
        conflicts = reconcile_accommodation_anchors_and_conflicts(db)
        return {
            "booking": BookingResponse.model_validate(existing),
            "deduplicated": True,
            "day_anchors": _day_anchors_snapshot(db),
            "conflicts": conflicts,
        }

    booking, was_merged = _upsert_or_merge_parsed_booking(
        db=db,
        parsed=payload.model_dump(),
        source=payload.source,
        source_message_id=payload.source_message_id,
        attachment_path=payload.attachment_path,
    )
    db.commit()
    db.refresh(booking)

    await sync_confirmed_bookings_to_places(db, allow_external_geocoding=False)
    conflicts = reconcile_accommodation_anchors_and_conflicts(db)
    log_audit(db, "Марина", "booking_create", f"Добавлена бронь «{booking.title}» ({booking.booking_type})")
    return {
        "booking": BookingResponse.model_validate(booking),
        "deduplicated": was_merged,
        "day_anchors": _day_anchors_snapshot(db),
        "conflicts": conflicts,
    }


@router.patch("/{booking_id}")
async def update_booking(
    trip_slug: str,
    booking_id: int,
    payload: dict[str, Any],
    db: Session = Depends(get_db),
    global_db: Session = Depends(get_global_db),
) -> dict[str, Any]:
    """Полностью или частично обновляет поля брони, синхронизирует якоря, слоты билетов и расходы."""
    booking = db.query(Booking).filter(Booking.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Бронь не найдена")

    normalized_payload = dict(payload or {})
    if "provider" in normalized_payload and "provider_name" not in normalized_payload:
        normalized_payload["provider_name"] = normalized_payload.pop("provider")
    if "currency" in normalized_payload and "price_currency" not in normalized_payload:
        normalized_payload["price_currency"] = normalized_payload.pop("currency")

    editable_fields = {
        "booking_type",
        "status",
        "title",
        "confirmation_code",
        "provider_name",
        "origin_city",
        "origin_code",
        "destination_city",
        "destination_code",
        "terminal",
        "pickup_location",
        "dropoff_location",
        "address",
        "lat",
        "lng",
        "google_place_id",
        "start_datetime",
        "end_datetime",
        "checkin_time",
        "checkout_time",
        "quantity",
        "price_amount",
        "price_currency",
        "external_url",
        "notes",
    }
    prev_start = booking.start_datetime
    prev_end = booking.end_datetime

    for key, val in normalized_payload.items():
        if key not in editable_fields:
            continue
        if key in ("origin_code", "destination_code", "price_currency") and isinstance(val, str):
            val = val.strip().upper() or None
        elif key == "quantity" and val is not None:
            try:
                val = max(1, int(val))
            except (TypeError, ValueError):
                continue
        elif key == "price_amount" and val is not None:
            try:
                val = round(float(val), 2)
            except (TypeError, ValueError):
                continue
        setattr(booking, key, val)

    # Синхронизация времени check-in / check-out с ISO-метками start_datetime / end_datetime
    if booking.checkin_time and booking.start_datetime:
        start_d = booking.start_datetime[:10]
        if "T" not in booking.start_datetime or "checkin_time" in normalized_payload:
            booking.start_datetime = f"{start_d}T{booking.checkin_time[:5]}"
    elif booking.start_datetime and "T" in booking.start_datetime and booking.start_datetime[11:16] != "00:00":
        if booking.booking_type == "accommodation" and not booking.checkin_time:
            booking.checkin_time = booking.start_datetime[11:16]

    if booking.checkout_time and booking.end_datetime:
        end_d = booking.end_datetime[:10]
        if "T" not in booking.end_datetime or "checkout_time" in normalized_payload:
            booking.end_datetime = f"{end_d}T{booking.checkout_time[:5]}"
    elif booking.end_datetime and "T" in booking.end_datetime and booking.end_datetime[11:16] != "00:00":
        if booking.booking_type == "accommodation" and not booking.checkout_time:
            booking.checkout_time = booking.end_datetime[11:16]

    db.commit()
    db.refresh(booking)

    await sync_confirmed_bookings_to_places(db, allow_external_geocoding=False)
    conflicts = reconcile_accommodation_anchors_and_conflicts(db)

    # Синхронизация связанного входного билета в Ticket Vault, слота DayStop и расхода Expense
    if booking.booking_type == "event_ticket":
        matched_place = (
            db.query(Place)
            .filter(Place.is_deleted.is_(False), Place.name == booking.title)
            .first()
        )
        if matched_place is not None:
            ticket = (
                db.query(Ticket)
                .filter(Ticket.place_id == matched_place.id)
                .order_by(Ticket.id.desc())
                .first()
            )
            if ticket is not None:
                slot_d = booking.start_datetime[:10] if booking.start_datetime else None
                slot_t = (
                    booking.start_datetime[11:16]
                    if booking.start_datetime and "T" in booking.start_datetime and booking.start_datetime[11:16] != "00:00"
                    else ticket.slot_time
                )
                if slot_d:
                    ticket.slot_date = slot_d
                if slot_t:
                    ticket.slot_time = slot_t
                if "price_amount" in normalized_payload:
                    ticket.cost_amount = booking.price_amount
                if "price_currency" in normalized_payload and booking.price_currency:
                    ticket.cost_currency = booking.price_currency
                if "notes" in normalized_payload:
                    ticket.notes = booking.notes
                sync_ticket_fixed_time_slot(db, ticket)
                if ticket.cost_amount and float(ticket.cost_amount) > 0:
                    exp = sync_ticket_with_expense(
                        db=db,
                        global_db=global_db,
                        trip_slug=trip_slug,
                        ticket=ticket,
                        place=matched_place,
                    )
                    if exp is not None:
                        ticket.expense_id = exp.id
                db.commit()

    # Если изменились даты или время — пересчитываем затронутые дни
    affected_dates = {
        d[:10]
        for d in (prev_start, prev_end, booking.start_datetime, booking.end_datetime)
        if d and len(d) >= 10
    }
    if affected_dates:
        for td in db.query(TripDay).filter(TripDay.trip_date.in_(sorted(affected_dates))).all():
            await recalculate_city_day_timeline(db, td, allow_external_routes_api=False)
        db.commit()

    return {
        "booking": BookingResponse.model_validate(booking),
        "day_anchors": _day_anchors_snapshot(db),
        "conflicts": conflicts,
    }


@router.delete("/{booking_id}")
async def delete_booking(
    trip_slug: str,
    booking_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Удаляет бронь, очищает связанные якорные остановки и пересчитывает дни поездки."""
    _ = trip_slug
    booking = db.query(Booking).filter(Booking.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Бронь не найдена")

    affected_day_ids = {
        int(st.day_id)
        for st in db.query(DayStop).filter(DayStop.booking_id == booking_id).all()
    }
    db.query(DayStop).filter(DayStop.booking_id == booking_id).delete(synchronize_session=False)
    for td in db.query(TripDay).all():
        if td.start_booking_id == booking_id:
            td.start_booking_id = None
            affected_day_ids.add(int(td.id))
        if td.end_booking_id == booking_id:
            td.end_booking_id = None
            affected_day_ids.add(int(td.id))

    db.delete(booking)
    db.commit()
    conflicts = reconcile_accommodation_anchors_and_conflicts(db)
    for td in db.query(TripDay).filter(TripDay.id.in_(sorted(affected_day_ids))).all():
        await recalculate_city_day_timeline(db, td, allow_external_routes_api=False)
    db.commit()
    return {"status": "deleted", "id": booking_id, "day_anchors": _day_anchors_snapshot(db), "conflicts": conflicts}


@router.post("/sync-google")
async def sync_bookings_from_google(
    trip_slug: str,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_db),
    global_db: Session = Depends(get_global_db),
) -> dict[str, Any]:
    """Автоимпорт подтвержденных броней и билетов из Google Calendar и Gmail по сохраненному `google_refresh_token_enc`."""
    user = resolve_current_user(
        global_db,
        x_user_id=x_user_id,
        x_user_email=x_user_email,
        authorization=authorization,
        session_cookie=session_cookie,
    )
    if not user or not getattr(user, "google_refresh_token_enc", None):
        raise HTTPException(
            status_code=400,
            detail="У пользователя не подключен Google Refresh Token для чтения Gmail и Calendar",
        )

    try:
        plain_refresh = decrypt_refresh_token(user.google_refresh_token_enc)
        access_token = await refresh_google_access_token(plain_refresh)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Ошибка авторизации Google Sync: {exc}") from exc

    settings = db.query(TripSettings).first()
    start_date_str = settings.start_date if settings else "2027-01-01"
    end_date_str = settings.end_date if settings else "2027-12-31"
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)

    # Автоочистка любых ранее накопленных дублей в существующей базе поездки перед новой синхронизацией
    merged_existing = deduplicate_existing_bookings_in_db(db)

    cal_items = await fetch_calendar_candidate_items(access_token, start_date_str, end_date_str)
    gmail_items = await fetch_gmail_candidate_items(access_token, db, end_date_str)

    created_bookings: list[Booking] = []
    imported_tickets_count = 0
    skipped_duplicates = merged_existing

    for item in cal_items + gmail_items:
        src = item["source"]
        msg_id = item["source_message_id"]
        # Жесткая дедупликация ДО вызова Gemini LLM!
        if is_booking_already_imported(db, src, msg_id):
            skipped_duplicates += 1
            continue

        item_pdf_bytes = item.get("pdf_bytes") if isinstance(item.get("pdf_bytes"), (bytes, bytearray)) else None
        try:
            parsed = await parse_booking_via_ai(
                item["raw_text"],
                trip_dir,
                start_date_str=start_date_str,
                end_date_str=end_date_str,
                pdf_bytes=item_pdf_bytes,
            )
        except TypeError:
            parsed = await parse_booking_via_ai(item["raw_text"], trip_dir)
        if not parsed:
            continue

        b_type_val = str(parsed.get("booking_type") or "other").strip().lower()
        # Если событие пришло из Google Calendar как цельнодневное жилье (all-day) и LLM оставил exclusive дату выезда,
        # принудительно корректируем дату выезда по уже скорректированному gcal_adjusted_end_date!
        if (
            src == "gcal"
            and b_type_val == "accommodation"
            and item.get("is_gcal_all_day")
            and item.get("gcal_adjusted_end_date")
        ):
            adj_end = str(item["gcal_adjusted_end_date"]).strip()[:10]
            gcal_start = str(item.get("gcal_start_date") or "").strip()[:10]
            cur_end = str(parsed.get("end_datetime") or "").strip()
            if not cur_end or cur_end[:10] > adj_end:
                if not gcal_start or adj_end > gcal_start:
                    parsed["end_datetime"] = f"{adj_end}T00:00"

        booking_rec, was_merged = _upsert_or_merge_parsed_booking(
            db=db,
            parsed=parsed,
            source=src,
            source_message_id=msg_id,
        )
        if was_merged:
            skipped_duplicates += 1
        else:
            created_bookings.append(booking_rec)

        # Если найден входной билет (музей/галерея/тур/шоу) — автоматически помещаем в Ticket Vault и нужный день/слот
        if b_type_val == "event_ticket" or parsed.get("slot_time"):
            payment_dt = item.get("payment_date") if isinstance(item.get("payment_date"), date) else date.today()
            att_tuple = item.get("attachment_file")
            await ingest_event_ticket_into_vault_and_day(
                db=db,
                global_db=global_db,
                trip_slug=trip_slug,
                trip_dir=trip_dir,
                parsed=parsed,
                payment_date_val=payment_dt,
                attachment_file=att_tuple,
                paid_by_user_id=user.id,
            )
            imported_tickets_count += 1

    if settings:
        settings.last_booking_sync_at = utc_now()
    db.commit()
    for bk in created_bookings:
        db.refresh(bk)

    await sync_confirmed_bookings_to_places(db)
    conflicts = reconcile_accommodation_anchors_and_conflicts(db)
    return {
        "status": "ok",
        "imported_count": len(created_bookings),
        "imported_tickets_count": imported_tickets_count,
        "skipped_duplicates": skipped_duplicates,
        "imported": [BookingResponse.model_validate(b) for b in created_bookings],
        "day_anchors": _day_anchors_snapshot(db),
        "conflicts": conflicts,
    }


@router.post("/import-document")
async def import_booking_from_text_or_pdf(
    trip_slug: str,
    raw_text: Optional[str] = Form(None),
    source: str = Form("telegram"),
    file: Optional[UploadFile] = File(None),
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_db),
    global_db: Session = Depends(get_global_db),
) -> dict[str, Any]:
    """Импортирует бронь или многостраничный PDF-билет (с автосохранением в `Ticket Vault`, `expenses` и слот `day_stops`)."""
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    extracted_parts: list[str] = []
    saved_rel_path: str | None = None
    uploaded_pdf_bytes: bytes | None = None
    inline_media: tuple[str, bytes] | None = None
    attachment_tuple: tuple[str, str, bytes] | None = None
    hasher = hashlib.sha256()

    if raw_text and raw_text.strip():
        extracted_parts.append(raw_text.strip())
        hasher.update(raw_text.strip().encode("utf-8"))

    if file is not None:
        file_bytes = await file.read()
        if not file_bytes:
            raise HTTPException(status_code=400, detail="Загруженный файл ваучера пуст")
        if len(file_bytes) > 15 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Размер файла превышает 15 МБ")
        hasher.update(file_bytes)

        orig_fname = file.filename or "voucher.pdf"
        fname = orig_fname.lower()
        ext = fname.rsplit(".", 1)[-1] if "." in fname else "pdf"
        detected_img_mime = _detect_image_mime(file_bytes, ext, file.content_type)
        is_pdf = ext == "pdf" or file_bytes.startswith(b"%PDF")

        if is_pdf:
            ext = "pdf"
        elif detected_img_mime is not None:
            ext = detected_img_mime.split("/", 1)[1].replace("jpeg", "jpg")
        elif ext not in ("txt", "eml", "html"):
            ext = "pdf"

        safe_filename = f"booking_{int(time.time() * 1000)}.{ext}"
        tickets_dir = trip_dir / "tickets"
        tickets_dir.mkdir(parents=True, exist_ok=True)
        target_path = tickets_dir / safe_filename
        target_path.write_bytes(file_bytes)
        saved_rel_path = f"tickets/{safe_filename}"

        mime_val = (
            "application/pdf"
            if is_pdf
            else (detected_img_mime or file.content_type or "text/plain")
        )
        attachment_tuple = (orig_fname, mime_val, file_bytes)

        if is_pdf:
            uploaded_pdf_bytes = file_bytes
            inline_media = ("application/pdf", file_bytes)
            pdf_text = extract_text_from_pdf_bytes(file_bytes)
            if pdf_text:
                extracted_parts.append(pdf_text)
        elif detected_img_mime is not None:
            inline_media = (detected_img_mime, file_bytes)
        elif ext in ("txt", "eml", "html"):
            extracted_parts.append(file_bytes.decode("utf-8", errors="ignore")[:10000])

    combined_text = "\n\n".join(p for p in extracted_parts if p).strip()
    if not combined_text and inline_media is None:
        raise HTTPException(
            status_code=400,
            detail="Не передан текст, PDF-документ или изображение/скриншот бронирования",
        )

    doc_hash_id = f"doc:{hasher.hexdigest()[:24]}"
    norm_source = (source or "manual").strip().lower()
    if is_booking_already_imported(db, norm_source, doc_hash_id):
        existing = (
            db.query(Booking)
            .filter(Booking.source == norm_source, Booking.source_message_id == doc_hash_id)
            .first()
        )
        conflicts = reconcile_accommodation_anchors_and_conflicts(db)
        return {
            "booking": BookingResponse.model_validate(existing),
            "deduplicated": True,
            "ticket_ingested": False,
            "day_anchors": _day_anchors_snapshot(db),
            "conflicts": conflicts,
        }

    try:
        parsed = await parse_booking_via_ai(
            combined_text,
            trip_dir,
            pdf_bytes=uploaded_pdf_bytes,
            inline_document=inline_media,
        )
    except TypeError:
        parsed = await parse_booking_via_ai(combined_text, trip_dir)

    if not parsed:
        raise HTTPException(
            status_code=422,
            detail=(
                "Не удалось распознать подтвержденную бронь, рейс или входной билет в документе/скриншоте. "
                "Убедитесь, что на изображении четко видны название/номер рейса, дата и время, "
                "или добавьте пару слов пояснения в текстовое поле."
            ),
        )

    # Интерактивное разрешение совпадений: если найдены существующие кандидаты с отличиями
    # (например, перенос времени билета 10:00 -> 17:00 или новый рейс взамен старого),
    # возвращаем resolution_required=True для явного выбора пользователем.
    match_candidates = find_import_match_candidates(db, parsed)
    if match_candidates:
        all_diffs: list[str] = []
        for cand in match_candidates:
            for d_line in describe_booking_differences(cand, parsed):
                if d_line not in all_diffs:
                    all_diffs.append(d_line)
        if all_diffs:
            return {
                "resolution_required": True,
                "deduplicated": False,
                "dates_extended": False,
                "ticket_ingested": False,
                "proposed_booking": {
                    **parsed,
                    "source": norm_source,
                    "source_message_id": doc_hash_id,
                    "attachment_path": saved_rel_path,
                },
                "existing_candidates": [
                    BookingResponse.model_validate(c) for c in match_candidates
                ],
                "changed_fields_summary": all_diffs,
                "day_anchors": _day_anchors_snapshot(db),
                "conflicts": [],
            }

    booking, was_merged = _upsert_or_merge_parsed_booking(
        db=db,
        parsed=parsed,
        source=norm_source,
        source_message_id=doc_hash_id,
        attachment_path=saved_rel_path,
    )

    dates_extended = _extend_trip_dates_for_booking(db, booking)

    b_type_val = str(parsed.get("booking_type") or "other").strip().lower()
    ticket_id_out: Optional[int] = None
    if b_type_val == "event_ticket" or parsed.get("slot_time"):
        current_user = resolve_current_user(
            global_db,
            x_user_id=x_user_id,
            x_user_email=x_user_email,
            authorization=authorization,
            session_cookie=session_cookie,
        )
        ticket_obj = await ingest_event_ticket_into_vault_and_day(
            db=db,
            global_db=global_db,
            trip_slug=trip_slug,
            trip_dir=trip_dir,
            parsed=parsed,
            payment_date_val=date.today(),
            attachment_file=attachment_tuple,
            paid_by_user_id=current_user.id if current_user else None,
        )
        ticket_id_out = ticket_obj.id

    db.commit()
    db.refresh(booking)
    await sync_confirmed_bookings_to_places(db)
    conflicts = reconcile_accommodation_anchors_and_conflicts(db)
    return {
        "resolution_required": False,
        "booking": BookingResponse.model_validate(booking),
        "deduplicated": was_merged,
        "dates_extended": dates_extended,
        "ticket_ingested": ticket_id_out is not None,
        "ticket_id": ticket_id_out,
        "day_anchors": _day_anchors_snapshot(db),
        "conflicts": conflicts,
    }


@router.post("/resolve-import")
async def resolve_booking_import_conflicts(
    trip_slug: str,
    payload: BookingImportResolveRequest,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_db),
    global_db: Session = Depends(get_global_db),
) -> dict[str, Any]:
    """Применяет выбор пользователя при совпадении броней/билетов (заменить, оставить выбранные или оставить все)."""
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    proposed = dict(payload.proposed_booking or {})
    affected_dates: set[str] = set()

    # 0. Переводим в статус cancelled записи, которые пользователь оставил в истории («Отметить как отмененный»)
    cancel_ids = [int(i) for i in payload.cancel_existing_ids if int(i) not in set(payload.keep_existing_ids)]
    for cid in cancel_ids:
        c_bk = db.query(Booking).filter(Booking.id == cid).first()
        if not c_bk:
            continue
        if c_bk.start_datetime and len(c_bk.start_datetime) >= 10:
            affected_dates.add(c_bk.start_datetime[:10])
        c_bk.status = "cancelled"
        db.query(DayStop).filter(DayStop.booking_id == cid).delete(synchronize_session=False)
        for td in db.query(TripDay).all():
            if td.start_booking_id == cid:
                td.start_booking_id = None
            if td.end_booking_id == cid:
                td.end_booking_id = None

    # 1. Удаляем старые записи, с которых сняты галочки (или при выборе «Заменить старую запись новой»)
    remove_ids = [
        int(i)
        for i in payload.remove_existing_ids
        if int(i) not in set(payload.keep_existing_ids) and int(i) not in set(cancel_ids)
    ]
    for old_id in remove_ids:
        old_bk = db.query(Booking).filter(Booking.id == old_id).first()
        if not old_bk:
            continue
        if old_bk.start_datetime and len(old_bk.start_datetime) >= 10:
            affected_dates.add(old_bk.start_datetime[:10])
        if old_bk.end_datetime and len(old_bk.end_datetime) >= 10:
            affected_dates.add(old_bk.end_datetime[:10])

        db.query(DayStop).filter(DayStop.booking_id == old_id).delete(synchronize_session=False)
        for td in db.query(TripDay).all():
            if td.start_booking_id == old_id:
                td.start_booking_id = None
            if td.end_booking_id == old_id:
                td.end_booking_id = None

        # Если заменяем старый билет на новый, очищаем устаревший слот и билет у канонического места (чтобы новый слот встал чисто)
        if old_bk.booking_type == "event_ticket" and payload.include_new:
            old_place = find_canonical_place_match(
                db=db,
                name=old_bk.title,
                lat=old_bk.lat,
                lng=old_bk.lng,
                google_place_id=old_bk.google_place_id,
            )
            if old_place is not None:
                old_date = (old_bk.start_datetime or "")[:10]
                old_day = db.query(TripDay).filter(TripDay.trip_date == old_date).first()
                if old_day is not None:
                    db.query(DayStop).filter(
                        DayStop.day_id == old_day.id,
                        DayStop.place_id == old_place.id,
                    ).delete(synchronize_session=False)
                old_tickets = (
                    db.query(Ticket)
                    .filter(Ticket.place_id == old_place.id, Ticket.slot_date == old_date)
                    .all()
                )
                for old_tk in old_tickets:
                    if old_tk.expense_id is not None:
                        db.query(Expense).filter(Expense.id == old_tk.expense_id).delete(
                            synchronize_session=False
                        )
                    db.delete(old_tk)

        db.delete(old_bk)

    db.flush()

    created_booking: Booking | None = None
    dates_extended = False
    ticket_id_out: Optional[int] = None

    # 2. Сохраняем новую запись (если include_new == True)
    if payload.include_new:
        norm_source = str(proposed.get("source") or "manual").strip().lower()
        doc_hash_id = proposed.get("source_message_id")
        att_rel_path = proposed.get("attachment_path")
        created_booking = _save_parsed_booking(
            db=db,
            parsed=proposed,
            source=norm_source,
            source_message_id=str(doc_hash_id) if doc_hash_id else None,
            attachment_path=str(att_rel_path) if att_rel_path else None,
        )
        dates_extended = _extend_trip_dates_for_booking(db, created_booking)
        if created_booking.start_datetime and len(created_booking.start_datetime) >= 10:
            affected_dates.add(created_booking.start_datetime[:10])

        b_type_val = str(created_booking.booking_type or "other").strip().lower()
        if b_type_val == "event_ticket" or proposed.get("slot_time"):
            current_user = resolve_current_user(
                global_db,
                x_user_id=x_user_id,
                x_user_email=x_user_email,
                authorization=authorization,
                session_cookie=session_cookie,
            )
            att_tuple: tuple[str, str, bytes] | None = None
            if att_rel_path:
                cand_path = (trip_dir / str(att_rel_path)).resolve()
                if cand_path.is_file():
                    ext = cand_path.suffix.lstrip(".").lower()
                    mime = "application/pdf" if ext == "pdf" else f"image/{'jpeg' if ext == 'jpg' else ext}"
                    att_tuple = (cand_path.name, mime, cand_path.read_bytes())

            # Если сохраняем оба варианта в один день (keep_existing_ids не пуст),
            # передаем обновленный ticket и явно синхронизируем слот/расход
            ticket_obj = await ingest_event_ticket_into_vault_and_day(
                db=db,
                global_db=global_db,
                trip_slug=trip_slug,
                trip_dir=trip_dir,
                parsed=proposed,
                payment_date_val=date.today(),
                attachment_file=att_tuple,
                paid_by_user_id=current_user.id if current_user else None,
            )
            ticket_id_out = ticket_obj.id

    db.commit()
    if created_booking is not None:
        db.refresh(created_booking)

    await sync_confirmed_bookings_to_places(db, allow_external_geocoding=False)
    conflicts = reconcile_accommodation_anchors_and_conflicts(db)
    if affected_dates:
        for td in db.query(TripDay).filter(TripDay.trip_date.in_(sorted(affected_dates))).all():
            await recalculate_city_day_timeline(db, td, allow_external_routes_api=False)
        db.commit()

    all_items = db.query(Booking).order_by(Booking.start_datetime.asc(), Booking.id.asc()).all()
    return {
        "status": "resolved",
        "booking": BookingResponse.model_validate(created_booking) if created_booking else None,
        "items": [BookingResponse.model_validate(b) for b in all_items],
        "dates_extended": dates_extended,
        "ticket_ingested": ticket_id_out is not None,
        "ticket_id": ticket_id_out,
        "day_anchors": _day_anchors_snapshot(db),
        "conflicts": conflicts,
    }
