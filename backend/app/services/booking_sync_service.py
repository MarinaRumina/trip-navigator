"""Сервис синхронизации броней (Gmail / Google Calendar / PDF), привязки жилья к дням и детекции конфликтов.

Обеспечивает:
1. Дедупликацию по `(source, source_message_id)` в БД поездки ДО обращения к Gemini API (нулевой расход токенов на уже импортированные письма и события).
2. Чтение событий Google Calendar (`[start_date - 1d, end_date + 1d]`) и писем Gmail с вложениями/подтверждениями по расшифрованному `refresh_token`.
3. Извлечение структурированных броней (`accommodation`, `flight`, `train`, `ferry`, `other`) из текста писем и PDF-ваучеров.
4. Автоматическую расстановку `trip_days.start_booking_id` и `end_booking_id` (включая дни переезда между двумя квартирами: утром старые апартаменты, вечером — новые) и поиск конфликтов с черновыми отелями.
"""

import base64
from datetime import date, datetime, timedelta
import html
import io
import json
import logging
import os
from pathlib import Path
import re
from typing import Any
import zlib
import httpx
from pypdf import PdfReader
from sqlalchemy.orm import Session

from app.models import Booking, Place, TripDay, utc_now
from app.services.gemini_agent import ERROR_PREFIX, ask_ai_navigator_with_meta, load_trip_context
from app.services.gmail_ticket_importer import (
    collect_gmail_attachment_descriptors,
    download_gmail_attachment_bytes,
    parse_email_payment_date,
)
from app.services.kml_importer import haversine_meters
from app.services.logistics_agent import extract_json_object
from app.services.oauth_crypto import GOOGLE_TOKEN_ENDPOINT

GCAL_EVENTS_URL = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
logger = logging.getLogger(__name__)
GMAIL_MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"

BOOKING_GMAIL_PROVIDERS_QUERY = (
    '(from:booking.com OR from:agoda OR from:airbnb OR from:expedia OR from:hotels.com '
    'OR from:trip.com OR from:wizzair OR from:ryanair OR from:easyjet OR from:lufthansa '
    'OR from:elal OR from:turkishairlines OR from:airfrance OR from:klm OR from:britishairways '
    'OR from:trainline OR from:omio OR from:flixbus OR from:eurail OR from:trenitalia '
    'OR from:italotreno OR from:bahn.de OR from:sncf OR from:renfe '
    'OR from:tiqets OR from:getyourguide OR from:viator OR from:headout OR from:klook '
    'OR from:ticketone OR from:vivaticket OR from:coopculture '
    'OR from:hertz OR from:avis OR from:europcar OR from:sixt OR from:budget OR from:enterprise '
    'OR from:discovercars OR from:rentalcars OR from:alamo OR from:thrifty OR from:maggiore '
    'OR subject:booking OR subject:confirmation OR subject:reservation OR subject:itinerary '
    'OR subject:"car rental" OR subject:"rental car" OR subject:"аренда авто" OR subject:"השכרת רכב" '
    'OR subject:voucher OR subject:"e-ticket" OR subject:"boarding pass" OR subject:"check-in" '
    'OR ticket OR tickets OR entrance OR admission OR tour OR museum OR gallery OR order '
    'OR prenotazione OR conferma OR biglietteria OR ingresso OR ordine '
    'OR reserva OR entrada OR réservation OR billet OR buchung '
    'OR biglietto OR biglietti OR כרטיס OR כרטיסים OR билет OR билеты '
    'OR subject:"бронирование" OR subject:"подтверждение" OR subject:"маршрутная квитанция" '
    'OR subject:"הזמנה" OR subject:"אישור הזמנה" OR subject:"כרטיס טיסה" '
    'OR subject:prenotazione OR subject:buchung OR subject:réservation OR subject:reserva)'
)

MAX_PDF_INLINE_PARSE_BYTES = 5 * 1024 * 1024


def _extract_iso_date(dt_str: str | None) -> date | None:
    """Извлекает календарную дату `YYYY-MM-DD` из ISO-строки `YYYY-MM-DD` или `YYYY-MM-DDTHH:MM...`."""
    if not dt_str or len(str(dt_str).strip()) < 10:
        return None
    try:
        return date.fromisoformat(str(dt_str).strip()[:10])
    except ValueError:
        return None


