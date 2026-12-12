"""Структурный анализатор текста расписания, фильтр псевдоточек (цен, фраз «Как добраться», шапок) и парсер встроенных координат `(lat, lng)`.

Вынесен в отдельный компактный модуль по принципу SRP (`.antigravityrules`):
1. Разбивает длинные путеводители (десятки тысяч символов) на:
   - вводную секцию общей логистики / бытовых советов (`intro_notes`, НЕ являющуюся точками Дня 1!);
   - отдельные секции по конкретным дням (`День 1..K` / `Day 1..K` / календарные даты);
   - опциональный встроенный JSON-блок точек в конце документа (если автор или генератор приложил каталог мест).
2. Извлекает встроенные координаты `(lat, lng)` напрямую из текста за `0` вызовов геокодера.
3. Жестко отбраковывает не-географические строки (фразы «Как добраться:», «Что смотреть:», «Бытовой лайфхак:»,
   цены «15 € (+2 € сад)», заголовки таблиц, голые домены сайтов и абстрактные действия «выход из дома / забрать чемоданы»).
4. Определяет, является ли указанное в тексте время жестким купленным билетным слотом (`is_booked_slot = True`)
   или обычным ориентировочным таймингом прогулки (`walk_time_hint`, который задает ТОЛЬКО `order_index`, но НЕ `fixed_time_slot`).
"""

from dataclasses import dataclass, field
from datetime import date
import json
import re
from typing import Any

from app.models import TripDay

# Координаты в тексте: (40.8453, 14.2508) или 40.8453, 14.2508
INLINE_COORDS_RE = re.compile(
    r"(?:\(|\b)(-?\d{1,2}\.\d{3,8})\s*,\s*(-?\d{1,3}\.\d{3,8})(?:\)|\b)"
)

# Заголовок дня в документе: "День 1", "## День 2 (13.12)", "Day 3:", "יום 1"
DAY_SECTION_HEADER_RE = re.compile(
    r"^\s*(?:#{1,4}\s*)?(?:\*{1,2})?(?:день|day|יום)\s*(\d{1,2})\b(.*)$",
    re.IGNORECASE,
)

# Заголовок секции альтернатив / на случай дождя внутри дня
OPTIONAL_SUBSECTION_HEADER_RE = re.compile(
    r"^\s*(?:#{1,4}\s*)?(?:\*{1,2})?(?:альтернатив\w*|на\s+случай\s+дождя|опциональн\w*|запасн\w*\s+вариант\w*|если\s+останется\s+время|optional|alternatives?|rainy\s+day)\b",
    re.IGNORECASE,
)

# Подпункты-пояснения, которые НИКОГДА не являются отдельными местами, а склеиваются в user_notes родительской точки
SUBPOINT_NOTE_PREFIX_RE = re.compile(
    r"^\s*(?:[-•*·–—]\s*)?(?:\*{1,2})?(?:"
    r"как\s+добраться|что\s+смотреть|что\s+заказать|что\s+попробовать|лайфхак|бытовой\s+лайфхак|"
    r"совет|важно|критически\s+важно|внимание|стоимость|цена|билет\w*|режим\s+работы|часы\s+работы|"
    r"рядом|обратно(?:\s+в\s+центр|\s+домой)?|пересадка|траволаторы\s+под|оплата\s+транспорта|"
    r"логистика\s+обратного|темп|маршрут\s+дня|статус\s*/\s*когда|место\s+и\s+ваш\s+слот|"
    r"официальный\s+сайт|в\s+кассах\s+на\s+входе|купить\s+заранее|на\s+месте|за\s+\d+\s*[–-]\s*\d+\s+дн|"
    r"экскурсии\s+каждый\s+час|работает\s+только|открыт\w*\s+в\s+|в\s+(?:понедельник|вторник|среду|четверг|пятницу|субботу|воскресенье)\s+закрыт|"
    r"прийти\s+за\s+\d+|выписка\s+из|забрать\s+чемодан\w*|выход\s+из\s+дома|возвращение\s+тем\s+же|"
    r"обед\s+и\s+отдых\s+дома|утром\s+\d+\s+\S+\s+до\s+\d{1,2}:\d{2}\s+вы\s+выписываетесь|"
    r"how\s+to\s+get|what\s+to\s+see|tip|price|tickets?|opening\s+hours"
    r")\b",
    re.IGNORECASE,
)

# Строки, являющиеся чистой ценой ("15 € (+2 € сад)", "~9–12 €", "от 6 € (с аудиогидом)", "16 € в кассе")
PURE_PRICE_STRING_RE = re.compile(
    r"^\s*(?:[~≈]|от\s+|до\s+)?\d+(?:[.,]\d+)?(?:\s*[/–-]\s*\d+(?:[.,]\d+)?)*\s*(?:€|евро\b|eur\b|\$|usd\b|₪|ils\b)",
    re.IGNORECASE,
)

