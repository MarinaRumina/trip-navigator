"""Сервис гео-привязки (Nominatim Reverse Geocoding) и обогащения промпта точки маршрута (`Place`).

Исключает географические галлюцинации ИИ-моделей при генерации и дополнении гидов (`places/{slug}.md`):
- Запрашивает фактический город, район, улицу и регион по координатам `lat, lng` через OpenStreetMap Nominatim.
- Определяет соседние точки того же дня маршрута (`prev_place_name -> next_place_name`).
- Извлекает исходные заметки из KML-карты (`places/{slug}.md`) и формирует промпт со строгим запретом
  выдумывать другой город, адрес или несуществующие исторические факты.
"""

import re
import httpx
from sqlalchemy.orm import Session

from app.config import NOMINATIM_BASE_URL
from app.models import Place

# Кэш результатов обратного геокодирования Nominatim в памяти процесса по (round(lat, 3), round(lng, 3))
_NOMINATIM_CACHE: dict[tuple[float, float], str] = {}


async def fetch_nominatim_verified_address(lat: float, lng: float) -> str:
    """Выполняет обратное геокодирование координат через OpenStreetMap Nominatim с in-memory кэшированием.

    Args:
        lat (float): Широта точки маршрута.
        lng (float): Долгота точки маршрута.

    Returns:
        str: Проверенный фактический адрес (город, улица, регион и `display_name`)
        или строка с координатами при недоступности сети.
    """
    cache_key = (round(float(lat), 3), round(float(lng), 3))
    if cache_key in _NOMINATIM_CACHE:
        return _NOMINATIM_CACHE[cache_key]

    url = (
        f"{NOMINATIM_BASE_URL.rstrip('/')}/reverse"
        f"?format=jsonv2&lat={lat}&lon={lng}&accept-language=ru,sk"
    )
    headers = {"User-Agent": "TripPilot/1.0"}
    try:
        async with httpx.AsyncClient(timeout=6.0) as http_client:
            resp = await http_client.get(url, headers=headers)
            resp.raise_for_status()
            data = resp.json()
            if not isinstance(data, dict):
                return f"Координаты: {lat:.6f}, {lng:.6f}"

            addr = data.get("address") or {}
            city = (
                addr.get("city")
                or addr.get("town")
                or addr.get("village")
                or addr.get("municipality")
                or addr.get("suburb")
                or addr.get("city_district")
                or ""
            )
            road = (
                addr.get("road")
                or addr.get("pedestrian")
                or addr.get("Aeroway")
                or addr.get("aeroway")
                or ""
            )
            house = addr.get("house_number") or ""
            region = addr.get("state") or addr.get("county") or ""
            display_name = str(data.get("display_name") or "").strip()

            parts: list[str] = []
            if city:
                parts.append(f"Город/нас. пункт: {city}")
            if road:
                street_full = f"{road} {house}".strip()
                parts.append(f"Улица: {street_full}")
            if region:
                parts.append(f"Регион: {region}")
            if display_name:
                parts.append(f"Полный адрес OSM: {display_name}")

            if parts:
                verified_str = " | ".join(parts)
                _NOMINATIM_CACHE[cache_key] = verified_str
                return verified_str
    except Exception:
        pass

    return f"Координаты: {lat:.6f}, {lng:.6f}"


def get_day_neighbors_context(db: Session, place: Place) -> tuple[str, str]:
    """Находит предыдущую и следующую точки маршрута того же дня для понимания логистического контекста.

    Args:
        db (Session): Сессия базы данных поездки.
        place (Place): Текущая точка маршрута.

    Returns:
        tuple[str, str]: `(prev_place_name, next_place_name)`.
    """
    day_places = (
        db.query(Place)
        .filter(Place.day_number == place.day_number)
        .order_by(Place.sort_order.asc(), Place.id.asc())
        .all()
    )
    if not day_places:
        return "Начало дня", "Конец дня"

    idx = next((i for i, p in enumerate(day_places) if p.id == place.id), -1)
    if idx == -1:
        return day_places[-1].name, "Конец дня"

    prev_name = day_places[idx - 1].name if idx > 0 else "Начало маршрута дня"
    next_name = (
        day_places[idx + 1].name
        if idx + 1 < len(day_places)
        else "Финал маршрута дня"
    )
    return prev_name, next_name


def extract_kml_notes_section(markdown_text: str) -> str:
    """Извлекает исходные заметки и ссылки из KML-карты, чтобы не потерять их при регенерации гида.

    Args:
        markdown_text (str): Текущее содержимое файла `places/{slug}.md`.

    Returns:
        str: Блок исходных заметок из карты или весь исходный текст без старого ИИ-дополнения.
    """
    if not markdown_text or not markdown_text.strip():
        return ""
    cleaned = re.split(r"\n##\s*(?:✨\s*Дополнение от ИИ-гида|🤖\s*Гид от ИИ)", markdown_text)[0]
    return cleaned.strip()


