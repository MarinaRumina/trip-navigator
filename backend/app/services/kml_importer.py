"""Сервис умного семантического импорта KML-карт из Google My Maps.

Обеспечивает:
- Очистку стартовых демо-точек (`INITIAL_SLOVAKIA_PLACES`) при импорте реального маршрута.
- Определение `day_number` строго по слоям `<Folder>` и `sort_order` по порядку точек внутри `<Folder>`.
- Семантический классификатор `analyze_place_semantics(name, description)`:
  * `[СТАРТ]`, `Аэропорт`, `Letisko`, `[МАШИНА]`, `EDENcars`, `[ФИНИШ]` -> `0 мин`, `requires_daylight=False`.
  * Парковки -> `0 мин`, `requires_daylight=False`.
  * Транзит / трассы -> `5 мин`, `requires_daylight=True`.
  * Фото-стопы / смотровые / мосты -> `20 мин`, `requires_daylight=True`.
  * Перекусы / колыбы / кафе -> `45 мин`, `layer_category="food"`, `requires_daylight=False`.
  * Ужины и вечерние прогулки -> `60 мин`, ночевки/отели -> `0 мин`, `requires_daylight=False`.
- Умную дедупликацию подпунктов (`1.5` и `1.5a`, `1.9а` и `1.9б`) и парковок в радиусе 800 м от объекта,
  чтобы автомобильный роутер OSRM не строил двойные петли к парковке и пешеходной зоне замка одновременно.
"""

import json
import re
import unicodedata
import xml.etree.ElementTree as ET
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
from typing import Any
from sqlalchemy.orm import Session

from app.models import Place

KML_NS = {"kml": "http://www.opengis.net/kml/2.2"}
PARKING_OBJECT_DEDUP_METERS = 800.0

DEMO_SEED_SLUGS = {
    "d1_bojnice_castle",
    "d1_cicmany_village",
    "d2_orava_castle",
    "d3_strbske_pleso",
    "food_sala_krajinka",
    "fun_besenova_thermal",
}

POINT_NUM_RE = re.compile(r"^\s*(\d+\.\d+)\s*([a-zA-Zа-яА-ЯёЁ])?(?:\.|\b)")


