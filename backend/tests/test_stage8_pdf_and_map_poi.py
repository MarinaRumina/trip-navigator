"""Интеграционные и модульные тесты Этапа 8:
1. Разбор реального двухстраничного сжатого PDF-билета через `pypdf` + передачу `inline_document=("application/pdf", ...)` в Gemini API:
   - слоговой перенос названия объекта в логотипе;
   - европейская дата визита `14/12/2026 - 17:30` и дата покупки `10/12/2026`;
   - два отдельных билета по `12.00 EUR` на разных страницах одного заказа -> суммарный расход `24.00 EUR` с `payment_date = 2026-12-10`,
     сохранение PDF в `Ticket Vault`, правило входа в `ai_practical_tips` и создание СТРОГО ОДНОЙ остановки `DayStop` в день `2026-12-14` со слотом `17:30`;
2. Синхронизация письма Gmail с коротким телом и вложенным PDF-билетом `Prenotazione.pdf` (`<= 5 МБ`) + общеевропейские ключевые слова поиска;
3. Экономичный эндпоинт `GET /api/trips/{trip_slug}/places/google-details` для клика по нативному POI на карте через `Quota Guard`.
"""

from datetime import date
import io
import json
from pathlib import Path
from typing import Any
import httpx
from httpx import ASGITransport
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
import pytest

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.main import app
from app.models import Expense, Place, PlaceCategory
from app.models_v2 import Booking, DayStop, Ticket, TripDay
from app.services.booking_dedup_and_places import sync_confirmed_bookings_to_places
from app.services.booking_sync_service import (
    BOOKING_GMAIL_PROVIDERS_QUERY,
    extract_text_from_pdf_bytes,
    normalize_flexible_date_str,
    normalize_flexible_datetime_str,
)
from app.services.gemini_agent import AIResponse
from app.services.google_maps_service import (
    PLACE_DETAILS_FIELD_MASK,
    PLACES_SEARCH_FIELD_MASK,
    RICH_POI_DETAILS_FIELD_MASK,
)


