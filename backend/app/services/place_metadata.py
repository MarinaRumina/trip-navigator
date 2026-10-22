"""Универсальный сервис извлечения и пакетного ИИ-обогащения метаданных точек маршрута (`Place`).

Принципы:
- Полное отсутствие хардкода конкретных стран, городов или достопримечательностей.
- Отсутствие выдуманных («гипотетических») рейтингов и цен: до проверки через ИИ (или явного указания
  в описании карты KML) `rating = None`, `reviews_count = None`, а `price_level = None`
  (либо `"Бесплатно"` для путевых точек трасс и явно бесплатных объектов).
- Пакетное ИИ-обогащение (`enrich_places_batch_with_ai`) через Gemini с `google_search` батчами по 10–15 точек:
  определяет точный `layer_category`, реальный рейтинг Google Maps (`rating`, `reviews_count`),
  стоимость билета или чека **строго на 1 взрослого человека** (`price_per_person`) и `recommended_duration_min`,
  сохраняя результат и метку времени `metadata_verified_at` в `trip.db`.
"""

import json
from pathlib import Path
import re
from typing import Any
from sqlalchemy.orm import Session

from app.models import Place, PlaceLayer, utc_now
from app.services.gemini_agent import ask_ai_navigator_with_meta, load_trip_context

VALID_SYSTEM_LAYERS = {
    "attraction",
    "viewpoint",
    "parking",
    "waypoint",
    "snack",
    "meal",
    "hotel",
    "entertainment",
    "shopping",
    "logistics",
}

PRICE_EXTRACT_RE = re.compile(
    r"((?:вход|билет[а-я]*|цена|парковка|чек)[^.\n,;]{0,30}?\d+(?:[.,]\d+)?(?:\s*[–-]\s*\d+(?:[.,]\d+)?)?\s*(?:€|евро|eur|₪|ils|\$|usd)(?:\s*/\s*(?:чел\.?|ч\.?|час))?|\d+(?:[.,]\d+)?\s*(?:€|евро|eur)\s*/\s*(?:час|ч\.?|чел\.?)|\bбесплатно\b)",
    re.IGNORECASE,
)
RATING_EXTRACT_RE = re.compile(
    r"(?:★|рейтинг(?:\s+google)?[:\s]*|оценка[:\s]*)([1-5]\.\d)",
    re.IGNORECASE,
)


def format_price_per_person(raw_price: str | None, layer_category: str = "attraction") -> str | None:
    """Нормализует строку стоимости к понятному формату на 1 взрослого человека.

    Args:
        raw_price (str | None): Исходная строка цены из KML или ответа ИИ.
        layer_category (str): Категория слоя точки маршрута.

    Returns:
        str | None: Отформатированная цена (например, `'Вход: 10 € / чел.'`, `'Чек: 12–18 € / чел.'`, `'Бесплатно'`) или `None`.
    """
    if not raw_price:
        return None
    cleaned = re.sub(r"\s+", " ", raw_price).strip().strip(".,;")
    if not cleaned:
        return None
    low = cleaned.lower()
    if low in ("null", "none", "нет", "неизвестно", "-", "n/a"):
        return None
    if "бесплатн" in low or "free" in low:
        return "Бесплатно"

    # Если уже указан "/ чел" или "парковка", аккуратно капитализируем первую букву
    if "/ чел" in low or "/чел" in low or "парковк" in low or "/ ч" in low:
        return cleaned[0].upper() + cleaned[1:]

    # Если есть сумма в валюте без указания "/ чел.", добавим суффикс "/ чел." для билетов и еды
    has_currency = any(sym in low for sym in ("€", "евро", "eur", "$", "₪"))
    if has_currency and layer_category in ("attraction", "entertainment", "meal", "snack"):
        prefix = ""
        if layer_category in ("meal", "snack") and not any(
            w in low for w in ("чек", "порци", "обед", "ужин", "кофе", "вход")
        ):
            prefix = "Чек: "
        elif layer_category in ("attraction", "entertainment") and not any(
            w in low for w in ("вход", "билет", "экскурси", "терм")
        ):
            prefix = "Вход: "
        base_str = f"{prefix}{cleaned}"
        return f"{base_str[0].upper() + base_str[1:]} / чел."

    return cleaned[0].upper() + cleaned[1:]


