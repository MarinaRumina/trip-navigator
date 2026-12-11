"""Сервис дельта-синхронизации со списком сохраненных мест Google Maps (`Saved List Sync`).

Правила экономии квот и сохранности данных:
1. Сохраняет URL публичного списка в `trip_settings.google_saved_list_url` и штамп `last_list_sync_at`.
2. Извлекает из списка названия, координаты (`lat`, `lng`), `google_place_id` и личные заметки автора списка
   (заметки записываются строго в изолированное поле `places.user_notes`).
3. Дельта-проверка при повторном нажатии «Обновить список»:
   - сверяет каждую точку по `google_place_id` либо по близости координат `< 35 м` + нормализованному имени;
   - уже существующие точки НЕ запрашиваются повторно в Google Places API и НЕ перезаписывают свои
     `user_notes`, категории (`place_categories`) и `locked_fields_json`.
4. Если координаты уже присутствуют в данных списка, квота Geocoding/Places ради координат не расходуется.
   При массовом импорте (`> 10` новых точек за один раз) не запускает синхронный шторм запросов `Place Details`
   и скрапинга сайтов — помечает `enrichment_deferred = True` для ленивого/пакетного обогащения по запросу.
"""

from dataclasses import dataclass
import html
import json
import re
from typing import Any
from urllib.parse import quote, urlsplit
import httpx
from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_trip_dir
from app.models import Place, TripSettings, utc_now
from app.place_logistics_schemas import PlaceLogistics, merge_logistics_respecting_locks
from app.services.google_maps_service import fetch_google_place_details
from app.services.kml_importer import haversine_meters, slugify
from app.services.place_layers import map_v2_category_to_legacy_layer, sync_place_categories_in_db
from app.services.quota_guard import QuotaExceededError

BULK_IMPORT_DEFER_THRESHOLD = 10
EMPTY_GOOGLE_LIST_DETAIL = (
    "Не удалось извлечь места по ссылке. Проверьте, что доступ к списку открыт по ссылке, или экспортируйте KML."
)
GOOGLE_CONSENT_COOKIES = {
    "SOCS": "CAISHAgBEhJnd3NfMjAyNDA1MTQtMF9SQzIaAmVuIAEaBgiA_LyaBg",
    "CONSENT": "YES+cb",
}
DESKTOP_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


@dataclass
class SavedListPlaceItem:
    """Нормализованный элемент места, извлеченный из списка сохраненных локаций Google Maps."""

    name: str
    lat: float | None = None
    lng: float | None = None
    google_place_id: str | None = None
    user_note: str | None = None
    address: str | None = None
    category_hint: str = "sight"


def _normalize_place_title(title: str) -> str:
    """Приводит название точки к нижнему регистру без спецсимволов и лишних пробелов для дельта-сравнения."""
    cleaned = re.sub(r"[^\w\s]", " ", (title or "").strip().lower(), flags=re.UNICODE)
    return re.sub(r"\s+", " ", cleaned).strip()


def _infer_category_from_text(name: str, note: str | None = None) -> str:
    """Определяет базовую категорию v2 по мультиязычным ключевым словам названия или заметки из списка без вызова ИИ."""
    blob = f"{name} {note or ''}".lower()
    if any(
        k in blob
        for k in (
            "gelat", "caffè", "caffe", "café", "cafe", "coffee", "bakery", "pastry", "pasticceria",
            "кофе", "кофейн", "джелат", "морожен", "пекарн", "кондитер", "קפה", "מאפייה", "גליד",
        )
    ):
        return "food_snack"
    if any(
        k in blob
        for k in (
            "pizzer", "trattor", "osteria", "ristorant", "restaurant", "bistro", "brasserie", "tavern", "enoteca",
            "ресторан", "пиццер", "таверн", "бистро", "обед", "ужин", "מסעדה", "פיצה", "טברנה",
        )
    ):
        return "food_meal"
    if any(
        k in blob
        for k in ("belvedere", "viewpoint", "mirador", "panorama", "смотров", "панорам", "вид на", "תצפית")
    ):
        return "viewpoint"
    if any(
        k in blob
        for k in ("mercato", "market", "mall", "shop", "boutique", "рынок", "магазин", "торгов", "שוק", "קניון")
    ):
        return "shopping"
    if any(
        k in blob
        for k in (
            "stazione", "station", "funicolare", "funicular", "ascensore", "metro", "porto", "airport", "terminal",
            "вокзал", "станци", "фуникулер", "лифт", "причал", "аэропорт", "תחנה", "רכבל", "נמל",
        )
    ):
        return "transport"
    return "sight"