def is_food_or_cafe_place(name: str, layer_category: str) -> bool:
    """Проверяет, относится ли точка к категории еды, кафе, сыроварен или колыб (`snack`, `meal`, `food`).

    Args:
        name (str): Название точки маршрута.
        layer_category (str): Категория слоя точки.

    Returns:
        bool: `True`, если локация является гастрономической точкой.
    """
    if (layer_category or "").lower() in ("snack", "meal", "food"):
        return True
    n_low = (name or "").lower()
    return any(
        kw in n_low
        for kw in (
            "колыб",
            "koliba",
            "салаш",
            "salaš",
            "salas",
            "ресторан",
            "reštaurácia",
            "кафе",
            "kaviareň",
            "сыроварн",
            "пекарн",
            "кондитер",
        )
    )


async def build_place_guide_prompt(
    db: Session,
    place: Place,
    existing_md_text: str,
    mode: str = "generate",
) -> tuple[str, str]:
    """Строит верифицированный промпт для генерации/дополнения гида точки без гео-галлюцинаций.

    Для гастрономических точек (`snack`, `meal`, `food`) обязательно включает блок
    «Что заказать здесь (Шпаргалка по меню)» с 3–5 блюдами на словацком языке, переводом и ценой.

    Args:
        db (Session): Сессия базы данных поездки.
        place (Place): ORM-объект точки маршрута.
        existing_md_text (str): Существующий текст из `places/{slug}.md`.
        mode (str): Режим `"generate"` или `"append"`.

    Returns:
        tuple[str, str]: `(prompt, verified_address)`.
    """
    verified_address = await fetch_nominatim_verified_address(place.lat, place.lng)
    prev_place_name, next_place_name = get_day_neighbors_context(db, place)
    existing_md_notes = (
        extract_kml_notes_section(existing_md_text)
        or existing_md_text.strip()
        or "Заметки отсутствуют"
    )
    is_gastro = is_food_or_cafe_place(place.name, place.layer_category)

    facts_header = (
        f"ЛОКАЦИЯ: «{place.name}» (День {place.day_number or 1}, категория: {place.layer_category}, "
        f"координаты: {place.lat}, {place.lng})\n"
        f"ФАКТИЧЕСКИЙ АДРЕС ПО КООРДИНАТАМ (OpenStreetMap): {verified_address}\n"
        f"КОНТЕКСТ В МАРШРУТЕ ДНЯ: Находится рядом с точкой '{prev_place_name}' -> '{next_place_name}'\n"
        f"ИСХОДНЫЕ ЗАМЕТКИ ИЗ КАРТЫ:\n{existing_md_notes}\n\n"
        f"КРИТИЧЕСКИ ВАЖНО:\n"
        f"1) Никогда не выдумывай другой город или адрес! Описывай место строго по указанному фактическому адресу ({verified_address}) и его роли в маршруте "
        f"(например, если в названии [МАШИНА] EDENcars рядом с аэропортом Братиславы — это пункт получения нашего прокатного авто "
        f"в Братиславе в 03:00 ночи из Паспорта поездки context.md, дай практические советы по осмотру машины при приемке ночью, "
        f"выезду с парковки и проверке виньетки eZnamka!). Если информации нет, запрещено придумывать истории или новые факты.\n"
        f"2) ЗАПРЕЩЕНО упоминать имена участников в тексте ответа ('для Светланы', 'для Марины', 'для Вики', 'для Димы'). "
        f"Пиши обезличенно и естественно: например, 'ровная прогулочная дорожка без ступенек и с лавочками для отдыха', "
        f"'отличная точка и мягкий свет для эффектных кадров', 'место с приятной атмосферой'.\n"
        f"3) ЗАПРЕЩЕНО называть марку и модель машины ('Hyundai Tucson'). Пиши просто 'машина' (или 'кроссовер' только там, "
        f"где речь идет о грунтовых дорогах/крутых перевалах и реально важен клиренс).\n\n"
    )

    gastro_instruction = (
        "\nОБЯЗАТЕЛЬНО добавь отдельный раздел `## Что заказать здесь (Шпаргалка по меню)`:\n"
        "Укажи 3–5 главных местных блюд или специалитетов именно этого места в формате списка:\n"
        "- **Оригинальное название на местном языке (например, Bryndzové halušky)** — перевод на русский и краткое описание вкуса (~9–12 € / чел.)\n"
        "Это нужно, чтобы легко найти блюдо в меню или показать официанту."
        if is_gastro
        else ""
    )

    if mode == "append" and existing_md_text.strip():
        task_instruction = (
            "Дополни существующую заметку проверенными интересными фактами, практическими советами "
            "(парковка, логистика, билеты или порядок действий на месте), а также укажи актуальный рейтинг Google "
            "(например, ★ 4.8) и ценовой диапазон / стоимость билета в евро (€) на русском языке в формате Markdown."
            + gastro_instruction
        )
    else:
        task_instruction = (
            "Создай живой, точный и полезный гид по этой точке на русском языке в формате Markdown:\n"
            "0) В первой строке укажи краткую сводку: `Рейтинг Google: ★ X.X | Цены / Билеты: ... € (или Бесплатно)`,\n"
            "1) О чем это место и его роль в нашем дне маршрута (для исторических мест — реальная история и легенды, "
            "для логистических/дорожных точек — точная памятка действий),\n"
            "2) На что обратить внимание на месте,\n"
            "3) Практические советы (парковка, подъезд, сколько времени заложить, стоимость входа/чека)."
            + gastro_instruction
        )

    return facts_header + task_instruction, verified_address
