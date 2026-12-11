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

from datetime import date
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
from app.models import Booking, TripDay, TripSettings, utc_now
from app.routers.auth import resolve_current_user
from app.services.auth_session import SESSION_COOKIE_NAME
from app.schemas_v2 import BookingCreateRequest, BookingResponse
from app.services.booking_dedup_and_places import (
    are_bookings_semantically_same,
    deduplicate_existing_bookings_in_db,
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
        pickup_location=str(parsed.get("pickup_location") or "").strip() or None,
        dropoff_location=str(parsed.get("dropoff_location") or "").strip() or None,
        dropoff_lat=dropoff_lat_val,
        dropoff_lng=dropoff_lng_val,
        start_datetime=str(parsed["start_datetime"]).strip(),
        end_datetime=str(parsed.get("end_datetime") or "").strip() or None,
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
def update_booking(
    trip_slug: str,
    booking_id: int,
    payload: dict[str, Any],
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Частично обновляет поля брони (например, меняет статус черновика `draft -> cancelled` при разрешении конфликта)."""
    _ = trip_slug
    booking = db.query(Booking).filter(Booking.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Бронь не найдена")

    editable_fields = {
        "booking_type", "status", "title", "confirmation_code", "provider_name",
        "address", "lat", "lng", "google_place_id", "start_datetime", "end_datetime",
        "price_amount", "price_currency", "external_url", "notes",
    }
    for key, val in payload.items():
        if key in editable_fields:
            setattr(booking, key, val)

    db.commit()
    db.refresh(booking)
    conflicts = reconcile_accommodation_anchors_and_conflicts(db)
    return {
        "booking": BookingResponse.model_validate(booking),
        "day_anchors": _day_anchors_snapshot(db),
        "conflicts": conflicts,
    }


@router.delete("/{booking_id}")
def delete_booking(
    trip_slug: str,
    booking_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Удаляет бронь и пересчитывает якорные отели/рейсы дней поездки."""
    _ = trip_slug
    booking = db.query(Booking).filter(Booking.id == booking_id).first()
    if not booking:
        raise HTTPException(status_code=404, detail="Бронь не найдена")
    db.delete(booking)
    db.commit()
    conflicts = reconcile_accommodation_anchors_and_conflicts(db)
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
        if ext not in ("pdf", "txt", "eml", "html", "png", "jpg", "jpeg", "webp"):
            ext = "pdf"
        safe_filename = f"booking_{int(time.time() * 1000)}.{ext}"
        tickets_dir = trip_dir / "tickets"
        tickets_dir.mkdir(parents=True, exist_ok=True)
        target_path = tickets_dir / safe_filename
        target_path.write_bytes(file_bytes)
        saved_rel_path = f"tickets/{safe_filename}"

        is_pdf = ext == "pdf" or file_bytes.startswith(b"%PDF")
        mime_val = file.content_type or ("application/pdf" if is_pdf else f"image/{ext}")
        attachment_tuple = (orig_fname, mime_val, file_bytes)

        if is_pdf:
            uploaded_pdf_bytes = file_bytes
            pdf_text = extract_text_from_pdf_bytes(file_bytes)
            if pdf_text:
                extracted_parts.append(pdf_text)
        elif ext in ("txt", "eml", "html"):
            extracted_parts.append(file_bytes.decode("utf-8", errors="ignore")[:10000])

    combined_text = "\n\n".join(p for p in extracted_parts if p).strip()
    if not combined_text and uploaded_pdf_bytes is None:
        raise HTTPException(
            status_code=400,
            detail="Не передан текст или PDF-документ бронирования",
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
        )
    except TypeError:
        parsed = await parse_booking_via_ai(combined_text, trip_dir)

    if not parsed:
        raise HTTPException(
            status_code=422,
            detail=(
                "Не удалось распознать подтвержденную бронь или входной билет в документе. "
                "Проверьте, что PDF содержит читаемые данные заказа или дату и время визита."
            ),
        )

    booking, was_merged = _upsert_or_merge_parsed_booking(
        db=db,
        parsed=parsed,
        source=norm_source,
        source_message_id=doc_hash_id,
        attachment_path=saved_rel_path,
    )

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
        "booking": BookingResponse.model_validate(booking),
        "deduplicated": was_merged,
        "ticket_ingested": ticket_id_out is not None,
        "ticket_id": ticket_id_out,
        "day_anchors": _day_anchors_snapshot(db),
        "conflicts": conflicts,
    }