def _strip_google_xssi_prefix(raw_text: str) -> str:
    """Удаляет защитный XSSI-префикс Google `)]}'` перед разбором JSON."""
    stripped = (raw_text or "").lstrip()
    if stripped.startswith(")]}'"):
        parts = stripped.split("\n", 1)
        return parts[1].strip() if len(parts) > 1 else stripped[4:].strip()
    return stripped


def _parse_entitylist_getlist_array(parsed: Any) -> list[SavedListPlaceItem]:
    """Разбирает вложенный массив ответа `/maps/preview/entitylist/getlist` публичного списка Google Maps."""
    if not isinstance(parsed, list) or not parsed:
        return []
    root = parsed[0] if isinstance(parsed[0], list) else None
    if not isinstance(root, list) or len(root) <= 8 or not isinstance(root[8], list):
        return []

    out: list[SavedListPlaceItem] = []
    seen: set[tuple[str, float, float]] = set()
    for entry in root[8]:
        if not isinstance(entry, list) or len(entry) < 3:
            continue
        loc_meta = entry[1] if isinstance(entry[1], list) else []
        title = str(entry[2] or "").strip()
        if not title and len(loc_meta) > 4 and isinstance(loc_meta[4], str):
            title = loc_meta[4].strip()
        if not title:
            continue

        coords = loc_meta[5] if len(loc_meta) > 5 and isinstance(loc_meta[5], list) else []
        lat_val: float | None = None
        lng_val: float | None = None
        if len(coords) >= 4 and coords[2] is not None and coords[3] is not None:
            try:
                lat_val = float(coords[2])
                lng_val = float(coords[3])
            except (TypeError, ValueError):
                lat_val, lng_val = None, None

        address_val: str | None = None
        if len(loc_meta) > 2 and isinstance(loc_meta[2], str) and loc_meta[2].strip():
            address_val = loc_meta[2].strip()
        elif len(loc_meta) > 4 and isinstance(loc_meta[4], str) and loc_meta[4].strip() and loc_meta[4].strip() != title:
            address_val = loc_meta[4].strip()

        # Извлекаем ChIJ place_id (если присутствует), иначе оставляем None, чтобы не вызывать Place Details с синтетическим ID
        place_id_val: str | None = None
        if len(loc_meta) > 0 and isinstance(loc_meta[0], str) and loc_meta[0].startswith("ChIJ"):
            place_id_val = loc_meta[0].strip()
        elif len(loc_meta) > 7 and isinstance(loc_meta[7], str) and loc_meta[7].startswith("ChIJ"):
            place_id_val = loc_meta[7].strip()

        note_val: str | None = None
        if len(entry) > 3 and isinstance(entry[3], str) and entry[3].strip():
            note_val = entry[3].strip()

        if lat_val is not None and lng_val is not None:
            dedup_key = (_normalize_place_title(title), round(lat_val, 5), round(lng_val, 5))
            if dedup_key in seen:
                continue
            seen.add(dedup_key)

        out.append(
            SavedListPlaceItem(
                name=title,
                lat=lat_val,
                lng=lng_val,
                google_place_id=place_id_val,
                user_note=note_val,
                address=address_val,
                category_hint=_infer_category_from_text(title, note_val),
            )
        )
    return out


