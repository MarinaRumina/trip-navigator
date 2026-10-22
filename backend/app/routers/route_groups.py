"""Роутер FastAPI для управления группами участков маршрута (`RouteSegmentGroup`).

Обеспечивает:
- Хранение упорядоченного списка ID точек (`place_ids_json`) в группе с поддержкой общих
  граничных (стыковочных) точек между соседними группами (например `[A, B, C]` и `[C, D, E]`).
- Эндпоинты `GET / POST / PATCH / DELETE /api/trips/{trip_slug}/route-groups` для создания группы
  из выбранных `place_ids`, добавления/удаления точки из группы, сворачивания и разгруппировки.
"""

import json
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.database import get_db, log_audit
from app.models import Place, RouteSegmentGroup, utc_now
from app.schemas import (
    RouteSegmentGroupCreateRequest,
    RouteSegmentGroupResponse,
    RouteSegmentGroupUpdateRequest,
)

route_groups_router = APIRouter(
    prefix="/api/trips/{trip_slug}/route-groups",
    tags=["Route Segment Groups"],
)


def _normalize_group_place_ids(
    db: Session,
    raw_place_ids: list[int],
    expand_continuous: bool = True,
) -> list[int]:
    """Нормализует список ID точек участка маршрута и при `expand_continuous=True` автоматически включает все активные точки между началом и концом участка.

    Args:
        db (Session): Сессия базы данных поездки.
        raw_place_ids (list[int]): Входящий список идентификаторов точек.
        expand_continuous (bool): Включать ли все промежуточные активные точки между `#Start` и `#End`.

    Returns:
        list[int]: Упорядоченный непрерывный список уникальных ID точек участка.
    """
    unique_ids: list[int] = []
    for pid in raw_place_ids:
        pid_int = int(pid)
        if pid_int not in unique_ids:
            unique_ids.append(pid_int)
    if not unique_ids:
        return []

    places = db.query(Place).filter(Place.id.in_(unique_ids)).all()
    if not places:
        return []

    order_map = {p.id: (p.day_number or 0, p.sort_order or 0, p.id) for p in places}
    valid_ids = [pid for pid in unique_ids if pid in order_map]
    valid_ids.sort(key=lambda pid: order_map[pid])

    if expand_continuous and len(valid_ids) >= 2:
        first_p = next(p for p in places if p.id == valid_ids[0])
        last_p = next(p for p in places if p.id == valid_ids[-1])
        if (
            first_p.day_number is not None
            and first_p.day_number == last_p.day_number
            and first_p.sort_order is not None
            and last_p.sort_order is not None
        ):
            min_sort = min(first_p.sort_order, last_p.sort_order)
            max_sort = max(first_p.sort_order, last_p.sort_order)
            day_range_places = (
                db.query(Place)
                .filter(
                    Place.day_number == first_p.day_number,
                    Place.sort_order >= min_sort,
                    Place.sort_order <= max_sort,
                    Place.status != "skipped",
                )
                .order_by(Place.sort_order.asc(), Place.id.asc())
                .all()
            )
            endpoint_ids = {first_p.id, last_p.id}
            continuous_ids = [
                p.id
                for p in day_range_places
                if p.is_active_in_route or p.id in endpoint_ids
            ]
            if len(continuous_ids) >= 2:
                return continuous_ids

    return valid_ids


def serialize_route_group(group: RouteSegmentGroup) -> RouteSegmentGroupResponse:
    """Преобразует ORM-модель `RouteSegmentGroup` в Pydantic-схему `RouteSegmentGroupResponse`.

    Args:
        group (RouteSegmentGroup): ORM-запись группы участков.

    Returns:
        RouteSegmentGroupResponse: Сериализованный ответ API.
    """
    try:
        place_ids = [int(x) for x in json.loads(group.place_ids_json or "[]")]
    except Exception:
        place_ids = []

    return RouteSegmentGroupResponse(
        id=group.id,
        day_number=group.day_number,
        title=group.title,
        color=group.color,
        place_ids=place_ids,
        is_collapsed=bool(group.is_collapsed),
        created_at=group.created_at or utc_now(),
        updated_at=group.updated_at or utc_now(),
    )


def sync_route_groups_for_day(
    db: Session,
    day_number: int | None = None,
    deleted_place_id: int | None = None,
) -> None:
    """Синхронизирует порядок `place_ids_json` в группах после перестановки или удаления точки.

    Args:
        db (Session): Сессия базы данных поездки.
        day_number (int | None): Номер дня для фильтрации групп (если указан).
        deleted_place_id (int | None): ID удаленной точки для исключения из групп.
    """
    query = db.query(RouteSegmentGroup)
    if day_number is not None and deleted_place_id is None:
        query = query.filter(RouteSegmentGroup.day_number == day_number)
    groups = query.all()
    for grp in groups:
        try:
            current_ids = [int(x) for x in json.loads(grp.place_ids_json or "[]")]
        except Exception:
            current_ids = []
        if deleted_place_id is not None:
            current_ids = [pid for pid in current_ids if pid != deleted_place_id]
        sorted_ids = _normalize_group_place_ids(db, current_ids)
        grp.place_ids_json = json.dumps(sorted_ids)
        grp.updated_at = utc_now()


