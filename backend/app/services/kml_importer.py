"""Сервис умного дифференцированного импорта KML-карт из Google My Maps.

Обеспечивает:
- Анализ `<styleUrl>` иконок Google My Maps в комбинации с семантикой названия и описания.
- Разделение сущности места (`layer_category`: `attraction`, `viewpoint`, `parking`, `waypoint`,
  `snack`, `meal`, `hotel`, `entertainment`, `logistics`) и флага опциональности (`is_optional`).
- Глубокий анализ веток альтернатив (`branch_group`, `branch_option`): первая опция (`branch_option == 1`
  или вариант `а`) ВСЕГДА включается в маршрут по умолчанию (`is_active_in_route = True`).
- Связывание парковок и замков (`linked_place_id`, порядок `Парковка -> Пешком -> Объект`, `transport_mode = "walking"`).
- Автоматическое заполнение `rating`, `reviews_count` и `price_level`.
"""

import io
import json
import re
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
from typing import Any
from sqlalchemy.orm import Session

from app.models import Place, TripSettings
from app.services.kml_branches_and_parking import (
    assign_branches_and_defaults,
     extract_explicit_branch_option,
    parse_kml_style_icon,
)
from app.services.place_layers import sync_place_categories_in_db
from app.services.place_metadata import enrich_place_metadata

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
    """Извлекает базовый номер точки (`'1.5'`) и буквенный суффикс (`'a'`, `'б'`)."""
    m = POINT_NUM_RE.match(name)
    if not m:
        return None, ""
    return m.group(1), (m.group(2) or "").lower()


def extract_links_and_clean_text(
    raw_html: str, lat: float, lng: float, name: str
) -> tuple[list[dict[str, str]], str]:
    """Извлекает ссылки из HTML-описания KML и очищает текст для Markdown-заметки."""
    _ = name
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
        return day_num, "meal"
    if any(w in fname for w in ["развлеч", "сыр", "лошад", "терм", "активн", "мастер", "fun"]):
        return day_num, "entertainment"
    if any(w in fname for w in ["ночлег", "отел", "апарт", "жилье", "hotel", "sleep"]):
        return day_num, "hotel"
    if any(w in fname for w in ["опци", "запас", "альтерн", "optional"]):
        return day_num, "attraction"

    return (day_num or fallback_day), "attraction"


