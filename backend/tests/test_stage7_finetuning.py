"""Интеграционные и модульные тесты Fine-tuning Этапа 7 (пункты 1–5):
1. Обязательный Auth Gate (401 без сессии), 30-дневная `httpOnly` cookie и склейка legacy-заглушек `users.db`;
2. Семантическая дедупликация броней между Gmail и Calendar (PNR, номер рейса, близость жилья) и автосоздание точек жилья/транспорта на карте;
3. Импорт входных билетов из вложений Gmail -> `Ticket Vault` + `expenses` (`payment_date`) + авторазмещение в `day_stops` с `fixed_time_slot`;
4. Свободный график дня (`day_start_time = None`, `planned_duration_min = None`), границы рейсов первого/последнего дня и обратный дедлайн `latest_exit_time`;
5. Неограниченное многократное добавление одного места (например, апартаментов или станции) в один день и кросс-дневная карта `planned_days_by_place_id`.
"""

from datetime import date
import json
from pathlib import Path
from typing import Any
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE, create_global_session, create_session_for_trip
from app.main import app
from app.models import Expense, Place, TripMember, UserAccount
from app.models_v2 import Booking, DayStop, Ticket
from app.services.auth_session import SESSION_COOKIE_NAME
from app.services.oauth_crypto import encrypt_refresh_token