def parse_google_saved_list_payload(raw_content: str) -> list[SavedListPlaceItem]:
    """Извлекает элементы `SavedListPlaceItem` из ответа `entitylist/getlist`, JSON или HTML публичного списка Google Maps."""
    text = _strip_google_xssi_prefix(raw_content or "")
    if not text:
        return []

    items: list[SavedListPlaceItem] = []

    # Вариант 1: Ответ entitylist/getlist или структурированный JSON (массив / объект с ключом places / items / features)
    if text.startswith("{") or text.startswith("["):
        try:
            parsed = json.loads(text)
            entitylist_items = _parse_entitylist_getlist_array(parsed)
            if entitylist_items:
                return entitylist_items

            raw_list = (
                parsed
                if isinstance(parsed, list)
                else (parsed.get("items") or parsed.get("places") or parsed.get("features") or [])
                if isinstance(parsed, dict)
                else []
            )
            if isinstance(raw_list, list) and raw_list and isinstance(raw_list[0], dict):
                for entry in raw_list:
                    if not isinstance(entry, dict):
                        continue
                    props = entry.get("properties") if isinstance(entry.get("properties"), dict) else entry
                    geom = entry.get("geometry") if isinstance(entry.get("geometry"), dict) else {}
                    coords = geom.get("coordinates") if isinstance(geom.get("coordinates"), list) else []
                    name = str(props.get("name") or props.get("title") or "").strip()
                    if not name:
                        continue
                    lat_v = props.get("lat") if props.get("lat") is not None else (coords[1] if len(coords) >= 2 else None)
                    lng_v = props.get("lng") if props.get("lng") is not None else (coords[0] if len(coords) >= 2 else None)
                    note_v = props.get("note") or props.get("comment") or props.get("user_notes") or props.get("description")
                    pid_v = props.get("google_place_id") or props.get("place_id")
                    items.append(
                        SavedListPlaceItem(
                            name=name,
                            lat=float(lat_v) if lat_v is not None else None,
                            lng=float(lng_v) if lng_v is not None else None,
                            google_place_id=str(pid_v).strip() if pid_v else None,
                            user_note=str(note_v).strip() if note_v else None,
                            address=str(props.get("address") or "").strip() or None,
                            category_hint=_infer_category_from_text(name, str(note_v or "")),
                        )
                    )
                if items:
                    return items
        except Exception:
            pass

    # Вариант 2: Парсинг HTML-страницы публичного списка Google Maps (блоки данных с координатами и заметками)
    for block_match in re.finditer(
        r'<script[^>]*type=["\']application/json["\'][^>]*>(.*?)</script>',
        text,
        flags=re.IGNORECASE | re.DOTALL,
    ):
        sub_items = parse_google_saved_list_payload(html.unescape(block_match.group(1)))
        if sub_items:
            return sub_items

    pattern = re.compile(
        r'\[null,\s*\[null,\s*null,\s*(-?\d+\.\d+),\s*(-?\d+\.\d+)\]'
        r'[^\]]*\],\s*"([^"]+)"(?:\s*,\s*(?:"([^"]*)"|null))?'
        r'(?:[^\n]{0,300}?"(ChIJ[A-Za-z0-9_-]{8,})")?'
    )
    seen_keys: set[tuple[str, float, float]] = set()
    for m in pattern.finditer(text):
        lat_f = float(m.group(1))
        lng_f = float(m.group(2))
        title = html.unescape(m.group(3)).strip()
        note = html.unescape(m.group(4)).strip() if m.group(4) else None
        place_id = m.group(5).strip() if m.group(5) else None
        dedup_k = (_normalize_place_title(title), round(lat_f, 5), round(lng_f, 5))
        if not title or dedup_k in seen_keys:
            continue
        seen_keys.add(dedup_k)
        items.append(
            SavedListPlaceItem(
                name=title,
                lat=lat_f,
                lng=lng_f,
                google_place_id=place_id,
                user_note=note or None,
                category_hint=_infer_category_from_text(title, note),
            )
        )

    return items


def _extract_entitylist_getlist_url(html_text: str, final_url: str) -> str | None:
    """Находит preload-ссылку `/maps/preview/entitylist/getlist?...` в HTML или строит её по `list_id` из URL."""
    link_match = re.search(
        r'<link[^>]+href=["\'](/maps/preview/entitylist/getlist\?[^"\']+)["\']',
        html_text or "",
        flags=re.IGNORECASE,
    )
    if link_match:
        rel = html.unescape(link_match.group(1)).strip()
        return f"https://www.google.com{rel}"

    # Фоллбэк: извлекаем list_id из URL вида `/maps/placelists/list/<LIST_ID>` или `!2s<LIST_ID>!3e`
    list_id: str | None = None
    m_placelist = re.search(r"/maps/placelists/list/([A-Za-z0-9_-]{12,})", final_url or "")
    if m_placelist:
        list_id = m_placelist.group(1)
    else:
        m_data = re.search(r"!11m2!2s([A-Za-z0-9_-]{12,})!3e", final_url or "")
        if m_data:
            list_id = m_data.group(1)

    if list_id:
        pb = f"!1m4!1s{list_id}!2e1!3m1!1e1!2e2!3e2!4i500!16b1"
        return f"https://www.google.com/maps/preview/entitylist/getlist?authuser=0&hl=ru&pb={quote(pb, safe='')}"
    return None