def infer_wc_and_coffee(
    name: str,
    description: str = "",
    layer_category: str = "attraction",
) -> tuple[bool, bool]:
    """Автоматически определяет наличие туалета (`has_wc`) и кофе (`has_coffee`) по типу и описанию места.

    Args:
        name (str): Название точки маршрута.
        description (str): Описание локации из KML или заметки.
        layer_category (str): Категория слоя (`snack`, `meal`, `attraction`, `entertainment` и т.д.).

    Returns:
        tuple[bool, bool]: Пара `(has_wc, has_coffee)`.
    """
    combined = f"{name or ''} {description or ''}".lower()
    cat = (layer_category or "attraction").lower()

    has_wc = False
    has_coffee = False

    if cat in ("snack", "meal", "food", "hotel", "entertainment", "shopping", "logistics"):
        has_wc = True
        has_coffee = True

    wc_keywords = (
        "туалет",
        "wc",
        "toalety",
        "санузел",
        "замок",
        "град",
        "hrad",
        "zámok",
        "zamok",
        "музей",
        "múzeum",
        "пещер",
        "jaskyňa",
        "терм",
        "aquapark",
        "колыб",
        "koliba",
        "салаш",
        "salaš",
        "salas",
        "кафе",
        "kaviareň",
        "ресторан",
        "reštaurácia",
        "отель",
        "hotel",
        "бензин",
        "заправк",
        "азс",
        "slovnaft",
        "omv",
        "shell",
        "orlen",
        "торговый центр",
        "супермаркет",
        "аэропорт",
        "letisko",
    )
    coffee_keywords = (
        "кофе",
        "kava",
        "káva",
        "кафе",
        "kaviareň",
        "cafe",
        "coffee",
        "пекарн",
        "кондитер",
        "сыроварн",
        "салаш",
        "salaš",
        "salas",
        "колыб",
        "koliba",
        "ресторан",
        "reštaurácia",
        "буфет",
        "бистро",
        "терм",
        "aquapark",
        "бензин",
        "заправк",
        "азс",
        "slovnaft",
        "omv",
        "shell",
        "orlen",
        "маккафе",
        "mccafe",
    )

    if any(kw in combined for kw in wc_keywords):
        has_wc = True
    if any(kw in combined for kw in coffee_keywords):
        has_coffee = True
        has_wc = True

    if "без туалета" in combined or "туалета нет" in combined:
        has_wc = False

    return has_wc, has_coffee


def enrich_place_metadata(
    name: str,
    description: str = "",
    layer_category: str = "attraction",
    lat: float | None = None,
    lng: float | None = None,
) -> dict[str, Any]:
    """Извлекает только явно указанные в описании KML метаданные без выдуманных шаблонных цен и рейтингов.

    Если в тексте описания нет явного рейтинга или цены, возвращает `rating = None`, `reviews_count = None`
    и `price_level = None` (либо `'Бесплатно'` для путевых точек трасс и явно бесплатных объектов),
    чтобы точка получила честные проверенные данные через пакетное ИИ-обогащение (`enrich_places_batch_with_ai`).

    Args:
        name (str): Название локации.
        description (str): Описание локации из KML или заметки.
        layer_category (str): Категория слоя точки (`attraction`, `viewpoint`, `parking`, `waypoint` и т.д.).
        lat (float | None): Широта локации (не используется для хардкода).
        lng (float | None): Долгота локации (не используется для хардкода).

    Returns:
        dict[str, Any]: Словарь с ключами `rating`, `reviews_count`, `price_level`, `has_wc`, `has_coffee`.
    """
    _ = (lat, lng)
    n_low = (name or "").lower()
    desc_low = (description or "").lower()
    combined_low = f"{n_low} {desc_low}"
    has_wc, has_coffee = infer_wc_and_coffee(name, description, layer_category)

    # 1. Извлекаем только явно присутствующую цену из текста KML
    explicit_price: str | None = None
    price_match = PRICE_EXTRACT_RE.search(description or "")
    if price_match:
        explicit_price = format_price_per_person(price_match.group(1), layer_category)

    # 2. Извлекаем только явно указанный рейтинг из текста KML (если автор карты записал его в заметку)
    explicit_rating: float | None = None
    r_match = RATING_EXTRACT_RE.search(description or "")
    if r_match:
        try:
            val = float(r_match.group(1))
            if 1.0 <= val <= 5.0:
                explicit_rating = val
        except ValueError:
            pass

    # 3. Очевидные бесплатные категории (путевые точки трасс или явная пометка "бесплатно")
    if layer_category == "waypoint":
        return {
            "rating": explicit_rating,
            "reviews_count": None,
            "price_level": "Бесплатно",
            "has_wc": has_wc,
            "has_coffee": has_coffee,
        }

    if "бесплатн" in combined_low and explicit_price is None:
        explicit_price = "Бесплатно"

    return {
        "rating": explicit_rating,
        "reviews_count": None,
        "price_level": explicit_price,
        "has_wc": has_wc,
        "has_coffee": has_coffee,
    }