def slugify(value: str) -> str:
    """Преобразует название локации в безопасный файловый идентификатор (slug)."""
    value = unicodedata.normalize("NFKC", value).strip().lower()
    value = re.sub(r"[^\w\s-]", "", value)
    return re.sub(r"[-\s]+", "_", value)[:60] or "place"


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Вычисляет расстояние в метрах между двумя GPS-координатами по формуле гаверсинуса."""
    r = 6371000
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    a = (
        sin(dlat / 2) ** 2
        + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    )
    return 2 * r * asin(sqrt(a))


def extract_number_and_suffix(name: str) -> tuple[str | None, str]:
    """Извлекает базовый номер точки (например `'1.5'`) и буквенный суффикс (`'a'`, `'б'`).

    Args:
        name (str): Название точки из KML.

    Returns:
        tuple[str | None, str]: `(base_number, letter_suffix_lower)`.
    """
    m = POINT_NUM_RE.match(name)
    if not m:
        return None, ""
    return m.group(1), (m.group(2) or "").lower()


def extract_links_and_clean_text(
    raw_html: str, lat: float, lng: float, name: str
) -> tuple[list[dict[str, str]], str]:
    """Извлекает ссылки из HTML-описания KML и очищает текст для Markdown-заметки."""
    links: list[dict[str, str]] = []
    clean_text = raw_html or ""

    if raw_html:
        for match in re.finditer(
            r'<a[^>]+href=["\'](https?://[^"\']+)["\'][^>]*>(.*?)</a>',
            raw_html,
            re.I | re.S,
        ):
            url = match.group(1).strip()
            label = re.sub(r"<[^>]+>", "", match.group(2)).strip()
            links.append({"title": label or "Ссылка из карты", "url": url})

        existing_urls = {l["url"] for l in links}
        for url_match in re.finditer(r'(https?://[^\s<>"\']+)', raw_html):
            url = url_match.group(1).rstrip(".,;)")
            if url not in existing_urls:
                links.append({"title": "Внешняя ссылка", "url": url})
                existing_urls.add(url)

        clean_text = re.sub(r"<br\s*/?>", "\n", clean_text, flags=re.I)
        clean_text = re.sub(r"<[^>]+>", "", clean_text).strip()

    links.append(
        {
            "title": "Открыть в Google Maps",
            "url": f"https://www.google.com/maps/search/?api=1&query={lat},{lng}",
        }
    )
    return links, clean_text


def detect_day_and_category(
    folder_name: str, fallback_day: int = 0
) -> tuple[int, str]:
    """Определяет номер дня (1..N или 0) и базовую категорию слоя по названию папки `<Folder>`."""
    fname = folder_name.lower()
    day_match = re.search(r"(?:день|day)\s*(\d+)|^(\d+)\s*(?:день|day|\.)", fname)
    day_num = int(day_match.group(1) or day_match.group(2)) if day_match else 0

    if any(w in fname for w in ["еда", "колыб", "ресторан", "кафе", "обед", "food"]):
        return day_num, "food"
    if any(
        w in fname
        for w in ["развлеч", "сыр", "лошад", "терм", "активн", "мастер", "fun"]
    ):
        return day_num, "entertainment"
    if any(w in fname for w in ["ночлег", "отел", "апарт", "жилье", "hotel", "sleep"]):
        return day_num, "hotel"
    if any(w in fname for w in ["опци", "запас", "альтерн", "optional"]):
        return day_num, "optional"

    return (day_num or fallback_day), "main"


def analyze_place_semantics(
    name: str, description: str = "", folder_category: str = "main"
) -> dict[str, Any]:
    """Семантически анализирует название и описание точки (RU/SK/EN).

    Args:
        name (str): Название точки из KML.
        description (str): Очищенный текст описания точки.
        folder_category (str): Категория родительской папки `<Folder>`.

    Returns:
        dict[str, Any]: Словарь с ключами `layer_category`, `planned_duration_min`,
            `requires_daylight`, `is_active_in_route`, `semantic_group`.
    """
    n_low = name.lower()
    full_low = f"{n_low} {description.lower()}"

    is_optional = bool(
        re.search(r"\bопц|\bопция|альтернатив|\boptional\b", n_low)
        or ("по желанию" in n_low and not n_low.startswith("5.4б"))
        or folder_category == "optional"
    )

    is_start_or_finish = any(
        w in n_low
        for w in [
            "[старт",
            "аэропорт",
            "letisko",
            "[машина",
            "edencars",
            "[финиш",
            "возврат авто",
            "возврат машины",
        ]
    )

    is_parking = any(
        w in n_low for w in ["парковка", "паркинг", "parking", "parkovisko", "стоянка"]
    ) and not any(
        w in n_low for w in ["[прогулка", "[ужин", "[перекус", "[ночевка", "[сад"]
    )

    is_transit = (
        any(
            w in n_low
            for w in [
                "трасса",
                "проезд через",
                "проезд по",
                "проезд к",
                "[проезд",
                "переезд",
                "съезд",
                "серпантин",
                "дорога",
                "cesta",
            ]
        )
        and "cesta v čase" not in n_low
    )

    is_overnight = any(
        w in n_low
        for w in ["ночевка", "ночлег", "отель", "hotel", "penzión", "апартамент"]
    ) and not any(w in n_low for w in ["ужин", "перекус", "обед"])

    is_dinner_or_evening = any(
        w in n_low
        for w in ["ужин", "вечер", "площадь", "námestie", "гусиный", "husacie"]
    )

    is_food = any(
        w in n_low
        for w in [
            "перекус",
            "обед",
            "колыба",
            "koliba",
            "салаш",
            "salaš",
            "кафе",
            "котокафе",
            "café",
            "kafé",
            "kaviareň",
            "mačkafé",
            "ресторан",
            "reštaurácia",
            "шоколад",
            "сыр",
            "korbáčiky",
            "пир",
            "гусь",
            "медоварня",
            "пивовар",
            "pivovar",
        ]
    )

    is_viewpoint = any(
        w in n_low
        for w in [
            "фото",
            "вид на",
            "вид с",
            "смотровая",
            "vyhliadka",
            "viewpoint",
            "статуя",
            "памятник",
            "мост",
            "виадук",
            "viadukt",
            "аномалия",
            "окно в прошлое",
            "озеро",
            "водопад",
            "фонтан",
            "скульптур",
        ]
    )

    is_thermal = any(
        w in full_low
        for w in ["терм", "аквапарк", "thermal", "aquarelax", "bešeňová", "vrbov"]
    )

    if is_start_or_finish:
        duration, daylight, cat, group = 0, False, "main", "start_finish"
    elif is_parking:
        duration, daylight, cat, group = 0, False, "main", "parking"
    elif is_transit:
        duration, daylight, cat, group = 5, True, "main", "transit"
    elif is_overnight:
        duration, daylight, cat, group = 0, False, "hotel", "overnight"
    elif is_dinner_or_evening:
        cat = "food" if ("ужин" in n_low or "пир" in n_low) else "hotel"
        group = "dinner" if cat == "food" else "evening"
        duration, daylight = 60, False
    elif is_food or folder_category == "food":
        duration, daylight, cat, group = 45, False, "food", "food"
    elif is_viewpoint:
        duration, daylight, cat, group = 20, True, "main", "viewpoint"
    elif is_thermal:
        duration, daylight, cat, group = 60, False, "entertainment", "attraction"
    else:
        duration = 60
        daylight = folder_category not in ("hotel", "food", "entertainment")
        cat = folder_category if folder_category != "main" else "main"
        group = "attraction"

    if is_optional:
        cat = "optional"
        is_active = False
    else:
        is_active = folder_category not in ("optional", "entertainment")

    return {
        "layer_category": cat,
        "planned_duration_min": duration,
        "requires_daylight": daylight,
        "is_active_in_route": is_active,
        "semantic_group": group,
    }


def _deduplicate_folder_items(items: list[dict[str, Any]], day_number: int, folder_cat: str) -> None:
    """Деактивирует технические подпункты (`1.5a`), дубли парковок в радиусе 800 м и вторые альтернативы.

    1. Внутри группы с одинаковым базовым номером (`X.Y`, например `1.4` + `1.4а..в` или `1.9а` + `1.9б`):
       - Если есть точка без суффикса (`X.Y`) и она не парковка — активна только она, а все `X.Yа/б/в` получают `is_active_in_route = False`.
       - Если все точки группы имеют буквенный суффикс (`1.9а`, `1.9б`), активной выбирается первая не-парковочная точка с `duration > 0` (например `1.9б. [ПАРК / ДВОР] Замок Бойнице`), а парковка `1.9а` получает `is_active_in_route = False`.
    2. Любая парковка (`semantic_group == "parking"`), находящаяся в радиусе <= 800 м от активного не-парковочного объекта этого же дня, получает `is_active_in_route = False`, чтобы OSRM не строил петлю и на парковку, и в пешеходную зону замка.
    3. Подряд идущие однотипные парковки или ужины: активен только первый вариант.
    """
    by_base_num: dict[str, list[dict[str, Any]]] = {}
    for it in items:
        bnum = it["base_num"]
        if bnum:
            by_base_num.setdefault(bnum, []).append(it)

    for bnum, group in by_base_num.items():
        if len(group) < 2:
            continue
        active_candidates = [g for g in group if g["sem"]["is_active_in_route"]]
        if not active_candidates:
            continue

        # Ищем главную точку без буквенного суффикса (например 1.5 или 3.1), которая не является парковкой
        exact_main = next(
            (
                g
                for g in active_candidates
                if g["suffix"] == "" and g["sem"]["semantic_group"] != "parking"
            ),
            None,
        )
        # Иначе берем первую не-парковочную точку с временем осмотра > 0 (например 1.9б вместо парковки 1.9а)
        best_non_parking = next(
            (
                g
                for g in active_candidates
                if g["sem"]["semantic_group"] != "parking"
                and g["sem"]["planned_duration_min"] > 0
            ),
            None,
        )
        winner = exact_main or best_non_parking or active_candidates[0]

        for g in group:
            if g is not winner:
                g["sem"]["is_active_in_route"] = False
                if g["sem"]["semantic_group"] in ("dinner", "food", "viewpoint"):
                    g["sem"]["layer_category"] = "optional"

    # Отключаем парковки в радиусе 800 м от любого активного объекта дня (кроме самой парковки)
    active_objects = [
        it
        for it in items
        if it["sem"]["is_active_in_route"]
        and it["sem"]["semantic_group"] != "parking"
    ]
    for it in items:
        if it["sem"]["semantic_group"] == "parking" and it["sem"]["is_active_in_route"]:
            near_object = any(
                haversine_meters(it["lat"], it["lng"], obj["lat"], obj["lng"])
                <= PARKING_OBJECT_DEDUP_METERS
                for obj in active_objects
            )
            if near_object:
                it["sem"]["is_active_in_route"] = False

    # Подряд идущие парковки или ужины без номеров
    prev_group: str | None = None
    for it in items:
        cur_group = it["sem"]["semantic_group"]
        if cur_group in ("parking", "dinner", "food") and prev_group == cur_group:
            it["sem"]["layer_category"] = "optional"
            it["sem"]["is_active_in_route"] = False
        if day_number == 0 and folder_cat != "main":
            it["sem"]["is_active_in_route"] = False
        prev_group = cur_group


def import_kml_to_trip(
    db: Session,
    trip_dir: Path,
    kml_bytes: bytes,
    updated_by: str = "System",
) -> dict[str, int]:
    """Импортирует KML-файл в БД поездки с семантическим анализом и дедупликацией подпунктов."""
    trip_dir.mkdir(parents=True, exist_ok=True)
    places_dir = trip_dir / "places"
    places_dir.mkdir(parents=True, exist_ok=True)
    (trip_dir / "source_map.kml").write_bytes(kml_bytes)

    for demo_place in db.query(Place).filter(Place.slug.in_(DEMO_SEED_SLUGS)).all():
        db.delete(demo_place)
    db.flush()

    root = ET.fromstring(kml_bytes)
    pre_existing = list(db.query(Place).all())
    matched_ids: set[int] = set()
    all_slugs: set[str] = {p.slug for p in pre_existing}

    stats = {"created": 0, "updated": 0, "total_parsed": 0}
    day_folder_seq = 0

    for folder in root.findall(".//kml:Folder", KML_NS):
        folder_name_el = folder.find("kml:name", KML_NS)
        folder_name = (
            folder_name_el.text.strip()
            if folder_name_el is not None and folder_name_el.text
            else "Основной"
        )
        raw_day, folder_cat = detect_day_and_category(folder_name, fallback_day=0)
        if raw_day > 0:
            day_number = raw_day
            day_folder_seq = max(day_folder_seq, raw_day)
        elif folder_cat == "main":
            day_folder_seq += 1
            day_number = day_folder_seq
        else:
            day_number = 0

        parsed_items: list[dict[str, Any]] = []
        for idx, pm in enumerate(folder.findall("kml:Placemark", KML_NS), start=1):
            name_el = pm.find("kml:name", KML_NS)
            coord_el = pm.find(".//kml:Point/kml:coordinates", KML_NS)
            if name_el is None or coord_el is None or not coord_el.text:
                continue

            name = name_el.text.strip()
            parts = coord_el.text.strip().split(",")
            if len(parts) < 2:
                continue
            lng, lat = float(parts[0]), float(parts[1])

            desc_el = pm.find("kml:description", KML_NS)
            raw_desc = desc_el.text if desc_el is not None and desc_el.text else ""
            links, clean_desc = extract_links_and_clean_text(raw_desc, lat, lng, name)
            sem = analyze_place_semantics(name, clean_desc, folder_cat)
            base_num, suffix = extract_number_and_suffix(name)

            parsed_items.append(
                {
                    "idx": idx,
                    "name": name,
                    "lat": lat,
                    "lng": lng,
                    "links": links,
                    "clean_desc": clean_desc,
                    "sem": sem,
                    "base_num": base_num,
                    "suffix": suffix,
                }
            )

        _deduplicate_folder_items(parsed_items, day_number, folder_cat)

        for item in parsed_items:
            idx = item["idx"]
            name = item["name"]
            lat, lng = item["lat"], item["lng"]
            links = item["links"]
            clean_desc = item["clean_desc"]
            sem = item["sem"]
            stats["total_parsed"] += 1

            matched = next(
                (
                    p
                    for p in pre_existing
                    if p.id not in matched_ids and p.name.lower() == name.lower()
                ),
                None,
            )
            if matched is None:
                matched = next(
                    (
                        p
                        for p in pre_existing
                        if p.id not in matched_ids
                        and haversine_meters(p.lat, p.lng, lat, lng) < 50
                    ),
                    None,
                )

            if matched:
                matched_ids.add(matched.id)
                matched.name = name
                matched.lat = lat
                matched.lng = lng
                if matched.status != "postponed":
                    matched.day_number = day_number
                matched.sort_order = idx
                matched.layer_category = sem["layer_category"]
                matched.planned_duration_min = sem["planned_duration_min"]
                matched.requires_daylight = sem["requires_daylight"]
                matched.is_active_in_route = sem["is_active_in_route"]
                matched.external_links_json = json.dumps(links, ensure_ascii=False)
                matched.updated_by = updated_by
                stats["updated"] += 1
            else:
                base_slug = (
                    f"d{day_number}_{slugify(name)}" if day_number else slugify(name)
                )
                slug = base_slug
                counter = 2
                while slug in all_slugs:
                    slug = f"{base_slug}_{counter}"
                    counter += 1
                all_slugs.add(slug)

                new_place = Place(
                    slug=slug,
                    name=name,
                    lat=lat,
                    lng=lng,
                    day_number=day_number,
                    sort_order=idx,
                    layer_category=sem["layer_category"],
                    status="planned",
                    is_active_in_route=sem["is_active_in_route"],
                    is_unplanned=False,
                    requires_daylight=sem["requires_daylight"],
                    planned_duration_min=sem["planned_duration_min"],
                    external_links_json=json.dumps(links, ensure_ascii=False),
                    created_by=updated_by,
                    updated_by=updated_by,
                )
                db.add(new_place)
                stats["created"] += 1

                md_path = places_dir / f"{slug}.md"
                if not md_path.exists():
                    md_content = f"# {name}\n\n"
                    if clean_desc:
                        md_content += f"## Заметки из карты\n{clean_desc}\n\n"
                    md_path.write_text(md_content, encoding="utf-8")

    db.commit()
    return stats
