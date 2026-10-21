"""Модуль анализа иконок `<styleUrl>`, веток альтернатив (`ОПЦ 1` vs `ОПЦ 2`) и связки «Парковка -> Пешком к объекту».

Выполняет при импорте KML:
1. Распознавание кодов иконок Google My Maps (`#icon-1644` -> `parking`, `#icon-1538` -> `waypoint`, и т.д.).
2. Группировку альтернативных веток (`branch_group`, `branch_option`) с автоматическим включением
   ПЕРВОЙ опции (`branch_option == 1` или вариант `а`) в маршрут по умолчанию (`is_active_in_route = True`),
   включая все входящие в ветку транзитные точки трассы (`2.5а–2.5д`).
3. Связывание парковок (`layer_category == "parking"`) с объектами в радиусе < 800 м (`linked_place_id`),
   выстраивание порядка `Парковка (driving) -> Объект (walking)` и установку `transport_mode = "walking"`
   для пешеходных зон и перехода `1.1. Аэропорт -> 1.1a. EDENcars`.
"""

import re
from typing import Any

ICON_CODE_RE = re.compile(r"icon-(\d{4})", re.IGNORECASE)
EXPLICIT_OPT_NUM_RE = re.compile(
    r"(?:\bопц(?:ия)?|\bвариант|\boption)\s*(\d+)", re.IGNORECASE
)

# Карта кодов иконок Google My Maps -> базовый слой PlaceLayer
GOOGLE_MY_MAPS_ICON_TO_LAYER: dict[str, str] = {
    "1644": "parking",
    "1577": "meal",
    "1534": "meal",
    "1567": "snack",
    "1535": "viewpoint",
    "1502": "viewpoint",
    "1523": "viewpoint",
    "1580": "viewpoint",
    "1602": "hotel",
    "1538": "waypoint",
    "1528": "waypoint",
    "1739": "waypoint",
    "1899": "waypoint",
    "1598": "attraction",
    "1521": "attraction",
    "1720": "attraction",
    "1596": "attraction",
    "1643": "attraction",
    "1892": "attraction",
    "1504": "logistics",
    "1741": "logistics",
    "1684": "logistics",
    "1697": "entertainment",
    "1832": "entertainment",
    "1507": "entertainment",
    "1766": "snack",
}

SUFFIX_TO_OPTION_INDEX: dict[str, int] = {
    "a": 1,
    "а": 1,
    "b": 2,
    "б": 2,
    "c": 3,
    "в": 3,
    "d": 4,
    "г": 4,
    "e": 5,
    "д": 5,
}


def parse_kml_style_icon(style_url: str | None) -> tuple[str | None, str | None]:
    """Извлекает 4-значный код иконки из `<styleUrl>` и соответствующий слой `PlaceLayer`.

    Args:
        style_url (str | None): Строка `<styleUrl>` из KML (например, `'#icon-1644-1A237E'`).

    Returns:
        tuple[str | None, str | None]: `(icon_code, mapped_layer_slug)`.
    """
    if not style_url:
        return None, None
    m = ICON_CODE_RE.search(style_url)
    if not m:
        return None, None
    code = m.group(1)
    return code, GOOGLE_MY_MAPS_ICON_TO_LAYER.get(code)


def extract_explicit_branch_option(name: str) -> int | None:
    """Извлекает явный номер ветки из названия (`'ОПЦ 1'`, `'ОПЦ 2'`, `'Вариант 1'`)."""
    m = EXPLICIT_OPT_NUM_RE.search(name)
    if not m:
        return None
    return int(m.group(1))


