"""Тесты загрузки `.env`, импорта броней (Gmail/Calendar/PDF + переезд между квартирами) и дельта-импорта списков Google Maps."""

import json
import os
from pathlib import Path
from typing import Any
import httpx
from httpx import ASGITransport
import pytest

from app.config import load_deterministic_env_files
from app.database import _ENGINE_CACHE, create_global_session
from app.main import app
from app.models import UserAccount
from app.services.google_maps_service import PLACES_AUTOCOMPLETE_FIELD_MASK
from app.services.oauth_crypto import encrypt_refresh_token


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` и отключает реальные внешние ключи Google API."""
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    monkeypatch.delenv("GOOGLE_MAPS_SERVER_API_KEY", raising=False)
    yield tmp_path
    _ENGINE_CACHE.clear()


@pytest.mark.asyncio
async def test_deterministic_dotenv_priority_and_expense_payment_date(
    isolated_env: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет приоритет `backend/.env` (`override=True`) над корневым `.env` (`override=False`) и колонку `payment_date`."""
    backend_env = isolated_env / "backend_test.env"
    root_env = isolated_env / "root_test.env"

    backend_env.write_text(
        "TEST_PRIORITY_KEY=from_backend_env\nTEST_BACKEND_ONLY=secret_123\n",
        encoding="utf-8",
    )
    root_env.write_text(
        "TEST_PRIORITY_KEY=from_root_env\nTEST_ROOT_FALLBACK=fallback_456\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("TEST_PRIORITY_KEY", "stale_shell_value")
    monkeypatch.delenv("TEST_BACKEND_ONLY", raising=False)
    monkeypatch.delenv("TEST_ROOT_FALLBACK", raising=False)

    load_deterministic_env_files(backend_env_path=backend_env, root_env_path=root_env)
    assert os.getenv("TEST_PRIORITY_KEY") == "from_backend_env"
    assert os.getenv("TEST_BACKEND_ONLY") == "secret_123"
    assert os.getenv("TEST_ROOT_FALLBACK") == "fallback_456"

    # Проверка сохранения и сериализации payment_date в таблице expenses
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        exp_resp = await client.post(
            "/api/trips/slovakia-2026/expenses",
            json={
                "title": "Предварительная покупка билетов",
                "category": "Билеты",
                "amount_original": 44.0,
                "currency_original": "EUR",
                "payment_date": "2026-09-15",
            },
        )
        assert exp_resp.status_code == 200
        assert exp_resp.json()["payment_date"] == "2026-09-15"


@pytest.mark.asyncio
async def test_booking_sync_dedup_apartment_changeover_and_draft_conflicts(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет Gmail/GCal/PDF импорт броней, дедупликацию до вызова LLM, переезд между квартирами и конфликт с черновиком."""
    llm_calls: list[str] = []

    async def fake_refresh_access_token(refresh_token: str) -> str:
        assert refresh_token == "1//mock_refresh_token_bookings"
        return "ya29.mock_access_token"

    async def fake_fetch_calendar(access_token: str, start_date_str: str, end_date_str: str):
        return [
            {
                "source": "gcal",
                "source_message_id": "gcal_evt_apt_1",
                "raw_text": "Stay at Centro Storico Loft Napoli, check-in 2027-04-10, check-out 2027-04-12",
            }
        ]

    async def fake_fetch_gmail(access_token: str, db, end_date_str: str, max_messages: int = 15):
        from app.services.booking_sync_service import is_booking_already_imported

        # Эмулируем реальную фильтрацию в fetch_gmail_candidate_items
        if is_booking_already_imported(db, "gmail", "gmail_msg_apt_2"):
            return []
        return [
            {
                "source": "gmail",
                "source_message_id": "gmail_msg_apt_2",
                "raw_text": "Booking.com Confirmation: Vomero Sea View Flat, 2027-04-12 to 2027-04-14",
            }
        ]

    async def fake_parse_booking_ai(raw_text: str, trip_dir: Path) -> dict[str, Any] | None:
        llm_calls.append(raw_text)
        if "Centro Storico Loft" in raw_text:
            return {
                "is_booking": True,
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Centro Storico Loft Napoli",
                "confirmation_code": "BK-111",
                "provider_name": "Airbnb",
                "lat": 40.8510,
                "lng": 14.2580,
                "start_datetime": "2027-04-10T15:00",
                "end_datetime": "2027-04-12T10:00",
                "price_amount": 240.0,
                "price_currency": "EUR",
            }
        if "Vomero Sea View" in raw_text:
            return {
                "is_booking": True,
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Vomero Sea View Flat",
                "confirmation_code": "BK-222",
                "provider_name": "Booking.com",
                "lat": 40.8440,
                "lng": 14.2340,
                "start_datetime": "2027-04-12T14:00",
                "end_datetime": "2027-04-14T11:00",
                "price_amount": 310.0,
                "price_currency": "EUR",
            }
        if "Wizz Air W6" in raw_text:
            return {
                "is_booking": True,
                "booking_type": "flight",
                "status": "confirmed",
                "title": "Wizz Air W6 2345 TLV -> NAP",
                "confirmation_code": "WIZZPNR",
                "provider_name": "Wizz Air",
                "start_datetime": "2027-04-10T08:15",
                "end_datetime": "2027-04-10T10:40",
            }
        return None

    monkeypatch.setattr("app.routers.bookings.refresh_google_access_token", fake_refresh_access_token)
    monkeypatch.setattr("app.routers.bookings.fetch_calendar_candidate_items", fake_fetch_calendar)
    monkeypatch.setattr("app.routers.bookings.fetch_gmail_candidate_items", fake_fetch_gmail)
    monkeypatch.setattr("app.routers.bookings.parse_booking_via_ai", fake_parse_booking_ai)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        u_resp = await client.post(
            "/api/auth/google",
            json={"email": "marina@example.com", "name": "Марина"},
        )
        uid = u_resp.json()["id"]
        with create_global_session() as g_db:
            acc = g_db.query(UserAccount).filter(UserAccount.id == uid).one()
            acc.google_refresh_token_enc = encrypt_refresh_token("1//mock_refresh_token_bookings")
            g_db.commit()

        await client.post(
            "/api/trips",
            headers={"X-User-Id": str(uid)},
            json={
                "name": "Неаполь Переезд 2027",
                "slug": "naples-move-2027",
                "start_date": "2027-04-10",
                "end_date": "2027-04-14",
            },
        )

        # Создаем черновой отель на 10..12 апреля, чтобы проверить детектор конфликтов с подтвержденной бронью
        draft_resp = await client.post(
            "/api/trips/naples-move-2027/bookings",
            json={
                "booking_type": "accommodation",
                "status": "draft",
                "title": "Черновой Отель у вокзала (заметка)",
                "start_datetime": "2027-04-10T14:00",
                "end_datetime": "2027-04-12T11:00",
            },
        )
        assert draft_resp.status_code == 200

        # 1. Первый запуск sync-google: импортирует обе квартиры (2 вызова LLM)
        sync1 = await client.post(
            "/api/trips/naples-move-2027/bookings/sync-google",
            headers={"X-User-Id": str(uid)},
        )
        assert sync1.status_code == 200
        s1_data = sync1.json()
        assert s1_data["imported_count"] == 2
        assert len(llm_calls) == 2

        imported_by_title = {b["title"]: b["id"] for b in s1_data["imported"]}
        apt1_id = imported_by_title["Centro Storico Loft Napoli"]
        apt2_id = imported_by_title["Vomero Sea View Flat"]

        # Проверяем расстановку якорей по дням (включая День 3 — 2027-04-12, день переезда Apt1 -> Apt2!)
        anchors = {a["trip_date"]: a for a in s1_data["day_anchors"]}
        assert anchors["2027-04-11"]["start_booking_id"] == apt1_id
        assert anchors["2027-04-11"]["end_booking_id"] == apt1_id
        # День смены жилья 2027-04-12: утром выезд из Apt1, вечером заезд в Apt2!
        assert anchors["2027-04-12"]["start_booking_id"] == apt1_id
        assert anchors["2027-04-12"]["end_booking_id"] == apt2_id
        assert anchors["2027-04-13"]["start_booking_id"] == apt2_id
        assert anchors["2027-04-13"]["end_booking_id"] == apt2_id

        # Детектор конфликтов нашел пересечение с черновым отелем
        assert len(s1_data["conflicts"]) == 1
        assert s1_data["conflicts"][0]["conflict_type"] == "draft_booking"
        assert s1_data["conflicts"][0]["confirmed_booking_id"] == apt1_id

        # 2. Повторный запуск sync-google: дедупликация срабатывает ДО вызова Gemini (llm_calls остается == 2!)
        sync2 = await client.post(
            "/api/trips/naples-move-2027/bookings/sync-google",
            headers={"X-User-Id": str(uid)},
        )
        assert sync2.status_code == 200
        assert sync2.json()["imported_count"] == 0
        assert len(llm_calls) == 2

        # 3. Загрузка PDF-ваучера рейса со второго аккаунта / Telegram (POST /bookings/import-document)
        fake_pdf = b"%PDF-1.4\nstream\n(Wizz Air W6 2345 TLV -> NAP 2027-04-10)\nendstream\n%%EOF"
        doc_resp = await client.post(
            "/api/trips/naples-move-2027/bookings/import-document",
            files={"file": ("flight_voucher.pdf", fake_pdf, "application/pdf")},
            data={"source": "telegram"},
        )
        assert doc_resp.status_code == 200
        assert doc_resp.json()["deduplicated"] is False
        assert doc_resp.json()["booking"]["booking_type"] == "flight"
        assert len(llm_calls) == 3

        # Повторная загрузка того же PDF дедуплицируется по хэшу без вызова LLM
        doc_dup = await client.post(
            "/api/trips/naples-move-2027/bookings/import-document",
            files={"file": ("flight_voucher.pdf", fake_pdf, "application/pdf")},
            data={"source": "telegram"},
        )
        assert doc_dup.status_code == 200
        assert doc_dup.json()["deduplicated"] is True
        assert len(llm_calls) == 3


@pytest.mark.asyncio
async def test_google_saved_list_delta_sync_bulk_defer_autocomplete_and_map_pin(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет дельта-импорт списка Google Maps без потери `user_notes`, массовый порог >10 точек, `Autocomplete` с `session_token` и `map_pin`."""
    place_details_calls: list[str] = []

    async def fake_place_details(db, google_place_id: str, **kwargs):
        place_details_calls.append(google_place_id)
        return {
            "google_place_id": google_place_id,
            "name": "Loaded from Details",
            "address": "Napoli Centro",
            "lat": 40.8500,
            "lng": 14.2500,
            "official_website": "https://example.it",
            "logistics": {},
        }

    monkeypatch.setattr("app.services.google_list_sync.fetch_google_place_details", fake_place_details)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/trips",
            json={
                "name": "Неаполь Списки",
                "slug": "naples-lists",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2027-04-10",
                "end_date": "2027-04-12",
            },
        )

        # 1. Ручной пин на карте (source='map_pin') — 0 вызовов внешних API
        pin_resp = await client.post(
            "/api/trips/naples-lists/places",
            json={
                "name": "Секретная лестница Педраментина",
                "lat": 40.8455,
                "lng": 14.2432,
                "source": "map_pin",
                "user_notes": "Точка для заката",
            },
        )
        assert pin_resp.status_code == 200
        assert pin_resp.json()["source"] == "map_pin"
        assert len(place_details_calls) == 0

        # 2. Первичная синхронизация списка Google Maps из 2 точек с личными комментариями
        list_v1 = json.dumps(
            [
                {
                    "name": "Pizzeria Starita",
                    "lat": 40.8562,
                    "lng": 14.2471,
                    "google_place_id": "ChIJ_Starita_1",
                    "note": "Взять жареную пиццу Montanara!",
                },
                {
                    "name": "Belvedere San Martino",
                    "lat": 40.8435,
                    "lng": 14.2415,
                    "note": "Лучший вид на залив и Везувий",
                },
            ],
            ensure_ascii=False,
        )
        sync_r1 = await client.post(
            "/api/trips/naples-lists/places/sync-google-list",
            json={"url": "https://maps.app.goo.gl/naplesSaved123", "raw_payload": list_v1},
        )
        assert sync_r1.status_code == 200
        assert sync_r1.json()["created_count"] == 2
        assert sync_r1.json()["skipped_existing_count"] == 0
        # Для точки с ChIJ_Starita_1 был 1 экономный вызов Details, для Belvedere без place_id (но с координатами) — 0
        assert place_details_calls == ["ChIJ_Starita_1"]

        all_places = (await client.get("/api/trips/naples-lists/places")).json()
        starita = next(p for p in all_places if p["name"] == "Pizzeria Starita")
        assert starita["user_notes"] == "Взять жареную пиццу Montanara!"

        # Пользователь дополняет заметку вручную и блокирует поле логистики
        await client.patch(
            f"/api/trips/naples-lists/places/{starita['id']}",
            json={
                "user_notes": "Мое дополнение к заметке Starita — неприкосновенно!",
                "logistics": {"last_entry_offset_min": 25},
            },
        )

        # 3. Повторная дельта-синхронизация (2 старые точки + 1 новая): старые пропускаются без API и без перезаписи!
        list_v2 = json.dumps(
            [
                {
                    "name": "Pizzeria Starita",
                    "lat": 40.8562,
                    "lng": 14.2471,
                    "google_place_id": "ChIJ_Starita_1",
                    "note": "Старая заметка из Google Maps",
                },
                {
                    "name": "Belvedere San Martino",
                    "lat": 40.84352,  # Сдвиг < 5 метров (в пределах порога 35 м!)
                    "lng": 14.24151,
                    "note": "Старая заметка",
                },
                {
                    "name": "Gelateria Casa Infante",
                    "lat": 40.8380,
                    "lng": 14.2490,
                    "google_place_id": "ChIJ_Casa_Infante",
                    "note": "Фисташковое джелато",
                },
            ],
            ensure_ascii=False,
        )
        sync_r2 = await client.post(
            "/api/trips/naples-lists/places/sync-google-list",
            json={"url": "https://maps.app.goo.gl/naplesSaved123", "raw_payload": list_v2},
        )
        assert sync_r2.status_code == 200
        assert sync_r2.json()["created_count"] == 1
        assert sync_r2.json()["skipped_existing_count"] == 2
        # API вызвался ТОЛЬКО для новой 3-й точки ChIJ_Casa_Infante!
        assert place_details_calls == ["ChIJ_Starita_1", "ChIJ_Casa_Infante"]

        places_after = (await client.get("/api/trips/naples-lists/places")).json()
        starita_after = next(p for p in places_after if p["id"] == starita["id"])
        assert starita_after["user_notes"] == "Мое дополнение к заметке Starita — неприкосновенно!"
        assert "last_entry_offset_min" in starita_after["locked_fields"]

        # 4. Массовый импорт (> 10 новых точек за раз): синхронные вызовы Place Details откладываются (enrichment_deferred=True)
        bulk_list = json.dumps(
            [
                {
                    "name": f"Bulk Spot #{i}",
                    "lat": 40.80 + i * 0.002,
                    "lng": 14.20 + i * 0.002,
                    "google_place_id": f"ChIJ_Bulk_{i}",
                }
                for i in range(12)
            ]
        )
        calls_before_bulk = len(place_details_calls)
        bulk_resp = await client.post(
            "/api/trips/naples-lists/places/sync-google-list",
            json={"url": "https://maps.app.goo.gl/bulk12", "raw_payload": bulk_list},
        )
        assert bulk_resp.status_code == 200
        assert bulk_resp.json()["created_count"] == 12
        assert bulk_resp.json()["enrichment_deferred"] is True
        assert len(place_details_calls) == calls_before_bulk  # Ни одного шторм-запроса!

        # 5. Живой Autocomplete с передачей session_token и минимальной маской полей
        monkeypatch.setenv("GOOGLE_MAPS_SERVER_API_KEY", "test-autocomplete-key")
        captured_ac: list[tuple[dict[str, str], dict[str, Any]]] = []
        orig_post = httpx.AsyncClient.post

        class FakeAcResponse:
            status_code = 200

            def raise_for_status(self) -> None:
                return None

            def json(self) -> dict[str, Any]:
                return {
                    "suggestions": [
                        {
                            "placePrediction": {
                                "placeId": "ChIJ_MANN_Museum",
                                "text": {"text": "Museo Archeologico Nazionale di Napoli"},
                                "structuredFormat": {
                                    "mainText": {"text": "Museo Archeologico"},
                                    "secondaryText": {"text": "Piazza Museo, Napoli"},
                                },
                                "types": ["museum"],
                            }
                        }
                    ]
                }

        async def fake_ac_post(self, url: str, headers=None, json=None, **kwargs):
            if "places:autocomplete" in str(url):
                captured_ac.append((dict(headers or {}), dict(json or {})))
                return FakeAcResponse()
            return await orig_post(self, url, headers=headers, json=json, **kwargs)

        monkeypatch.setattr(httpx.AsyncClient, "post", fake_ac_post)

        ac_resp = await client.get(
            "/api/trips/naples-lists/places/autocomplete",
            params={"q": "Museo Arch", "session_token": "sess-uuid-999"},
        )
        assert ac_resp.status_code == 200
        assert ac_resp.json()["count"] == 1
        assert ac_resp.json()["suggestions"][0]["google_place_id"] == "ChIJ_MANN_Museum"
        assert len(captured_ac) == 1
        sent_headers, sent_body = captured_ac[0]
        assert sent_headers["X-Goog-FieldMask"] == PLACES_AUTOCOMPLETE_FIELD_MASK
        assert sent_body["sessionToken"] == "sess-uuid-999"
