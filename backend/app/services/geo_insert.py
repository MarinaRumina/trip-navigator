"""Сервис умной гео-вставки новых точек в маршрут и SQLite-кэширования сегментов OSRM (`RouteLegCache`).

Реализует:
- Минимизацию дополнительного крюка при вставке точки `New` между соседними точками `A` и `B`:
  `detour = dist(A, New) + dist(New, B) - dist(A, B)`.
- Автоматическое определение оптимального `sort_order` внутри конкретного дня (перед первой,
  между двумя соседними или после последней точки).
- Поиск топ-K лучших позиций вставки по всем дням маршрута для вкладки «Все дни».
- Чтение и запись рассчитанных дорожных сегментов `A -> B` в таблицу `route_leg_cache` (SQLite).
"""

import json
import re
from sqlalchemy.orm import Session

from app.models import Place, RouteLegCache, utc_now
from app.schemas import InsertionCandidateSchema
from app.services.kml_importer import haversine_meters

ROAD_FACTOR = 1.35
LINKED_CLUSTER_RADIUS_M = 2500.0
WALKING_CLUSTER_RADIUS_M = 2000.0
BASE_NUM_PATTERN = re.compile(r"^\s*(\d+)\.(\d+)")


def extract_base_num_tuple(name: str | None) -> tuple[int, int] | None:
    """Извлекает числовой префикс `X.Y` (например `(1, 4)` из `'1.4а. Парковка'`) для связки парковки и объекта.

    Args:
        name (str | None): Название точки маршрута.

    Returns:
        tuple[int, int] | None: Кортеж `(day_prefix, stop_num)` или `None`.
    """
    if not name:
        return None
    match = BASE_NUM_PATTERN.match(name)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2))


def are_places_linked_cluster(stop_a: Place, stop_b: Place) -> bool:
    """Проверяет, образуют ли две точки неделимую связку «парковка + объект» или локальный пеший кластер.

    Args:
        stop_a (Place): Первая точка маршрута.
        stop_b (Place): Вторая точка маршрута.

    Returns:
        bool: `True`, если точки нельзя разрывать чужими точками из другого города.
    """
    dist_m = haversine_meters(stop_a.lat, stop_a.lng, stop_b.lat, stop_b.lng)
    if dist_m > LINKED_CLUSTER_RADIUS_M:
        return False
    if (
        getattr(stop_a, "linked_place_id", None) == stop_b.id
        or getattr(stop_b, "linked_place_id", None) == stop_a.id
    ):
        return True
    bnum_a = extract_base_num_tuple(stop_a.name)
    bnum_b = extract_base_num_tuple(stop_b.name)
    if bnum_a is not None and bnum_a == bnum_b:
        return True
    if getattr(stop_b, "transport_mode", "") == "walking" and dist_m <= WALKING_CLUSTER_RADIUS_M:
        return True
    return False


def build_leg_cache_key(
    lat1: float, lng1: float, lat2: float, lng2: float, mode_suffix: str = ""
) -> str:
    """Формирует канонический ключ сегмента `A -> B` с точностью до 4 знаков (~11 м) и суффиксом режима.

    Args:
        lat1 (float): Широта точки отправления A.
        lng1 (float): Долгота точки отправления A.
        lat2 (float): Широта точки назначения B.
        lng2 (float): Долгота точки назначения B.
        mode_suffix (str): Опциональный суффикс режима (например, `':avoid_motorway'`).

    Returns:
        str: Строковый ключ вида `'48.7799,18.5775->48.9565,18.5169'`.
    """
    base = f"{lat1:.4f},{lng1:.4f}->{lat2:.4f},{lng2:.4f}"
    return f"{base}{mode_suffix}" if mode_suffix else base