async def fetch_remote_google_saved_list(list_url: str) -> str:
    """Разворачивает короткие ссылки `maps.app.goo.gl`, обходит экран согласия EU и скачивает JSON списка `entitylist/getlist`."""
    clean_url = (list_url or "").strip()
    parsed_host = (urlsplit(clean_url).hostname or "").lower()

    # Шаг 1. Короткие ссылки Firebase Dynamic Links (`maps.app.goo.gl` / `goo.gl`) отдают HTTP 302 Location
    # для легких HTTP-клиентов, тогда как на десктопный Chrome возвращают пустую JS-оболочку DurableDeepLinkUi
    if parsed_host in ("maps.app.goo.gl", "goo.gl"):
        async with httpx.AsyncClient(
            timeout=10.0,
            follow_redirects=False,
            headers={"User-Agent": "curl/8.7.1"},
        ) as short_client:
            hop = await short_client.get(clean_url)
            while hop.status_code in (301, 302, 303, 307, 308) and hop.headers.get("location"):
                loc = hop.headers["location"]
                clean_url = loc if loc.startswith("http") else f"https://{parsed_host}{loc}"
                if (urlsplit(clean_url).hostname or "").lower() not in ("maps.app.goo.gl", "goo.gl"):
                    break
                hop = await short_client.get(clean_url)

    # Шаг 2. Загружаем страницу списка Google Maps с браузерным User-Agent и cookie обхода EU Consent
    headers = {
        "User-Agent": DESKTOP_BROWSER_UA,
        "Accept-Language": "ru,en;q=0.9,he;q=0.8",
    }
    async with httpx.AsyncClient(
        timeout=15.0,
        follow_redirects=True,
        headers=headers,
        cookies=GOOGLE_CONSENT_COOKIES,
    ) as http_client:
        resp = await http_client.get(clean_url)
        resp.raise_for_status()
        page_text = resp.text
        final_url = str(resp.url)

        getlist_url = _extract_entitylist_getlist_url(page_text, final_url)
        if getlist_url:
            gl_resp = await http_client.get(getlist_url)
            if gl_resp.status_code == 200 and gl_resp.text.strip():
                return gl_resp.text

        return page_text


def _find_matching_existing_place(
    existing_places: list[Place],
    candidate: SavedListPlaceItem,
) -> Place | None:
    """Проверяет, есть ли точка из списка уже в БД по `google_place_id` или близости `< 35 м` + имени."""
    if candidate.google_place_id:
        for pl in existing_places:
            if pl.google_place_id and pl.google_place_id == candidate.google_place_id:
                return pl

    cand_norm = _normalize_place_title(candidate.name)
    for pl in existing_places:
        pl_norm = _normalize_place_title(pl.name)
        if candidate.lat is not None and candidate.lng is not None:
            dist_m = haversine_meters(pl.lat, pl.lng, candidate.lat, candidate.lng)
            if dist_m < 35.0 and (
                cand_norm == pl_norm
                or cand_norm in pl_norm
                or pl_norm in cand_norm
            ):
                return pl
        elif cand_norm and cand_norm == pl_norm:
            return pl
    return None