def parse_ai_guide_metadata(markdown_text: str) -> dict[str, Any]:
    """Извлекает рейтинг (`rating`), отзывы (`reviews_count`) и цену на 1 человека (`price_level`) из ИИ-гида.

    Args:
        markdown_text (str): Текст ответа ИИ-модели в формате Markdown.

    Returns:
        dict[str, Any]: Найденные поля `rating`, `reviews_count`, `price_level`.
    """
    result: dict[str, Any] = {
        "rating": None,
        "reviews_count": None,
        "price_level": None,
    }
    if not markdown_text:
        return result

    r_match = RATING_EXTRACT_RE.search(markdown_text)
    if r_match:
        try:
            val = float(r_match.group(1))
            if 1.0 <= val <= 5.0:
                result["rating"] = val
        except ValueError:
            pass

    rev_match = re.search(r"(\d[\d\s\xa0]{1,7})\s*отзыв", markdown_text, re.IGNORECASE)
    if rev_match:
        digits = re.sub(r"\D", "", rev_match.group(1))
        if digits:
            result["reviews_count"] = int(digits)

    p_match = PRICE_EXTRACT_RE.search(markdown_text)
    if p_match:
        result["price_level"] = format_price_per_person(p_match.group(1))

    return result


def _extract_json_array_from_text(raw_text: str) -> list[dict[str, Any]]:
    """Безопасно извлекает массив или объект JSON из ответа LLM (включая Markdown-блоки ```json)."""
    if not raw_text:
        return []
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    for candidate in (cleaned,):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, list):
                return [item for item in parsed if isinstance(item, dict)]
            if isinstance(parsed, dict):
                for key in ("places", "items", "results", "data"):
                    if isinstance(parsed.get(key), list):
                        return [item for item in parsed[key] if isinstance(item, dict)]
                return [parsed]
        except Exception:
            pass

    # Попытка вырезать первый JSON-массив [...] из произвольного текста
    arr_start = cleaned.find("[")
    arr_end = cleaned.rfind("]")
    if arr_start != -1 and arr_end > arr_start:
        try:
            parsed = json.loads(cleaned[arr_start : arr_end + 1])
            if isinstance(parsed, list):
                return [item for item in parsed if isinstance(item, dict)]
        except Exception:
            pass
    return []