def get_cached_leg(
    db: Session,
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    mode_suffix: str = "",
) -> tuple[int, float, list[list[float]]] | None:
    """Читает сохраненный сегмент маршрута `A -> B` из таблицы `route_leg_cache` в SQLite.

    Args:
        db (Session): Активная сессия базы данных поездки.
        lat1 (float): Широта точки A.
        lng1 (float): Долгота точки A.
        lat2 (float): Широта точки B.
        lng2 (float): Долгота точки B.
        mode_suffix (str): Опциональный суффикс режима (`':avoid_motorway'`).

    Returns:
        tuple[int, float, list[list[float]]] | None: Кортеж `(drive_min, distance_km, geom)` или `None`.
    """
    key = build_leg_cache_key(lat1, lng1, lat2, lng2, mode_suffix=mode_suffix)
    row = db.query(RouteLegCache).filter(RouteLegCache.leg_key == key).first()
    if not row:
        return None
    try:
        geom = json.loads(row.geometry_json or "[]")
    except Exception:
        return None
    raw_m = haversine_meters(lat1, lng1, lat2, lng2)
    if not isinstance(geom, list) or len(geom) < 2 or (len(geom) <= 2 and raw_m > 2000.0):
        return None
    return int(row.drive_min), float(row.distance_km), geom


def save_cached_leg(
    db: Session,
    lat1: float,
    lng1: float,
    lat2: float,
    lng2: float,
    drive_min: int,
    distance_km: float,
    geom: list[list[float]],
    mode_suffix: str = "",
) -> None:
    """Сохраняет или обновляет рассчитанный дорожный сегмент `A -> B` в SQLite (`route_leg_cache`).

    Никогда не сохраняет прямую линию из `<= 2` точек для междугородних участков длиннее 2000 м.
    """
    raw_m = haversine_meters(lat1, lng1, lat2, lng2)
    if not isinstance(geom, list) or len(geom) < 2 or (len(geom) <= 2 and raw_m > 2000.0):
        return
    key = build_leg_cache_key(lat1, lng1, lat2, lng2, mode_suffix=mode_suffix)
    row = db.query(RouteLegCache).filter(RouteLegCache.leg_key == key).first()
    geom_str = json.dumps(geom)
    if not row:
        row = RouteLegCache(
            leg_key=key,
            drive_min=int(drive_min),
            distance_km=float(distance_km),
            geometry_json=geom_str,
            updated_at=utc_now(),
        )
        db.add(row)
    else:
        row.drive_min = int(drive_min)
        row.distance_km = float(distance_km)
        row.geometry_json = geom_str
        row.updated_at = utc_now()
    db.commit()


def road_distance_km(
    lat1: float, lng1: float, lat2: float, lng2: float
) -> float:
    """Вычисляет оценочную дорожную дистанцию между двумя точками в км (гаверсинус * 1.35).

    Args:
        lat1 (float): Широта первой точки.
        lng1 (float): Долгота первой точки.
        lat2 (float): Широта второй точки.
        lng2 (float): Долгота второй точки.

    Returns:
        float: Дорожное расстояние в километрах.
    """
    return (haversine_meters(lat1, lng1, lat2, lng2) / 1000.0) * ROAD_FACTOR


