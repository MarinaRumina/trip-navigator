"""Роутер FastAPI для мультивалютного учета расходов (`EUR`, `USD`, `ILS`) и взаиморасчетов между `trip_members`.

Содержит:
- Прозрачную финансовую логику конвертации `convert_to_base_currency` с защитой от деления на ноль.
- Проверку принадлежности `paid_by_user_id` и `split_member_ids` строго к составу участников текущей поездки (`trip_members`).
- Точный алгоритм распределения долей в целых центах (`split_amount_exact_cents`) без потери центов на округлении
  и расчет чистого баланса (`member_balances`) и минимальных взаиморасчетов (`settlements`) в базовой валюте поездки.
- 100% обратную совместимость со строковым полем `created_by` и `display_name_alias` для поездки `slovakia-2026`.
"""

import json
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import DEFAULT_FX_RATES, PRE_SEEDED_EXPENSE_CATEGORIES, sanitize_trip_slug
from app.database import get_db, get_global_db, log_audit
from app.models import Expense, ExpenseCategory, TripMember, TripSettings, UserAccount
from app.schemas import ExpenseCreateRequest, ExpenseResponse

router = APIRouter(prefix="/api/trips/{trip_slug}", tags=["Expenses"])


def convert_to_base_currency(
    amount_original: float,
    currency_original: str,
    fx_rates: dict[str, float] | None = None,
    base_currency: str = "EUR",
) -> tuple[float, float]:
    """Конвертирует сумму расхода из исходной валюты (`EUR`, `USD`, `ILS`) в базовую валюту поездки (`EUR`).

    Финансовая математика:
    - В `fx_rates` хранятся курсы вида `{ "EUR": 1.0, "USD": 1.08, "ILS": 4.0 }`,
      означающие стоимость 1 единицы базовой валюты (EUR) в исходной валюте.
    - Формула пересчета: `amount_base = round(amount_original / rate_per_eur, 2)`.
    - Защита от краевых случаев:
      - Если `amount_original <= 0` или `None`, выбрасывается `ValueError`.
      - Если курс валюты отсутствует, равен `None` или `<= 0` (деление на ноль),
        используется безопасный резервный курс из `DEFAULT_FX_RATES` (или `1.0`).

    Args:
        amount_original (float): Сумма расхода в валюте оплаты.
        currency_original (str): Код валюты оплаты (`EUR`, `USD`, `ILS`).
        fx_rates (dict[str, float] | None): Словарь курсов валют поездки.
        base_currency (str): Базовая валюта поездки (по умолчанию `'EUR'`).

    Returns:
        tuple[float, float]: Кортеж `(amount_base, exchange_rate_used)`.

    Raises:
        ValueError: Если сумма расхода некорректна (`<= 0`).
    """
    if amount_original is None or amount_original <= 0:
        raise ValueError("Сумма расхода должна быть строго больше нуля")

    curr = (currency_original or base_currency).strip().upper()
    base = (base_currency or "EUR").strip().upper()

    if curr == base:
        return round(float(amount_original), 2), 1.0

    rates = fx_rates or DEFAULT_FX_RATES
    raw_rate = rates.get(curr)
    if raw_rate is None or float(raw_rate) <= 0:
        raw_rate = DEFAULT_FX_RATES.get(curr, 1.0)
    safe_rate = float(raw_rate) if float(raw_rate) > 0 else 1.0

    amount_base = round(float(amount_original) / safe_rate, 2)
    return amount_base, round(safe_rate, 4)