@route_groups_router.get("", response_model=list[RouteSegmentGroupResponse])
def list_route_groups(
    trip_slug: str,
    day_number: int | None = None,
    db: Session = Depends(get_db),
) -> list[RouteSegmentGroupResponse]:
    """Возвращает список групп участков маршрута (`RouteSegmentGroup`) для поездки или конкретного дня.

    Args:
        trip_slug (str): Идентификатор поездки.
        day_number (int | None): Опциональный фильтр по номеру дня.
        db (Session): Сессия БД поездки.

    Returns:
        list[RouteSegmentGroupResponse]: Список групп участков маршрута.
    """
    _ = trip_slug
    query = db.query(RouteSegmentGroup)
    if day_number is not None:
        query = query.filter(RouteSegmentGroup.day_number == day_number)
    groups = query.order_by(
        RouteSegmentGroup.day_number.asc(), RouteSegmentGroup.id.asc()
    ).all()
    return [serialize_route_group(g) for g in groups]


@route_groups_router.post("", response_model=RouteSegmentGroupResponse)
def create_route_group(
    trip_slug: str,
    payload: RouteSegmentGroupCreateRequest,
    db: Session = Depends(get_db),
) -> RouteSegmentGroupResponse:
    """Создает новую группу участков маршрута (`RouteSegmentGroup`) из выбранных `place_ids`.

    Поддерживает общие граничные (стыковочные) точки между соседними группами:
    одна и та же точка `C` может одновременно входить в Группу 1 (`[A, B, C]`) и Группу 2 (`[C, D, E]`).

    Args:
        trip_slug (str): Идентификатор поездки.
        payload (RouteSegmentGroupCreateRequest): Параметры создаваемой группы.
        db (Session): Сессия БД поездки.

    Returns:
        RouteSegmentGroupResponse: Созданная группа участков маршрута.
    """
    _ = trip_slug
    sorted_ids = _normalize_group_place_ids(db, payload.place_ids)
    new_group = RouteSegmentGroup(
        day_number=payload.day_number,
        title=payload.title.strip() or "Участок маршрута",
        color=payload.color.strip() or "#3b82f6",
        place_ids_json=json.dumps(sorted_ids),
        is_collapsed=bool(payload.is_collapsed),
    )
    db.add(new_group)
    db.commit()
    db.refresh(new_group)

    log_audit(
        db,
        payload.created_by,
        "route_group_create",
        f"Создана группа участков «{new_group.title}» (День {new_group.day_number}, точек: {len(sorted_ids)})",
    )
    return serialize_route_group(new_group)


@route_groups_router.patch("/{group_id}", response_model=RouteSegmentGroupResponse)
def update_route_group(
    trip_slug: str,
    group_id: int,
    payload: RouteSegmentGroupUpdateRequest,
    db: Session = Depends(get_db),
) -> RouteSegmentGroupResponse:
    """Обновляет группу участков маршрута (название, цвет, сворачивание, добавление/удаление точки).

    Args:
        trip_slug (str): Идентификатор поездки.
        group_id (int): ID обновляемой группы.
        payload (RouteSegmentGroupUpdateRequest): Поля для частичного обновления.
        db (Session): Сессия БД поездки.

    Returns:
        RouteSegmentGroupResponse: Обновленная группа участков маршрута.
    """
    _ = trip_slug
    group = db.query(RouteSegmentGroup).filter(RouteSegmentGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=404, detail="Группа участков не найдена")

    try:
        current_ids = [int(x) for x in json.loads(group.place_ids_json or "[]")]
    except Exception:
        current_ids = []

    if payload.place_ids is not None:
        current_ids = list(payload.place_ids)
    if payload.add_place_id is not None and payload.add_place_id not in current_ids:
        current_ids.append(payload.add_place_id)
    if payload.remove_place_id is not None:
        current_ids = [pid for pid in current_ids if pid != payload.remove_place_id]
        sorted_ids = _normalize_group_place_ids(
            db, current_ids, expand_continuous=False
        )
    else:
        sorted_ids = _normalize_group_place_ids(
            db, current_ids, expand_continuous=True
        )
    group.place_ids_json = json.dumps(sorted_ids)

    if payload.title is not None and payload.title.strip():
        group.title = payload.title.strip()
    if payload.color is not None and payload.color.strip():
        group.color = payload.color.strip()
    if payload.is_collapsed is not None:
        group.is_collapsed = bool(payload.is_collapsed)

    group.updated_at = utc_now()
    db.commit()
    db.refresh(group)

    log_audit(
        db,
        payload.updated_by,
        "route_group_update",
        f"Обновлена группа участков «{group.title}» (точек: {len(sorted_ids)})",
    )
    return serialize_route_group(group)


@route_groups_router.delete("/{group_id}")
def delete_route_group(
    trip_slug: str,
    group_id: int,
    deleted_by: str = "Марина",
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Разгруппировывает (удаляет) группу участков маршрута, сохраняя все входящие в неё точки.

    Args:
        trip_slug (str): Идентификатор поездки.
        group_id (int): ID удаляемой группы.
        deleted_by (str): Имя участника.
        db (Session): Сессия БД поездки.

    Returns:
        dict[str, Any]: Подтверждение разгруппировки.
    """
    _ = trip_slug
    group = db.query(RouteSegmentGroup).filter(RouteSegmentGroup.id == group_id).first()
    if not group:
        raise HTTPException(status_code=404, detail="Группа участков не найдена")

    removed_title = group.title
    db.delete(group)
    db.commit()

    log_audit(
        db,
        deleted_by,
        "route_group_delete",
        f"Разгруппирован участок «{removed_title}»",
    )
    return {"status": "deleted", "id": group_id, "title": removed_title}