async def sync_google_saved_list_to_trip(
    db: Session,
    trip_slug: str,
    list_url: str,
    raw_override_payload: str | None = None,
) -> dict[str, Any]:
    """Выполняет неразрушающую дельта-синхронизацию списка сохраненных мест Google Maps с БД поездки.

    Args:
        db (Session): Сессия `trip.db`.
        trip_slug (str): Идентификатор поездки.
        list_url (str): Ссылка «Поделиться списком» Google Maps.
        raw_override_payload (str | None): Опциональное тело списка (для офлайн-импорта или тестов).

    Returns:
        dict[str, Any]: Сводка `created_count`, `skipped_existing_count`, `enrichment_deferred`, `created_place_ids`.
    """
    settings = db.query(TripSettings).first()
    if settings:
        settings.google_saved_list_url = list_url.strip()

    content = (
        raw_override_payload
        if raw_override_payload is not None
        else await fetch_remote_google_saved_list(list_url)
    )
    parsed_items = parse_google_saved_list_payload(content)
    if not parsed_items:
        raise HTTPException(status_code=422, detail=EMPTY_GOOGLE_LIST_DETAIL)

    existing_places = db.query(Place).all()
    existing_slugs = {p.slug for p in existing_places}

    new_candidates: list[SavedListPlaceItem] = []
    skipped_existing = 0
    skipped_deleted = 0
    for item in parsed_items:
        matched_pl = _find_matching_existing_place(existing_places, item)
        if matched_pl is not None:
            if getattr(matched_pl, "is_deleted", False):
                skipped_deleted += 1
            skipped_existing += 1
        else:
            new_candidates.append(item)

    # Защита квот: при массовом импорте (> 10 новых точек за раз) не штормим Place Details синхронно
    defer_details_enrichment = len(new_candidates) > BULK_IMPORT_DEFER_THRESHOLD

    max_order_opt = (
        db.query(Place)
        .filter(Place.day_number == 0)
        .order_by(Place.sort_order.desc())
        .first()
    )
    next_sort_order = (max_order_opt.sort_order + 1) if max_order_opt else 1
    trip_dir = get_trip_dir(trip_slug, create_if_missing=True)
    places_dir = trip_dir / "places"

    created_places: list[Place] = []
    for cand in new_candidates:
        lat_val = cand.lat
        lng_val = cand.lng
        addr_val = cand.address
        website_val: str | None = None
        logistics_json_val: str | None = None
        verif_src = "none"

        # Если координат нет в списке ИЛИ это небольшой импорт (<= 10) с известным google_place_id —
        # экономно запрашиваем Place Details через Quota Guard (но НЕ трогаем координаты, если они уже есть)
        need_coords = lat_val is None or lng_val is None
        if cand.google_place_id and (need_coords or not defer_details_enrichment):
            try:
                details = await fetch_google_place_details(db, cand.google_place_id)
            except QuotaExceededError:
                details = None
            except Exception:
                details = None

            if isinstance(details, dict) and details:
                if lat_val is None and details.get("lat") is not None:
                    lat_val = float(details["lat"])
                if lng_val is None and details.get("lng") is not None:
                    lng_val = float(details["lng"])
                addr_val = addr_val or details.get("address")
                website_val = details.get("official_website")
                if isinstance(details.get("logistics"), dict):
                    merged_log, _ = merge_logistics_respecting_locks(
                        existing_logistics=PlaceLogistics(),
                        incoming_logistics=details["logistics"],
                        locked_fields=[],
                        manual_edit=False,
                    )
                    logistics_json_val = json.dumps(merged_log.model_dump(), ensure_ascii=False)
                    verif_src = "google_places"

        if lat_val is None or lng_val is None:
            continue

        base_slug = slugify(cand.name)
        slug = base_slug
        counter = 2
        while slug in existing_slugs:
            slug = f"{base_slug}_{counter}"
            counter += 1
        existing_slugs.add(slug)

        legacy_layer = map_v2_category_to_legacy_layer(cand.category_hint)
        default_links = [
            {
                "title": "Открыть в Google Maps",
                "url": f"https://www.google.com/maps/search/?api=1&query={lat_val},{lng_val}",
            }
        ]

        new_place = Place(
            slug=slug,
            google_place_id=cand.google_place_id,
            name=cand.name,
            address=addr_val,
            lat=lat_val,
            lng=lng_val,
            day_number=0,
            sort_order=next_sort_order,
            layer_category=legacy_layer,
            is_optional=True,
            is_active_in_route=False,
            status="planned",
            visit_status="unvisited",
            official_website=website_val,
            user_notes=cand.user_note,  # Строго в user_notes!
            logistics_json=logistics_json_val,
            locked_fields_json="[]",
            verification_source=verif_src,
            source="google_list",
            external_links_json=json.dumps(default_links, ensure_ascii=False),
            created_by="Google List Sync",
            updated_by="Google List Sync",
        )
        next_sort_order += 1
        db.add(new_place)
        db.flush()

        sync_place_categories_in_db(
            db=db,
            place_id=new_place.id,
            categories=[cand.category_hint],
            primary_category=cand.category_hint,
        )
        existing_places.append(new_place)
        created_places.append(new_place)

        md_path = places_dir / f"{slug}.md"
        if not md_path.exists():
            md_path.write_text(
                f"# {new_place.name}\n\nКоординаты: {lat_val:.5f}, {lng_val:.5f}\n",
                encoding="utf-8",
            )

    if settings:
        settings.last_list_sync_at = utc_now()
    db.commit()

    return {
        "status": "ok",
        "google_saved_list_url": list_url.strip(),
        "total_in_list": len(parsed_items),
        "created_count": len(created_places),
        "skipped_existing_count": skipped_existing,
        "skipped_deleted_count": skipped_deleted,
        "enrichment_deferred": defer_details_enrichment,
        "created_place_ids": [p.id for p in created_places],
    }
