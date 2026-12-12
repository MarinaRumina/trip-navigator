"""Роутер сверки логистики, межгородских переездов, успеваемости к слотам и очистки дублей (`logistics.py`)."""

from typing import Any, Optional
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import DayStop, TripDay
from app.schemas_v2 import BookingResponse
from app.services.day_hotel_anchors import ensure_day_accommodation_anchor_stops
from app.services.logistics_reconciler import (
    analyze_trip_logistics,
    apply_pre_arrival_sync,
    create_intercity_transfer_booking,
    reconcile_trip_integrity,
)
from app.services.timeline_engine import recalculate_city_day_timeline

router = APIRouter(prefix="/api/trips/{trip_slug}/logistics", tags=["Logistics Reconciliation"])


class PreArrivalSyncRequest(BaseModel):
    """Запрос на синхронизацию плана с фактическим временем прилёта."""

    cancel_impossible_bookings: bool = True


class IntercityTransferCreateRequest(BaseModel):
    """Запрос на создание межгородского переезда из `Intercity Gap Detector`."""

    day_number: int
    transfer_kind: str = "high_speed_train"  # high_speed_train | train | bus | car
    departure_time: Optional[str] = None
    arrival_time: Optional[str] = None
    status: str = "draft"


@router.get("/reconciliation")
def get_trip_logistics_reconciliation(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Возвращает полный аудит логистики поездки (`pre_arrival`, `intercity_gaps`, `slot_feasibility`)."""
    _ = trip_slug
    return analyze_trip_logistics(db)


@router.post("/sync-pre-arrival")
async def sync_pre_arrival_endpoint(
    trip_slug: str,
    payload: PreArrivalSyncRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Синхронизирует дни и остановки поездки с фактическим временем прилёта без потери мест в пуле опций."""
    _ = trip_slug
    res = apply_pre_arrival_sync(
        db=db,
        cancel_impossible_bookings=payload.cancel_impossible_bookings,
    )
    for d in db.query(TripDay).order_by(TripDay.day_number.asc()).all():
        await recalculate_city_day_timeline(db, d, allow_external_routes_api=False)
    db.commit()
    return {
        **res,
        "reconciliation": analyze_trip_logistics(db),
    }


@router.post("/intercity-transfer")
async def create_intercity_transfer_endpoint(
    trip_slug: str,
    payload: IntercityTransferCreateRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Создает межгородской переезд и перестраивает транзитную цепочку дня."""
    _ = trip_slug
    try:
        bk = create_intercity_transfer_booking(
            db=db,
            day_number=payload.day_number,
            transfer_kind=payload.transfer_kind,
            departure_time=payload.departure_time,
            arrival_time=payload.arrival_time,
            status=payload.status,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    td = db.query(TripDay).filter(TripDay.day_number == payload.day_number).first()
    if td:
        ensure_day_accommodation_anchor_stops(db, td, reset_suppression=False)
        await recalculate_city_day_timeline(db, td, allow_external_routes_api=False)
        db.commit()

    return {
        "booking": BookingResponse.model_validate(bk),
        "reconciliation": analyze_trip_logistics(db),
    }


@router.post("/reconcile-integrity")
async def reconcile_integrity_endpoint(
    trip_slug: str,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Запускает идемпотентную сверку целостности БД (склейка дублей мест/слотов, отмена устаревших рейсов)."""
    summary = reconcile_trip_integrity(trip_slug, create_backup=True)
    for d in db.query(TripDay).order_by(TripDay.day_number.asc()).all():
        await recalculate_city_day_timeline(db, d, allow_external_routes_api=False)
    db.commit()
    return {
        **summary,
        "reconciliation": analyze_trip_logistics(db),
    }


@router.post("/days/{day_number}/skip-checkin")
async def skip_checkin_before_slot_endpoint(
    trip_slug: str,
    day_number: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Пропускает заезд в отель перед вечерним слотом (`suppress_arrival_checkin_anchor = True`) и пересчитывает день."""
    _ = trip_slug
    td = db.query(TripDay).filter(TripDay.day_number == day_number).first()
    if not td:
        raise HTTPException(status_code=404, detail=f"День {day_number} не найден")

    td.suppress_arrival_checkin_anchor = True
    db.query(DayStop).filter(
        DayStop.day_id == td.id,
        DayStop.stop_role == "checkin_hotel",
    ).delete(synchronize_session=False)
    db.commit()

    ensure_day_accommodation_anchor_stops(db, td, reset_suppression=False)
    await recalculate_city_day_timeline(db, td, allow_external_routes_api=False)
    db.commit()
    return {
        "status": "ok",
        "day_number": day_number,
        "reconciliation": analyze_trip_logistics(db),
    }
