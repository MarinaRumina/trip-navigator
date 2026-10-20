"""Роутер FastAPI для мультивалютного учета расходов (`EUR`, `USD`, `ILS`) и справочника категорий.

Содержит:
- Прозрачную финансовую логику конвертации `convert_to_base_currency` с защитой от деления на ноль.
- Автоматическое добавление новых пользовательских категорий в таблицу `ExpenseCategory`.
- Эндпоинты получения списка расходов, создания, удаления и агрегированной сводки по бюджету.
"""

import json
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import DEFAULT_FX_RATES, PRE_SEEDED_EXPENSE_CATEGORIES
from app.database import get_db, log_audit
from app.models import Expense, ExpenseCategory, TripSettings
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


@router.get("/expense-categories", response_model=list[str])
def list_expense_categories(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> list[str]:
    """Возвращает список всех доступных категорий расходов (предзаполненные + пользовательские).

    Args:
        trip_slug (str): Идентификатор поездки.
        db (Session): Сессия базы данных поездки.

    Returns:
        list[str]: Отсортированный список названий категорий.
    """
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
) -> dict[str, Any]:
    """Возвращает список расходов и агрегированную мультивалютную сводку бюджета.

    Args:
        trip_slug (str): Идентификатор поездки.
        place_id (int | None): Опциональный фильтр по точке маршрута.
        day_number (int | None): Опциональный фильтр по дню.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, Any]: Список `items`, общий итог в `EUR`, разбивка по категориям и валютам.
    """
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

    return {
        "items": [ExpenseResponse.model_validate(e) for e in items],
        "total_base_eur": total_base,
        "by_category_eur": by_category,
        "by_original_currency": by_currency,
    }


@router.post("/expenses", response_model=ExpenseResponse)
def create_expense(
    trip_slug: str,
    payload: ExpenseCreateRequest,
    db: Session = Depends(get_db),
) -> ExpenseResponse:
    """Создает запись о расходе, автоматически конвертирует в EUR и сохраняет новую категорию.

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (ExpenseCreateRequest): Параметры нового расхода.
        db (Session): Сессия базы данных поездки.

    Returns:
        ExpenseResponse: Созданная запись о расходе.
    """
    settings = db.query(TripSettings).first()
    try:
        rates = json.loads(settings.fx_rates_json) if settings and settings.fx_rates_json else DEFAULT_FX_RATES
    except Exception:
        rates = dict(DEFAULT_FX_RATES)

    base_curr = settings.base_currency if settings else "EUR"
    cat_clean = payload.category.strip() or "Разное"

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
        created_by=payload.created_by,
    )
    db.add(expense)
    db.commit()
    db.refresh(expense)

    log_audit(
        db,
        payload.created_by,
        "add_expense",
        f"Расход «{expense.title}»: {expense.amount_original} {expense.currency_original} ({expense.amount_base} {base_curr})",
    )
    return ExpenseResponse.model_validate(expense)


@router.delete("/expenses/{expense_id}")
def delete_expense(
    trip_slug: str,
    expense_id: int,
    user_name: str = "Марина",
    db: Session = Depends(get_db),
) -> dict[str, str]:
    """Удаляет запись о расходе по идентификатору.

    Args:
        trip_slug (str): Идентификатор поездки.
        expense_id (int): ID удаляемого расхода.
        user_name (str): Имя участника, удалившего запись.
        db (Session): Сессия базы данных поездки.

    Returns:
        dict[str, str]: Статус удаления.
    """
    exp = db.query(Expense).filter(Expense.id == expense_id).first()
    if not exp:
        raise HTTPException(status_code=404, detail="Расход не найден")
    title = exp.title
    db.delete(exp)
    db.commit()
    log_audit(db, user_name, "delete_expense", f"Удален расход «{title}»")
    return {"status": "deleted"}