def split_amount_exact_cents(amount_base: float, participant_ids: list[int]) -> dict[int, int]:
    """Делит сумму в базовой валюте на целочисленные центы между `participant_ids` без потери копеек.

    Гарантирует инвариант `sum(shares_cents.values()) == round(amount_base * 100)` и защиту от `len == 0`.

    Args:
        amount_base (float): Сумма расхода в базовой валюте поездки (`EUR`).
        participant_ids (list[int]): Уникальные `user_id` дольщиков данного расхода.

    Returns:
        dict[int, int]: Словарь `{user_id: доля_в_центах}`.
    """
    unique_sorted = sorted(set(participant_ids))
    if not unique_sorted or amount_base <= 0:
        return {}
    total_cents = int(round(float(amount_base) * 100))
    count = len(unique_sorted)
    base_share = total_cents // count
    remainder = total_cents % count
    return {
        uid: base_share + (1 if idx < remainder else 0)
        for idx, uid in enumerate(unique_sorted)
    }


def _load_trip_members_directory(
    global_db: Session, trip_slug: str
) -> tuple[dict[int, dict[str, str]], dict[str, int]]:
    """Загружает справочник участников поездки `{user_id: info}` и индекс алиасов `{name_lower: user_id}`."""
    safe_slug = sanitize_trip_slug(trip_slug)
    rows = (
        global_db.query(TripMember, UserAccount)
        .join(UserAccount, UserAccount.id == TripMember.user_id)
        .filter(TripMember.trip_slug == safe_slug)
        .order_by(TripMember.user_id.asc())
        .all()
    )
    members_by_id: dict[int, dict[str, str]] = {}
    alias_to_id: dict[str, int] = {}
    for member, user in rows:
        display_label = member.display_name_alias or user.name
        members_by_id[user.id] = {
            "name": display_label,
            "email": user.email,
            "role": member.role,
        }
        if member.display_name_alias:
            alias_to_id[member.display_name_alias.strip().lower()] = user.id
        if user.name:
            alias_to_id[user.name.strip().lower()] = user.id
    return members_by_id, alias_to_id


def _parse_split_ids(raw_json: str | None) -> list[int]:
    """Безопасно парсит JSON-список `user_id` из колонки `split_members_json`."""
    if not raw_json:
        return []
    try:
        parsed = json.loads(raw_json)
        if isinstance(parsed, list):
            return [int(x) for x in parsed if isinstance(x, (int, str)) and str(x).isdigit()]
    except Exception:
        pass
    return []


def _serialize_expense(exp: Expense) -> ExpenseResponse:
    """Преобразует ORM-запись `Expense` в `ExpenseResponse` с массивом `split_member_ids`."""
    return ExpenseResponse(
        id=exp.id,
        place_id=exp.place_id,
        day_number=exp.day_number,
        title=exp.title,
        category=exp.category,
        amount_original=exp.amount_original,
        currency_original=exp.currency_original,
        amount_base=exp.amount_base,
        exchange_rate_used=exp.exchange_rate_used,
        paid_by_user_id=getattr(exp, "paid_by_user_id", None),
        split_member_ids=_parse_split_ids(getattr(exp, "split_members_json", "[]")),
        payment_date=getattr(exp, "payment_date", None),
        created_by=exp.created_by,
        created_at=exp.created_at,
    )


