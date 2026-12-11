"""Модуль расчета свободного графика дня (без обязательного `day_start_time`) и обратных дедлайнов (`Hard Anchors`).

Реализует:
1. Определение окна доступности первого и последнего дня поездки по подтвержденным рейсам/поездам (`bookings`):
   - В первый день прилета: `earliest_available_min = arrival_time + arrival_buffer_min` (`60` мин для рейса, `25` мин для поезда/парома);
   - В последний день вылета: жесткий дедлайн выезда в аэропорт/на вокзал `departure_deadline_min = flight_departure - departure_buffer_min`
     (по умолчанию `150` мин / 2.5 часа до вылета рейса, `60` мин до поезда).
2. Обратный расчет (`latest_exit_time`, `must_finish_by`, `deadline_hint`) для всех свободных точек, стоящих в плане дня
   ПЕРЕД точкой с жестким слотом `fixed_time_slot = T_fixed` или перед дедлайном выезда на рейс вылета:
   - Вычитает из `T_fixed` сумму времени переходов `RouteLeg` и заданных `planned_duration_min`;
   - Проверяет, успевает ли точка до слота вообще открыться до своего `latest_entry_min` (если объект открывается позже,
     формирует предупреждение конфликта `cannot_fit_before_slot`).
3. Прямое ориентировочное окно `flexible_window_hint = "после HH:MM"` для свободных точек, стоящих ПОСЛЕ жесткого слота.
"""

import re
from typing import Any, Optional
from sqlalchemy.orm import Session

from app.models import Booking, DayStop, Place, RouteLeg, TripDay
from app.services.city_weather_and_layers import (
    parse_place_logistics,
    weekday_code_for_date,
)
from app.services.routing import minutes_to_hhmm, parse_hhmm_to_minutes

DEFAULT_FLIGHT_ARRIVAL_BUFFER_MIN = 60
DEFAULT_TRAIN_ARRIVAL_BUFFER_MIN = 25
DEFAULT_FLIGHT_DEPARTURE_BUFFER_MIN = 150
DEFAULT_TRAIN_DEPARTURE_BUFFER_MIN = 60


def _parse_iso_time_min(iso_str: Optional[str]) -> Optional[int]:
    """Извлекает время `HH:MM` в минутах от полуночи из `YYYY-MM-DDTHH:MM`, игнорируя заглушки `00:00`/`23:59`."""
    raw = str(iso_str or "").strip()
    if "T" not in raw:
        return None
    hhmm = raw.split("T", 1)[1][:5]
    if not re.match(r"^\d{2}:\d{2}$", hhmm) or hhmm in ("00:00", "23:59"):
        return None
    return parse_hhmm_to_minutes(hhmm)


def resolve_day_transport_bounds(
    db: Session,
    trip_day: TripDay,
    total_days_count: int,
    departure_buffer_min: Optional[int] = None,
    arrival_buffer_min: Optional[int] = None,
) -> dict[str, Any]:
    """Определяет ограничения начала и конца дня по подтвержденным авиарейсам/поездам в первый и последний день поездки."""
    day_transports = (
        db.query(Booking)
        .filter(
            Booking.status == "confirmed",
            Booking.booking_type.in_(("flight", "train", "ferry")),
        )
        .order_by(Booking.start_datetime.asc(), Booking.id.asc())
        .all()
    )
    matching = [
        bk
        for bk in day_transports
        if str(bk.start_datetime or "")[:10] == trip_day.trip_date
        or str(bk.end_datetime or "")[:10] == trip_day.trip_date
    ]

    earliest_start_min: Optional[int] = None
    earliest_start_label: Optional[str] = None
    departure_deadline_min: Optional[int] = None
    departure_deadline_label: Optional[str] = None
    departure_booking_title: Optional[str] = None

    if not matching:
        return {
            "earliest_start_min": None,
            "earliest_start_time": None,
            "earliest_start_label": None,
            "departure_deadline_min": None,
            "departure_deadline_time": None,
            "departure_deadline_label": None,
        }

    is_first_day = trip_day.day_number == 1
    is_last_day = total_days_count > 1 and trip_day.day_number == total_days_count

    if is_first_day:
        arr_bk = matching[0]
        arr_time_min = (
            _parse_iso_time_min(arr_bk.end_datetime)
            if str(arr_bk.end_datetime or "")[:10] == trip_day.trip_date
            else None
        ) or _parse_iso_time_min(arr_bk.start_datetime)
        if arr_time_min is not None:
            buf = (
                arrival_buffer_min
                if arrival_buffer_min is not None
                else (
                    DEFAULT_FLIGHT_ARRIVAL_BUFFER_MIN
                    if arr_bk.booking_type == "flight"
                    else DEFAULT_TRAIN_ARRIVAL_BUFFER_MIN
                )
            )
            earliest_start_min = min(23 * 60 + 59, arr_time_min + buf)
            earliest_start_label = (
                f"Доступно после прилета «{arr_bk.title}» (~{minutes_to_hhmm(earliest_start_min)})"
            )

    if is_last_day or (total_days_count == 1 and len(matching) >= 1):
        dep_bk = matching[-1]
        if str(dep_bk.start_datetime or "")[:10] == trip_day.trip_date:
            dep_time_min = _parse_iso_time_min(dep_bk.start_datetime)
            if dep_time_min is not None and not (is_first_day and total_days_count > 1):
                buf = (
                    departure_buffer_min
                    if departure_buffer_min is not None
                    else (
                        DEFAULT_FLIGHT_DEPARTURE_BUFFER_MIN
                        if dep_bk.booking_type == "flight"
                        else DEFAULT_TRAIN_DEPARTURE_BUFFER_MIN
                    )
                )
                departure_deadline_min = max(0, dep_time_min - buf)
                departure_booking_title = dep_bk.title
                hub_word = "аэропорт" if dep_bk.booking_type == "flight" else "вокзал"
                departure_deadline_label = (
                    f"Выезд в {hub_word} не позже {minutes_to_hhmm(departure_deadline_min)} "
                    f"(рейс «{dep_bk.title}» в {minutes_to_hhmm(dep_time_min)})"
                )

    return {
        "earliest_start_min": earliest_start_min,
        "earliest_start_time": (
            minutes_to_hhmm(earliest_start_min) if earliest_start_min is not None else None
        ),
        "earliest_start_label": earliest_start_label,
        "departure_deadline_min": departure_deadline_min,
        "departure_deadline_time": (
            minutes_to_hhmm(departure_deadline_min)
            if departure_deadline_min is not None
            else None
        ),
        "departure_deadline_label": departure_deadline_label,
        "departure_booking_title": departure_booking_title,
    }