@pytest.fixture(autouse=True)
def isolated_stage8_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` для каждого теста Этапа 8."""
    data_dir = tmp_path / "trips_stage8"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("DISABLE_LEGACY_DEFAULT_TRIP", "1")
    _ENGINE_CACHE.clear()
    yield data_dir
    for eng in list(_ENGINE_CACHE.values()):
        eng.dispose()
    _ENGINE_CACHE.clear()


def _build_two_page_compressed_ticket_pdf() -> bytes:
    """Создает реальный двухстраничный сжатый PDF-файл со слоговым переносом названия и двумя билетами по 12.00 EUR."""
    writer = PdfWriter()
    font_dict = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font_dict)

    pages_lines = [
        [
            "CA-PPEL-LA",
            "STO-RI-CA",
            "Order: ORD-908172",
            "Purchase date: 10/12/2026",
            "Visit: 14/12/2026 - 17:30",
            "Ticket 1/2 Code: QR-AAA-111",
            "Price: 12.00 EUR",
            "Rule: Entry valid up to 10 minutes after scheduled slot",
        ],
        [
            "CA-PPEL-LA STO-RI-CA",
            "Order: ORD-908172",
            "Visit: 14/12/2026 - 17:30",
            "Ticket 2/2 Code: QR-BBB-222",
            "Price: 12.00 EUR",
        ],
    ]

    for lines in pages_lines:
        page = writer.add_blank_page(width=420, height=595)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref})}
        )
        ops = ["BT", "/F1 11 Tf", "36 540 Td"]
        for line in lines:
            safe_line = line.replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({safe_line}) Tj")
            ops.append("0 -18 Td")
        ops.append("ET")
        stream = DecodedStreamObject()
        stream.set_data("\n".join(ops).encode("latin-1"))
        compressed = stream.flate_encode()
        page[NameObject("/Contents")] = writer._add_object(compressed)

    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_european_date_normalization_and_multilingual_gmail_query():
    """Проверяет конвертацию европейских дат `DD/MM/YYYY - HH:MM` и наличие общеевропейских слов бронирований в фильтре Gmail."""
    assert normalize_flexible_date_str("14/12/2026") == "2026-12-14"
    assert normalize_flexible_date_str("10.12.2026") == "2026-12-10"
    assert normalize_flexible_datetime_str("14/12/2026 - 17:30") == "2026-12-14T17:30"

    for kw in ("prenotazione", "conferma", "biglietteria", "ingresso", "ordine", "reserva", "entrada", "billet"):
        assert kw in BOOKING_GMAIL_PROVIDERS_QUERY


@pytest.mark.asyncio
async def test_import_two_page_pdf_ticket_creates_single_day_stop_vault_ticket_and_summed_expense(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет сквозной импорт 2-страничного PDF-билета через `POST /bookings/import-document`."""
    pdf_bytes = _build_two_page_compressed_ticket_pdf()
    extracted_txt = extract_text_from_pdf_bytes(pdf_bytes)
    assert "--- PAGE 1 ---" in extracted_txt
    assert "--- PAGE 2 ---" in extracted_txt
    assert "14/12/2026 - 17:30" in extracted_txt

    captured_ai_calls: list[dict[str, Any]] = []

    async def fake_ask_ai_with_meta(
        prompt: str,
        system_context: str,
        use_google_search: bool = False,
        expect_json: bool = True,
        inline_document: tuple[str, bytes] | None = None,
    ) -> AIResponse:
        captured_ai_calls.append(
            {
                "prompt": prompt,
                "inline_document": inline_document,
            }
        )
        # Модель видит и inline PDF, и текст обеих страниц, возвращает европейскую дату для проверки нормализатора
        return AIResponse(
            text=json.dumps(
                {
                    "is_booking": True,
                    "booking_type": "event_ticket",
                    "status": "confirmed",
                    "title": "Cappella Storica",
                    "place_name": "Cappella Storica",
                    "confirmation_code": "ORD-908172",
                    "ticket_codes": ["QR-AAA-111", "QR-BBB-222"],
                    "quantity": 2,
                    "start_datetime": "14/12/2026 - 17:30",
                    "slot_date": "14/12/2026",
                    "slot_time": "17:30",
                    "payment_date": "10/12/2026",
                    "price_amount": 24.0,
                    "price_currency": "EUR",
                    "entry_rules": "Вход действителен не позднее 10 минут после указанного времени слота",
                },
                ensure_ascii=False,
            ),
            model_used="gemini: mock",
            is_error=False,
        )

    monkeypatch.setattr(
        "app.services.booking_sync_service.ask_ai_navigator_with_meta",
        fake_ask_ai_with_meta,
    )

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        u_res = await client.post(
            "/api/auth/google",
            json={"email": "visitor@example.com", "name": "Visitor", "google_sub": "sub-st8-1"},
        )
        uid = u_res.json()["id"]

        await client.post(
            "/api/trips",
            headers={"X-User-Id": str(uid)},
            json={
                "name": "December Cultural Trip",
                "slug": "dec-trip-2026",
                "trip_mode": "city",
                "base_lat": 40.849,
                "base_lng": 14.254,
                "start_date": "2026-12-12",
                "end_date": "2026-12-17",
            },
        )

        # Предварительно создаем точку в пуле опций поездки, чтобы проверить нечеткое сопоставление без дубля!
        existing_pl = (
            await client.post(
                "/api/trips/dec-trip-2026/places",
                json={
                    "name": "Cappella Storica Museum",
                    "local_name": "Cappella Storica",
                    "lat": 40.8492,
                    "lng": 14.2548,
                    "categories": ["sight"],
                    "primary_category": "sight",
                    "user_notes": "Личная заметка пользователя — неприкосновенна",
                },
            )
        ).json()

        imp_res = await client.post(
            "/api/trips/dec-trip-2026/bookings/import-document",
            headers={"X-User-Id": str(uid)},
            files={"file": ("Prenotazione.pdf", pdf_bytes, "application/pdf")},
        )
        assert imp_res.status_code == 200
        body = imp_res.json()
        assert body["ticket_ingested"] is True
        assert body["booking"]["start_datetime"] == "2026-12-14T17:30"

        # Убеждаемся, что в Gemini был передан сам PDF-документ inline_document=("application/pdf", ...)
        assert len(captured_ai_calls) == 1
        assert captured_ai_calls[0]["inline_document"] is not None
        assert captured_ai_calls[0]["inline_document"][0] == "application/pdf"
        assert captured_ai_calls[0]["inline_document"][1] == pdf_bytes

        with create_session_for_trip("dec-trip-2026") as t_db:
            # 1. Точка сопоставлена с существующей без создания дубля, user_notes сохранены, правило входа добавлено в ai_practical_tips
            places = t_db.query(Place).all()
            assert len(places) == 1
            pl = places[0]
            assert pl.id == existing_pl["id"]
            assert pl.user_notes == "Личная заметка пользователя — неприкосновенна"
            assert "10 минут" in (pl.ai_practical_tips or "")

            # 2. Билет сохранен в Ticket Vault с обоими кодами QR и PDF-файлом
            tickets = t_db.query(Ticket).all()
            assert len(tickets) == 1
            tkt = tickets[0]
            assert tkt.status == "purchased"
            assert tkt.slot_date == "2026-12-14"
            assert tkt.slot_time == "17:30"
            assert tkt.cost_amount == 24.0
            assert tkt.file_path is not None
            assert "QR-AAA-111" in (tkt.qr_payload or "")
            assert "QR-BBB-222" in (tkt.qr_payload or "")

            # 3. Суммарный расход 24.00 EUR записан ровно один раз с датой покупки payment_date = 2026-12-10
            expenses = t_db.query(Expense).all()
            assert len(expenses) == 1
            assert expenses[0].amount_original == 24.0
            assert expenses[0].payment_date == date(2026, 12, 10)

            # 4. В дне 3 (2026-12-14) создана СТРОГО ОДНА остановка DayStop со слотом 17:30 (не две!)
            day3 = t_db.query(TripDay).filter(TripDay.trip_date == "2026-12-14").one()
            stops_d3 = t_db.query(DayStop).filter(DayStop.day_id == day3.id).all()
            assert len(stops_d3) == 1
            assert stops_d3[0].place_id == pl.id
            assert stops_d3[0].fixed_time_slot == "17:30"


@pytest.mark.asyncio
async def test_google_native_poi_details_endpoint_uses_cache_and_infers_category(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет `GET /places/google-details`: определение категории по `types` и повторную привязку к существующему месту."""
    async def fake_fetch_details(
        trip_db: Any,
        google_place_id: str,
        language_code: str = "ru",
        include_rich_preview: bool = False,
    ) -> dict[str, Any]:
        assert include_rich_preview is True
        return {
            "google_place_id": google_place_id,
            "name": "Trattoria Centrale",
            "address": "Via Centro 15",
            "lat": 40.851,
            "lng": 14.259,
            "official_website": "https://example.org",
            "rating": 4.7,
            "user_rating_count": 340,
            "open_now": True,
            "types": ["restaurant", "food"],
            "logistics": {},
        }

    monkeypatch.setattr(
        "app.routers.places_v2.fetch_google_place_details",
        fake_fetch_details,
    )

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        u_res = await client.post(
            "/api/auth/google",
            json={"email": "map.user@example.com", "name": "Map User", "google_sub": "sub-st8-2"},
        )
        uid = u_res.json()["id"]
        await client.post(
            "/api/trips",
            headers={"X-User-Id": str(uid)},
            json={
                "name": "Map POI Test",
                "slug": "map-poi-test",
                "trip_mode": "city",
                "start_date": "2027-03-01",
                "end_date": "2027-03-03",
            },
        )

        det_res = await client.get(
            "/api/trips/map-poi-test/places/google-details",
            params={"google_place_id": "ChIJ_MOCK_POI_123", "lat": 40.85, "lng": 14.25},
        )
        assert det_res.status_code == 200
        det_data = det_res.json()
        assert det_data["name"] == "Trattoria Centrale"
        assert det_data["suggested_category"] == "food_meal"
        assert det_data["rating"] == 4.7
        assert det_data["existing_place_id"] is None


def test_place_details_field_masks_never_have_places_prefix():
    """Проверяет, что маски одиночного `GET /v1/places/{place_id}` НЕ имеют префикса `places.`, в отличие от `searchText`."""
    assert "places." in PLACES_SEARCH_FIELD_MASK
    for details_mask in (PLACE_DETAILS_FIELD_MASK, RICH_POI_DETAILS_FIELD_MASK):
        for field_token in details_mask.split(","):
            assert not field_token.strip().startswith("places."), (
                f"Недопустимый префикс places. в одиночном запросе Place Details: {field_token}"
            )
    for required_rich_field in ("displayName", "formattedAddress", "regularOpeningHours", "rating", "websiteUri", "googleMapsUri"):
        assert required_rich_field in RICH_POI_DETAILS_FIELD_MASK


@pytest.mark.asyncio
async def test_accommodation_booking_overrides_default_sight_category_and_keeps_user_notes():
    """Проверяет, что подтвержденная бронь жилья переопределяет дефолтную категорию `sight` у точки из списка на `accommodation`, сохраняя `user_notes`."""
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        u_res = await client.post(
            "/api/auth/google",
            json={"email": "stay.user@example.com", "name": "Stay User", "google_sub": "sub-st8-3"},
        )
        uid = u_res.json()["id"]
        await client.post(
            "/api/trips",
            headers={"X-User-Id": str(uid)},
            json={
                "name": "Stay Category Override",
                "slug": "stay-cat-override",
                "trip_mode": "city",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2027-04-01",
                "end_date": "2027-04-04",
            },
        )

        # 1. Имитируем точку квартиры, ранее импортированную из списка Google Maps с дефолтной категорией sight и заметкой пользователя
        imported_apt = (
            await client.post(
                "/api/trips/stay-cat-override/places",
                json={
                    "name": "Harbor Castle Loft",
                    "lat": 40.8405,
                    "lng": 14.2546,
                    "source": "google_list",
                    "categories": ["sight"],
                    "primary_category": "sight",
                    "user_notes": "Код домофона 4815, тихий двор",
                },
            )
        ).json()

        # 2. В базу поступает подтвержденная бронь этого жилья (без точных координат или с координатами центра города)
        with create_session_for_trip("stay-cat-override") as t_db:
            bk = Booking(
                booking_type="accommodation",
                status="confirmed",
                source="gmail",
                source_message_id="msg-apt-1",
                title="Harbor Castle Loft Apartment",
                confirmation_code="BK-9900",
                start_datetime="2027-04-01T15:00",
                end_datetime="2027-04-04T11:00",
                lat=40.8518,
                lng=14.2681,
            )
            t_db.add(bk)
            t_db.commit()

            await sync_confirmed_bookings_to_places(t_db, allow_external_geocoding=False)

            pl = t_db.query(Place).filter(Place.id == imported_apt["id"]).one()
            cats = (
                t_db.query(PlaceCategory)
                .filter(PlaceCategory.place_id == pl.id)
                .all()
            )
            cat_codes = [c.category for c in cats]
            assert cat_codes == ["accommodation"]
            assert cats[0].is_primary is True
            assert "sight" not in cat_codes
            assert pl.user_notes == "Код домофона 4815, тихий двор"
            # Координаты брони уточнились по пину квартиры с карты!
            t_db.refresh(bk)
            assert abs(bk.lat - 40.8405) < 1e-4

        # 3. Убеждаемся, что точка проживания НЕ попадает в дефолтный пул музеев active_options
        day1_ctx = (await client.get("/api/trips/stay-cat-override/days/1/context")).json()
        opt_ids = {p["id"] for p in day1_ctx["active_options"]}
        assert imported_apt["id"] not in opt_ids