def compute_member_balances_and_settlements(
    expenses: list[Expense],
    members_by_id: dict[int, dict[str, str]],
    alias_to_id: dict[str, int],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Рассчитывает баланс каждого участника поездки и минимальные переводы для закрытия долгов в базовой валюте.

    Учитываются только расходы, чей плательщик сопоставлен с действующим участником `trip_members`
    (напрямую по `paid_by_user_id` либо через обратную совместимость `created_by -> display_name_alias`).

    Args:
        expenses (list[Expense]): Выборка расходов поездки.
        members_by_id (dict[int, dict[str, str]]): Справочник активных участников поездки.
        alias_to_id (dict[str, int]): Маппинг строковых имен участников на `user_id`.

    Returns:
        tuple[list[dict[str, Any]], list[dict[str, Any]]]: `(member_balances, settlements)`.
    """
    if not members_by_id:
        return [], []

    all_member_ids = sorted(members_by_id.keys())
    paid_cents: dict[int, int] = {uid: 0 for uid in all_member_ids}
    owed_cents: dict[int, int] = {uid: 0 for uid in all_member_ids}

    for exp in expenses:
        payer_id = getattr(exp, "paid_by_user_id", None)
        if payer_id not in members_by_id and exp.created_by:
            payer_id = alias_to_id.get(exp.created_by.strip().lower())
        if payer_id not in members_by_id:
            continue

        raw_split = [
            uid
            for uid in _parse_split_ids(getattr(exp, "split_members_json", "[]"))
            if uid in members_by_id
        ]
        target_participants = raw_split if raw_split else all_member_ids
        shares = split_amount_exact_cents(exp.amount_base, target_participants)
        if not shares:
            continue

        exp_total_cents = sum(shares.values())
        paid_cents[payer_id] += exp_total_cents
        for uid, share_c in shares.items():
            owed_cents[uid] += share_c

    balances: list[dict[str, Any]] = []
    debtors: list[list[int]] = []
    creditors: list[list[int]] = []

    for uid in all_member_ids:
        net_c = paid_cents[uid] - owed_cents[uid]
        balances.append(
            {
                "user_id": uid,
                "name": members_by_id[uid]["name"],
                "paid_base": round(paid_cents[uid] / 100.0, 2),
                "owed_base": round(owed_cents[uid] / 100.0, 2),
                "net_balance_base": round(net_c / 100.0, 2),
            }
        )
        if net_c < 0:
            debtors.append([uid, -net_c])
        elif net_c > 0:
            creditors.append([uid, net_c])

    settlements: list[dict[str, Any]] = []
    d_idx = 0
    c_idx = 0
    while d_idx < len(debtors) and c_idx < len(creditors):
        d_uid, d_amt = debtors[d_idx]
        c_uid, c_amt = creditors[c_idx]
        transfer_c = min(d_amt, c_amt)
        if transfer_c > 0:
            settlements.append(
                {
                    "from_user_id": d_uid,
                    "from_name": members_by_id[d_uid]["name"],
                    "to_user_id": c_uid,
                    "to_name": members_by_id[c_uid]["name"],
                    "amount_base": round(transfer_c / 100.0, 2),
                }
            )
        debtors[d_idx][1] -= transfer_c
        creditors[c_idx][1] -= transfer_c
        if debtors[d_idx][1] == 0:
            d_idx += 1
        if creditors[c_idx][1] == 0:
            c_idx += 1

    return balances, settlements


@router.get("/expense-categories", response_model=list[str])
def list_expense_categories(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> list[str]:
    """Возвращает список всех доступных категорий расходов (предзаполненные + пользовательские)."""
    _ = trip_slug
    cats = [c.name for c in db.query(ExpenseCategory).order_by(ExpenseCategory.id.asc()).all()]
    if not cats:
        return list(PRE_SEEDED_EXPENSE_CATEGORIES)
    return cats


@router.get("/expenses")
def list_expenses_and_summary(
    trip_slug: str,
    place_id: int | None = None,
    day_number: int | None = None,
    db: Session = Depends(get_db),
    global_db: Session = Depends(get_global_db),
) -> dict[str, Any]:
    """Возвращает список расходов, мультивалютную сводку бюджета и баланс деления между `trip_members`."""
    query = db.query(Expense)
    if place_id is not None:
        query = query.filter(Expense.place_id == place_id)
    if day_number is not None:
        query = query.filter(Expense.day_number == day_number)

    items = query.order_by(Expense.created_at.desc(), Expense.id.desc()).all()

    total_base = round(sum(e.amount_base for e in items), 2)
    by_category: dict[str, float] = {}
    by_currency: dict[str, float] = {}

    for e in items:
        by_category[e.category] = round(by_category.get(e.category, 0.0) + e.amount_base, 2)
        by_currency[e.currency_original] = round(
            by_currency.get(e.currency_original, 0.0) + e.amount_original, 2
        )

    members_by_id, alias_to_id = _load_trip_members_directory(global_db, trip_slug)
    member_balances, settlements = compute_member_balances_and_settlements(
        items, members_by_id, alias_to_id
    )

    return {
        "items": [_serialize_expense(e) for e in items],
        "total_base_eur": total_base,
        "by_category_eur": by_category,
        "by_original_currency": by_currency,
        "member_balances": member_balances,
        "settlements": settlements,
    }


@router.post("/expenses", response_model=ExpenseResponse)
def create_expense(
    trip_slug: str,
    payload: ExpenseCreateRequest,
    db: Session = Depends(get_db),
    global_db: Session = Depends(get_global_db),
) -> ExpenseResponse:
    """Создает запись о расходе, конвертирует в базовую валюту и валидирует участников деления по `trip_members`."""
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
    cat_clean = payload.category.strip() or "Разное"

    members_by_id, alias_to_id = _load_trip_members_directory(global_db, trip_slug)

    resolved_payer_id = payload.paid_by_user_id
    if resolved_payer_id is not None:
        if resolved_payer_id not in members_by_id:
            raise HTTPException(
                status_code=400,
                detail=f"Плательщик user_id={resolved_payer_id} не является участником данной поездки (trip_members)",
            )
    elif payload.created_by and members_by_id:
        resolved_payer_id = alias_to_id.get(payload.created_by.strip().lower())

    clean_split_ids: list[int] = []
    if payload.split_member_ids:
        invalid_ids = [uid for uid in payload.split_member_ids if uid not in members_by_id]
        if invalid_ids:
            raise HTTPException(
                status_code=400,
                detail=f"Деление расходов разрешено только между участниками поездки. Неизвестные user_id: {invalid_ids}",
            )
        clean_split_ids = sorted(set(payload.split_member_ids))
    elif members_by_id:
        clean_split_ids = sorted(members_by_id.keys())

    created_by_label = payload.created_by
    if resolved_payer_id is not None and resolved_payer_id in members_by_id:
        if not created_by_label or created_by_label == "Марина":
            created_by_label = members_by_id[resolved_payer_id]["name"]

    existing_cat = (
        db.query(ExpenseCategory).filter(ExpenseCategory.name == cat_clean).first()
    )
    if not existing_cat:
        db.add(ExpenseCategory(name=cat_clean))
        db.flush()

    amount_base, rate_used = convert_to_base_currency(
        amount_original=payload.amount_original,
        currency_original=payload.currency_original,
        fx_rates=rates,
        base_currency=base_curr,
    )

    expense = Expense(
        place_id=payload.place_id,
        day_number=payload.day_number,
        title=payload.title.strip(),
        category=cat_clean,
        amount_original=round(payload.amount_original, 2),
        currency_original=payload.currency_original.upper(),
        amount_base=amount_base,
        exchange_rate_used=rate_used,
        paid_by_user_id=resolved_payer_id,
        split_members_json=json.dumps(clean_split_ids),
        payment_date=payload.payment_date,
        created_by=created_by_label,
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)

    log_audit(
        db,
        created_by_label,
        "add_expense",
        f"Расход «{expense.title}»: {expense.amount_original} {expense.currency_original} ({expense.amount_base} {base_curr})",
    )
    return _serialize_expense(expense)


@router.delete("/expenses/{expense_id}")
def delete_expense(
    trip_slug: str,
    expense_id: int,
    user_name: str = "Марина",
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Удаляет запись о расходе по идентификатору."""
    _ = trip_slug
    exp = db.query(Expense).filter(Expense.id == expense_id).first()
    if not exp:
        raise HTTPException(status_code=404, detail="Расход не найден")
    title = exp.title
    db.delete(exp)
    db.commit()
    log_audit(db, user_name, "delete_expense", f"Удален расход «{title}»")
    return {"status": "deleted"}