def assign_branches_and_defaults(
    items: list[dict[str, Any]],
    day_number: int,
    folder_cat: str,
    haversine_fn,
) -> None:
    """Формирует группы альтернативных веток (`branch_group`, `branch_option`) и связывает парковки с объектами.

    Правила:
    1. Явные ветки `ОПЦ 1` vs `ОПЦ 2` внутри дня объединяются общим `branch_group`
       (для Дня 2 — `'day2_gorge_vs_lake'`, иначе `'day{N}_opt_branch'`).
       ВСЕ точки `branch_option == 1` (включая транзитные трассы `2.5а`, `2.5б`, `2.5д`)
       получают `is_active_in_route = True` по умолчанию, а `branch_option >= 2` — `False`.
    2. Связка «Парковка -> Пешком к объекту»:
       - Если в группе `X.Y` или в радиусе < 800 м есть парковка (`layer_category == "parking"`) и целевой объект:
         * Первая (основная) парковка ставится перед объектом (`transport_mode = "driving"`),
         * Сам объект получает `transport_mode = "walking"`,
         * Между ними проставляется связь `linked_partner_idx`.
         * Дополнительные/запасные парковки того же объекта (`3.1б`, `4.6б`, `4.6в`, `6.2б..г`, `6.7б`)
           получают `is_active_in_route = False` и `is_optional = True`.
    3. Буквенные альтернативы одного шага (`X.Yа`, `X.Yб`, `X.Yв`), не являющиеся связкой «парковка + объект»,
       получают `branch_group = f"day{day_number}_branch_{bnum}"` и `branch_option = 1, 2, ...`,
       причем первая опция (`branch_option == 1`, вариант `а`) ВСЕГДА включена (`is_active_in_route = True`).
    """
    # Шаг 1: Явные ветки ОПЦ 1 vs ОПЦ 2 (например 2.5а–2.5д и 2.6)
    explicit_opt_items = [
        it for it in items if extract_explicit_branch_option(it["name"]) is not None
    ]
    if explicit_opt_items:
        b_group_name = (
            "day2_gorge_vs_lake"
            if day_number == 2
            else f"day{day_number or 1}_opt_branch"
        )
        for it in explicit_opt_items:
            opt_num = extract_explicit_branch_option(it["name"]) or 1
            it["sem"]["branch_group"] = b_group_name
            it["sem"]["branch_option"] = opt_num
            it["sem"]["is_optional"] = True
            it["sem"]["is_active_in_route"] = opt_num == 1

    # Шаг 2: Группировка по базовому номеру X.Y
    by_base_num: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        bnum = it["base_num"]
        if bnum and it["sem"].get("branch_group") is None:
            by_base_num.setdefault(bnum, []).append(it)

    for bnum, group in by_base_num.items():
        if len(group) < 2:
            continue

        # Переход в начале/конце маршрута (напр., Аэропорт -> прокат авто): пешком ТОЛЬКО если расстояние <= 600 м
        if bnum == "1.1" or any("edencars" in g["name"].lower() for g in group):
            for idx_g, g in enumerate(group):
                g["sem"]["is_active_in_route"] = True
                if idx_g > 0:
                    dist_m = haversine_fn(
                        group[0]["lat"], group[0]["lng"], g["lat"], g["lng"]
                    )
                    g["sem"]["transport_mode"] = (
                        "walking" if dist_m <= 600.0 else "driving"
                    )
                    g["linked_partner_item"] = group[0]
                    group[0]["linked_partner_item"] = g
            continue

        parkings = [g for g in group if g["sem"]["layer_category"] == "parking"]
        non_parkings = [g for g in group if g["sem"]["layer_category"] != "parking"]

        if parkings and non_parkings:
            # Связка Парковка -> Объект внутри одного номера X.Y (напр. 1.5 + 1.5a, 1.9а + 1.9б, 3.1а + 3.1, 6.1 + 6.1а, 7.2 + 7.2а)
            main_obj = non_parkings[0]
            primary_park = parkings[0]
            main_active = main_obj["sem"]["is_active_in_route"]

            primary_park["linked_partner_item"] = main_obj
            main_obj["linked_partner_item"] = primary_park
            primary_park["sem"]["transport_mode"] = "driving"

            # Если целевой объект активен в маршруте, его основная парковка ОБЯЗАНА быть активной,
            # чтобы машина доехала до парковки, а пеший переход считался только от парковки до объекта!
            if main_active:
                primary_park["sem"]["is_active_in_route"] = True
                main_obj["sem"]["transport_mode"] = "walking"
            else:
                primary_park["sem"]["is_active_in_route"] = False
                main_obj["sem"]["transport_mode"] = "walking"

            # Запасные парковки (вторая, третья) отключаем по умолчанию
            for extra_p in parkings[1:]:
                extra_p["sem"]["is_active_in_route"] = False
                extra_p["sem"]["is_optional"] = True
                extra_p["linked_partner_item"] = main_obj

            # Остальные не-парковочные подпункты (напр. 4.3а, 4.3б, 4.3г вокруг Спишского Града или 4.7а, 4.7б в Бардейове)
            for extra_np in non_parkings[1:]:
                if extra_np["sem"].get("is_optional"):
                    extra_np["sem"]["is_active_in_route"] = False
                else:
                    # Внутри старого города (4.7а, 4.8в) — пешком и активны
                    if haversine_fn(main_obj["lat"], main_obj["lng"], extra_np["lat"], extra_np["lng"]) <= 600.0:
                        extra_np["sem"]["transport_mode"] = "walking"
            continue

        if len(parkings) >= 2 and not non_parkings:
            # Несколько парковок одного номера (например 4.6а, 4.6б, 4.6в в Бардейове)
            parkings[0]["sem"]["is_active_in_route"] = True
            for extra_p in parkings[1:]:
                extra_p["sem"]["is_active_in_route"] = False
                extra_p["sem"]["is_optional"] = True
            continue

        # Альтернативные варианты (например 1.7а/б/в, 2.1а/б, 2.3а/б, 2.8а/б, 3.6а/б, 3.14а/б, 5.1a/б, 5.3а/б/в, 5.8а/б/в, 5.10а/б)
        b_group = f"day{day_number or 1}_branch_{bnum.replace('.', '_')}"
        for idx_g, g in enumerate(group, start=1):
            suf = g["suffix"]
            opt_idx = SUFFIX_TO_OPTION_INDEX.get(suf, idx_g)
            # Если в группе несколько точек с одной опцией или без суффикса, нумеруем по порядку
            if sum(1 for x in group if SUFFIX_TO_OPTION_INDEX.get(x["suffix"], 0) == opt_idx) > 1:
                opt_idx = idx_g
            g["sem"]["branch_group"] = b_group
            g["sem"]["branch_option"] = opt_idx
            # Первая опция (вариант 1 / 'а') ВСЕГДА включена по умолчанию!
            g["sem"]["is_active_in_route"] = opt_idx == 1

    # Шаг 3: Связка парковок без общего номера, находящихся < 800 м от соседнего объекта, и перестановка Парковка -> Объект
    _reorder_and_link_nearby_parkings(items, day_number, folder_cat, haversine_fn)


