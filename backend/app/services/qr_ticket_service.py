"""Сервис хранилища билетов (`Ticket Vault`): валидация файлов, связка с расходами и синхронизация `fixed_time_slot`.

Обеспечивает:
1. Проверку расширения, размера (`<= 15 МБ`) и сигнатур байтов (`PDF`, `PNG`, `JPG`/`JPEG`, `WEBP`)
   загружаемых файлов билетов и сохранение в `data/trips/{trip_slug}/tickets/`.
2. Автоматическое создание или обновление связанного расхода в `expenses` (`ticket.expense_id`)
   с прозрачной конвертацией через `convert_to_base_currency` и сохранением `payment_date`.
3. Автоматическую простановку `day_stops.fixed_time_slot = ticket.slot_time` для купленных билетов
   (`status == 'purchased'`) с указанными `slot_date` и `slot_time`.
"""

from datetime import date
import json
from pathlib import Path
import time
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import DEFAULT_FX_RATES, sanitize_trip_slug
from app.models import (
    DayStop,
    Expense,
    ExpenseCategory,
    Place,
    Ticket,
    TripDay,
    TripMember,
    TripSettings,
)
from app.routers.expenses import convert_to_base_currency

MAX_TICKET_FILE_BYTES = 15 * 1024 * 1024  # 15 МБ
ALLOWED_TICKET_EXTENSIONS: dict[str, str] = {
    "pdf": "application/pdf",
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "gif": "image/gif",
}


def validate_and_store_ticket_file(
    trip_dir: Path,
    ticket_id: int,
    original_filename: str | None,
    content_type: str | None,
    file_bytes: bytes,
) -> tuple[str, str]:
    """Валидирует размер, расширение и сигнатуру файла билета и сохраняет его в `tickets/`.

    Args:
        trip_dir (Path): Путь к директории поездки `data/trips/{trip_slug}`.
        ticket_id (int): Идентификатор билета `Ticket.id`.
        original_filename (str | None): Имя загруженного файла.
        content_type (str | None): MIME-тип из HTTP-заголовка загрузки.
        file_bytes (bytes): Содержимое файла.

    Returns:
        tuple[str, str]: `(relative_file_path, media_type)` (например, `("tickets/ticket_1_1700.pdf", "application/pdf")`).

    Raises:
        HTTPException: Статусы 400 (пустой файл / недопустимый формат) или 413 (превышен лимит 15 МБ).
    """
    if not file_bytes:
        raise HTTPException(status_code=400, detail="Файл билета пуст")
    if len(file_bytes) > MAX_TICKET_FILE_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Размер файла билета превышает максимально допустимые 15 МБ",
        )

    raw_name = (original_filename or "").strip().lower()
    ext = raw_name.rsplit(".", 1)[-1] if "." in raw_name else ""

    # Проверка magic-bytes файла для защиты от подмены расширения
    detected_ext: str | None = None
    if file_bytes.startswith(b"%PDF"):
        detected_ext = "pdf"
    elif file_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        detected_ext = "png"
    elif file_bytes.startswith(b"\xff\xd8\xff"):
        detected_ext = "jpg"
    elif len(file_bytes) >= 12 and file_bytes[:4] == b"RIFF" and file_bytes[8:12] == b"WEBP":
        detected_ext = "webp"
    elif file_bytes.startswith((b"GIF87a", b"GIF89a")):
        detected_ext = "gif"

    final_ext = detected_ext or (ext if ext in ALLOWED_TICKET_EXTENSIONS else "")
    if not final_ext and content_type:
        ct_low = content_type.lower()
        for cand_ext, mime in ALLOWED_TICKET_EXTENSIONS.items():
            if mime in ct_low:
                final_ext = cand_ext
                break

    if final_ext not in ALLOWED_TICKET_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Поддерживаются только файлы билетов форматов PDF, PNG, JPG, WEBP и GIF",
        )
    # Если передано недопустимое расширение И magic-bytes тоже не подтвердили валидный формат — отклоняем,
    # а также отклоняем несовпадение явно запрещенного текстового/исполняемого файла без валидной сигнатуры
    if ext and ext not in ALLOWED_TICKET_EXTENSIONS and detected_ext is None:
        raise HTTPException(
            status_code=400,
            detail=f"Недопустимое расширение файла билета: .{ext}",
        )

    tickets_dir = trip_dir / "tickets"
    tickets_dir.mkdir(parents=True, exist_ok=True)
    safe_name = f"ticket_{ticket_id}_{int(time.time() * 1000)}.{final_ext}"
    target_path = (tickets_dir / safe_name).resolve()
    if tickets_dir.resolve() not in target_path.parents:
        raise HTTPException(status_code=400, detail="Некорректный путь сохранения билета")

    target_path.write_bytes(file_bytes)
    return f"tickets/{safe_name}", ALLOWED_TICKET_EXTENSIONS[final_ext]


