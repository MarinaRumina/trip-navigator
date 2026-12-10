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
import json
import os
from pathlib import Path
import re
from typing import Any
import zlib
import httpx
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
GMAIL_MESSAGES_URL = "https://gmail.googleapis.com/gmail/v1/users/me/messages"

BOOKING_GMAIL_PROVIDERS_QUERY = (
    '(from:booking.com OR from:agoda OR from:airbnb OR from:expedia OR from:hotels.com '
    'OR from:trip.com OR from:wizzair OR from:ryanair OR from:easyjet OR from:lufthansa '
    'OR from:elal OR from:turkishairlines OR from:airfrance OR from:klm OR from:britishairways '
    'OR from:trainline OR from:omio OR from:flixbus OR from:eurail OR from:trenitalia '
    'OR from:italotreno OR from:bahn.de OR from:sncf OR from:renfe '
    'OR from:tiqets OR from:getyourguide OR from:viator OR from:headout OR from:klook '
    'OR from:ticketone OR from:vivaticket OR from:coopculture '
    'OR subject:booking OR subject:confirmation OR subject:reservation OR subject:itinerary '
    'OR subject:voucher OR subject:"e-ticket" OR subject:"boarding pass" OR subject:"check-in" '
    'OR ticket OR tickets OR entrance OR admission OR tour OR museum OR gallery OR order '
    'OR biglietto OR biglietti OR כרטיס OR כרטיסים OR билет OR билеты '
    'OR subject:"бронирование" OR subject:"подтверждение" OR subject:"маршрутная квитанция" '
    'OR subject:"הזמנה" OR subject:"אישור הזמנה" OR subject:"כרטיס טיסה" '
    'OR subject:prenotazione OR subject:buchung OR subject:réservation OR subject:reserva)'
)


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


def extract_text_from_pdf_bytes(pdf_bytes: bytes, max_chars: int = 8000) -> str:
    """Безопасно извлекает читаемый текст из байтов PDF-ваучера без тяжелых внешних бинарных библиотек."""
    if not pdf_bytes:
        return ""

    chunks: list[str] = []
    # Распаковываем сжатые потоки FlateDecode и собираем текстовые литералы PDF (...)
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
        # Резерв: извлекаем печатаемые ASCII/UTF-8 последовательности из незашифрованного PDF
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


async def fetch_calendar_candidate_items(
    access_token: str,
    start_date_str: str,
    end_date_str: str,
) -> list[dict[str, str]]:
    """Запрашивает события Google Calendar в окне `[start_date - 1 день, end_date + 1 день]`."""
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

    candidates: list[dict[str, str]] = []
    booking_keywords = (
        "flight", "hotel", "apartment", "hostel", "resort", "check-in", "booking", "reservation",
        "itinerary", "e-ticket", "ticket", "museum", "gallery", "tour", "admission", "entrance",
        "airbnb", "agoda", "expedia", "train", "ferry", "airline",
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
        start_val = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date") or ""
        end_val = (ev.get("end") or {}).get("dateTime") or (ev.get("end") or {}).get("date") or ""
        raw_text = (
            f"CALENDAR EVENT: {summary}\nLocation: {loc}\n"
            f"Start: {start_val}\nEnd: {end_val}\nDetails: {desc[:3000]}"
        )
        candidates.append({"source": "gcal", "source_message_id": str(ev["id"]), "raw_text": raw_text})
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

            # Проверяем и скачиваем вложенный PDF или изображение QR-билета (при наличии)
            att_descriptors = collect_gmail_attachment_descriptors(payload)
            attachment_file: tuple[str, str, bytes] | None = None
            pdf_extracted_hint = ""
            for desc in att_descriptors[:2]:
                raw_bytes = await download_gmail_attachment_bytes(access_token, msg_id, desc)
                if not raw_bytes:
                    continue
                if attachment_file is None:
                    attachment_file = (desc["filename"], desc["mime_type"], raw_bytes)
                if desc["filename"].lower().endswith(".pdf") or raw_bytes.startswith(b"%PDF"):
                    pdf_extracted_hint = extract_text_from_pdf_bytes(raw_bytes, max_chars=3000)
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
                    "raw_text": full_raw_text,
                }
            )
    return candidates