def compute_backward_and_forward_anchor_hints(
    stops: list[DayStop],
    ordered_legs: list[RouteLeg],
    places_by_id: dict[int, Place],
    trip_date_str: str,
    transport_bounds: dict[str, Any],
) -> list[dict[str, Any]]:
    """Вычисляет для каждой остановки дня обратный дедлайн `latest_exit_time` перед жестким слотом/рейсом и окно `после HH:MM`."""
    n = len(stops)
    if n == 0:
        return []

    wd_code = weekday_code_for_date(trip_date_str)
    earliest_day_min: Optional[int] = transport_bounds.get("earliest_start_min")
    dep_deadline_min: Optional[int] = transport_bounds.get("departure_deadline_min")
    dep_title: Optional[str] = transport_bounds.get("departure_booking_title")

    results: list[dict[str, Any]] = [
        {
            "latest_exit_time": None,
            "must_finish_by": None,
            "deadline_hint": None,
            "flexible_window_hint": None,
            "extra_warnings": [],
        }
        for _ in range(n)
    ]

    # Список жестких временных якорей справа: (anchor_stop_index_or_end, anchor_time_min, anchor_reason_text, target_title)
    # Если у точки k задан fixed_time_slot = T_k, то все точки i < k обязаны завершиться вовремя, чтобы дойти до k к T_k.
    hard_anchors: list[tuple[int, int, str, str | None]] = []
    for idx, st in enumerate(stops):
        if st.fixed_time_slot and ":" in st.fixed_time_slot:
            t_min = parse_hhmm_to_minutes(st.fixed_time_slot)
            st_pl = places_by_id.get(st.place_id) if st.place_id else None
            target_name = st_pl.name if st_pl else None
            hard_anchors.append((idx, t_min, f"слоту {st.fixed_time_slot}", target_name))

    # Дедлайн выезда в аэропорт/на вокзал в финальный день:
    # - если последняя точка дня (stops[n-1]) является якорем аэропорта/вокзала вылета (anchor_end),
    #   дедлайн выезда из последней дневной точки к аэропорту равен dep_deadline_min (время выезда в аэропорт за 150 мин до рейса),
    #   поэтому якорь привязан к позиции (n - 1) без лишнего вычитания последнего перехода!
    if dep_deadline_min is not None:
        has_trailing_hub_anchor = n > 0 and stops[n - 1].stop_role == "anchor_end"
        dep_anchor_pos = (n - 1) if has_trailing_hub_anchor else n
        reason = (
            f"выезду на рейс «{dep_title}» ({minutes_to_hhmm(dep_deadline_min)})"
            if dep_title
            else f"выезду в аэропорт ({minutes_to_hhmm(dep_deadline_min)})"
        )
        hard_anchors.append((dep_anchor_pos, dep_deadline_min, reason, None))

    # 1. Обратный проход от каждого жесткого якоря к предыдущим свободным точкам
    prev_anchor_idx = -1
    for anchor_idx, anchor_min, reason_label, target_name in hard_anchors:
        running_deadline = anchor_min
        upper = anchor_idx - 1
        for i in range(upper, prev_anchor_idx, -1):
            # Вычитаем время перехода от точки i к точке i+1 (если i+1 существует и не является самим якорем аэропорта вылета, где anchor_min уже является временем ВЫЕЗДА в аэропорт)
            leg_dur_to_next = 0
            is_dep_hub_anchor = (
                dep_deadline_min is not None
                and anchor_min == dep_deadline_min
                and anchor_idx == n - 1
                and stops[anchor_idx].stop_role == "anchor_end"
            )
            if i < n - 1 and not (is_dep_hub_anchor and i == anchor_idx - 1):
                leg_dur_to_next = int(ordered_legs[i].duration_min or 0)
                running_deadline -= leg_dur_to_next

            # Теперь running_deadline — самое позднее время ВЫХОДА (latest_exit_time) из точки i
            latest_exit_m = running_deadline
            dur_i = int(stops[i].planned_duration_min or 0)
            latest_arrival_m = latest_exit_m - dur_i

            if not stops[i].fixed_time_slot:
                exit_hhmm = minutes_to_hhmm(max(0, latest_exit_m))
                results[i]["latest_exit_time"] = exit_hhmm
                results[i]["must_finish_by"] = exit_hhmm

                # Спокойную информационную подсказку выхода выводим ТОЛЬКО на одной остановке,
                # стоящей непосредственно перед точкой с fixed_time_slot (или на финальной точке перед выездом в аэропорт),
                # чтобы не спамить одинаковыми плашками на все карточки дня подряд!
                if i == anchor_idx - 1:
                    if anchor_idx < n and target_name:
                        slot_str = stops[anchor_idx].fixed_time_slot or minutes_to_hhmm(anchor_min)
                        results[i]["deadline_hint"] = (
                            f"Выйти к «{target_name}» не позже {exit_hhmm} "
                            f"(~{leg_dur_to_next} мин в пути к слоту {slot_str})"
                        )
                    else:
                        results[i]["deadline_hint"] = (
                            f"Выйти не позже {exit_hhmm}, чтобы успеть к {reason_label}"
                        )

                # Проверяем физическую помещаемость точки i перед якорем:
                # а) по времени открытия объекта в этот день недели
                pl_obj = places_by_id.get(stops[i].place_id) if stops[i].place_id else None
                if pl_obj is not None:
                    log = parse_place_logistics(pl_obj)
                    windows = log.weekly_hours.get(wd_code) or []
                    if windows:
                        earliest_open = min(parse_hhmm_to_minutes(w.open_time) for w in windows)
                        if earliest_open > latest_arrival_m:
                            results[i]["extra_warnings"].append(
                                {
                                    "code": "cannot_fit_before_slot",
                                    "opens_at": minutes_to_hhmm(earliest_open),
                                    "deadline_min": latest_arrival_m,
                                    "message": (
                                        f"Объект открывается в {minutes_to_hhmm(earliest_open)} и не помещается "
                                        f"до дедлайна входа {minutes_to_hhmm(max(0, latest_arrival_m))} (к {reason_label})"
                                    ),
                                }
                            )
                # б) по времени прилета рейса в День 1
                if earliest_day_min is not None and earliest_day_min > latest_arrival_m:
                    results[i]["extra_warnings"].append(
                        {
                            "code": "cannot_fit_before_slot",
                            "deadline_min": latest_arrival_m,
                            "message": (
                                f"С учетом прилета (~{minutes_to_hhmm(earliest_day_min)}) точка не помещается "
                                f"перед дедлайном {exit_hhmm} (к {reason_label})"
                            ),
                        }
                    )

            running_deadline = latest_arrival_m

        # Также проверяем сам жесткий слот на конфликт с прилетом в День 1 или вылетом в последний день
        if anchor_idx < n:
            if earliest_day_min is not None and anchor_min < earliest_day_min:
                results[anchor_idx]["extra_warnings"].append(
                    {
                        "code": "before_flight_arrival",
                        "deadline_min": anchor_min,
                        "message": (
                            f"Слот {minutes_to_hhmm(anchor_min)} стоит раньше доступного времени после прилета "
                            f"(~{minutes_to_hhmm(earliest_day_min)})"
                        ),
                    }
                )
            if dep_deadline_min is not None:
                st_dur = int(stops[anchor_idx].planned_duration_min or 0)
                if anchor_min + st_dur > dep_deadline_min:
                    results[anchor_idx]["extra_warnings"].append(
                        {
                            "code": "after_airport_departure_deadline",
                            "deadline_min": dep_deadline_min,
                            "message": (
                                f"Визит в {minutes_to_hhmm(anchor_min)} пересекает дедлайн выезда на рейс "
                                f"({minutes_to_hhmm(dep_deadline_min)})"
                            ),
                        }
                    )
            prev_anchor_idx = anchor_idx

    # 2. Прямой ориентир «после HH:MM» для свободных точек, идущих ПОСЛЕ жесткого слота (или после прилета в День 1)
    forward_floor_min: Optional[int] = earliest_day_min
    for idx, st in enumerate(stops):
        if st.fixed_time_slot and ":" in st.fixed_time_slot:
            slot_m = parse_hhmm_to_minutes(st.fixed_time_slot)
            dur_m = int(st.planned_duration_min or 0)
            forward_floor_min = slot_m + dur_m
        elif forward_floor_min is not None:
            if idx > 0:
                forward_floor_min += int(ordered_legs[idx - 1].duration_min or 0)
            results[idx]["flexible_window_hint"] = f"после {minutes_to_hhmm(forward_floor_min)}"
            if st.planned_duration_min:
                forward_floor_min += int(st.planned_duration_min)

    return results