def resolve_ticket_file_path(trip_dir: Path, stored_rel_path: str | None) -> tuple[Path, str]:
    """Безопасно проверяет и возвращает абсолютный путь к файлу билета и его MIME-тип."""
    if not stored_rel_path:
        raise HTTPException(status_code=404, detail="К этому билету еще не прикреплен файл")

    tickets_root = (trip_dir / "tickets").resolve()
    candidate = (trip_dir / stored_rel_path).resolve()
    if tickets_root not in candidate.parents or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Файл билета не найден в хранилище")

    ext = candidate.suffix.lstrip(".").lower()
    mime = ALLOWED_TICKET_EXTENSIONS.get(ext, "application/octet-stream")
    return candidate, mime


def sync_ticket_fixed_time_slot(db: Session, ticket: Ticket) -> int:
    """Синхронизирует `day_stops.fixed_time_slot = ticket.slot_time` для купленных билетов на конкретную дату и время.

    Returns:
        int: Количество обновленных остановок `DayStop`.
    """
    if ticket.status != "purchased" or not ticket.slot_date or not ticket.slot_time:
        return 0

    day_row = (
        db.query(TripDay)
        .filter(TripDay.trip_date == ticket.slot_date.strip())
        .first()
    )
    if not day_row:
        return 0

    stops = (
        db.query(DayStop)
        .filter(
            DayStop.day_id == day_row.id,
            DayStop.place_id == ticket.place_id,
        )
        .all()
    )
    for st in stops:
        st.fixed_time_slot = ticket.slot_time.strip()
    if stops:
        db.flush()
    return len(stops)


def sync_ticket_with_expense(
    db: Session,
    global_db: Session,
    trip_slug: str,
    ticket: Ticket,
    place: Place,
    payment_date_val: date | None = None,
    paid_by_user_id: int | None = None,
    created_by: str = "Марина",
) -> Expense | None:
    """Создает или обновляет запись расхода `Expense` (`ticket.expense_id`) при `cost_amount > 0`."""
    if ticket.cost_amount is None or float(ticket.cost_amount) <= 0:
        return None

    settings = db.query(TripSettings).first()
    try:
        rates = (
            json.loads(settings.fx_rates_json)
            if settings and settings.fx_rates_json
            else DEFAULT_FX_RATES
        )
    except Exception:
        rates = dict(DEFAULT_FX_RATES)
    base_curr = settings.base_currency if settings else "EUR"

    amount_base, rate_used = convert_to_base_currency(
        amount_original=float(ticket.cost_amount),
        currency_original=ticket.cost_currency or base_curr,
        fx_rates=rates,
        base_currency=base_curr,
    )

    # Определяем номер дня по slot_date -> TripDay.day_number, иначе place.day_number или 1
    resolved_day = place.day_number if place.day_number and place.day_number > 0 else 1
    if ticket.slot_date:
        t_day = db.query(TripDay).filter(TripDay.trip_date == ticket.slot_date).first()
        if t_day:
            resolved_day = t_day.day_number

    eff_payment_date = payment_date_val or date.today()
    exp_title = f"Билеты: {place.name}"

    if not db.query(ExpenseCategory).filter(ExpenseCategory.name == "Билеты").first():
        db.add(ExpenseCategory(name="Билеты"))
        db.flush()

    safe_slug = sanitize_trip_slug(trip_slug)
    member_ids = sorted(
        r[0]
        for r in global_db.query(TripMember.user_id)
        .filter(TripMember.trip_slug == safe_slug)
        .all()
    )
    resolved_payer = paid_by_user_id if paid_by_user_id in member_ids else (member_ids[0] if member_ids else None)

    existing_exp: Expense | None = None
    if ticket.expense_id is not None:
        existing_exp = db.query(Expense).filter(Expense.id == ticket.expense_id).first()

    if existing_exp is not None:
        existing_exp.place_id = place.id
        existing_exp.day_number = resolved_day
        existing_exp.title = exp_title
        existing_exp.amount_original = round(float(ticket.cost_amount), 2)
        existing_exp.currency_original = (ticket.cost_currency or "EUR").upper()
        existing_exp.amount_base = amount_base
        existing_exp.exchange_rate_used = rate_used
        existing_exp.payment_date = eff_payment_date
        if paid_by_user_id is not None and paid_by_user_id in member_ids:
            existing_exp.paid_by_user_id = paid_by_user_id
        db.flush()
        return existing_exp

    new_exp = Expense(
        place_id=place.id,
        day_number=resolved_day,
        title=exp_title,
        category="Билеты",
        amount_original=round(float(ticket.cost_amount), 2),
        currency_original=(ticket.cost_currency or "EUR").upper(),
        amount_base=amount_base,
        exchange_rate_used=rate_used,
        paid_by_user_id=resolved_payer,
        split_members_json=json.dumps(member_ids),
        payment_date=eff_payment_date,
        created_by=created_by,
    )
    db.add(new_exp)
    db.flush()
    ticket.expense_id = new_exp.id
    return new_exp
