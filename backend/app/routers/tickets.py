"""Модульный роутер хранилища билетов (`Ticket Vault`: CRUD, загрузка и офлайн-раздача PDF/QR, связка с расходами).

Эндпоинты:
- `GET /api/trips/{trip_slug}/tickets` — список всех билетов поездки (опционально по `place_id`).
- `POST /api/trips/{trip_slug}/tickets` — создание билета с автосинхронизацией `Expense` (`sync_to_expenses=True`)
  и обновлением `day_stops.fixed_time_slot`.
- `PATCH /api/trips/{trip_slug}/tickets/{ticket_id}` — обновление параметров билета, слота времени, QR и цены.
- `DELETE /api/trips/{trip_slug}/tickets/{ticket_id}` — удаление билета и локального файла.
- `POST /api/trips/{trip_slug}/tickets/{ticket_id}/file` — загрузка файла `PDF`, `PNG`, `JPG`, `WEBP` (до 15 МБ).
- `GET /api/trips/{trip_slug}/tickets/{ticket_id}/file` — отдача файла с заголовками кэширования для PWA Offline Mode.
"""

from typing import Any, Optional
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from app.config import get_trip_dir
from app.database import get_db, get_global_db, log_audit
from app.models import Place, Ticket
from app.schemas_v2 import TicketCreateRequest, TicketResponse, TicketUpdateRequest
from app.services.qr_ticket_service import (
    resolve_ticket_file_path,
    sync_ticket_fixed_time_slot,
    sync_ticket_with_expense,
    validate_and_store_ticket_file,
)

router = APIRouter(prefix="/api/trips/{trip_slug}/tickets", tags=["Ticket Vault"])


@router.get("", response_model=list[TicketResponse])
def list_tickets(
    trip_slug: str,
    place_id: Optional[int] = Query(None, description="Фильтр по точке маршрута"),
    db: Session = Depends(get_db),
) -> list[TicketResponse]:
    """Возвращает список всех билетов поездки (или конкретного `place_id`)."""
    _ = trip_slug
    query = db.query(Ticket)
    if place_id is not None:
        query = query.filter(Ticket.place_id == place_id)
    rows = query.order_by(Ticket.slot_date.asc(), Ticket.slot_time.asc(), Ticket.id.asc()).all()
    return [TicketResponse.model_validate(r) for r in rows]


@router.post("", response_model=TicketResponse)
def create_ticket(
    trip_slug: str,
    payload: TicketCreateRequest,
    db: Session = Depends(get_db),
    global_db: Session = Depends(get_global_db),
) -> TicketResponse:
    """Создает запись билета в `Ticket Vault`, синхронизирует `expenses` и `day_stops.fixed_time_slot`."""
    place = db.query(Place).filter(Place.id == payload.place_id).first()
    if not place:
        raise HTTPException(status_code=404, detail="Точка маршрута для билета не найдена")

    ticket = Ticket(
        place_id=payload.place_id,
        status=payload.status,
        slot_date=payload.slot_date,
        slot_time=payload.slot_time,
        cost_amount=payload.cost_amount,
        cost_currency=(payload.cost_currency or "EUR").upper(),
        expense_id=payload.expense_id,
        booking_url=payload.booking_url,
        file_path=payload.file_path,
        qr_payload=payload.qr_payload,
        notes=payload.notes,
    )
    db.add(ticket)
    db.flush()

    if payload.sync_to_expenses and payload.cost_amount and payload.cost_amount > 0:
        sync_ticket_with_expense(
            db=db,
            global_db=global_db,
            trip_slug=trip_slug,
            ticket=ticket,
            place=place,
            payment_date_val=payload.payment_date,
            paid_by_user_id=payload.paid_by_user_id,
        )

    sync_ticket_fixed_time_slot(db, ticket)
    db.commit()
    db.refresh(ticket)
    log_audit(db, "Марина", "ticket_create", f"Добавлен билет для «{place.name}» ({ticket.status})")
    return TicketResponse.model_validate(ticket)