# Голый домен/URL ("galleriaborbonica.com", "https://...")
BARE_DOMAIN_OR_URL_RE = re.compile(
    r"^\s*(?:https?://)?[a-z0-9.-]+\.(?:com|it|org|net|eu|gov|info|ru|il)(?:/\S*)?\s*$",
    re.IGNORECASE,
)

# Заголовки общих разделов путеводителя (не географические точки)
GENERIC_SECTION_TITLE_RE = re.compile(
    r"^\s*(?:"
    r"гид\s+по\s+всей\s+поездке|полный\s+маршрут\s+по\s+дням|базовая\s+логистика|"
    r"базовые\s+точки\s+проживания|главные\s+хитрости\s+передвижения|гастро-?шпаргалка|"
    r"густой\s+т[её]мный\s+.*кофе|траттории\s+с\s+настоящим|исторические\s+пиццерии\s+без|"
    r"вечерний\s+маршрут\s+по\s+огням.*:|открытые\s+.*дворики.*:|вместо\s+поездки\s+в\b|"
    r"кофейная\s+пауза\s+в\s+паре\s+минут"
    r")",
    re.IGNORECASE,
)

# Маркеры того, что время в тексте — действительно жесткий купленный билет/бронь, а НЕ просто час прогулки
EXPLICIT_BOOKED_SLOT_RE = re.compile(
    r"(?:куплен\w*\s+билет|подтвержден\w*\s+бронь|ваш\s+слот|фиксированн\w*\s+слот|"
    r"слот\s+входа|бронь\s+на\s+\d{1,2}:\d{2}|booked\s+slot|timed\s+entry\s+ticket|prenotazione\s+confermata)",
    re.IGNORECASE,
)


@dataclass
class ScheduleDaySection:
    """Выделенный блок текста конкретного календарного дня поездки."""

    day_number: int
    trip_date: str
    header_line: str
    raw_text: str


@dataclass
class StructuredScheduleDocument:
    """Результат структурной предобработки документа расписания до отправки в LLM."""

    intro_logistics_notes: str = ""
    day_sections: list[ScheduleDaySection] = field(default_factory=list)
    embedded_places_catalog: list[dict[str, Any]] = field(default_factory=list)


def extract_inline_coords(text: str | None) -> tuple[float, float] | None:
    """Извлекает координаты `(lat, lng)` из строки текста, если они валидны географически."""
    if not text:
        return None
    for m in INLINE_COORDS_RE.finditer(text):
        try:
            lat = float(m.group(1))
            lng = float(m.group(2))
            if -90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0:
                # Исключаем случайное совпадение с датами/ценами вроде "14.12, 15.30"
                if abs(lat) >= 1.0 or abs(lng) >= 1.0:
                    return lat, lng
        except ValueError:
            continue
    return None


def clean_extracted_place_name(raw_name: str | None) -> str:
    """Очищает название объекта от ведущих маркеров списка (`·`, `•`), тегов `[Транспорт]`, таймингов и хвостовых координат/цен."""
    s = (raw_name or "").strip()
    if not s:
        return ""
    # Убираем ведущие маркеры, номера и время вида "15:30 · [Транспорт] "
    s = re.sub(r"^\s*(?:[-•*·–—]+|\d+[.)])\s*", "", s)
    s = re.sub(
        r"^\s*\d{1,2}[:.]\d{2}(?:\s*[–—-]\s*\d{1,2}[:.]\d{2})?\s*(?:[·•–—:-]\s*)?",
        "",
        s,
    )
    s = re.sub(r"^\s*\[[^\]]{2,25}\]\s*", "", s)
    s = re.sub(r"^\s*(?:утренняя|вечерняя|дневная)\s+альтернатива[^:]{0,35}:\s*", "", s, flags=re.I)
    s = re.sub(r"^\s*база\s*\d+\s*\([^)]*\)\s*:\s*", "", s, flags=re.I)

    # Убираем суффикс вида " · Пн, 14.12 в 17:30" из сводных таблиц билетов
    s = re.sub(
        r"\s*[·•|]\s*(?:пн|вт|ср|чт|пт|сб|вс|mon|tue|wed|thu|fri|sat|sun)\b.*$",
        "",
        s,
        flags=re.I,
    )
    # Убираем в конце скобки, если внутри скобок координаты или цена/адрес длиннее 12 символов с цифрами
    s = re.sub(
        r"\s*\((?:[^()]*\d{1,2}\.\d{3,6}[^()]*|[^()]*[€$₪][^()]*)\)\s*$",
        "",
        s,
    )
    s = re.sub(r"\s+", " ", s).strip(" ·•–—:;,-")
    return s