def _reorder_and_link_nearby_parkings(
    items: list[dict[str, Any]],
    day_number: int,
    folder_cat: str,
    haversine_fn,
) -> None:
    """Выстраивает порядок `Парковка -> Пешком -> Объект` и назначает `transport_mode = "walking"` для пеших зон."""
    # Если основная парковка идет СРАЗУ ПОСЛЕ своего связанного объекта (напр. 1.4 -> 1.4а, 1.5 -> 1.5a, 6.1 -> 6.1а, 7.2 -> 7.2а, 7.6 -> 7.6а),
    # меняем их местами в списке (независимо от того, активна ли пара прямо сейчас),
    # чтобы маршрут всегда строился: Авто до Парковки -> Пешком к Объекту!
    i = 0
    while i < len(items) - 1:
        cur_it = items[i]
        nxt_it = items[i + 1]
        if (
            cur_it.get("linked_partner_item") is nxt_it
            and cur_it["sem"]["layer_category"] != "parking"
            and nxt_it["sem"]["layer_category"] == "parking"
        ):
            items[i], items[i + 1] = nxt_it, cur_it
            i += 2
            continue
        i += 1

    # Пересчитываем sort_order (idx) после перестановки Парковка -> Объект
    for new_idx, it in enumerate(items, start=1):
        it["idx"] = new_idx

    # Связываем одиночные парковки (< 800 м) со следующим/предыдущим объектом и отмечаем пешие переходы внутри старого города
    prev_active: dict[str, Any] | None = None
    for idx_pos, it in enumerate(items):
        cat = it["sem"]["layer_category"]
        if day_number == 0 and folder_cat != "main":
            it["sem"]["is_active_in_route"] = False

        # Подряд идущие парковки без номеров (например, Бесплатная парковка + Парковка 2)
        if (
            cat == "parking"
            and prev_active is not None
            and prev_active["sem"]["layer_category"] == "parking"
            and not it["base_num"]
        ):
            it["sem"]["is_active_in_route"] = False
            it["sem"]["is_optional"] = True

        # Если парковка близко (< 800 м) к следующему активному замку/достопримечательности, связываем их
        if cat == "parking" and it.get("linked_partner_item") is None and idx_pos + 1 < len(items):
            nxt = items[idx_pos + 1]
            if (
                nxt["sem"]["layer_category"] != "parking"
                and haversine_fn(it["lat"], it["lng"], nxt["lat"], nxt["lng"]) <= 800.0
            ):
                it["linked_partner_item"] = nxt
                nxt["linked_partner_item"] = it
                nxt["sem"]["transport_mode"] = "walking"
                if nxt["sem"]["is_active_in_route"]:
                    it["sem"]["is_active_in_route"] = True

        # Пешеходные переходы между близкими точками (< 550 м) внутри старых городов или от парковки
        if (
            prev_active is not None
            and it["sem"]["is_active_in_route"]
            and cat not in ("parking", "waypoint")
            and it["sem"]["transport_mode"] != "pass_through"
        ):
            dist_from_prev = haversine_fn(
                prev_active["lat"], prev_active["lng"], it["lat"], it["lng"]
            )
            if (
                prev_active["sem"]["layer_category"] == "parking"
                and dist_from_prev <= 800.0
            ):
                it["sem"]["transport_mode"] = "walking"
            elif (
                dist_from_prev <= 550.0
                and prev_active["sem"]["layer_category"] != "waypoint"
                and not any(
                    pw in it["name"].lower()
                    for pw in ("паркинг", "парковка", "parkovisko")
                )
            ):
                it["sem"]["transport_mode"] = "walking"
            elif it["sem"]["transport_mode"] == "walking" and dist_from_prev > 2000.0:
                # Защита от междугородних пеших переходов (> 2 км): если парковки перед точкой нет, едем на транспорте
                it["sem"]["transport_mode"] = "driving"

        if it["sem"]["is_active_in_route"]:
            prev_active = it