async def parse_booking_via_ai(
    raw_text: str,
    trip_dir: Path,
    start_date_str: str | None = None,
    end_date_str: str | None = None,
) -> dict[str, Any] | None:
    """Извлекает структурированный JSON подтвержденной брони или входного билета через Gemini."""
    date_window_hint = (
        f"Даты текущей поездки: {start_date_str} .. {end_date_str}. "
        "Если бронь/билет явно относится к совершенно другим датам вне окна поездки (±2 дня), верни `{\"is_booking\": false}`.\n"
        if start_date_str and end_date_str
        else ""
    )
    prompt = (
        "Проанализируй текст письма/события/ваучера и извлеки подтвержденную туристическую бронь или купленный входной билет.\n"
        f"{date_window_hint}"
        "Если текст НЕ содержит брони жилья, перелета, поезда, парома или купленного входного билета (музей/галерея/тур/шоу), верни `{\"is_booking\": false}`.\n"
        "Иначе верни СТРОГО JSON:\n"
        "{\n"
        '  "is_booking": true,\n'
        '  "booking_type": "accommodation" | "flight" | "train" | "ferry" | "event_ticket" | "other",\n'
        '  "status": "confirmed" | "draft" | "cancelled",\n'
        '  "title": "Точное название отеля/апартаментов, номер рейса/поезда или название музея/экскурсии",\n'
        '  "place_name": "Для event_ticket: чистое название музея/объекта без слов Ticket/Order",\n'
        '  "local_name": "Опциональное оригинальное название объекта на местном языке",\n'
        '  "confirmation_code": "PNR, номер заказа или QR-код",\n'
        '  "provider_name": "Провайдер / авиакомпания / касса музея",\n'
        '  "address": "Точный адрес объекта или аэропорт/вокзал отправления",\n'
        '  "lat": null,\n'
        '  "lng": null,\n'
        '  "start_datetime": "YYYY-MM-DDTHH:MM",\n'
        '  "end_datetime": "YYYY-MM-DDTHH:MM",\n'
        '  "slot_date": "YYYY-MM-DD (для входного билета event_ticket)",\n'
        '  "slot_time": "HH:MM (точное время слота входа для event_ticket, если указано)",\n'
        '  "price_amount": 25.0,\n'
        '  "price_currency": "EUR",\n'
        '  "notes": "Краткие детали (терминал, код двери, сектор/вход)"\n'
        "}\n\n"
        f"ИСХОДНЫЙ ТЕКСТ:\n{raw_text[:6800]}"
    )
    sys_ctx = load_trip_context(trip_dir)
    ai_res = await ask_ai_navigator_with_meta(
        prompt=prompt,
        system_context=sys_ctx,
        use_google_search=False,
        expect_json=True,
    )
    if ai_res.is_error or ai_res.text.strip().startswith(ERROR_PREFIX):
        return None

    parsed = extract_json_object(ai_res.text)
    if not parsed or parsed.get("is_booking") is False:
        return None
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

        if morning_stay is not None:
            day.start_booking_id = morning_stay.id
        elif day_transports:
            day.start_booking_id = day_transports[0].id
        elif evening_stay is not None:
            day.start_booking_id = evening_stay.id

        if evening_stay is not None:
            day.end_booking_id = evening_stay.id
        elif day_transports:
            day.end_booking_id = day_transports[-1].id
        elif morning_stay is not None:
            day.end_booking_id = morning_stay.id

    db.flush()

    # Детекция конфликтов между подтвержденным жильем и черновиками (Booking status='draft' или Place layer='hotel')
    conflicts: list[dict[str, Any]] = []
    for conf_bk, c_in, c_out in confirmed_stays:
        for dr_bk, d_in, d_out in draft_stays:
            if d_in < c_out and c_in < d_out and dr_bk.title.strip().lower() != conf_bk.title.strip().lower():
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

    hotel_places = (
        db.query(Place)
        .filter(
            Place.layer_category == "hotel",
            Place.status != "skipped",
            Place.source != "booking_sync",
        )
        .all()
    )
    day_num_to_date = {
        day.day_number: _extract_iso_date(day.trip_date)
        for day in days
    }
    for hp in hotel_places:
        hp_date = day_num_to_date.get(hp.day_number or 0)
        for conf_bk, c_in, c_out in confirmed_stays:
            date_matches = (hp_date is not None and c_in <= hp_date < c_out) or (hp.day_number in (None, 0))
            if not date_matches:
                continue
            same_name = conf_bk.title.strip().lower() in hp.name.strip().lower() or hp.name.strip().lower() in conf_bk.title.strip().lower()
            close_coords = (
                conf_bk.lat is not None
                and conf_bk.lng is not None
                and haversine_meters(hp.lat, hp.lng, conf_bk.lat, conf_bk.lng) <= 150.0
            )
            if not same_name and not close_coords:
                conflicts.append(
                    {
                        "conflict_type": "draft_place_hotel",
                        "draft_booking_id": None,
                        "draft_place_id": hp.id,
                        "draft_title": hp.name,
                        "confirmed_booking_id": conf_bk.id,
                        "confirmed_title": conf_bk.title,
                        "overlap_dates": f"{c_in.isoformat()}..{c_out.isoformat()}",
                        "suggested_action": "replace_draft_with_confirmed",
                    }
                )

    db.commit()
    return conflicts