def analyze_place_semantics(
    name: str,
    description: str = "",
    folder_category: str = "main",
    style_url: str | None = None,
) -> dict[str, Any]:
    """Комбинирует `<styleUrl>` и семантику названия/описания для определения слоя, тайминга и режима движения.

    Args:
        name (str): Название точки из KML.
        description (str): Очищенный текст описания точки.
        folder_category (str): Категория родительской папки `<Folder>`.
        style_url (str | None): Код стиля `<styleUrl>` из KML.

    Returns:
        dict[str, Any]: Словарь с полями `layer_category`, `is_optional`, `transport_mode`,
            `planned_duration_min`, `requires_daylight`, `is_active_in_route`, `semantic_group`,
            `rating`, `reviews_count`, `price_level`.
    """
    n_low = name.lower()
    full_low = f"{n_low} {description.lower()}"
    icon_code, icon_layer = parse_kml_style_icon(style_url)

    is_optional = bool(
        re.search(r"\bопц|\bопция|альтернатив|\boptional\b", n_low)
        or ("по желанию" in n_low and not n_low.startswith("5.4б"))
        or folder_category == "optional"
    )
    explicit_opt_num = extract_explicit_branch_option(name)

    is_shopping = icon_code in ("1685", "1686") or any(
        w in n_low
        for w in [
            "kaufland",
            "avion shopping",
            "aupark",
            "сувенир",
            "шопинг",
            "супермаркет",
            "торговый центр",
            "тц ",
        ]
    )

    is_logistics = icon_code in ("1504", "1741", "1684") or any(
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

    is_parking = (
        icon_code == "1644"
        or any(w in n_low for w in ["парковка", "паркинг", "parking", "parkovisko", "стоянка"])
    ) and not any(
        w in n_low for w in ["[прогулка", "[ужин", "[перекус", "[ночевка", "[сад"]
    )

    is_waypoint = (
        icon_code in ("1538", "1528", "1739")
        or any(
            w in n_low
            for w in [
                "трасса",
                "проезд через",
                "проезд по",
                "проезд к",
                "[проезд",
                "переезд",
                "съезд",
                "дорога",
                "cesta",
            ]
        )
    ) and not any(
        w in n_low for w in ["cesta v čase", "[фото-стоп", "мануфактура", "парковка"]
    )

    is_hotel = (
        icon_code == "1602"
        or any(w in n_low for w in ["ночевка", "ночлег", "отель", "hotel", "penzión", "апартамент"])
    ) and not any(w in n_low for w in ["ужин", "перекус", "обед"])

    is_snack = icon_code in ("1567", "1766") or any(
        w in n_low
        for w in [
            "перекус",
            "салаш",
            "salaš",
            "кафе",
            "котокафе",
            "café",
            "kafé",
            "kaviareň",
            "mačkafé",
            "шоколад",
            "сыр",
            "korbáčiky",
            "медоварня",
        ]
    )

    is_meal = icon_code in ("1577", "1534") or any(
        w in n_low
        for w in [
            "ужин",
            "обед",
            "колыба",
            "koliba",
            "ресторан",
            "reštaurácia",
            "пир",
            "гусиный",
            "husacie",
            "пивовар",
            "pivovar",
        ]
    )

    is_viewpoint = icon_code in ("1535", "1502", "1523", "1580") or any(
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
            "фонтан",
            "скульптур",
        ]
    )

    is_entertainment = icon_code in ("1697", "1832", "1507") or any(
        w in full_low
        for w in [
            "терм",
            "аквапарк",
            "thermal",
            "aquarelax",
            "bešeňová",
            "vrbov",
            "лабиринт",
            "зоопарк",
            "zoo kontakt",
            "cesta v čase",
            "развлекаловка",
        ]
    )

    transport_mode = "driving"
    if is_shopping:
        duration, daylight, cat, group = 45, False, "shopping", "shopping"
    elif is_logistics:
        duration, daylight, cat, group = 0, False, "logistics", "start_finish"
    elif is_parking:
        duration, daylight, cat, group = 0, False, "parking", "parking"
    elif is_waypoint:
        duration, daylight, cat, group = 0, True, "waypoint", "transit"
        transport_mode = "pass_through"
    elif is_hotel:
        duration, daylight, cat, group = 0, False, "hotel", "overnight"
    elif is_snack and "[фото-стоп" not in n_low:
        duration, daylight, cat, group = 35, False, "snack", "food"
    elif is_meal or folder_category in ("food", "meal"):
        duration, daylight, cat, group = 60, False, "meal", "dinner"
    elif is_entertainment or folder_category == "entertainment":
        duration, daylight, cat, group = 90, False, "entertainment", "attraction"
    elif is_viewpoint:
        duration = 35 if is_snack else 20
        daylight, cat, group = True, "viewpoint", "viewpoint"
    else:
        cat = icon_layer if icon_layer and icon_layer != "waypoint" else "attraction"
        duration = 60
        daylight = not any(w in n_low for w in ["вечер", "ужин", "ноч"])
        group = "attraction"

    if explicit_opt_num == 1:
        is_active = True
    elif is_optional:
        is_active = False
    else:
        is_active = folder_category not in ("optional", "entertainment")

    meta = enrich_place_metadata(name, description, cat)
    return {
        "layer_category": cat,
        "is_optional": is_optional,
        "branch_group": None,
        "branch_option": explicit_opt_num,
        "transport_mode": transport_mode,
        "planned_duration_min": duration,
        "requires_daylight": daylight,
        "is_active_in_route": is_active,
        "semantic_group": group,
        "rating": meta["rating"],
        "reviews_count": meta["reviews_count"],
        "price_level": meta["price_level"],
        "has_wc": bool(meta.get("has_wc", False)),
        "has_coffee": bool(meta.get("has_coffee", False)),
    }


