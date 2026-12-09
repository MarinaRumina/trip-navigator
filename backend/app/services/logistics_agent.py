"""ИИ-агент верификации логистики (официальные сайты, сиеста, `last_entry`, перекрытия) и гида (`tips` / `story`).

Соблюдает строгую изоляцию 4 блоков карточки `Place`:
1. `user_notes` — никогда не читается для перезаписи и не модифицируется агентом.
2. `logistics_json` — обновляется только через `merge_logistics_respecting_locks(..., manual_edit=False)`,
   поэтому поля из `locked_fields_json` остаются неприкосновенными.
3. `ai_practical_tips` — краткая прикладная шпаргалка (2–4 пункта по входу, свету, специалитетам или транспорту).
4. `ai_story` — развернутый историко-культурный рассказ для чтения и TTS.
"""

import html
import json
from pathlib import Path
import re
from typing import Any
import httpx
from sqlalchemy.orm import Session

from app.models import Place, PlaceCategory, TripSettings, utc_now
from app.place_logistics_schemas import PlaceLogistics, merge_logistics_respecting_locks
from app.services.gemini_agent import (
    ERROR_PREFIX,
    ask_ai_navigator_with_meta,
    load_trip_context,
)
from app.services.google_maps_service import (
    fetch_google_place_details,
    search_google_places_text,
)
from app.services.place_context import fetch_nominatim_verified_address
from app.services.quota_guard import QuotaExceededError