def is_junk_non_place_entity(raw_name: str | None) -> bool:
    """Возвращает `True`, если строка является абзацем-пояснением, ценой, доменом, шапкой раздела или бытовым действием, а НЕ точкой карты."""
    raw = (raw_name or "").strip()
    if not raw:
        return True

    if SUBPOINT_NOTE_PREFIX_RE.match(raw):
        return True
    if PURE_PRICE_STRING_RE.match(raw):
        return True
    if BARE_DOMAIN_OR_URL_RE.match(raw):
        return True
    if GENERIC_SECTION_TITLE_RE.match(raw):
        return True

    cleaned = clean_extracted_place_name(raw)
    if len(cleaned) < 2 or len(cleaned) > 115:
        return True
    if PURE_PRICE_STRING_RE.match(cleaned) or BARE_DOMAIN_OR_URL_RE.match(cleaned):
        return True
    if SUBPOINT_NOTE_PREFIX_RE.match(cleaned) or GENERIC_SECTION_TITLE_RE.match(cleaned):
        return True

    low = cleaned.lower()
    # Табличные заголовки и статусы покупки билетов
    junk_exact_or_prefixes = (
        "цена (взрослый)",
        "цена",
        "стоимость",
        "статус",
        "место и ваш слот",
        "официальный сайт",
        "купить заранее",
        "в кассах на входе",
        "на месте",
        "выходной",
        "бесплатно",
        "отдых в отеле",
        "свободное время",
        "сборы в аэропорт",
        "завтрак дома",
    )
    if any(low == jp or low.startswith(jp + " ") or low.startswith(jp + ":") for jp in junk_exact_or_prefixes):
        return True

    # Длинные повествовательные предложения с глаголами/предлогами и двоеточием или точкой внутри
    words = cleaned.split()
    if len(words) >= 12 and (":" in cleaned or ". " in cleaned or "вы " in low or "держите " in low):
        return True
    if cleaned.endswith(":"):
        return True

    return False


def is_explicitly_booked_time_slot(
    has_db_lock: bool,
    llm_is_booked_flag: bool,
    notes_or_context: str | None,
) -> bool:
    """Решает, можно ли записывать время в жесткий `DayStop.fixed_time_slot`.

    Правило: обычные ориентировочные часы прогулки (`14:30`, `15:30`, `16:50`) определяют ТОЛЬКО `order_index`
    и подсказку в заметке, но НИКОГДА не становятся `fixed_time_slot`, чтобы не вызывать ложных ошибок опоздания к слоту билета.
    """
    if has_db_lock:
        return True
    if llm_is_booked_flag and notes_or_context and EXPLICIT_BOOKED_SLOT_RE.search(notes_or_context):
        return True
    return False


def _extract_embedded_json_places(text: str) -> tuple[str, list[dict[str, Any]]]:
    """Извлекает опциональный встроенный JSON-массив/объект точек из конца документа (например ```json ... ```), если он есть."""
    catalog: list[dict[str, Any]] = []
    cleaned_text = text

    for fence_match in list(re.finditer(r"```(?:json)?\s*(\{.*?\}|\[.*?\])\s*```", text, flags=re.DOTALL)):
        snippet = fence_match.group(1)
        try:
            parsed = json.loads(snippet)
        except Exception:
            continue
        items_cand: list[Any] = []
        if isinstance(parsed, list):
            items_cand = parsed
        elif isinstance(parsed, dict):
            for key in ("places", "items", "stops", "points", "locations"):
                if isinstance(parsed.get(key), list):
                    items_cand = parsed[key]
                    break
        valid_objs = [
            x for x in items_cand if isinstance(x, dict) and (x.get("name") or x.get("title"))
        ]
        if valid_objs:
            catalog.extend(valid_objs)
            cleaned_text = cleaned_text.replace(fence_match.group(0), "\n")

    return cleaned_text, catalog


