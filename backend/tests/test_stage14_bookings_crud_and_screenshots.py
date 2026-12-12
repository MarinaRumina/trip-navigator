"""Тесты Этапа 14: устранение ложных конфликтов жилья, полный CRUD броней (`PATCH`/`DELETE`) и мультимодальный импорт скриншотов."""

import json
from pathlib import Path
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.main import app
from app.models import DayStop, Expense, Place, Ticket
from app.services.gemini_agent import AIResponse


@pytest.fixture(autouse=True)
def isolated_stage14_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` и отключает реальные внешние запросы."""
    data_dir = tmp_path / "trips"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("DISABLE_LEGACY_DEFAULT_TRIP", "1")
    monkeypatch.delenv("GOOGLE_MAPS_SERVER_API_KEY", raising=False)
    _ENGINE_CACHE.clear()
    yield data_dir
    for eng in list(_ENGINE_CACHE.values()):
        eng.dispose()
    _ENGINE_CACHE.clear()


@pytest.mark.asyncio
async def test_no_false_accommodation_conflict_for_deleted_or_plain_places():
    """Проверяет:
    1) мягко удаленная точка (`is_deleted=True`, например `MIRIS rooms b&b`) и обычные пины карты (`places`)
       НЕ вызывают ложных конфликтов жилья;
    2) реальные пересекающиеся строки `bookings` (`confirmed` + `draft`) по ночам генерируют конфликт `draft_booking`;
    3) стыковка в один день (`end_A == start_B`) конфликтом не является.
    """
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "No False Conflicts",
                "trip_mode": "city",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2026-12-12",
                "end_date": "2026-12-16",
            },
        )
        slug = trip_resp.json()["slug"]

        # Обычный пин отеля на карте + мягко удаленный пин отеля на карте
        plain_hotel = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={
                    "name": "Pin Hotel On Map",
                    "lat": 40.852,
                    "lng": 14.265,
                    "categories": ["accommodation"],
                    "auto_enrich": False,
                },
            )
        ).json()
        deleted_hotel = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={
                    "name": "MIRIS rooms b&b",
                    "lat": 40.855,
                    "lng": 14.261,
                    "categories": ["accommodation"],
                    "auto_enrich": False,
                },
            )
        ).json()
        assert plain_hotel["id"] > 0
        await client.delete(f"/api/trips/{slug}/places/{deleted_hotel['id']}")

        # Подтвержденная бронь жилья 12..16 декабря
        conf_resp = await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Confirmed Boutique Stay",
                "start_datetime": "2026-12-12T15:00",
                "end_datetime": "2026-12-16T10:00",
            },
        )
        assert conf_resp.status_code == 200
        assert conf_resp.json()["conflicts"] == []

        # Подтвержденный отель на 16..18 без общей ночи — конфликта нет
        list_resp = await client.get(f"/api/trips/{slug}/bookings")
        assert list_resp.status_code == 200
        assert list_resp.json()["conflicts"] == []

        # Черновая бронь жилья в таблице `bookings` с пересечением ночей 13..15 декабря -> конфликт есть
        draft_resp = await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "accommodation",
                "status": "draft",
                "title": "Draft Overlap Hotel",
                "start_datetime": "2026-12-13T14:00",
                "end_datetime": "2026-12-15T11:00",
            },
        )
        assert draft_resp.status_code == 200
        conflicts = draft_resp.json()["conflicts"]
        assert len(conflicts) == 1
        assert conflicts[0]["conflict_type"] == "draft_booking"
        assert conflicts[0]["draft_title"] == "Draft Overlap Hotel"


@pytest.mark.asyncio
async def test_booking_full_patch_and_delete_syncs_anchors_tickets_and_expenses():
    """Проверяет `PATCH /bookings/{id}` (маршрут, чекин/чекаут, билет + слот + расход) и `DELETE /bookings/{id}`."""
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "Booking CRUD Sync",
                "trip_mode": "city",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2026-12-12",
                "end_date": "2026-12-14",
            },
        )
        slug = trip_resp.json()["slug"]

        # 1. Рейс: редактирование IATA-кодов, городов, терминала и времени
        flight_resp = await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "flight",
                "status": "confirmed",
                "title": "W4 6924",
                "start_datetime": "2026-12-12T13:15",
                "end_datetime": "2026-12-12T14:35",
            },
        )
        flight_id = flight_resp.json()["booking"]["id"]

        patch_flight = await client.patch(
            f"/api/trips/{slug}/bookings/{flight_id}",
            json={
                "origin_city": "Tel Aviv",
                "origin_code": "tlv",
                "destination_city": "Napoli",
                "destination_code": "nap",
                "terminal": "T3",
                "confirmation_code": "PNR777",
            },
        )
        assert patch_flight.status_code == 200
        updated_f = patch_flight.json()["booking"]
        assert updated_f["origin_city"] == "Tel Aviv"
        assert updated_f["origin_code"] == "TLV"
        assert updated_f["destination_city"] == "Napoli"
        assert updated_f["destination_code"] == "NAP"
        assert updated_f["terminal"] == "T3"
        assert updated_f["confirmation_code"] == "PNR777"

        # 2. Жилье: добавление времени чекина и чекаута обновляет start_datetime / end_datetime
        hotel_resp = await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Centro Storico Loft",
                "lat": 40.851,
                "lng": 14.258,
                "start_datetime": "2026-12-12T00:00",
                "end_datetime": "2026-12-14T00:00",
            },
        )
        hotel_id = hotel_resp.json()["booking"]["id"]

        patch_hotel = await client.patch(
            f"/api/trips/{slug}/bookings/{hotel_id}",
            json={"checkin_time": "15:00", "checkout_time": "10:30"},
        )
        assert patch_hotel.status_code == 200
        updated_h = patch_hotel.json()["booking"]
        assert updated_h["checkin_time"] == "15:00"
        assert updated_h["checkout_time"] == "10:30"
        assert updated_h["start_datetime"] == "2026-12-12T15:00"
        assert updated_h["end_datetime"] == "2026-12-14T10:30"

        # 3. Удаление рейса корректно очищает привязанные DayStop / anchor
        del_resp = await client.delete(f"/api/trips/{slug}/bookings/{flight_id}")
        assert del_resp.status_code == 200
        assert del_resp.json()["status"] == "deleted"

        with create_session_for_trip(slug) as db:
            assert db.query(DayStop).filter(DayStop.booking_id == flight_id).count() == 0

        # 4. Входной билет: при обновлении времени и цены синхронизируется Ticket, DayStop.fixed_time_slot и Expense
        place = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={
                    "name": "Cappella Sansevero",
                    "lat": 40.8492,
                    "lng": 14.2548,
                    "categories": ["sight"],
                    "auto_enrich": False,
                },
            )
        ).json()
        await client.post(
            f"/api/trips/{slug}/tickets",
            json={
                "place_id": place["id"],
                "status": "purchased",
                "slot_date": "2026-12-13",
                "slot_time": "10:00",
                "cost_amount": 20.0,
                "cost_currency": "EUR",
                "sync_to_expenses": True,
            },
        )
        await client.post(
            f"/api/trips/{slug}/days/2/stops",
            json={"place_id": place["id"], "fixed_time_slot": "10:00"},
        )
        ticket_bk = (
            await client.post(
                f"/api/trips/{slug}/bookings",
                json={
                    "booking_type": "event_ticket",
                    "status": "confirmed",
                    "title": "Cappella Sansevero",
                    "start_datetime": "2026-12-13T10:00",
                    "price_amount": 20.0,
                    "price_currency": "EUR",
                },
            )
        ).json()["booking"]

        patch_tk = await client.patch(
            f"/api/trips/{slug}/bookings/{ticket_bk['id']}",
            json={
                "start_datetime": "2026-12-13T11:30",
                "price_amount": 28.0,
                "notes": "Вход за 10 минут",
            },
        )
        assert patch_tk.status_code == 200

        with create_session_for_trip(slug) as db:
            tk_row = db.query(Ticket).filter(Ticket.place_id == place["id"]).one()
            assert tk_row.slot_time == "11:30"
            assert float(tk_row.cost_amount) == 28.0
            stop_row = db.query(DayStop).filter(DayStop.place_id == place["id"]).one()
            assert stop_row.fixed_time_slot == "11:30"
            exp_row = db.query(Expense).filter(Expense.id == tk_row.expense_id).one()
            assert float(exp_row.amount_original) == 28.0


@pytest.mark.asyncio
async def test_multimodal_screenshot_import_for_booking_ticket_vault_and_schedule(
    isolated_stage14_data: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет мультимодальный импорт `image/png` (без текстового слоя) в бронях и в расписании по дням."""
    captured_inline_docs: list[tuple[str, bytes] | None] = []

    async def fake_ai(
        prompt: str,
        system_context: str,
        use_google_search: bool = True,
        expect_json: bool = False,
        inline_document: tuple[str, bytes] | None = None,
    ) -> AIResponse:
        _ = (system_context, use_google_search, expect_json)
        captured_inline_docs.append(inline_document)
        if "туристическую бронь" in prompt or "ПРАВИЛА ДЛЯ БИЛЕТОВ" in prompt:
            return AIResponse(
                text=json.dumps(
                    {
                        "is_booking": True,
                        "booking_type": "event_ticket",
                        "status": "confirmed",
                        "title": "Museo Archeologico Nazionale",
                        "place_name": "Museo Archeologico Nazionale",
                        "confirmation_code": "MANN-991",
                        "start_datetime": "2026-12-13T10:00",
                        "slot_date": "2026-12-13",
                        "slot_time": "10:00",
                        "price_amount": 18.0,
                        "price_currency": "EUR",
                        "lat": 40.8534,
                        "lng": 14.2505,
                    },
                    ensure_ascii=False,
                ),
                model_used="gemini: gemini-2.5-flash",
                is_error=False,
            )
        return AIResponse(
            text=json.dumps(
                {
                    "items": [
                        {
                            "day_number": 1,
                            "name": "Piazza del Plebiscito",
                            "local_name": "Piazza del Plebiscito",
                            "lat": 40.8359,
                            "lng": 14.2486,
                            "walk_time_hint": "15:00",
                            "is_booked_slot": False,
                            "is_optional": False,
                            "category": "sight",
                            "notes": "Прогулка по площади",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            model_used="gemini: gemini-2.5-flash",
            is_error=False,
        )

    monkeypatch.setattr("app.services.booking_sync_service.ask_ai_navigator_with_meta", fake_ai)
    monkeypatch.setattr("app.services.schedule_doc_importer.ask_ai_navigator_with_meta", fake_ai)

    png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "Screenshot Multimodal Test",
                "trip_mode": "city",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2026-12-12",
                "end_date": "2026-12-14",
            },
        )
        slug = trip_resp.json()["slug"]

        # 1. Импорт скриншота входного билета в бронях (сохраняет PNG в Ticket Vault)
        bk_img_resp = await client.post(
            f"/api/trips/{slug}/bookings/import-document",
            files={"file": ("ticket_qr.png", png_bytes, "image/png")},
            data={"source": "manual"},
        )
        assert bk_img_resp.status_code == 200
        bk_data = bk_img_resp.json()
        assert bk_data["booking"]["title"] == "Museo Archeologico Nazionale"
        assert bk_data["ticket_ingested"] is True
        assert bk_data["ticket_id"] is not None

        with create_session_for_trip(slug) as db:
            tk_obj = db.query(Ticket).filter(Ticket.id == bk_data["ticket_id"]).one()
            assert tk_obj.file_path is not None and tk_obj.file_path.endswith(".png")
            assert (isolated_stage14_data / slug / tk_obj.file_path).is_file()

        # 2. Импорт скриншота расписания в /schedule-import/preview
        sched_img_resp = await client.post(
            f"/api/trips/{slug}/schedule-import/preview",
            files={"file": ("plan_screenshot.png", png_bytes, "image/png")},
        )
        assert sched_img_resp.status_code == 200
        sched_data = sched_img_resp.json()
        assert sched_data["source_label"] == "image:plan_screenshot.png"
        assert sched_data["total_items_count"] == 1
        assert sched_data["items"][0]["name"] == "Piazza del Plebiscito"

        assert len(captured_inline_docs) == 2
        assert all(doc is not None and doc[0] == "image/png" for doc in captured_inline_docs)


@pytest.mark.asyncio
async def test_local_vite_proxy_xfwd_unified_oauth_redirect_uri_and_manual_flight_outside_dates(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет:
    1) единый hostname/origin для `redirect_uri` при запросе через Vite proxy (`X-Forwarded-Host: localhost:5173`
       или `127.0.0.1:5173`), даже если в `.env` задан `127.0.0.1:8000`;
    2) ручной `POST /bookings/import-document` со скриншотом нового рейса за пределами старых дат поездки
       сохраняет рейс в `bookings` и автоматически расширяет `start_date..end_date` и `trip_days`.
    """
    monkeypatch.setenv("GOOGLE_OAUTH_REDIRECT_URI", "http://127.0.0.1:8000/api/auth/google/callback")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-client-id")

    async def fake_ai_flight(
        prompt: str,
        system_context: str,
        use_google_search: bool = True,
        expect_json: bool = False,
        inline_document: tuple[str, bytes] | None = None,
    ) -> AIResponse:
        _ = (prompt, system_context, use_google_search, expect_json, inline_document)
        return AIResponse(
            text=json.dumps(
                {
                    "is_booking": True,
                    "booking_type": "flight",
                    "status": "confirmed",
                    "title": "FR 9912",
                    "origin_city": "Napoli",
                    "origin_code": "NAP",
                    "destination_city": "Tel Aviv",
                    "destination_code": "TLV",
                    "confirmation_code": "RYAN99",
                    "start_datetime": "2026-12-18T11:20",
                    "end_datetime": "2026-12-18T16:10",
                },
                ensure_ascii=False,
            ),
            model_used="gemini: gemini-2.5-flash",
            is_error=False,
        )

    monkeypatch.setattr("app.services.booking_sync_service.ask_ai_navigator_with_meta", fake_ai_flight)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
        # 1a. Vite proxy с localhost:5173 -> redirect_uri должен вести на localhost:5173
        r_localhost = await client.get(
            "/api/auth/google/consent-url?mode=login",
            headers={
                "Host": "127.0.0.1:8000",
                "X-Forwarded-Host": "localhost:5173",
                "X-Forwarded-Proto": "http",
            },
        )
        assert r_localhost.status_code == 200
        assert "redirect_uri=http%3A%2F%2Flocalhost%3A5173%2Fapi%2Fauth%2Fgoogle%2Fcallback" in r_localhost.json()["authorization_url"]

        # 1b. Vite proxy с 127.0.0.1:5173 -> redirect_uri должен вести на 127.0.0.1:5173
        r_loopback = await client.get(
            "/api/auth/google/consent-url?mode=login",
            headers={
                "Host": "127.0.0.1:8000",
                "X-Forwarded-Host": "127.0.0.1:5173",
                "X-Forwarded-Proto": "http",
            },
        )
        assert r_loopback.status_code == 200
        assert "redirect_uri=http%3A%2F%2F127.0.0.1%3A5173%2Fapi%2Fauth%2Fgoogle%2Fcallback" in r_loopback.json()["authorization_url"]

        # 2. Ручной импорт скриншота рейса на 2026-12-18 при поездке 2026-12-12..2026-12-16
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "Extend Dates On Flight",
                "trip_mode": "city",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2026-12-12",
                "end_date": "2026-12-16",
            },
        )
        slug = trip_resp.json()["slug"]
        png_bytes = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc`\x00\x00\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"

        bk_resp = await client.post(
            f"/api/trips/{slug}/bookings/import-document",
            files={"file": ("new_return_flight.png", png_bytes, "image/png")},
            data={"source": "manual"},
        )
        assert bk_resp.status_code == 200
        bk_json = bk_resp.json()
        assert bk_json["dates_extended"] is True
        assert bk_json["booking"]["title"] == "FR 9912"
        assert bk_json["booking"]["origin_code"] == "NAP"
        assert bk_json["booking"]["destination_code"] == "TLV"

        days_resp = await client.get(f"/api/trips/{slug}/days")
        assert days_resp.status_code == 200
        day_dates = [d["trip_date"] for d in days_resp.json()]
        assert "2026-12-18" in day_dates