def find_optimal_insertion_for_day(
    db: Session, day_number: int, lat: float, lng: float
) -> InsertionCandidateSchema:
    """Находит географически оптимальную позицию вставки новой точки в маршрут заданного дня.

    Минимизирует дополнительный крюк `dist(A, New) + dist(New, B) - dist(A, B)` среди всех
    пар соседних точек `A -> B`, а также проверяет края маршрута (перед первой и после последней).

    Args:
        db (Session): Сессия БД поездки.
        day_number (int): Номер дня маршрута (1..8).
        lat (float): Широта новой точки.
        lng (float): Долгота новой точки.

    Returns:
        InsertionCandidateSchema: Лучший кандидат вставки с `sort_order`, `detour_km` и описанием.
    """
    all_day_places = (
        db.query(Place)
        .filter(Place.day_number == day_number, Place.status != "skipped")
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    active_stops = [p for p in all_day_places if p.is_active_in_route]
    stops = active_stops if active_stops else all_day_places

    if not stops:
        return InsertionCandidateSchema(
            day_number=day_number,
            sort_order=1,
            detour_km=0.0,
            position_type="after_last",
            prev_place_name=None,
            next_place_name=None,
            label=f"День {day_number} — в начало маршрута дня",
        )

    prev_day_last: Place | None = None
    if day_number > 1:
        prev_day_last = (
            db.query(Place)
            .filter(
                Place.day_number == day_number - 1,
                Place.is_active_in_route.is_(True),
                Place.status != "skipped",
            )
            .order_by(Place.sort_order.desc(), Place.id.desc())
            .first()
        )

    max_sort_order = max(p.sort_order for p in all_day_places)

    if len(stops) == 1:
        only = stops[0]
        dist_to_only = road_distance_km(only.lat, only.lng, lat, lng)
        if prev_day_last:
            detour_before = max(
                0.0,
                road_distance_km(prev_day_last.lat, prev_day_last.lng, lat, lng)
                + dist_to_only
                - road_distance_km(
                    prev_day_last.lat, prev_day_last.lng, only.lat, only.lng
                ),
            )
            if detour_before < dist_to_only:
                return InsertionCandidateSchema(
                    day_number=day_number,
                    sort_order=only.sort_order,
                    detour_km=round(detour_before, 1),
                    position_type="before_first",
                    prev_place_name=prev_day_last.name,
                    next_place_name=only.name,
                    label=f"День {day_number} — перед «{only.name}»",
                )
        return InsertionCandidateSchema(
            day_number=day_number,
            sort_order=max_sort_order + 1,
            detour_km=round(dist_to_only, 1),
            position_type="after_last",
            prev_place_name=only.name,
            next_place_name=None,
            label=f"День {day_number} — после «{only.name}»",
        )

    candidates: list[tuple[float, int, InsertionCandidateSchema]] = []

    # 1. Вставка между соседними точками A и B (приоритет 0 при равенстве крюка)
    for i in range(len(stops) - 1):
        stop_a = stops[i]
        stop_b = stops[i + 1]
        # Никогда не разрываем связку «парковка + объект» (1.4а и 1.4) чужой точкой из другого города!
        if are_places_linked_cluster(stop_a, stop_b):
            dist_to_a_m = haversine_meters(stop_a.lat, stop_a.lng, lat, lng)
            dist_to_b_m = haversine_meters(stop_b.lat, stop_b.lng, lat, lng)
            if max(dist_to_a_m, dist_to_b_m) > LINKED_CLUSTER_RADIUS_M:
                continue
        base_ab = road_distance_km(stop_a.lat, stop_a.lng, stop_b.lat, stop_b.lng)
        detour = max(
            0.0,
            road_distance_km(stop_a.lat, stop_a.lng, lat, lng)
            + road_distance_km(lat, lng, stop_b.lat, stop_b.lng)
            - base_ab,
        )
        cand = InsertionCandidateSchema(
            day_number=day_number,
            sort_order=stop_a.sort_order + 1,
            detour_km=round(detour, 1),
            position_type="between",
            prev_place_name=stop_a.name,
            next_place_name=stop_b.name,
            label=f"День {day_number} — между «{stop_a.name}» и «{stop_b.name}»",
        )
        candidates.append((detour, 0, cand))

    # 2. Вставка перед первой точкой дня
    first_stop = stops[0]
    if prev_day_last:
        detour_before = max(
            0.0,
            road_distance_km(prev_day_last.lat, prev_day_last.lng, lat, lng)
            + road_distance_km(lat, lng, first_stop.lat, first_stop.lng)
            - road_distance_km(
                prev_day_last.lat, prev_day_last.lng, first_stop.lat, first_stop.lng
            ),
        )
    else:
        detour_before = road_distance_km(lat, lng, first_stop.lat, first_stop.lng)

    candidates.append(
        (
            detour_before,
            1,
            InsertionCandidateSchema(
                day_number=day_number,
                sort_order=first_stop.sort_order,
                detour_km=round(detour_before, 1),
                position_type="before_first",
                prev_place_name=prev_day_last.name if prev_day_last else None,
                next_place_name=first_stop.name,
                label=f"День {day_number} — перед «{first_stop.name}»",
            ),
        )
    )

    # 3. Вставка после последней точки дня
    last_stop = stops[-1]
    detour_after = road_distance_km(last_stop.lat, last_stop.lng, lat, lng)
    candidates.append(
        (
            detour_after,
            1,
            InsertionCandidateSchema(
                day_number=day_number,
                sort_order=max_sort_order + 1,
                detour_km=round(detour_after, 1),
                position_type="after_last",
                prev_place_name=last_stop.name,
                next_place_name=None,
                label=f"День {day_number} — после «{last_stop.name}»",
            ),
        )
    )

    candidates.sort(key=lambda item: (round(item[0], 3), item[1]))
    return candidates[0][2]


def suggest_insertions_across_days(
    db: Session, lat: float, lng: float, top_k: int = 3
) -> list[InsertionCandidateSchema]:
    """Находит топ-K лучших вариантов гео-вставки новой точки по всем дням маршрута.

    Args:
        db (Session): Сессия БД поездки.
        lat (float): Широта новой точки.
        lng (float): Долгота новой точки.
        top_k (int): Количество возвращаемых лучших вариантов (по умолчанию 3).

    Returns:
        list[InsertionCandidateSchema]: Отсортированный по минимальному крюку список кандидатов.
    """
    day_rows = (
        db.query(Place.day_number)
        .filter(Place.day_number.isnot(None), Place.day_number > 0, Place.status != "skipped")
        .distinct()
        .all()
    )
    days = sorted({int(r[0]) for r in day_rows if r[0] is not None})
    if not days:
        days = [1]

    all_candidates = [
        find_optimal_insertion_for_day(db, d, lat, lng) for d in days
    ]
    all_candidates.sort(key=lambda c: (c.detour_km, c.day_number))
    return all_candidates[: max(1, top_k)]


def shift_day_sort_orders_for_insertion(
    db: Session, day_number: int, insert_sort_order: int
) -> None:
    """Сдвигает `sort_order` существующих точек дня (`>= insert_sort_order`) на +1 перед вставкой.

    Args:
        db (Session): Сессия БД поездки.
        day_number (int): Номер дня маршрута.
        insert_sort_order (int): Позиция, на которую вставляется новая точка.
    """
    subsequent = (
        db.query(Place)
        .filter(
            Place.day_number == day_number,
            Place.sort_order >= insert_sort_order,
        )
        .order_by(Place.sort_order.desc())
        .all()
    )
    for pl in subsequent:
        pl.sort_order = pl.sort_order + 1
    db.flush()


def normalize_day_sort_orders(db: Session, day_number: int) -> None:
    """Нормализует порядковые номера `sort_order` (1..N) всех точек заданного дня без пропусков.

    Args:
        db (Session): Сессия БД поездки.
        day_number (int): Номер дня маршрута.
    """
    day_places = (
        db.query(Place)
        .filter(Place.day_number == day_number)
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    for idx, pl in enumerate(day_places, start=1):
        pl.sort_order = idx
    db.flush()


def insert_place_after_anchor(
    db: Session,
    day_number: int,
    insert_after_place_id: int,
    lat: float,
    lng: float,
) -> int | None:
    """Вычисляет и резервирует `sort_order` для строгой вставки новой точки сразу после точки `A` на сегменте `A -> B`.

    Если `A` — парковка объекта (`1.4а`), а сразу за ней идет сам связанный объект (`1.4`),
    и вставляемая точка находится в другом городе (`> 2.5 км`), сдвигает якорь за объект `1.4`,
    чтобы парковка и объект никогда не разрывались чужими точками.

    Args:
        db (Session): Сессия БД поездки.
        day_number (int): Номер дня маршрута.
        insert_after_place_id (int): ID начальной точки `A` выбранного сегмента `A -> B`.
        lat (float): Широта новой точки.
        lng (float): Долгота новой точки.

    Returns:
        int | None: Позиция `sort_order` для новой точки или `None`, если точка `A` не найдена.
    """
    day_places = (
        db.query(Place)
        .filter(Place.day_number == day_number)
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    anchor_idx = next(
        (idx for idx, p in enumerate(day_places) if p.id == insert_after_place_id),
        None,
    )
    if anchor_idx is None:
        return None

    anchor = day_places[anchor_idx]
    dist_to_anchor_m = haversine_meters(anchor.lat, anchor.lng, lat, lng)
    if dist_to_anchor_m > LINKED_CLUSTER_RADIUS_M:
        while anchor_idx + 1 < len(day_places) and are_places_linked_cluster(
            anchor, day_places[anchor_idx + 1]
        ):
            anchor_idx += 1
            anchor = day_places[anchor_idx]

    target_sort_order = anchor.sort_order + 1
    shift_day_sort_orders_for_insertion(db, day_number, target_sort_order)
    return target_sort_order


def _count_xy_inversions(clusters: list[list[Place]]) -> int:
    """Подсчитывает количество инверсий авторских номеров `X.Y` между кластерами маршрута дня."""
    nums: list[tuple[int, int]] = []
    for cl in clusters:
        t = extract_base_num_tuple(cl[0].name)
        if t is not None:
            nums.append(t)
    inversions = 0
    for i in range(len(nums)):
        for j in range(i + 1, len(nums)):
            if nums[i] > nums[j]:
                inversions += 1
    return inversions


def unloop_day_route_2opt(db: Session, day_number: int) -> bool:
    """Автоматически распутывает возвратные петли и зигзаги на 180° в маршруте дня (2-opt + Or-opt).

    Строгие гарантии:
    1. Парковка объекта (`1.4а`) и сам объект (`1.4`) объединяются в неделимый кластер
       и никогда не разрываются чужими точками из другого города (при этом парковка всегда идет первой).
    2. Первая активная точка/связка (старт дня) и последняя активная точка/связка (финиш дня)
       сохраняются строго на своих местах.
    3. Промежуточные точки/связки переставляются алгоритмами Or-opt (перенос выпавшей точки)
       и 2-opt (разворот петли), если это устраняет возвратный крюк.

    Args:
        db (Session): Сессия базы данных поездки.
        day_number (int): Номер дня маршрута.

    Returns:
        bool: `True`, если порядок точек дня был изменен (петля распутана), иначе `False`.
    """
    if not day_number or day_number <= 0:
        return False

    day_places = (
        db.query(Place)
        .filter(Place.day_number == day_number)
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    if len(day_places) <= 2:
        return False

    orig_ids = [p.id for p in day_places]
    active = [
        p for p in day_places if p.is_active_in_route and p.status != "skipped"
    ]
    if len(active) <= 2:
        return False

    # 1. Объединяем разорванные связки «парковка + объект» (linked_place_id или общий X.Y в радиусе 2.5 км)
    reunited: list[list[Place]] = []
    used_active_ids: set[int] = set()
    for i, p in enumerate(active):
        if p.id in used_active_ids:
            continue
        group = [p]
        used_active_ids.add(p.id)
        bnum = extract_base_num_tuple(p.name)
        for j in range(i + 1, len(active)):
            cand = active[j]
            if cand.id in used_active_ids:
                continue
            cand_bnum = extract_base_num_tuple(cand.name)
            is_linked = (
                getattr(p, "linked_place_id", None) == cand.id
                or getattr(cand, "linked_place_id", None) == p.id
            )
            is_same_bnum = bnum is not None and cand_bnum == bnum
            dist_m = haversine_meters(
                group[-1].lat, group[-1].lng, cand.lat, cand.lng
            )
            if (is_linked or is_same_bnum) and dist_m <= LINKED_CLUSTER_RADIUS_M:
                group.append(cand)
                used_active_ids.add(cand.id)
        # Если первая точка связки не является парковкой, но в связке есть основная парковка,
        # поднимаем только ПЕРВУЮ парковку перед объектом, сохраняя порядок остальных точек (напр. 1.4а -> 1.4 -> 1.4б)
        if getattr(group[0], "layer_category", "") != "parking":
            first_park_idx = next(
                (
                    idx_p
                    for idx_p, item_p in enumerate(group)
                    if getattr(item_p, "layer_category", "") == "parking"
                ),
                None,
            )
            if first_park_idx is not None:
                park_item = group.pop(first_park_idx)
                group.insert(0, park_item)
        reunited.append(group)

    # Присоединяем соседние пешеходные точки (<= 2 км) к их стартовому объекту/парковке
    clusters: list[list[Place]] = []
    for grp in reunited:
        if clusters and getattr(grp[0], "transport_mode", "") == "walking":
            prev_last = clusters[-1][-1]
            if (
                haversine_meters(
                    prev_last.lat, prev_last.lng, grp[0].lat, grp[0].lng
                )
                <= WALKING_CLUSTER_RADIUS_M
            ):
                clusters[-1].extend(grp)
                continue
        clusters.append(grp)

    def _route_clusters_distance(cl_list: list[list[Place]]) -> float:
        return sum(
            haversine_meters(
                cl_list[k][-1].lat,
                cl_list[k][-1].lng,
                cl_list[k + 1][0].lat,
                cl_list[k + 1][0].lng,
            )
            for k in range(len(cl_list) - 1)
        )

    # 2. Итеративное 2-opt и Or-opt распутывание промежуточных кластеров (сохраняя старт [0] и финиш [-1])
    improved = True
    while improved and len(clusters) > 3:
        improved = False
        base_dist = _route_clusters_distance(clusters)
        base_inv = _count_xy_inversions(clusters)
        best_dist = base_dist
        best_clusters: list[list[Place]] | None = None

        candidates: list[list[list[Place]]] = []
        for i in range(1, len(clusters) - 1):
            rem = clusters[:i] + clusters[i + 1 :]
            for ins in range(1, len(rem)):
                if ins != i:
                    candidates.append(rem[:ins] + [clusters[i]] + rem[ins:])
        for i in range(1, len(clusters) - 2):
            for j in range(i + 1, len(clusters) - 1):
                candidates.append(
                    clusters[:i]
                    + list(reversed(clusters[i : j + 1]))
                    + clusters[j + 1 :]
                )

        for cand_cl in candidates:
            d_val = _route_clusters_distance(cand_cl)
            saving_m = base_dist - d_val
            cand_inv = _count_xy_inversions(cand_cl)
            threshold_m = 15_000.0 if cand_inv > base_inv else 500.0
            if saving_m > threshold_m and d_val < best_dist:
                best_dist = d_val
                best_clusters = cand_cl

        if best_clusters is not None:
            clusters = best_clusters
            improved = True

    new_active = [p for cl in clusters for p in cl]
    if [p.id for p in active] == [p.id for p in new_active]:
        return False

    # 3. Встраиваем неактивные/пропущенные точки дня сразу после их связанной активной точки/кластера
    inactive = [p for p in day_places if p.id not in used_active_ids]
    attached_after: dict[int, list[Place]] = {p.id: [] for p in new_active}
    prepend_before_all: list[Place] = []

    for inact in inactive:
        inact_bnum = extract_base_num_tuple(inact.name)
        target_active_id: int | None = None

        if getattr(inact, "linked_place_id", None) in attached_after:
            target_active_id = int(inact.linked_place_id)
        if target_active_id is None and inact_bnum is not None:
            same_bnum_matches = [
                ap.id
                for ap in new_active
                if extract_base_num_tuple(ap.name) == inact_bnum
            ]
            if same_bnum_matches:
                target_active_id = same_bnum_matches[-1]
            else:
                le_bnum_matches = [
                    ap.id
                    for ap in new_active
                    if (extract_base_num_tuple(ap.name) or (999, 999))
                    <= inact_bnum
                ]
                if le_bnum_matches:
                    target_active_id = le_bnum_matches[-1]

        if target_active_id is None:
            orig_idx = next(
                idx for idx, pl in enumerate(day_places) if pl.id == inact.id
            )
            prev_active = [
                pl.id
                for pl in day_places[:orig_idx]
                if pl.id in attached_after
            ]
            if prev_active:
                target_active_id = prev_active[-1]

        if target_active_id is not None and target_active_id in attached_after:
            attached_after[target_active_id].append(inact)
        else:
            prepend_before_all.append(inact)

    final_ordered: list[Place] = list(prepend_before_all)
    for ap in new_active:
        final_ordered.append(ap)
        final_ordered.extend(attached_after.get(ap.id, []))

    for idx, pl in enumerate(final_ordered, start=1):
        pl.sort_order = idx
    db.flush()

    return [p.id for p in final_ordered] != orig_ids