async def enrich_places_batch_with_ai(
    db: Session,
    trip_dir: Path,
    day_number: int | None = None,
    force_refresh: bool = True,
    batch_size: int = 12,
) -> dict[str, Any]:
    """Пакетно проверяет и обогащает точки маршрута через ИИ Gemini с `google_search`.

    Отправляет точки батчами по `batch_size` (10–15 точек за 1 запрос) и запрашивает строгий JSON:
    - `id`: ID точки в БД;
    - `layer_category`: проверенный слой точки (`attraction`, `viewpoint`, `parking`, `waypoint`,
      `snack`, `meal`, `hotel`, `entertainment`, `shopping`, `logistics`);
    - `rating`: реальный рейтинг места в Google Maps (`1.0..5.0` или `null` для простых участков трасс);
    - `reviews_count`: реальное/ориентировочное число отзывов в Google Maps (`int` или `null`);
    - `price_per_person`: реальная стоимость входного билета **на 1 взрослого человека**
      (например, `"Вход: 12 € / чел."`, `"Бесплатно"`, а для кафе/ресторанов — средний чек
      **на 1 человека**, например `"Чек: 12–18 € / чел."`);
    - `recommended_duration_min`: рекомендуемое время на объекте в минутах.

    Args:
        db (Session): Активная сессия базы данных поездки.
        trip_dir (Path): Папка поездки (`data/trips/{trip_slug}`).
        day_number (int | None): Конкретный день маршрута или `None` для всех точек поездки.
        force_refresh (bool): Обновлять ли точки, у которых уже есть `metadata_verified_at`.
        batch_size (int): Размер одного батча точек (по умолчанию 12).

    Returns:
        dict[str, Any]: Статистика обработки (`processed_count`, `updated_count`, `model_used`).
    """
    query = db.query(Place)
    if day_number is not None:
        query = query.filter(Place.day_number == day_number)
    places = query.order_by(Place.day_number.asc(), Place.sort_order.asc(), Place.id.asc()).all()

    if not force_refresh:
        places = [p for p in places if p.metadata_verified_at is None]

    if not places:
        return {
            "processed_count": 0,
            "updated_count": 0,
            "model_used": None,
        }

    valid_layers = set(VALID_SYSTEM_LAYERS) | {
        row.slug for row in db.query(PlaceLayer).all()
    }
    sys_context = load_trip_context(trip_dir)
    places_dir = trip_dir / "places"

    total_processed = 0
    total_updated = 0
    last_model_used: str | None = None

    for start_idx in range(0, len(places), batch_size):
        batch = places[start_idx : start_idx + batch_size]
        total_processed += len(batch)

        items_payload: list[dict[str, Any]] = []
        for pl in batch:
            md_file = places_dir / f"{pl.slug}.md"
            notes_snippet = ""
            if md_file.exists():
                raw_md = md_file.read_text(encoding="utf-8")
                notes_snippet = re.sub(r"\s+", " ", raw_md).strip()[:280]
            items_payload.append(
                {
                    "id": pl.id,
                    "name": pl.name,
                    "lat": round(pl.lat, 5),
                    "lng": round(pl.lng, 5),
                    "current_layer": pl.layer_category,
                    "notes": notes_snippet,
                }
            )

        prompt = (
            "Проведи точную проверку списка точек маршрута по их названию, описанию и координатам GPS.\n"
            "Для КАЖДОЙ точки верни проверенные данные в формате JSON-массива объектов `[{...}, ...]`:\n"
            "- `id` (int): точный ID точки из входного списка;\n"
            "- `layer_category` (str): один из слоев (`attraction`, `viewpoint`, `parking`, `waypoint`, "
            "`snack`, `meal`, `hotel`, `entertainment`, `shopping`, `logistics`). "
            "Важно: дорожные аномалии, смотровые площадки, панорамные мосты и виадуки — это `viewpoint`; "
            "супермаркеты, торговые центры и сувенирные лавки — `shopping`; путевые точки трасс — `waypoint`;\n"
            "- `rating` (float | null): реальный рейтинг места в Google Maps (например `4.8`), "
            "или `null`, если это просто участок трассы (`waypoint`) без карточки в Google Maps;\n"
            "- `reviews_count` (int | null): примерное количество отзывов в Google Maps (например `3400`) или `null`;\n"
            "- `price_per_person` (str): ТОЛЬКО реальная стоимость входного билета НА 1 ВЗРОСЛОГО ЧЕЛОВЕКА "
            "(например: `\"Вход: 12 € / чел.\"` или `\"Бесплатно\"` для бесплатных природных ущелий, озер, площадей, "
            "лесных дорог, гравитационных аномалий, виадуков и бесплатных парковок; для платных парковок — "
            "`\"Парковка: ~2–3 €\"`; для кафе/ресторанов/колыб — средний чек НА 1 ЧЕЛОВЕКА, например `\"Чек: 12–18 € / чел.\"`);\n"
            "- `recommended_duration_min` (int): рекомендуемое время осмотра в минутах (`0` для `parking`, `waypoint`, `hotel`; "
            "`15–25` для `viewpoint`; `35–45` для `snack`/`shopping`; `60` для `meal`; `60–120` для замков и музеев);\n"
            "- `has_wc` (bool): есть ли на локации или у входа туалет (`true` для кафе, колыб, салашей, замков, музеев, терм, ТЦ, заправок);\n"
            "- `has_coffee` (bool): можно ли купить кофе / горячие напитки (`true` для кафе, колыб, салашей, пекарен, АЗС, терм).\n\n"
            f"ВХОДНОЙ СПИСОК ТОЧЕК:\n{json.dumps(items_payload, ensure_ascii=False, indent=2)}\n\n"
            "Верни ТОЛЬКО валидный JSON-массив `[{...}]` без лишнего текста."
        )

        ai_res = await ask_ai_navigator_with_meta(
            prompt=prompt,
            system_context=sys_context,
            use_google_search=True,
            expect_json=False,
        )
        if ai_res.is_error:
            continue
        if ai_res.model_used:
            last_model_used = ai_res.model_used

        enriched_items = _extract_json_array_from_text(ai_res.text)
        by_id: dict[int, dict[str, Any]] = {}
        for item in enriched_items:
            raw_id = item.get("id")
            if isinstance(raw_id, int) or (isinstance(raw_id, str) and raw_id.isdigit()):
                by_id[int(raw_id)] = item

        now_ts = utc_now()
        for pl in batch:
            info = by_id.get(pl.id)
            if not info:
                continue

            new_layer = str(info.get("layer_category") or "").strip().lower()
            if new_layer in valid_layers and pl.layer_category not in ("parking", "waypoint"):
                pl.layer_category = new_layer

            raw_rating = info.get("rating")
            if isinstance(raw_rating, (int, float)) and 1.0 <= float(raw_rating) <= 5.0:
                pl.rating = round(float(raw_rating), 1)
            elif raw_rating is None and pl.layer_category == "waypoint":
                pl.rating = None

            raw_reviews = info.get("reviews_count")
            if isinstance(raw_reviews, (int, float)) and int(raw_reviews) >= 0:
                pl.reviews_count = int(raw_reviews)
            elif raw_reviews is None and pl.layer_category == "waypoint":
                pl.reviews_count = None

            raw_price = info.get("price_per_person") or info.get("price_level")
            if isinstance(raw_price, str) and raw_price.strip():
                pl.price_level = format_price_per_person(raw_price, pl.layer_category)

            raw_dur = info.get("recommended_duration_min")
            if isinstance(raw_dur, (int, float)) and 0 <= int(raw_dur) <= 360:
                if pl.layer_category in ("parking", "waypoint", "hotel"):
                    pl.planned_duration_min = 0
                elif pl.planned_duration_min in (0, 20, 35, 60, 90):
                    pl.planned_duration_min = int(raw_dur)

            inferred_wc, inferred_coffee = infer_wc_and_coffee(
                pl.name, "", pl.layer_category
            )
            if isinstance(info.get("has_wc"), bool):
                pl.has_wc = bool(info["has_wc"]) or inferred_wc
            else:
                pl.has_wc = bool(getattr(pl, "has_wc", False)) or inferred_wc

            if isinstance(info.get("has_coffee"), bool):
                pl.has_coffee = bool(info["has_coffee"]) or inferred_coffee
            else:
                pl.has_coffee = bool(getattr(pl, "has_coffee", False)) or inferred_coffee

            pl.metadata_verified_at = now_ts
            total_updated += 1

        db.commit()

    return {
        "processed_count": total_processed,
        "updated_count": total_updated,
        "model_used": last_model_used,
    }