async def fetch_official_website_snippet(url: str | None, max_chars: int = 6000) -> str:
    """Безопасно загружает и очищает от HTML-разметки текст официального сайта объекта.

    Использует короткий таймаут (`4.5` сек) и перехватывает любые сетевые ошибки, SSL-сбои
    или коды `4xx/5xx`, возвращая пустую строку без прерывания процесса обогащения.

    Args:
        url (str | None): URL официального сайта локации (`official_website`).
        max_chars (int): Максимальная длина очищенного текста для передачи в промпт Gemini.

    Returns:
        str: Очищенный текстовый фрагмент страницы либо пустая строка.
    """
    clean_url = (url or "").strip()
    if not clean_url or not clean_url.startswith(("http://", "https://")):
        return ""

    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; TripPilotLogisticsBot/2.0)",
        "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.5",
    }
    try:
        async with httpx.AsyncClient(
            timeout=4.5,
            follow_redirects=True,
        ) as http_client:
            resp = await http_client.get(clean_url, headers=headers)
            if resp.status_code >= 400:
                return ""
            raw_html = resp.text or ""
    except Exception:
        return ""

    # Удаляем скрипты, стили и SVG, затем снимаем HTML-теги
    no_scripts = re.sub(
        r"<(script|style|noscript|svg)[^>]*>.*?</\1>",
        " ",
        raw_html,
        flags=re.IGNORECASE | re.DOTALL,
    )
    no_tags = re.sub(r"<[^>]+>", " ", no_scripts)
    unescaped = html.unescape(no_tags)
    compact = re.sub(r"\s+", " ", unescaped).strip()
    return compact[:max_chars]


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Извлекает первый валидный JSON-объект из текстового ответа LLM (включая Markdown-блоки ```json)."""
    if not raw_text:
        return {}
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL)
    candidates = [fence_match.group(1)] if fence_match else []

    start_idx = cleaned.find("{")
    end_idx = cleaned.rfind("}")
    if start_idx != -1 and end_idx > start_idx:
        candidates.append(cleaned[start_idx : end_idx + 1])

    for cand in candidates:
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            continue
    return {}


def _load_existing_logistics_and_locks(place: Place) -> tuple[PlaceLogistics, list[str]]:
    """Читает текущие `logistics_json` и `locked_fields_json` из ORM-объекта `Place`."""
    try:
        raw_log = json.loads(place.logistics_json) if place.logistics_json else {}
        logistics = PlaceLogistics.model_validate(raw_log if isinstance(raw_log, dict) else {})
    except Exception:
        logistics = PlaceLogistics()

    try:
        raw_locks = json.loads(place.locked_fields_json or "[]")
        locks = [str(k) for k in raw_locks if isinstance(k, str)]
    except Exception:
        locks = []
    return logistics, locks


def _build_enrichment_prompt(
    place: Place,
    categories: list[str],
    verified_address: str,
    website_snippet: str,
    want_logistics: bool,
    want_tips: bool,
    want_story: bool,
) -> str:
    """Формирует строгий JSON-промпт к Gemini для проверки расписания/ограничений и генерации шпаргалки/истории."""
    cats_str = ", ".join(categories) if categories else "via / транзитный узел"
    is_transport_or_pass = any(c in ("transport", "road_pass") for c in categories) or not categories

    special_focus = (
        "Особый фокус для ТРАНСПОРТА / ПЕРЕВАЛА / ТРАНЗИТНОЙ ТОЧКИ: укажи время первого и последнего рейса "
        "(фуникулер, метро, электричка, паром), интервалы движения, а также сезонные, ночные или погодные перекрытия "
        "(закрытие ворот, калиток, лестниц и троп при ливне/шторме) в массиве `access_restrictions` и флаге `seasonal_or_gated`."
        if is_transport_or_pass
        else "Проверь точные часы работы по дням недели (`mon`..`sun`), наличие дневного перерыва на сиесту "
        "(два интервала в один день), за сколько минут до закрытия прекращается вход (`last_entry_offset_min`), "
        "выходные дни (`closed_weekdays`), стоимость взрослого билета/чека (`adult_ticket_price`) и необходимость брони (`reservation_required`)."
    )

    website_block = (
        f"\nТЕКСТ С ОФИЦИАЛЬНОГО САЙТА ({place.official_website}):\n{website_snippet}\n"
        if website_snippet
        else f"\nОфициальный сайт: {place.official_website or 'не указан'} (используй достоверные официальные данные).\n"
    )

    requested_keys: list[str] = []
    if want_logistics:
        requested_keys.append(
            '"logistics": {"weekly_hours": {"mon": [{"open_time": "09:00", "close_time": "19:00"}]}, '
            '"closed_weekdays": [], "last_entry_offset_min": 0, "seasonal_or_gated": false, '
            '"access_restrictions": [], "adult_ticket_price": "15 €", '
            '"official_ticket_url": null, "reservation_required": false}'
        )
    if want_tips:
        requested_keys.append(
            '"ai_practical_tips": "2-4 кратких прикладных пункта на русском языке (вход/очереди/гардероб, '
            'лучший ракурс и время света, специалитет в кафе или правила пересадки/прохода)"'
        )
    if want_story:
        requested_keys.append(
            '"ai_story": "Живой, достоверный историко-культурный рассказ на русском языке для чтения и аудиогида на месте (без упоминания имен участников поездки)"'
        )

    schema_hint = "{\n  " + ",\n  ".join(requested_keys) + "\n}"
    return (
        f"ОБЪЕКТ: «{place.name}» (категории: {cats_str}, координаты: {place.lat:.6f}, {place.lng:.6f})\n"
        f"ПРОВЕРЕННЫЙ АДРЕС: {verified_address}\n"
        f"{website_block}\n"
        f"ЗАДАЧА: {special_focus}\n"
        f"Не выдумывай другой город и никогда не упоминай имена путешественников.\n"
        f"Верни СТРОГО валидный JSON-объект следующей структуры без лишнего текста:\n{schema_hint}"
    )


async def run_place_enrichment_pipeline(
    db: Session,
    trip_dir: Path,
    place: Place,
    fetch_google_places: bool = True,
    enrich_logistics: bool = True,
    enrich_practical_tips: bool = True,
    enrich_story: bool = True,
    allow_quota_error_propagate: bool = False,
) -> str | None:
    """Выполняет конвейер обогащения точки `Place` (Google Places API + скрапинг оф. сайта + Gemini).

    Гарантирует:
    - Неприкосновенность `place.user_notes`.
    - Защиту всех ключей из `place.locked_fields_json` при слиянии `logistics_json`.
    - Проставление достоверного `verification_source` (`official_site_ai` | `google_places` | сохранение `user_manual`).

    Args:
        db (Session): Активная сессия `trip.db`.
        trip_dir (Path): Папка поездки `data/trips/{trip_slug}`.
        place (Place): Обогащаемая ORM-запись `Place`.
        fetch_google_places (bool): Выполнять ли запрос к Google Places API (New) через `Quota Guard`.
        enrich_logistics (bool): Запускать ли проверку расписания, `last_entry` и ограничений.
        enrich_practical_tips (bool): Генерировать ли `ai_practical_tips`.
        enrich_story (bool): Генерировать ли `ai_story`.
        allow_quota_error_propagate (bool): Пробрасывать ли `QuotaExceededError` наружу (для явных запросов).

    Returns:
        str | None: Имя использованной ИИ-модели (`model_used`) либо `None`.
    """
    preserved_user_notes = place.user_notes
    current_logistics, locked_fields = _load_existing_logistics_and_locks(place)
    got_google_places_data = False

    # Шаг 1. Базовая сверка через экономичный Google Places API (New)
    if fetch_google_places:
        g_data: dict[str, Any] | None = None
        try:
            if place.google_place_id:
                g_data = await fetch_google_place_details(db, place.google_place_id)
            else:
                candidates = await search_google_places_text(
                    trip_db=db,
                    text_query=place.name,
                    lat_bias=place.lat,
                    lng_bias=place.lng,
                    radius_m=3000.0,
                    max_results=1,
                )
                if candidates:
                    g_data = candidates[0]
        except QuotaExceededError:
            if allow_quota_error_propagate:
                raise
            g_data = None
        except Exception:
            g_data = None

        if isinstance(g_data, dict) and g_data:
            got_google_places_data = True
            if g_data.get("google_place_id") and not place.google_place_id:
                place.google_place_id = str(g_data["google_place_id"])
            if g_data.get("address") and not place.address:
                place.address = str(g_data["address"])
            if g_data.get("official_website") and not place.official_website:
                place.official_website = str(g_data["official_website"])
            if isinstance(g_data.get("logistics"), dict):
                current_logistics, locked_fields = merge_logistics_respecting_locks(
                    existing_logistics=current_logistics,
                    incoming_logistics=g_data["logistics"],
                    locked_fields=locked_fields,
                    manual_edit=False,
                )

    # Шаг 2. ИИ-обогащение логистики (с чтением официального сайта), шпаргалки и истории
    model_used: str | None = None
    got_official_site_ai = False
    if enrich_logistics or enrich_practical_tips or enrich_story:
        cat_rows = (
            db.query(PlaceCategory)
            .filter(PlaceCategory.place_id == place.id)
            .order_by(PlaceCategory.is_primary.desc(), PlaceCategory.category.asc())
            .all()
        )
        categories = [r.category for r in cat_rows]
        verified_addr = place.address or await fetch_nominatim_verified_address(place.lat, place.lng)
        website_snippet = (
            await fetch_official_website_snippet(place.official_website)
            if enrich_logistics and place.official_website
            else ""
        )

        prompt = _build_enrichment_prompt(
            place=place,
            categories=categories,
            verified_address=verified_addr,
            website_snippet=website_snippet,
            want_logistics=enrich_logistics,
            want_tips=enrich_practical_tips,
            want_story=enrich_story,
        )
        sys_ctx = load_trip_context(trip_dir)
        ai_res = await ask_ai_navigator_with_meta(
            prompt=prompt,
            system_context=sys_ctx,
            use_google_search=True,
            expect_json=True,
        )
        model_used = ai_res.model_used

        if not ai_res.is_error and not ai_res.text.strip().startswith(ERROR_PREFIX):
            parsed = extract_json_object(ai_res.text)
            if enrich_logistics and isinstance(parsed.get("logistics"), dict):
                current_logistics, locked_fields = merge_logistics_respecting_locks(
                    existing_logistics=current_logistics,
                    incoming_logistics=parsed["logistics"],
                    locked_fields=locked_fields,
                    manual_edit=False,
                )
                if current_logistics.adult_ticket_price and not place.price_level:
                    place.price_level = current_logistics.adult_ticket_price
                got_official_site_ai = True

            if enrich_practical_tips and parsed.get("ai_practical_tips"):
                tips_val = parsed["ai_practical_tips"]
                if isinstance(tips_val, list):
                    place.ai_practical_tips = "\n".join(f"- {str(item).strip()}" for item in tips_val if str(item).strip())
                else:
                    place.ai_practical_tips = str(tips_val).strip()

            if enrich_story and parsed.get("ai_story"):
                place.ai_story = str(parsed["ai_story"]).strip()
            elif enrich_story and not parsed and ai_res.text.strip():
                # Резерв на случай, если текстовая модель ответила чистым Markdown без JSON-обертки
                place.ai_story = ai_res.text.strip()

            place.ai_verified_at = utc_now()

    # Сохраняем логистику, замки и честный источник верификации
    place.logistics_json = json.dumps(current_logistics.model_dump(), ensure_ascii=False)
    place.locked_fields_json = json.dumps(locked_fields, ensure_ascii=False)

    if got_official_site_ai:
        if place.verification_source != "user_manual" or website_snippet or not locked_fields:
            place.verification_source = "official_site_ai"
    elif got_google_places_data and place.verification_source == "none":
        place.verification_source = "google_places"

    # Гарантия 100% неприкосновенности личных заметок пользователя
    place.user_notes = preserved_user_notes

    # Синхронизация с .md файлом для совместимости с режимом roadtrip
    settings = db.query(TripSettings).first()
    if place.ai_story and (not settings or getattr(settings, "trip_mode", "roadtrip") == "roadtrip"):
        md_path = trip_dir / "places" / f"{place.slug}.md"
        if not md_path.exists() or md_path.stat().st_size < 120:
            md_path.write_text(f"# {place.name}\n\n{place.ai_story}\n", encoding="utf-8")

    place.updated_at = utc_now()
    db.commit()
    db.refresh(place)
    return model_used