@pytest.fixture(autouse=True)
def isolated_stage7_finetuning_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` для каждого теста Fine-tuning Этапа 7."""
    data_dir = tmp_path / "trips_stage7_ft"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("DISABLE_LEGACY_DEFAULT_TRIP", "1")
    _ENGINE_CACHE.clear()
    yield data_dir
    for eng in list(_ENGINE_CACHE.values()):
        eng.dispose()
    _ENGINE_CACHE.clear()


@pytest.mark.asyncio
async def test_auth_gate_30day_cookie_and_legacy_fake_accounts_cleanup(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет 401 без сессии (Auth Gate), 30-дневную cookie `trippilot_session` и перенос прав/расходов с legacy-заглушек."""
    monkeypatch.setenv("STRICT_AUTH_GATE", "1")
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Без cookie и заголовков GET /api/auth/me возвращает 401 (активирует Auth Gate)
        unauth_res = await client.get("/api/auth/me")
        assert unauth_res.status_code == 401

        # 2. Подготавливаем исторические технические заглушки v1 и приглашенного партнера `pending:`
        with create_global_session() as g_db:
            guest_fake = UserAccount(
                google_sub="google-0000111122223333",
                email="guest@trippilot.local",
                name="Гость",
                is_approved=True,
            )
            marina_fake = UserAccount(
                google_sub="google-aaaabbbbccccdddd",
                email="marina.trippilot@gmail.com",
                name="Марина",
                is_approved=True,
            )
            pending_partner = UserAccount(
                google_sub="pending:partner@example.com",
                email="partner@example.com",
                name="Partner",
                is_approved=True,
            )
            g_db.add_all([guest_fake, marina_fake, pending_partner])
            g_db.commit()
            fake_marina_id = marina_fake.id
            pending_id = pending_partner.id

        # Создаем поездку, где фейковая запись числилась owner и плательщиком расхода
        trip_res = await client.post(
            "/api/trips",
            headers={"X-User-Id": str(fake_marina_id)},
            json={
                "name": "Лиссабон Осень",
                "trip_mode": "city",
                "base_city_name": "Лиссабон",
                "start_date": "2027-10-01",
                "end_date": "2027-10-03",
            },
        )
        assert trip_res.status_code == 200
        trip_slug = trip_res.json()["slug"]

        with create_session_for_trip(trip_slug) as t_db:
            t_db.add(
                Expense(
                    title="Билеты на трамвай",
                    category="Транспорт",
                    amount_original=15.0,
                    currency_original="EUR",
                    exchange_rate_used=1.0,
                    amount_base=15.0,
                    created_by="Марина",
                    paid_by_user_id=fake_marina_id,
                    split_members_json=json.dumps([fake_marina_id, pending_id]),
                )
            )
            t_db.commit()

        # 3. Входит реальный владелец через Google -> получает 30-дневную httpOnly cookie, а фейковые дубли склеиваются!
        login_res = await client.post(
            "/api/auth/google",
            json={
                "google_sub": "109876543210987654321",
                "email": "real.owner@example.com",
                "name": "Marina Real",
            },
        )
        assert login_res.status_code == 200
        real_uid = login_res.json()["id"]
        assert SESSION_COOKIE_NAME in login_res.cookies
        set_cookie_hdr = login_res.headers.get("set-cookie", "")
        assert "Max-Age=2592000" in set_cookie_hdr
        assert "HttpOnly" in set_cookie_hdr

        # Повторный GET /api/auth/me без заголовков проходит чисто по сохраненной сессионной cookie
        me_res = await client.get("/api/auth/me")
        assert me_res.status_code == 200
        assert me_res.json()["id"] == real_uid

        # Проверяем, что технические заглушки удалены, `pending:` партнер сохранен, а owner и расходы переведены на real_uid
        with create_global_session() as g_db:
            remaining_emails = {u.email for u in g_db.query(UserAccount).all()}
            assert "guest@trippilot.local" not in remaining_emails
            assert "marina.trippilot@gmail.com" not in remaining_emails
            assert "partner@example.com" in remaining_emails
            assert "real.owner@example.com" in remaining_emails

            owner_member = (
                g_db.query(TripMember)
                .filter(
                    TripMember.trip_slug == trip_slug,
                    TripMember.user_id == real_uid,
                )
                .one()
            )
            assert owner_member.role == "owner"

        with create_session_for_trip(trip_slug) as t_db:
            exp = t_db.query(Expense).one()
            assert exp.paid_by_user_id == real_uid
            assert sorted(json.loads(exp.split_members_json)) == sorted([real_uid, pending_id])

        # Выход очищает cookie -> GET /api/auth/me снова возвращает 401
        await client.post("/api/auth/logout")
        client.cookies.clear()
        after_logout = await client.get("/api/auth/me")
        assert after_logout.status_code == 401


@pytest.mark.asyncio
async def test_semantic_booking_dedup_places_sync_and_gmail_ticket_pipeline(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет склейку дублей броней (рейс + жилье), создание пинов жилья/аэропорта и автоимпорт PDF-билета из Gmail в Ticket Vault и слот дня."""
    async def fake_refresh_token(_rt: str) -> str:
        return "mock_access_token"

    async def fake_calendar_items(_tok: str, _s: str, _e: str) -> list[dict[str, Any]]:
        return [
            {
                "source": "gcal",
                "source_message_id": "gcal-flight-1",
                "raw_text": "Calendar Event: Flight XY 402 Airport Hub -> Destination Hub 2027-06-10T10:15",
            },
            {
                "source": "gcal",
                "source_message_id": "gcal-hotel-1",
                "raw_text": "Calendar Stay: Harbor View Suites check-in 2027-06-10",
            },
        ]

    fake_pdf_bytes = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF"

    async def fake_gmail_items(_tok: str, _db: Any, _e: str) -> list[dict[str, Any]]:
        return [
            {
                "source": "gmail",
                "source_message_id": "gmail-flight-dup",
                "raw_text": "Carrier Confirmation PNR ZX9911 Flight XY402 on 2027-06-10",
                "payment_date": date(2027, 5, 1),
                "attachment_file": None,
            },
            {
                "source": "gmail",
                "source_message_id": "gmail-hotel-dup",
                "raw_text": "Booking Confirmation #HB-7788 Harbor View Suites 2027-06-10..2027-06-13",
                "payment_date": date(2027, 5, 2),
                "attachment_file": None,
            },
            {
                "source": "gmail",
                "source_message_id": "gmail-museum-ticket-1",
                "raw_text": "Here are your tickets: Modern Art Pavilion, Visit 2027-06-11 at 14:30, Total 28.00 EUR",
                "payment_date": date(2027, 5, 15),
                "attachment_file": ("art_pavilion_qr.pdf", "application/pdf", fake_pdf_bytes),
            },
        ]

    async def fake_parse_ai(raw_text: str, _trip_dir: Path, **_kwargs: Any) -> dict[str, Any] | None:
        if "gcal-flight-1" in raw_text or "Calendar Event: Flight XY 402" in raw_text:
            return {
                "is_booking": True,
                "booking_type": "flight",
                "status": "confirmed",
                "title": "XY 402",
                "address": "Central International Airport",
                "lat": 38.7742,
                "lng": -9.1342,
                "start_datetime": "2027-06-10T10:15",
                "end_datetime": "2027-06-10T13:00",
            }
        if "Carrier Confirmation PNR ZX9911" in raw_text:
            return {
                "is_booking": True,
                "booking_type": "flight",
                "status": "confirmed",
                "title": "Flight XY402 Confirmation",
                "confirmation_code": "ZX9911",
                "provider_name": "Global Air",
                "start_datetime": "2027-06-10T00:00",
                "price_amount": 190.0,
                "price_currency": "EUR",
            }
        if "Calendar Stay: Harbor View Suites" in raw_text:
            return {
                "is_booking": True,
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Harbor View Suites",
                "lat": 38.7110,
                "lng": -9.1360,
                "start_datetime": "2027-06-10T00:00",
                "end_datetime": "2027-06-13T00:00",
            }
        if "Booking Confirmation #HB-7788" in raw_text:
            return {
                "is_booking": True,
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Harbor View Suites Apartment",
                "confirmation_code": "HB-7788",
                "address": "Harbor Square 12",
                "lat": 38.7111,
                "lng": -9.1361,
                "start_datetime": "2027-06-10T15:00",
                "end_datetime": "2027-06-13T11:00",
                "price_amount": 420.0,
                "price_currency": "EUR",
            }
        if "Modern Art Pavilion" in raw_text:
            return {
                "is_booking": True,
                "booking_type": "event_ticket",
                "status": "confirmed",
                "title": "Modern Art Pavilion",
                "confirmation_code": "TKT-5500",
                "lat": 38.7075,
                "lng": -9.1450,
                "start_datetime": "2027-06-11T14:30",
                "slot_date": "2027-06-11",
                "slot_time": "14:30",
                "price_amount": 28.0,
                "price_currency": "EUR",
            }
        return None

    monkeypatch.setattr("app.routers.bookings.refresh_google_access_token", fake_refresh_token)
    monkeypatch.setattr("app.routers.bookings.fetch_calendar_candidate_items", fake_calendar_items)
    monkeypatch.setattr("app.routers.bookings.fetch_gmail_candidate_items", fake_gmail_items)
    monkeypatch.setattr("app.routers.bookings.parse_booking_via_ai", fake_parse_ai)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        u_res = await client.post(
            "/api/auth/google",
            json={"email": "sync.user@example.com", "name": "Sync User", "google_sub": "sub-sync-1"},
        )
        uid = u_res.json()["id"]
        with create_global_session() as g_db:
            acc = g_db.query(UserAccount).filter(UserAccount.id == uid).one()
            acc.google_refresh_token_enc = encrypt_refresh_token("1//mock-token")
            g_db.commit()

        await client.post(
            "/api/trips",
            headers={"X-User-Id": str(uid)},
            json={
                "name": "Harbor City 2027",
                "slug": "harbor-city-2027",
                "trip_mode": "city",
                "base_lat": 38.711,
                "base_lng": -9.136,
                "start_date": "2027-06-10",
                "end_date": "2027-06-13",
            },
        )

        sync_res = await client.post(
            "/api/trips/harbor-city-2027/bookings/sync-google",
            headers={"X-User-Id": str(uid)},
        )
        assert sync_res.status_code == 200
        payload = sync_res.json()
        # 5 сырых элементов (2 рейса + 2 отеля + 1 музейный билет) склеились ровно в 3 уникальные записи!
        assert payload["imported_count"] == 3
        assert payload["imported_tickets_count"] == 1

        with create_session_for_trip("harbor-city-2027") as t_db:
            all_bks = t_db.query(Booking).order_by(Booking.id.asc()).all()
            assert len(all_bks) == 3

            flight_bk = next(b for b in all_bks if b.booking_type == "flight")
            # Склеенный рейс сохранил точное время 10:15 из календаря И PNR ZX9911 + цену из письма!
            assert flight_bk.start_datetime == "2027-06-10T10:15"
            assert flight_bk.confirmation_code == "ZX9911"
            assert flight_bk.price_amount == 190.0

            stay_bk = next(b for b in all_bks if b.booking_type == "accommodation")
            assert stay_bk.confirmation_code == "HB-7788"
            assert stay_bk.start_datetime == "2027-06-10T15:00"

            # Проверим, что жилье, аэропорт и музей созданы в таблице places для отображения на карте
            places = t_db.query(Place).all()
            place_names = [p.name for p in places]
            assert any("Harbor View Suites" in n for n in place_names)
            assert any("Airport" in n or "XY 402" in n for n in place_names)
            pavilion_place = next(p for p in places if "Modern Art Pavilion" in p.name)

            # Проверим, что PDF-билет сохранен в Ticket Vault, синхронизирован с расходами и вставлен в День 2 (2027-06-11) со слотом 14:30
            ticket = t_db.query(Ticket).filter(Ticket.place_id == pavilion_place.id).one()
            assert ticket.status == "purchased"
            assert ticket.slot_date == "2027-06-11"
            assert ticket.slot_time == "14:30"
            assert ticket.file_path is not None
            assert ticket.expense_id is not None

            exp = t_db.query(Expense).filter(Expense.id == ticket.expense_id).one()
            assert exp.amount_original == 28.0
            assert exp.payment_date == date(2027, 5, 15)

        # Проверяем контекст Дня 2 (2027-06-11): музей автоматически стоит в маршруте с fixed_time_slot = "14:30"
        day2_ctx = (await client.get("/api/trips/harbor-city-2027/days/2/context")).json()
        assert any(
            s["title"] == "Modern Art Pavilion" and s["fixed_time_slot"] == "14:30"
            for s in day2_ctx["stops"]
        )


@pytest.mark.asyncio
async def test_flexible_day_backward_deadlines_flight_bounds_and_unlimited_place_reuse():
    """Проверяет свободный график без обязательных часов, обратный дедлайн до слота и вылета, и добавление жилья 3 раза за один день."""
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        u_res = await client.post(
            "/api/auth/google",
            json={"email": "planner@example.com", "name": "Planner", "google_sub": "sub-plan-1"},
        )
        uid = u_res.json()["id"]

        await client.post(
            "/api/trips",
            headers={"X-User-Id": str(uid)},
            json={
                "name": "Flexible Route 2027",
                "slug": "flex-route-2027",
                "trip_mode": "city",
                "base_lat": 41.3874,
                "base_lng": 2.1686,
                "start_date": "2027-09-10",
                "end_date": "2027-09-11",
            },
        )

        # По умолчанию у нового городского дня day_start_time == None («Свободный график»)
        days = (await client.get("/api/trips/flex-route-2027/days")).json()
        assert days[0]["day_start_time"] is None

        # Создаем жилье, утреннюю прогулочную точку (открывается поздно в 11:30 для проверки конфликта до слота) и музей со слотом 12:00
        apt = (
            await client.post(
                "/api/trips/flex-route-2027/places",
                json={
                    "name": "Base Apartment",
                    "lat": 41.3874,
                    "lng": 2.1686,
                    "categories": ["accommodation"],
                    "primary_category": "accommodation",
                },
            )
        ).json()
        late_park = (
            await client.post(
                "/api/trips/flex-route-2027/places",
                json={
                    "name": "Late Opening Terrace",
                    "lat": 41.3910,
                    "lng": 2.1650,
                    "categories": ["viewpoint"],
                    "primary_category": "viewpoint",
                    "logistics": {
                        "weekly_hours": {
                            "fri": [{"open_time": "11:55", "close_time": "19:00"}],
                        }
                    },
                },
            )
        ).json()
        slotted_gallery = (
            await client.post(
                "/api/trips/flex-route-2027/places",
                json={
                    "name": "Central Gallery",
                    "lat": 41.3950,
                    "lng": 2.1610,
                    "categories": ["sight"],
                    "primary_category": "sight",
                },
            )
        ).json()

        # Многократное добавление ОДНОГО И ТОГО ЖЕ жилья в День 1:
        # #1 Квартира (старт) -> #2 Терраса (без часов) -> #3 Галерея (слот 12:00) -> #4 Квартира (дневной отдых) -> #5 Квартира (вечер)
        await client.post(
            "/api/trips/flex-route-2027/days/1/stops",
            json={"place_id": apt["id"]},
        )
        await client.post(
            "/api/trips/flex-route-2027/days/1/stops",
            json={"place_id": late_park["id"]},
        )
        await client.post(
            "/api/trips/flex-route-2027/days/1/stops",
            json={"place_id": slotted_gallery["id"], "fixed_time_slot": "12:00", "planned_duration_min": 60},
        )
        await client.post(
            "/api/trips/flex-route-2027/days/1/stops",
            json={"place_id": apt["id"]},
        )
        ctx_day1 = (
            await client.post(
                "/api/trips/flex-route-2027/days/1/stops",
                json={"place_id": apt["id"]},
            )
        ).json()

        stops_d1 = ctx_day1["stops"]
        assert len(stops_d1) == 5
        assert [s["place_id"] for s in stops_d1].count(apt["id"]) == 3
        # Длительность у свободных точек не навязана (None)
        assert stops_d1[0]["planned_duration_min"] is None
        assert stops_d1[1]["planned_duration_min"] is None

        # Обратный дедлайн latest_exit_time рассчитан для точек #1 и #2, но подсказка выхода deadline_hint
        # показывается ТОЛЬКО на остановке #2, стоящей непосредственно перед слотом 12:00 (без спама на карточке #1)!
        assert stops_d1[0]["latest_exit_time"] is not None
        assert stops_d1[0]["deadline_hint"] is None
        assert stops_d1[1]["latest_exit_time"] is not None
        assert "12:00" in (stops_d1[1]["deadline_hint"] or "")
        # Терраса открывается в 11:55 и не успевает до слота 12:00 с учетом перехода -> конфликт cannot_fit_before_slot!
        warn_codes = [w["code"] for w in stops_d1[1]["validation_warnings"]]
        assert "cannot_fit_before_slot" in warn_codes

        # На точке #4 ПОСЛЕ слотовой Галереи (12:00 + 60 мин + дорога) показано ориентировочное окно «после HH:MM»
        assert (stops_d1[3]["flexible_window_hint"] or "").startswith("после 13:")

        # Точки НЕ исчезают из active_options и имеют карту запланированных дней planned_days_by_place_id
        full_ctx1 = (await client.get("/api/trips/flex-route-2027/days/1/context")).json()
        active_opt_ids = {p["id"] for p in full_ctx1["active_options"]}
        assert slotted_gallery["id"] in active_opt_ids
        assert full_ctx1["planned_days_by_place_id"][str(apt["id"])] == [1]

        # Проверяем День 2 (последний день поездки) с подтвержденным вечерним вылетом в 18:30 -> дедлайн выезда в аэропорт 16:00 (за 150 мин)
        await client.post(
            "/api/trips/flex-route-2027/bookings",
            json={
                "booking_type": "flight",
                "status": "confirmed",
                "title": "Return Flight HM 809",
                "start_datetime": "2027-09-11T18:30",
            },
        )
        ctx_day2 = (
            await client.post(
                "/api/trips/flex-route-2027/days/2/stops",
                json={"place_id": slotted_gallery["id"]},
            )
        ).json()
        # В Дне 2 без отдельной брони отеля сама бронь вылета Return Flight HM 809 встала и на start_booking_id, и на end_booking_id:
        # но если в этот же день нет ночевки, на Day 2 в финальный день аэропорт должен стоять ТОЛЬКО в конце (anchor_end), а не стартом дня!
        assert ctx_day2["day"]["transport_bounds"]["departure_deadline_time"] == "16:00"
        gallery_stop_d2 = next(s for s in ctx_day2["stops"] if s["place_id"] == slotted_gallery["id"])
        assert "16:00" in (gallery_stop_d2["deadline_hint"] or "")