def _match_date_in_header_line(line: str, trip_days: list[TripDay]) -> int | None:
    """Проверяет, является ли строка заголовком дня по календарной дате поездки (`12.12`, `12 декабря`, `2026-12-12`)."""
    stripped = line.strip()
    if len(stripped) > 110 or stripped.startswith(("-", "•", "*", "·")):
        return None

    # Не путаем строки таблицы билетов ("Капелла · Пн, 14.12 в 17:30") с заголовком целого дня!
    if "·" in stripped and re.search(r"\bв\s+\d{1,2}:\d{2}\b", stripped, flags=re.I):
        return None

    ru_months = {
        1: "январ",
        2: "феврал",
        3: "март",
        4: "апрел",
        5: "ма",
        6: "июн",
        7: "июл",
        8: "август",
        9: "сентябр",
        10: "октябр",
        11: "ноябр",
        12: "декабр",
    }

    for td in trip_days:
        try:
            dt = date.fromisoformat(td.trip_date[:10])
        except ValueError:
            continue
        iso_pat = re.escape(dt.isoformat())
        dm_dot = rf"\b0?{dt.day}[./]0?{dt.month}(?:[./]{dt.year})?\b"
        m_stem = ru_months.get(dt.month, "")
        ru_pat = rf"\b0?{dt.day}\s+{m_stem}[а-я]*\b" if m_stem else ""

        # Заголовок по дате без слова "День N" принимаем только если строка начинается с `#`, даты или дня недели
        looks_like_heading = bool(
            re.match(
                r"^\s*(?:#{1,4}\s*|\*{1,2}|(?:пн|вт|ср|чт|пт|сб|вс|понедельник|вторник|среда|четверг|пятница|суббота|воскресенье|mon|tue|wed|thu|fri|sat|sun)\b|\d{1,2}[./\s]|\d{4}-)",
                stripped,
                flags=re.I,
            )
        )
        if not looks_like_heading:
            continue
        # Исключаем диапазоны всей поездки вида "12–17 декабря" или "12-16 декабря"
        if re.search(rf"\b0?{dt.day}\s*[–—-]\s*\d{{1,2}}\b", stripped):
            continue

        if re.search(iso_pat, stripped) or re.search(dm_dot, stripped) or (
            ru_pat and re.search(ru_pat, stripped, flags=re.I)
        ):
            return int(td.day_number)
    return None


def split_schedule_document_by_days(
    raw_text: str,
    trip_days: list[TripDay],
) -> StructuredScheduleDocument:
    """Структурно разбивает документ любой длины на вводную логистику (`intro`) и изолированные секции `День 1..K`."""
    cleaned_text, embedded_catalog = _extract_embedded_json_places(raw_text or "")
    days_by_num = {int(d.day_number): d for d in trip_days}

    intro_lines: list[str] = []
    sections_acc: dict[int, list[str]] = {}
    headers_acc: dict[int, str] = {}
    current_day_num: int | None = None

    for line in cleaned_text.splitlines():
        stripped = line.strip()
        matched_day: int | None = None

        m_day = DAY_SECTION_HEADER_RE.match(stripped)

        # 1. Приоритет №1: явная календарная дата в заголовке (например "13.12", "13 декабря", "2026-12-13", "День 2 (13.12)")
        if stripped:
            matched_day = _match_date_in_header_line(stripped, trip_days)

        # 2. Приоритет №2: номер дня ("День 1", "День 2") по актуальному списку дней поездки после сдвига дат
        if matched_day is None and m_day:
            cand_num = int(m_day.group(1))
            tail = m_day.group(2) or ""
            # Отсекаем случайные упоминания внутри длинного абзаца (заголовок дня <= 130 символов)
            if cand_num in days_by_num and len(stripped) <= 130 and not tail.strip().startswith(("— это", "можно")):
                matched_day = cand_num

        if matched_day is not None:
            current_day_num = matched_day
            headers_acc.setdefault(matched_day, stripped)
            sections_acc.setdefault(matched_day, []).append(line)
            continue

        if current_day_num is None:
            if stripped:
                intro_lines.append(line)
        else:
            sections_acc[current_day_num].append(line)

    # Если в коротком списке вообще не было заголовков «День 1..K» — передаем весь текст как секцию Дня 1
    if not sections_acc and cleaned_text.strip() and trip_days:
        first_d = trip_days[0]
        return StructuredScheduleDocument(
            intro_logistics_notes="",
            day_sections=[
                ScheduleDaySection(
                    day_number=int(first_d.day_number),
                    trip_date=first_d.trip_date,
                    header_line=f"День {first_d.day_number}",
                    raw_text=cleaned_text.strip(),
                )
            ],
            embedded_places_catalog=embedded_catalog,
        )

    day_sections: list[ScheduleDaySection] = []
    for d_num in sorted(sections_acc.keys()):
        d_obj = days_by_num[d_num]
        sec_text = "\n".join(sections_acc[d_num]).strip()
        if sec_text:
            day_sections.append(
                ScheduleDaySection(
                    day_number=d_num,
                    trip_date=d_obj.trip_date,
                    header_line=headers_acc.get(d_num, f"День {d_num}"),
                    raw_text=sec_text,
                )
            )

    return StructuredScheduleDocument(
        intro_logistics_notes="\n".join(intro_lines).strip(),
        day_sections=day_sections,
        embedded_places_catalog=embedded_catalog,
    )