@router.patch("/{ticket_id}", response_model=TicketResponse)
def update_ticket(
    trip_slug: str,
    ticket_id: int,
    payload: TicketUpdateRequest,
    db: Session = Depends(get_db),
    global_db: Session = Depends(get_global_db),
) -> TicketResponse:
    """Обновляет статус, время слота, стоимость или QR-код билета с автосинхронизацией расхода и `fixed_time_slot`."""
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Билет не найден")

    place = db.query(Place).filter(Place.id == ticket.place_id).first()
    if not place:
        raise HTTPException(status_code=404, detail="Связанная точка маршрута не найдена")

    data = payload.model_dump(exclude_unset=True)
    sync_exp_flag = data.pop("sync_to_expenses", None)
    payment_date_val = data.pop("payment_date", None)
    paid_by_uid = data.pop("paid_by_user_id", None)

    for key, val in data.items():
        if key == "cost_currency" and val:
            val = str(val).upper()
        setattr(ticket, key, val)

    db.flush()

    should_sync_exp = (
        bool(sync_exp_flag)
        if sync_exp_flag is not None
        else (ticket.expense_id is not None)
    )
    if should_sync_exp and ticket.cost_amount and ticket.cost_amount > 0:
        sync_ticket_with_expense(
            db=db,
            global_db=global_db,
            trip_slug=trip_slug,
            ticket=ticket,
            place=place,
            payment_date_val=payment_date_val,
            paid_by_user_id=paid_by_uid,
        )

    sync_ticket_fixed_time_slot(db, ticket)
    db.commit()
    db.refresh(ticket)
    return TicketResponse.model_validate(ticket)


@router.delete("/{ticket_id}")
def delete_ticket(
    trip_slug: str,
    ticket_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Удаляет запись билета и прикрепленный локальный файл из `tickets/`."""
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Билет не найден")

    if ticket.file_path:
        trip_dir = get_trip_dir(trip_slug, create_if_missing=False)
        target = (trip_dir / ticket.file_path).resolve()
        tickets_root = (trip_dir / "tickets").resolve()
        if tickets_root in target.parents and target.exists():
            target.unlink(missing_ok=True)

    db.delete(ticket)
    db.commit()
    return {"status": "deleted", "id": ticket_id}


@router.post("/{ticket_id}/file", response_model=TicketResponse)
async def upload_ticket_file(
    trip_slug: str,
    ticket_id: int,
    file: UploadFile = File(...),
    qr_payload: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> TicketResponse:
    """Загружает файл ваучера или QR-кода (`PDF`, `PNG`, `JPG`, `WEBP`) в `data/trips/{trip_slug}/tickets/`."""
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Билет не найден")

    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    raw_bytes = await file.read()
    rel_path, _mime = validate_and_store_ticket_file(
        trip_dir=trip_dir,
        ticket_id=ticket.id,
        original_filename=file.filename,
        content_type=file.content_type,
        file_bytes=raw_bytes,
    )
    ticket.file_path = rel_path
    if qr_payload is not None and qr_payload.strip():
        ticket.qr_payload = qr_payload.strip()
    if ticket.status == "need_to_buy":
        ticket.status = "purchased"
        sync_ticket_fixed_time_slot(db, ticket)

    db.commit()
    db.refresh(ticket)
    return TicketResponse.model_validate(ticket)


@router.get("/{ticket_id}/file")
def download_ticket_file(
    trip_slug: str,
    ticket_id: int,
    db: Session = Depends(get_db),
) -> FileResponse:
    """Раздает файл билета со строгими заголовками кэширования для офлайн-просмотра в PWA Service Worker."""
    ticket = db.query(Ticket).filter(Ticket.id == ticket_id).first()
    if not ticket:
        raise HTTPException(status_code=404, detail="Билет не найден")

    trip_dir = get_trip_dir(trip_slug, create_if_missing=False)
    full_path, media_type = resolve_ticket_file_path(trip_dir, ticket.file_path)

    headers = {
        "Cache-Control": "private, max-age=31536000, immutable",
        "X-TripPilot-Offline-Cache": "ticket-vault",
        "Content-Disposition": f'inline; filename="{full_path.name}"',
    }
    return FileResponse(path=full_path, media_type=media_type, headers=headers)