def is_booking_already_imported(
    db: Session,
    source: str,
    source_message_id: str | None,
) -> bool:
    """Проверяет, импортировалось ли уже данное письмо/событие/документ в таблицу `bookings` этой поездки."""
    if not source_message_id or not source_message_id.strip():
        return False
    found = (
        db.query(Booking.id)
        .filter(
            Booking.source == source.strip().lower(),
            Booking.source_message_id == source_message_id.strip(),
        )
        .first()
    )
    return found is not None


def normalize_flexible_date_str(raw_val: str | None) -> str | None:
    """Нормализует дату из ISO (`YYYY-MM-DD`) или европейского формата (`DD/MM/YYYY`, `DD.MM.YYYY`, `DD-MM-YYYY`) в `YYYY-MM-DD`."""
    if not raw_val:
        return None
    val = str(raw_val).strip()
    m_iso = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", val)
    if m_iso:
        try:
            return date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))).isoformat()
        except ValueError:
            pass
    m_eu = re.search(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", val)
    if m_eu:
        try:
            return date(int(m_eu.group(3)), int(m_eu.group(2)), int(m_eu.group(1))).isoformat()
        except ValueError:
            pass
    return None


def normalize_flexible_datetime_str(
    raw_dt: str | None,
    fallback_date: str | None = None,
    fallback_time: str | None = None,
) -> str | None:
    """Приводит произвольную строку даты-времени (`DD/MM/YYYY - HH:MM`, `YYYY-MM-DDTHH:MM` и др.) к `YYYY-MM-DDTHH:MM`."""
    d_part = normalize_flexible_date_str(raw_dt) or normalize_flexible_date_str(fallback_date)
    if not d_part:
        return None

    t_part: str | None = None
    for src in (raw_dt, fallback_time):
        if not src:
            continue
        m_t = re.search(r"(?:T|\s|-\s*|^)(\d{1,2}):(\d{2})\b", str(src).strip())
        if m_t:
            hh, mm = int(m_t.group(1)), int(m_t.group(2))
            if 0 <= hh <= 23 and 0 <= mm <= 59:
                t_part = f"{hh:02d}:{mm:02d}"
                break
    return f"{d_part}T{t_part or '00:00'}"


def extract_text_from_pdf_bytes(pdf_bytes: bytes, max_chars: int = 10000) -> str:
    """Извлекает полный постраничный текст из PDF через `pypdf` (с низкоуровневым резервом по потокам)."""
    if not pdf_bytes:
        return ""

    page_blocks: list[str] = []
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        for idx, page in enumerate(reader.pages, start=1):
            try:
                page_txt = (page.extract_text() or "").strip()
            except Exception:
                page_txt = ""
            if page_txt:
                page_blocks.append(f"--- PAGE {idx} ---\n{page_txt}")
    except Exception:
        page_blocks = []

    if page_blocks:
        return "\n\n".join(page_blocks)[:max_chars]

    chunks: list[str] = []
    for match in re.finditer(rb"stream[\r\n]+(.*?)[\r\n]+endstream", pdf_bytes, flags=re.DOTALL):
        raw_stream = match.group(1)
        decoded_stream = raw_stream
        try:
            decoded_stream = zlib.decompress(raw_stream)
        except Exception:
            pass
        for lit in re.findall(rb"\(([^()\\]{2,200})\)", decoded_stream):
            try:
                chunks.append(lit.decode("utf-8", errors="ignore"))
            except Exception:
                continue

    if not chunks:
        plain = pdf_bytes.decode("utf-8", errors="ignore")
        printable = re.findall(r"[A-Za-zА-Яа-яЁё0-9:/.,@+\-# ]{4,}", plain)
        chunks.extend(printable)

    joined = re.sub(r"\s+", " ", " ".join(chunks)).strip()
    return joined[:max_chars]


async def refresh_google_access_token(refresh_token: str) -> str:
    """Обменивает расшифрованный `refresh_token` пользователя на свежий `access_token` Google API."""
    cid = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    csecret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    if not cid or not csecret:
        raise RuntimeError(
            "GOOGLE_CLIENT_ID и GOOGLE_CLIENT_SECRET не заданы для обновления токена Gmail/Calendar"
        )

    async with httpx.AsyncClient(timeout=10.0) as http_client:
        resp = await http_client.post(
            GOOGLE_TOKEN_ENDPOINT,
            data={
                "client_id": cid,
                "client_secret": csecret,
                "refresh_token": refresh_token.strip(),
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code >= 400:
            raise RuntimeError(
                f"Не удалось обновить access_token Google (HTTP {resp.status_code})"
            )
        data = resp.json()
        token = str(data.get("access_token") or "").strip()
        if not token:
            raise RuntimeError("Пустой access_token в ответе Google OAuth")
        return token


def _decode_gmail_body(payload: dict[str, Any]) -> str:
    """Рекурсивно извлекает и очищает текст письма из MIME-дерева ответа Gmail API."""
    texts: list[str] = []

    def _walk(part: dict[str, Any]) -> None:
        mime = str(part.get("mimeType") or "").lower()
        body_data = (part.get("body") or {}).get("data")
        if isinstance(body_data, str) and body_data and mime in ("text/plain", "text/html"):
            padding = "=" * ((4 - len(body_data) % 4) % 4)
            try:
                raw_str = base64.urlsafe_b64decode(body_data + padding).decode("utf-8", errors="ignore")
                if mime == "text/html":
                    raw_str = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", raw_str, flags=re.I | re.S)
                    raw_str = html.unescape(re.sub(r"<[^>]+>", " ", raw_str))
                texts.append(raw_str)
            except Exception:
                pass
        for sub in part.get("parts") or []:
            if isinstance(sub, dict):
                _walk(sub)

    _walk(payload)
    return re.sub(r"\s+", " ", " ".join(texts)).strip()[:7000]


def normalize_gcal_all_day_exclusive_end_date(
    start_obj: dict[str, Any] | None,
    end_obj: dict[str, Any] | None,
) -> tuple[str, str, bool]:
    """Преобразует цельнодневный (`start.date` / `end.date`) интервал Google Calendar из exclusive в реальную дату выезда (`end.date - 1 день`)."""
    s_obj = start_obj or {}
    e_obj = end_obj or {}
    start_dt = s_obj.get("dateTime")
    end_dt = e_obj.get("dateTime")
    if start_dt or end_dt:
        return str(start_dt or s_obj.get("date") or ""), str(end_dt or e_obj.get("date") or ""), False

    s_date_raw = str(s_obj.get("date") or "").strip()
    e_date_raw = str(e_obj.get("date") or "").strip()
    s_d = _extract_iso_date(s_date_raw)
    e_d = _extract_iso_date(e_date_raw)
    if s_d and e_d and e_d > s_d:
        # В Google Calendar API all-day end.date всегда exclusive:
        # например, проживание 12..16 декабря хранится как start.date=2026-12-12, end.date=2026-12-17.
        adjusted_end = (e_d - timedelta(days=1)).isoformat()
        return s_d.isoformat(), adjusted_end, True
    return s_date_raw, e_date_raw, bool(s_d)


async def fetch_calendar_candidate_items(
    access_token: str,
    start_date_str: str,
    end_date_str: str,
) -> list[dict[str, Any]]:
    """Запрашивает события Google Calendar в окне `[start_date - 1 день, end_date + 1 день]` с коррекцией exclusive `end.date`."""
    s_dt = (_extract_iso_date(start_date_str) or date.today()) - timedelta(days=1)
    e_dt = (_extract_iso_date(end_date_str) or date.today()) + timedelta(days=1)
    headers = {"Authorization": f"Bearer {access_token}"}
    params = {
        "timeMin": f"{s_dt.isoformat()}T00:00:00Z",
        "timeMax": f"{e_dt.isoformat()}T23:59:59Z",
        "singleEvents": "true",
        "maxResults": "50",
    }
    async with httpx.AsyncClient(timeout=10.0) as http_client:
        resp = await http_client.get(GCAL_EVENTS_URL, headers=headers, params=params)
        resp.raise_for_status()
        items = (resp.json() or {}).get("items") or []

    candidates: list[dict[str, Any]] = []
    booking_keywords = (
        "flight", "hotel", "apartment", "hostel", "resort", "check-in", "booking", "reservation",
        "itinerary", "e-ticket", "ticket", "museum", "gallery", "tour", "admission", "entrance",
        "airbnb", "agoda", "expedia", "train", "ferry", "airline", "stay", "suite", "residence", "b&b",
        "wizz", "ryanair", "easyjet", "el al", "lufthansa",
        "рейс", "вылет", "перелет", "отель", "гостиниц", "апартамент", "бронь", "бронирован", "поезд", "билет", "музей",
        "טיסה", "מלון", "דירה", "הזמנה", "רכבת", "כרטיס", "מוזיאון",
        "prenotazione", "biglietto", "buchung", "réservation", "reserva",
    )
    for ev in items:
        if not isinstance(ev, dict) or not ev.get("id"):
            continue
        summary = str(ev.get("summary") or "")
        desc = str(ev.get("description") or "")
        loc = str(ev.get("location") or "")
        combined_low = f"{summary} {desc} {loc}".lower()
        if not any(kw in combined_low for kw in booking_keywords):
            continue
        start_val, end_val, is_all_day = normalize_gcal_all_day_exclusive_end_date(
            ev.get("start"), ev.get("end")
        )
        date_hint = (
            f"All-day stay (check-in date: {start_val}, actual check-out date: {end_val})\n"
            if is_all_day and end_val and end_val != start_val
            else f"Start: {start_val}\nEnd: {end_val}\n"
        )
        raw_text = (
            f"CALENDAR EVENT: {summary}\nLocation: {loc}\n"
            f"{date_hint}Details: {desc[:3000]}"
        )
        candidates.append(
            {
                "source": "gcal",
                "source_message_id": str(ev["id"]),
                "is_gcal_all_day": is_all_day,
                "gcal_start_date": start_val if is_all_day else None,
                "gcal_adjusted_end_date": end_val if is_all_day else None,
                "raw_text": raw_text,
            }
        )
    return candidates


async def fetch_gmail_candidate_items(
    access_token: str,
    db: Session,
    end_date_str: str,
    max_messages: int = 25,
) -> list[dict[str, Any]]:
    """Ищет письма с бронями и входными билетами в Gmail (без отсечения ранних покупок) и скачивает PDF/QR вложения."""
    _ = end_date_str
    query = BOOKING_GMAIL_PROVIDERS_QUERY
    headers = {"Authorization": f"Bearer {access_token}"}

    async with httpx.AsyncClient(timeout=12.0) as http_client:
        list_resp = await http_client.get(
            GMAIL_MESSAGES_URL,
            headers=headers,
            params={"q": query, "maxResults": max_messages},
        )
        list_resp.raise_for_status()
        msg_stubs = (list_resp.json() or {}).get("messages") or []

        candidates: list[dict[str, Any]] = []
        for stub in msg_stubs:
            msg_id = str((stub or {}).get("id") or "").strip()
            if not msg_id or is_booking_already_imported(db, "gmail", msg_id):
                continue
            detail_resp = await http_client.get(
                f"{GMAIL_MESSAGES_URL}/{msg_id}",
                headers=headers,
                params={"format": "full"},
            )
            if detail_resp.status_code >= 400:
                continue
            msg_json = detail_resp.json() or {}
            payload = msg_json.get("payload") or {}
            hdrs = {
                str(h.get("name") or "").lower(): str(h.get("value") or "")
                for h in (payload.get("headers") or [])
                if isinstance(h, dict)
            }
            subject = hdrs.get("subject", "")
            sender = hdrs.get("from", "")
            date_hdr = hdrs.get("date", "")
            snippet = str(msg_json.get("snippet") or "")
            body_text = _decode_gmail_body(payload) or snippet

            # Проверяем и скачиваем вложенный PDF или изображение QR-билета (при наличии <= 5 МБ читаем полный PDF для парсера)
            att_descriptors = collect_gmail_attachment_descriptors(payload)
            attachment_file: tuple[str, str, bytes] | None = None
            pdf_bytes_for_ai: bytes | None = None
            pdf_extracted_hint = ""
            for desc in att_descriptors[:3]:
                raw_bytes = await download_gmail_attachment_bytes(access_token, msg_id, desc)
                if not raw_bytes:
                    continue
                if attachment_file is None:
                    attachment_file = (desc["filename"], desc["mime_type"], raw_bytes)
                is_pdf_att = (
                    desc["filename"].lower().endswith(".pdf")
                    or "pdf" in desc["mime_type"].lower()
                    or raw_bytes.startswith(b"%PDF")
                )
                if is_pdf_att and len(raw_bytes) <= MAX_PDF_INLINE_PARSE_BYTES:
                    pdf_bytes_for_ai = raw_bytes
                    pdf_extracted_hint = extract_text_from_pdf_bytes(raw_bytes, max_chars=8000)
                    break

            full_raw_text = f"EMAIL From: {sender}\nDate: {date_hdr}\nSubject: {subject}\nBody:\n{body_text}"
            if pdf_extracted_hint:
                full_raw_text = f"{full_raw_text}\n\nATTACHMENT PDF TEXT:\n{pdf_extracted_hint}"

            candidates.append(
                {
                    "source": "gmail",
                    "source_message_id": msg_id,
                    "payment_date": parse_email_payment_date(date_hdr),
                    "attachment_file": attachment_file,
                    "pdf_bytes": pdf_bytes_for_ai,
                    "raw_text": full_raw_text,
                }
            )
    return candidates


def _normalize_hhmm_or_none(raw: Any) -> str | None:
    """Нормализует время к `HH:MM` или возвращает `None`."""
    if not raw:
        return None
    m = re.search(r"\b(\d{1,2})[:.](\d{2})\b", str(raw).strip())
    if not m:
        return None
    hh, mm = int(m.group(1)), int(m.group(2))
    if 0 <= hh <= 23 and 0 <= mm <= 59:
        return f"{hh:02d}:{mm:02d}"
    return None


async def parse_booking_via_ai(
    raw_text: str,
    trip_dir: Path,
    start_date_str: str | None = None,
    end_date_str: str | None = None,
    pdf_bytes: bytes | None = None,
    inline_document: tuple[str, bytes] | None = None,
) -> dict[str, Any] | None:
    """Извлекает структурированный JSON подтвержденной брони или билета (из текста, PDF или скриншота) через Gemini."""
    date_window_hint = (
        f"Даты текущей поездки: {start_date_str} .. {end_date_str}. "
        "Если бронь/билет явно относится к совершенно другим датам ВИЗИТА вне окна поездки (±2 дня), верни `{\"is_booking\": false}` "
        "(внимание: дата ПОКУПКИ билета `payment_date` может быть за недели или месяцы до поездки — не путай дату покупки с датой визита!).\n"
        if start_date_str and end_date_str
        else ""
    )
    prompt = (
        "Проанализируй документ (письмо, событие календаря, скриншот/фото или PDF-билет/ваучер) и извлеки подтвержденную туристическую бронь или купленный входной билет.\n"
        f"{date_window_hint}"
        "ВАЖНЫЕ ПРАВИЛА ДЛЯ БИЛЕТОВ, РЕЙСОВ, ОТЕЛЕЙ И ВАУЧЕРОВ:\n"
        "1. Названия музеев/галерей/достопримечательностей в шапке или логотипе PDF/скриншота часто разбиты по слогам или строкам — собери их в единое грамотное название объекта (`place_name` и `title`).\n"
        "2. Распознавай европейские форматы дат `DD/MM/YYYY`, `DD.MM.YYYY`, `DD/MM/YYYY - HH:MM` и переводи их строго в ISO `YYYY-MM-DD` и `YYYY-MM-DDTHH:MM` (где первое число — день, второе — месяц!).\n"
        "3. Для авиарейсов, поездов и паромов (`flight`, `train`, `ferry`) ОБЯЗАТЕЛЬНО извлекай города и IATA/станционные коды вылета и прилета (`origin_city`, `origin_code`, `destination_city`, `destination_code`), а также точное время вылета (`start_datetime`) и прилета (`end_datetime`) в формате `YYYY-MM-DDTHH:MM`.\n"
        "4. Для жилья (`accommodation`) ОБЯЗАТЕЛЬНО извлекай время заезда (`checkin_time`, `HH:MM`) и время выезда (`checkout_time`, `HH:MM`), если они указаны в подтверждении, и дублируй их в `start_datetime` / `end_datetime`.\n"
        "5. Если в одном PDF-файле/документе несколько страниц с отдельными билетами ОДНОГО заказа на один и тот же визит/слот — верни ОДИН объединенный объект с суммарной стоимостью (`price_amount`, `quantity`, `ticket_codes`).\n"
        "6. Если на билете указана дата покупки/транзакции — верни её в `payment_date` (`YYYY-MM-DD`).\n"
        "7. Если на билете указаны важные правила входа (например, жесткий лимит опоздания к слоту, обязательный документ, вход через конкретные ворота, запрет багажа) — обязательно вынеси их кратко на русском языке в поле `entry_rules`.\n"
        "Если документ НЕ содержит брони жилья, перелета, поезда, парома, аренды автомобиля (car_rental) или купленного входного билета (музей/галерея/достопримечательность/тур/шоу), верни `{\"is_booking\": false}`.\n"
        "Иначе верни СТРОГО JSON:\n"
        "{\n"
        '  "is_booking": true,\n'
        '  "booking_type": "accommodation" | "flight" | "train" | "ferry" | "car_rental" | "event_ticket" | "other",\n'
        '  "status": "confirmed" | "draft" | "cancelled",\n'
        '  "title": "Точное название отеля, номер рейса/поезда, провайдер аренды авто или название музея/объекта",\n'
        '  "place_name": "Для event_ticket: чистое название музея/объекта без слов Ticket/Order/Prenotazione",\n'
        '  "local_name": "Опциональное оригинальное название объекта на языке страны",\n'
        '  "confirmation_code": "Номер заказа / PNR",\n'
        '  "ticket_codes": ["Код билета 1", "Код билета 2"],\n'
        '  "quantity": 1,\n'
        '  "provider_name": "Провайдер / авиакомпания / прокатная компания / официальная касса",\n'
        '  "origin_city": "Город вылета/отправления (например: Tel Aviv)",\n'
        '  "origin_code": "IATA или код станции отправления (например: TLV)",\n'
        '  "destination_city": "Город прилета/прибытия (например: Napoli)",\n'
        '  "destination_code": "IATA или код станции прибытия (например: NAP)",\n'
        '  "address": "Точный адрес объекта, стойки проката или аэропорт/вокзал",\n'
        '  "terminal": "Номер или буква терминала прилета/вылета, если указан в билете (например: Terminal 1, T3)",\n'
        '  "pickup_location": "Для car_rental: точная локация/терминал получения авто",\n'
        '  "dropoff_location": "Для car_rental: точная локация/терминал возврата авто",\n'
        '  "lat": null,\n'
        '  "lng": null,\n'
        '  "start_datetime": "YYYY-MM-DDTHH:MM (заезд, вылет, получение авто или начало визита)",\n'
        '  "end_datetime": "YYYY-MM-DDTHH:MM (выезд, прилет или возврат авто)",\n'
        '  "checkin_time": "HH:MM (время заезда в жилье, если указано)",\n'
        '  "checkout_time": "HH:MM (время выезда из жилья, если указано)",\n'
        '  "slot_date": "YYYY-MM-DD (дата визита для event_ticket)",\n'
        '  "slot_time": "HH:MM (точное время слота входа для event_ticket)",\n'
        '  "payment_date": "YYYY-MM-DD (дата покупки/оплаты билета, если есть)",\n'
        '  "price_amount": 24.0,\n'
        '  "price_currency": "EUR",\n'
        '  "entry_rules": "Важные правила входа с билета (например: Вход действителен не позднее 10 минут после времени слота)",\n'
        '  "notes": "Краткие детали (сектор, номер места, терминал, код двери)"\n'
        "}\n\n"
        f"ИЗВЛЕЧЕННЫЙ ТЕКСТ ДОКУМЕНТА:\n{(raw_text or '(текст отсутствует — проанализируй прикрепленное изображение/скриншот целиком)')[:8500]}"
    )
    sys_ctx = load_trip_context(trip_dir)
    inline_doc: tuple[str, bytes] | None = None
    if inline_document is not None and inline_document[1]:
        if len(inline_document[1]) <= MAX_PDF_INLINE_PARSE_BYTES:
            inline_doc = inline_document
    elif pdf_bytes and len(pdf_bytes) <= MAX_PDF_INLINE_PARSE_BYTES:
        inline_doc = ("application/pdf", pdf_bytes)
    ai_res = await ask_ai_navigator_with_meta(
        prompt=prompt,
        system_context=sys_ctx,
        use_google_search=False,
        expect_json=True,
        inline_document=inline_doc,
    )
    if ai_res.is_error or ai_res.text.strip().startswith(ERROR_PREFIX):
        logger.warning(
            "parse_booking_via_ai error (mime=%s): %s",
            inline_doc[0] if inline_doc else "text",
            ai_res.text[:300],
        )
        return None

    parsed = extract_json_object(ai_res.text)
    if not parsed or parsed.get("is_booking") is False:
        logger.warning(
            "parse_booking_via_ai empty/non-booking (mime=%s): %s",
            inline_doc[0] if inline_doc else "text",
            ai_res.text[:300],
        )
        return None

    # Нормализуем возможные европейские даты DD/MM/YYYY в строгий ISO формат
    norm_slot_date = normalize_flexible_date_str(parsed.get("slot_date"))
    if norm_slot_date:
        parsed["slot_date"] = norm_slot_date
    norm_payment_date = normalize_flexible_date_str(parsed.get("payment_date"))
    if norm_payment_date:
        parsed["payment_date"] = norm_payment_date

    checkin_t = _normalize_hhmm_or_none(parsed.get("checkin_time"))
    checkout_t = _normalize_hhmm_or_none(parsed.get("checkout_time"))
    if checkin_t:
        parsed["checkin_time"] = checkin_t
    if checkout_t:
        parsed["checkout_time"] = checkout_t

    norm_start = normalize_flexible_datetime_str(
        parsed.get("start_datetime"),
        fallback_date=parsed.get("slot_date"),
        fallback_time=parsed.get("slot_time") or checkin_t,
    )
    if norm_start:
        if checkin_t and norm_start.endswith("T00:00"):
            norm_start = f"{norm_start[:10]}T{checkin_t}"
        elif not checkin_t and str(parsed.get("booking_type") or "") == "accommodation" and "T" in norm_start and norm_start[11:16] != "00:00":
            parsed["checkin_time"] = norm_start[11:16]
        parsed["start_datetime"] = norm_start
        if not parsed.get("slot_date") and str(parsed.get("booking_type") or "") == "event_ticket":
            parsed["slot_date"] = norm_start[:10]
        if not parsed.get("slot_time") and "T" in norm_start and norm_start[11:16] != "00:00":
            if str(parsed.get("booking_type") or "") == "event_ticket":
                parsed["slot_time"] = norm_start[11:16]

    norm_end = normalize_flexible_datetime_str(
        parsed.get("end_datetime"),
        fallback_time=checkout_t,
    )
    if norm_end:
        if checkout_t and norm_end.endswith("T00:00"):
            norm_end = f"{norm_end[:10]}T{checkout_t}"
        elif not checkout_t and str(parsed.get("booking_type") or "") == "accommodation" and "T" in norm_end and norm_end[11:16] != "00:00":
            parsed["checkout_time"] = norm_end[11:16]
        parsed["end_datetime"] = norm_end

    for code_key in ("origin_code", "destination_code"):
        if parsed.get(code_key):
            parsed[code_key] = str(parsed[code_key]).strip().upper()[:12]

    if not parsed.get("title") and parsed.get("place_name"):
        parsed["title"] = str(parsed["place_name"]).strip()

    if not parsed.get("title") or not parsed.get("start_datetime"):
        return None
    return parsed


def reconcile_accommodation_anchors_and_conflicts(db: Session) -> list[dict[str, Any]]:
    """Привязывает подтвержденные брони жилья к `trip_days` (`start_booking_id` / `end_booking_id`) и находит конфликты.

    Логика расстановки по датам `D = trip_day.trip_date`:
    - `start_booking_id` (утро дня `D`): жилье, в котором путешественники провели ночь перед утром `D`
      (`check_in_date < D <= check_out_date`), либо (для первого дня заезда без предыдущего отеля)
      жилье с `check_in_date == D` (или утренний рейс прилета `flight` в дату `D`).
    - `end_booking_id` (вечер дня `D`): жилье, в котором путешественники ночуют вечером дня `D`
      (`check_in_date <= D < check_out_date`), либо вечерний рейс вылета в дату выезда.
    Таким образом, в день смены квартиры `D` (`Apt1.check_out == D` и `Apt2.check_in == D`)
    утром автоматически стоит `start_booking_id = Apt1`, а вечером — `end_booking_id = Apt2`.

    Returns:
        list[dict[str, Any]]: Список обнаруженных конфликтов с черновыми бронями жилья или точками слоя `hotel`.
    """
    all_bookings = db.query(Booking).order_by(Booking.start_datetime.asc(), Booking.id.asc()).all()
    confirmed_stays: list[tuple[Booking, date, date]] = []
    draft_stays: list[tuple[Booking, date, date]] = []
    flights_by_date: dict[date, list[Booking]] = {}

    for bk in all_bookings:
        s_date = _extract_iso_date(bk.start_datetime)
        if not s_date:
            continue
        e_date = _extract_iso_date(bk.end_datetime) or (s_date + timedelta(days=1))
        if e_date <= s_date and bk.booking_type == "accommodation":
            e_date = s_date + timedelta(days=1)

        if bk.booking_type == "accommodation":
            if bk.status == "confirmed":
                confirmed_stays.append((bk, s_date, e_date))
            elif bk.status == "draft":
                draft_stays.append((bk, s_date, e_date))
        elif bk.booking_type in ("flight", "train", "ferry") and bk.status == "confirmed":
            flights_by_date.setdefault(s_date, []).append(bk)

    days = db.query(TripDay).order_by(TripDay.day_number.asc()).all()
    total_days_cnt = len(days)
    for day in days:
        d_val = _extract_iso_date(day.trip_date)
        if not d_val:
            continue

        morning_stay = next(
            (bk for bk, cin, cout in confirmed_stays if cin < d_val <= cout),
            None,
        )
        evening_stay = next(
            (bk for bk, cin, cout in confirmed_stays if cin <= d_val < cout),
            None,
        )
        day_transports = flights_by_date.get(d_val, [])
        is_departure_only_day = total_days_cnt > 1 and day.day_number == total_days_cnt and evening_stay is None

        # В день прилета (когда предыдущей ночевки morning_stay еще нет и это НЕ финальный день вылета домой!),
        # первой точкой маршрута (start_booking_id) выступает АЭРОПОРТ / ВОКЗАЛ ПРИБЫТИЯ, а вечерним якорем — отель заселения!
        if morning_stay is not None:
            day.start_booking_id = morning_stay.id
        elif day_transports and not is_departure_only_day:
            day.start_booking_id = day_transports[0].id
        elif evening_stay is not None:
            day.start_booking_id = evening_stay.id
        else:
            day.start_booking_id = None

        # В финальный день вылета (когда evening_stay is None) последней точкой (end_booking_id) выступает АЭРОПОРТ / ВОКЗАЛ ВЫЛЕТА
        if evening_stay is not None:
            day.end_booking_id = evening_stay.id
        elif day_transports:
            day.end_booking_id = day_transports[-1].id
        else:
            day.end_booking_id = None

    db.flush()

    from app.services.day_hotel_anchors import ensure_day_accommodation_anchor_stops

    for day in days:
        ensure_day_accommodation_anchor_stops(db, day, reset_suppression=False)
    db.flush()

    # Детекция конфликтов ночей:
    # Два жилья пересекаются ТОЛЬКО если у них есть хотя бы одна общая ночь:
    # start_date_A < end_date_B AND start_date_B < end_date_A (строгое неравенство по датам ночей!).
    # Утренний выезд из Жилья 1 (end_date == D) и заселение в Жилье 2 (start_date == D) — штатная смена жилья, НЕ конфликт!
    # Обычные пины на карте (записи таблицы `places` без собственной строки в `bookings`) НЕ имеют дат проживания
    # и никогда не генерируют ложные конфликты (так же как и мягко удаленные точки `Place.is_deleted == True`).
    conflicts: list[dict[str, Any]] = []
    for conf_bk, c_in, c_out in confirmed_stays:
        for dr_bk, d_in, d_out in draft_stays:
            has_shared_night = d_in < c_out and c_in < d_out
            if has_shared_night and dr_bk.title.strip().lower() != conf_bk.title.strip().lower():
                ov_start = max(c_in, d_in).isoformat()
                ov_end = min(c_out, d_out).isoformat()
                conflicts.append(
                    {
                        "conflict_type": "draft_booking",
                        "draft_booking_id": dr_bk.id,
                        "draft_place_id": None,
                        "draft_title": dr_bk.title,
                        "confirmed_booking_id": conf_bk.id,
                        "confirmed_title": conf_bk.title,
                        "overlap_dates": f"{ov_start}..{ov_end}",
                        "suggested_action": "replace_draft_with_confirmed",
                    }
                )

    for idx_a, (bk_a, a_in, a_out) in enumerate(confirmed_stays):
        for bk_b, b_in, b_out in confirmed_stays[idx_a + 1 :]:
            has_shared_night = b_in < a_out and a_in < b_out
            if has_shared_night and bk_b.title.strip().lower() != bk_a.title.strip().lower():
                ov_start = max(a_in, b_in).isoformat()
                ov_end = min(a_out, b_out).isoformat()
                conflicts.append(
                    {
                        "conflict_type": "draft_booking",
                        "draft_booking_id": bk_b.id,
                        "draft_place_id": None,
                        "draft_title": bk_b.title,
                        "confirmed_booking_id": bk_a.id,
                        "confirmed_title": bk_a.title,
                        "overlap_dates": f"{ov_start}..{ov_end}",
                        "suggested_action": "replace_draft_with_confirmed",
                    }
                )

    db.commit()
    return conflicts