def extract_kml_xml_bytes(raw_bytes: bytes) -> bytes:
    """Извлекает XML-байты KML из обычного `.kml` или сжатого `.kmz` (ZIP-архива с `doc.kml`)."""
    if raw_bytes[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            kml_names = [n for n in zf.namelist() if n.lower().endswith(".kml")]
            if not kml_names:
                raise ValueError("Внутри KMZ-архива не найден файл .kml")
            return zf.read(kml_names[0])
    return raw_bytes


def import_kml_to_trip(
    db: Session,
    trip_dir: Path,
    kml_bytes: bytes,
    updated_by: str = "System",
    force_city_pool: bool | None = None,
) -> dict[str, int]:
    """Импортирует `.kml` или `.kmz` файл в БД поездки (в пул опций с `user_notes` для `city` и с ветками/парковками для `roadtrip`)."""
    xml_bytes = extract_kml_xml_bytes(kml_bytes)
    trip_dir.mkdir(parents=True, exist_ok=True)
    places_dir = trip_dir / "places"
    places_dir.mkdir(parents=True, exist_ok=True)
    (trip_dir / "source_map.kml").write_bytes(xml_bytes)

    settings = db.query(TripSettings).first()
    is_city_mode = (
        force_city_pool
        if force_city_pool is not None
        else (getattr(settings, "trip_mode", "roadtrip") == "city")
    )

    for demo_place in db.query(Place).filter(Place.slug.in_(DEMO_SEED_SLUGS)).all():
        db.delete(demo_place)
    db.flush()

    root = ET.fromstring(xml_bytes)
    pre_existing = list(db.query(Place).all())
    matched_ids: set[int] = set()
    all_slugs: set[str] = {p.slug for p in pre_existing}

    stats = {"created": 0, "updated": 0, "total_parsed": 0}
    day_folder_seq = 0

    folders = root.findall(".//kml:Folder", KML_NS)
    containers = folders if folders else [root]

    for folder in containers:
        folder_name_el = folder.find("kml:name", KML_NS)
        folder_name = (
            folder_name_el.text.strip()
            if folder_name_el is not None and folder_name_el.text
            else "Основной"
        )
        raw_day, folder_cat = detect_day_and_category(folder_name, fallback_day=0)
        if is_city_mode:
            day_number = 0
        elif raw_day > 0:
            day_number = raw_day
            day_folder_seq = max(day_folder_seq, raw_day)
        elif folder_cat == "main":
            day_folder_seq += 1
            day_number = day_folder_seq
        else:
            day_number = 0

        placemarks = (
            folder.findall("kml:Placemark", KML_NS)
            if folders
            else folder.findall(".//kml:Placemark", KML_NS)
        )
        parsed_items: list[dict[str, Any]] = []
        for idx, pm in enumerate(placemarks, start=1):
            name_el = pm.find("kml:name", KML_NS)
            coord_el = pm.find(".//kml:Point/kml:coordinates", KML_NS)
            if name_el is None or coord_el is None or not coord_el.text:
                continue

            name = name_el.text.strip()
            parts = coord_el.text.strip().split(",")
            if len(parts) < 2:
                continue
            lng, lat = float(parts[0]), float(parts[1])

            style_el = pm.find("kml:styleUrl", KML_NS)
            style_url = style_el.text.strip() if style_el is not None and style_el.text else None

            desc_el = pm.find("kml:description", KML_NS)
            raw_desc = desc_el.text if desc_el is not None and desc_el.text else ""
            links, clean_desc = extract_links_and_clean_text(raw_desc, lat, lng, name)
            sem = analyze_place_semantics(name, clean_desc, folder_cat, style_url=style_url)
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
                    "linked_partner_item": None,
                    "orm_place": None,
                }
            )

        assign_branches_and_defaults(
            parsed_items, day_number, folder_cat, haversine_meters
        )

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
                if getattr(matched, "is_deleted", False):
                    # Защита мягко удаленных пользователем точек при повторной загрузке KML/KMZ
                    stats["skipped_deleted"] = int(stats.get("skipped_deleted", 0)) + 1
                    continue
                matched.name = name
                matched.lat = lat
                matched.lng = lng
                if not is_city_mode and matched.status != "postponed":
                    matched.day_number = day_number
                matched.sort_order = idx
                matched.layer_category = sem["layer_category"]
                matched.is_optional = True if is_city_mode else sem["is_optional"]
                matched.branch_group = None if is_city_mode else sem["branch_group"]
                matched.branch_option = None if is_city_mode else sem["branch_option"]
                matched.transport_mode = sem["transport_mode"]
                matched.planned_duration_min = sem["planned_duration_min"]
                matched.requires_daylight = sem["requires_daylight"]
                matched.is_active_in_route = False if is_city_mode else sem["is_active_in_route"]
                if is_city_mode and clean_desc and not (matched.user_notes or "").strip():
                    matched.user_notes = clean_desc
                if matched.rating is None:
                    matched.rating = sem["rating"]
                matched.reviews_count = sem["reviews_count"]
                matched.price_level = sem["price_level"]
                matched.has_wc = bool(sem.get("has_wc", False))
                matched.has_coffee = bool(sem.get("has_coffee", False))
                matched.external_links_json = json.dumps(links, ensure_ascii=False)
                matched.updated_by = updated_by
                item["orm_place"] = matched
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
                    day_number=0 if is_city_mode else day_number,
                    sort_order=idx,
                    layer_category=sem["layer_category"],
                    is_optional=True if is_city_mode else sem["is_optional"],
                    branch_group=None if is_city_mode else sem["branch_group"],
                    branch_option=None if is_city_mode else sem["branch_option"],
                    transport_mode=sem["transport_mode"],
                    status="planned",
                    visit_status="unvisited",
                    is_active_in_route=False if is_city_mode else sem["is_active_in_route"],
                    is_unplanned=False,
                    requires_daylight=sem["requires_daylight"],
                    planned_duration_min=sem["planned_duration_min"],
                    rating=sem["rating"],
                    reviews_count=sem["reviews_count"],
                    price_level=sem["price_level"],
                    has_wc=bool(sem.get("has_wc", False)),
                    has_coffee=bool(sem.get("has_coffee", False)),
                    external_links_json=json.dumps(links, ensure_ascii=False),
                    user_notes=clean_desc if (is_city_mode and clean_desc) else None,
                    source="kml_import" if is_city_mode else "manual",
                    created_by=updated_by,
                    updated_by=updated_by,
                )
                db.add(new_place)
                item["orm_place"] = new_place
                stats["created"] += 1

                md_path = places_dir / f"{slug}.md"
                if not md_path.exists():
                    md_content = f"# {name}\n\n"
                    if clean_desc:
                        md_content += f"## Заметки из карты\n{clean_desc}\n\n"
                    md_path.write_text(md_content, encoding="utf-8")

        db.flush()
        for item in parsed_items:
            orm_pl = item.get("orm_place")
            if orm_pl is not None:
                sync_place_categories_in_db(
                    db,
                    orm_pl.id,
                    None,
                    fallback_layer_category=orm_pl.layer_category,
                )
            partner = item.get("linked_partner_item")
            if (
                not is_city_mode
                and orm_pl is not None
                and partner is not None
                and partner.get("orm_place") is not None
            ):
                orm_pl.linked_place_id = partner["orm_place"].id

    db.commit()
    return stats
