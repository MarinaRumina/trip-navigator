"""Интеграционные и модульные тесты Этапа 9:
1. IPv4-транспорт для серверных запросов Google (`local_address='0.0.0.0'`) и бесплатный резервный фоллбэк OpenStreetMap (`GET /places/osm-fallback`) с кэшем в SQLite при `HTTP 403` серверного ключа Google Places;
2. Парсинг файла `.docx` (`word/document.xml` с параграфами и таблицами) и экспорт текста из ссылки Google Docs (`/document/d/{ID}/export?format=txt`, включая ошибку `HTTP 422` при закрытом доступе);
3. Автораспределение расписания (`Preview -> Apply`) с кросс-языковым матчингом существующих мест поездки, строгим `0` вызовов `routes.googleapis.com` (`Draft Leg Mode`) и безусловным приоритетом купленного билета (точка остается в дне билета со слотом `fixed_time_slot`, а в дне из документа сохраняется информационная пометка в `schedule_warnings`).
"""

import io
import json
from pathlib import Path
from typing import Any
import zipfile
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.main import app
from app.models import GoogleApiCache, Place
from app.models_v2 import DayStop, Ticket, TripDay
from app.services import gemini_agent
from app.services.gemini_agent import AIResponse
from app.services.google_maps_service import _create_google_ipv4_client
from app.services.place_layers import sync_place_categories_in_db
from app.services.schedule_source_readers import (
    ScheduleSourceError,
    extract_google_doc_id,
    extract_text_from_docx_bytes,
    fetch_google_doc_plain_text,
)


@pytest.fixture(autouse=True)
def isolated_stage9_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` и очищает кэш SQLite-движков для каждого теста Этапа 9."""
    data_dir = tmp_path / "trips_stage9"
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("DATA_DIR", str(data_dir))
    monkeypatch.setenv("DISABLE_LEGACY_DEFAULT_TRIP", "1")
    monkeypatch.delenv("GOOGLE_MAPS_SERVER_API_KEY", raising=False)
    _ENGINE_CACHE.clear()
    yield data_dir
    for eng in list(_ENGINE_CACHE.values()):
        eng.dispose()
    _ENGINE_CACHE.clear()


def _build_minimal_docx_bytes(paragraphs: list[str], table_rows: list[list[str]] | None = None) -> bytes:
    """Формирует валидный `.docx` ZIP-архив с `word/document.xml` (параграфы + таблицы) без внешних библиотек."""
    w_ns = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
    body_xml: list[str] = []
    for p in paragraphs:
        body_xml.append(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>")

    if table_rows:
        tr_xml: list[str] = []
        for row in table_rows:
            tcs = "".join(
                f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>"
                for cell in row
            )
            tr_xml.append(f"<w:tr>{tcs}</w:tr>")
        body_xml.append(f"<w:tbl>{''.join(tr_xml)}</w:tbl>")

    doc_xml = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{w_ns}"><w:body>{"".join(body_xml)}</w:body></w:document>'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", doc_xml.encode("utf-8"))
    return buf.getvalue()


@pytest.mark.asyncio
async def test_ipv4_transport_and_osm_poi_fallback_with_sqlite_cache(monkeypatch: pytest.MonkeyPatch):
    """Проверяет привязку серверного клиента Google к IPv4 (`0.0.0.0`) и работу бесплатного OSM-фоллбэка с кэшированием в SQLite."""
    async with _create_google_ipv4_client(timeout=4.0) as g_client:
        pool = g_client._transport._pool  # type: ignore[attr-defined]
        assert getattr(pool, "_local_address", None) == "0.0.0.0"

    overpass_calls = 0

    class FakeOverpassResp:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return {
                "elements": [
                    {
                        "type": "node",
                        "id": 991122,
                        "lat": 48.20451,
                        "lon": 16.36882,
                        "tags": {
                            "name": "Cafe Central Historic",
                            "amenity": "cafe",
                            "addr:street": "Herrengasse",
                            "addr:housenumber": "14",
                            "opening_hours": "Mo-Sa 08:00-13:00,15:00-21:00; Su off",
                            "website": "https://cafecentral.example",
                        },
                    }
                ]
            }

    orig_post = httpx.AsyncClient.post

    async def fake_post(self, url: str, *args, **kwargs):
        nonlocal overpass_calls
        if "overpass-api.de" in str(url):
            overpass_calls += 1
            return FakeOverpassResp()
        return await orig_post(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_create = await client.post(
            "/api/trips",
            json={
                "name": "Osm Fallback Trip",
                "trip_mode": "city",
                "start_date": "2027-05-10",
                "end_date": "2027-05-12",
            },
        )
        assert r_create.status_code in (200, 201)
        slug = r_create.json()["slug"]

        # 1-й вызов идет в Overpass и сохраняет карточку с сиестой в SQLite-кэш
        r_osm1 = await client.get(
            f"/api/trips/{slug}/places/osm-fallback",
            params={
                "lat": 48.2045,
                "lng": 16.3688,
                "google_place_id": "ChIJ_LOCKED_403",
                "lang": "ru",
            },
        )
        assert r_osm1.status_code == 200
        body = r_osm1.json()
        assert body["name"] == "Cafe Central Historic"
        assert body["suggested_category"] == "food_snack"
        assert body["data_source"] == "openstreetmap"
        assert body["official_website"] == "https://cafecentral.example"
        assert len(body["logistics"]["weekly_hours"]["mon"]) == 2
        assert "sun" in body["logistics"]["closed_weekdays"]
        assert overpass_calls == 1

        # 2-й вызов по тем же координатам берется из SQLite-кэша без сетевых запросов
        r_osm2 = await client.get(
            f"/api/trips/{slug}/places/osm-fallback",
            params={"lat": 48.2045, "lng": 16.3688, "lang": "ru"},
        )
        assert r_osm2.status_code == 200
        assert overpass_calls == 1

    db = create_session_for_trip(slug)
    try:
        cached_rows = db.query(GoogleApiCache).filter(GoogleApiCache.api_name == "osm_poi").count()
        assert cached_rows == 1
    finally:
        db.close()


@pytest.mark.asyncio
async def test_docx_and_google_docs_url_extraction_and_closed_doc_422(monkeypatch: pytest.MonkeyPatch):
    """Проверяет чтение параграфов и таблиц из `.docx`, экспорт текста из ссылки Google Docs и честную ошибку при закрытом доступе."""
    docx_bytes = _build_minimal_docx_bytes(
        paragraphs=["Маршрутный план по дням", "День 1: Прибытие и старый квартал"],
        table_rows=[
            ["10:00", "Главный художественный музей", "Взять аудиогид"],
            ["14:30", "Панорамная терраса", "Лучший вид на закате"],
        ],
    )
    parsed_docx = extract_text_from_docx_bytes(docx_bytes)
    assert "День 1: Прибытие и старый квартал" in parsed_docx
    assert "10:00 | Главный художественный музей | Взять аудиогид" in parsed_docx
    assert "14:30 | Панорамная терраса | Лучший вид на закате" in parsed_docx

    doc_url = "https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUvWxYz123456/edit?usp=sharing"
    assert extract_google_doc_id(doc_url) == "1AbCdEfGhIjKlMnOpQrStUvWxYz123456"

    captured_urls: list[str] = []

    class FakePublicDocResp:
        status_code = 200
        url = httpx.URL("https://docs.google.com/document/d/1AbCdEfGhIjKlMnOpQrStUvWxYz123456/export?format=txt")
        headers = {"content-type": "text/plain; charset=utf-8"}
        text = "\ufeffДень 1\n- Старая крепость\nДень 2\n- Ботанический сад"

    class FakePrivateLoginResp:
        status_code = 200
        url = httpx.URL("https://accounts.google.com/v3/signin/identifier")
        headers = {"content-type": "text/html; charset=utf-8"}
        text = "<html><body>Sign in to Google Accounts</body></html>"

    mode_flag = {"private": False}
    orig_get = httpx.AsyncClient.get

    async def fake_get(self, url: str, *args, **kwargs):
        if "docs.google.com/document" in str(url):
            captured_urls.append(str(url))
            return FakePrivateLoginResp() if mode_flag["private"] else FakePublicDocResp()
        return await orig_get(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)

    txt = await fetch_google_doc_plain_text(doc_url)
    assert "День 1" in txt
    assert "Ботанический сад" in txt
    assert captured_urls[0].endswith("/export?format=txt")

    mode_flag["private"] = True
    with pytest.raises(ScheduleSourceError, match="Откройте доступ к документу по ссылке"):
        await fetch_google_doc_plain_text(doc_url)


@pytest.mark.asyncio
async def test_schedule_import_cross_language_matching_booking_priority_and_zero_routes_api(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет сквозной поток `Preview -> Apply`:
    - кросс-языковой матчинг русских названий в `.docx` с локальными пинами карты (`matched_place_id`);
    - `0` вызовов `routes.googleapis.com` (`Draft Leg Mode`);
    - приоритет купленного билета: в документе объект отнесен к Дню 1, но куплен билет на День 3 в `17:30` ->
      точка закрепляется за Днем 3 со слотом `17:30`, а в Дне 1 появляется информационная пометка `schedule_warnings`
      (с возможностью скрытия пометки через `DELETE /schedule-warnings/{id}`).
    """
    routes_api_calls = 0
    orig_post = httpx.AsyncClient.post
    orig_get = httpx.AsyncClient.get

    async def guard_post(self, url: str, *args, **kwargs):
        nonlocal routes_api_calls
        if "routes.googleapis.com" in str(url):
            routes_api_calls += 1
        return await orig_post(self, url, *args, **kwargs)

    async def guard_get(self, url: str, *args, **kwargs):
        if "nominatim" in str(url):
            class FakeNomResp:
                status_code = 200

                def json(self):
                    return [{"lat": "41.3891", "lon": "2.1722", "display_name": "Mercat Central"}]

            return FakeNomResp()
        return await orig_get(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", guard_post)
    monkeypatch.setattr(httpx.AsyncClient, "get", guard_get)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        r_trip = await client.post(
            "/api/trips",
            json={
                "name": "Schedule Priority Test",
                "trip_mode": "city",
                "base_city_name": "MetroCity",
                "base_lat": 41.3874,
                "base_lng": 2.1686,
                "start_date": "2027-09-10",
                "end_date": "2027-09-12",
            },
        )
        assert r_trip.status_code in (200, 201)
        slug = r_trip.json()["slug"]

    # Подготавливаем 2 существующих пина на местном языке + купленный билет на День 3 (2027-09-12 в 17:30)
    db = create_session_for_trip(slug)
    try:
        p_chapel = Place(
            slug="cappella-antica",
            google_place_id="ChIJ_CHAPEL_01",
            name="Cappella Antica",
            local_name="Cappella Antica",
            lat=41.3851,
            lng=2.1734,
            day_number=0,
            sort_order=1,
            layer_category="attraction",
            source="google_list",
        )
        p_castle = Place(
            slug="castell-maritim",
            google_place_id="ChIJ_CASTLE_02",
            name="Castell Maritim",
            local_name="Castell Maritim",
            lat=41.3812,
            lng=2.1815,
            day_number=0,
            sort_order=2,
            layer_category="attraction",
            source="google_list",
        )
        db.add_all([p_chapel, p_castle])
        db.flush()
        sync_place_categories_in_db(db, p_chapel.id, ["sight"], "sight")
        sync_place_categories_in_db(db, p_castle.id, ["sight"], "sight")

        purchased_ticket = Ticket(
            place_id=p_chapel.id,
            status="purchased",
            slot_date="2027-09-12",  # Это День 3!
            slot_time="17:30",
            cost_amount=24.0,
            cost_currency="EUR",
        )
        db.add(purchased_ticket)
        db.commit()
        chapel_id = p_chapel.id
        castle_id = p_castle.id
    finally:
        db.close()

    # Мокаем ответ Gemini: документ на русском языке ставит "Старинная капелла" в День 1 (конфликт с билетом Дня 3!),
    # "Морской замок" в День 1, а новую точку "Центральный гастрорынок" (нет в списке карты) в День 2 + опциональную смотровую.
    async def fake_llm_parse(prompt: str, system_context: str = "", **kwargs) -> AIResponse:
        assert "EXISTING_PLACES" in prompt
        assert "Cappella Antica" in prompt
        payload = {
            "items": [
                {
                    "day_number": 1,
                    "name": "Старинная капелла",
                    "local_name": "Cappella Antica",
                    "matched_place_id": chapel_id,
                    "requested_time": "11:00",
                    "is_optional": False,
                    "category": "sight",
                    "notes": "Обратить внимание на мраморную скульптуру",
                },
                {
                    "day_number": 1,
                    "name": "Морской замок",
                    "local_name": "Castell Maritim",
                    "matched_place_id": castle_id,
                    "requested_time": None,
                    "is_optional": False,
                    "category": "sight",
                    "notes": "Подняться на бастион",
                },
                {
                    "day_number": 2,
                    "name": "Центральный гастрорынок",
                    "local_name": "Mercat Central",
                    "matched_place_id": None,
                    "requested_time": "13:00",
                    "is_optional": False,
                    "category": "food_meal",
                    "notes": "Попробовать морепродукты у прилавка 4",
                },
                {
                    "day_number": 2,
                    "name": "Холм ветров (опционально)",
                    "local_name": "Mirador del Vent",
                    "matched_place_id": None,
                    "requested_time": None,
                    "is_optional": True,
                    "category": "viewpoint",
                    "notes": "Если останется время перед ужином",
                },
            ]
        }
        return AIResponse(text=json.dumps(payload, ensure_ascii=False), model_used="mock-gemini", is_error=False)

    monkeypatch.setattr("app.services.schedule_doc_importer.ask_ai_navigator_with_meta", fake_llm_parse)
    monkeypatch.setattr(gemini_agent, "ask_ai_navigator_with_meta", fake_llm_parse)

    docx_schedule = _build_minimal_docx_bytes(
        paragraphs=[
            "День 1: Старинная капелла (11:00), Морской замок",
            "День 2: Центральный гастрорынок (13:00), Холм ветров (опционально)",
        ]
    )

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Шаг 1: Preview
        r_prev = await client.post(
            f"/api/trips/{slug}/schedule-import/preview",
            files={
                "file": (
                    "plan.docx",
                    docx_schedule,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
        )
        assert r_prev.status_code == 200
        prev_data = r_prev.json()
        assert prev_data["matched_existing_count"] == 2
        assert prev_data["new_places_to_create_count"] == 2
        assert prev_data["optional_pool_count"] == 1
        assert prev_data["booking_overrides_count"] == 1

        ovr = prev_data["booking_overrides"][0]
        assert ovr["kind"] == "day_conflict"
        assert ovr["doc_day_number"] == 1
        assert ovr["locked_day_number"] == 3
        assert ovr["locked_slot_time"] == "17:30"
        assert "Днем 3" in ovr["message"]

        # Шаг 2: Apply в режиме Draft Leg Mode (0 вызовов Google Routes API!)
        r_apply = await client.post(
            f"/api/trips/{slug}/schedule-import/apply",
            json={
                "items": prev_data["items"],
                "apply_mode": "append",
                "active_day_number": 1,
            },
        )
        assert r_apply.status_code == 200
        apply_data = r_apply.json()
        assert routes_api_calls == 0
        assert apply_data["matched_places_count"] == 2
        assert apply_data["created_places_count"] == 2
        assert apply_data["booking_overrides_applied"] == 1

        # Проверяем День 1: в нем ТОЛЬКО Морской замок (Капелла НЕ перенесена в День 1!), но есть пометка о переносе по билету
        r_ctx1 = await client.get(f"/api/trips/{slug}/days/1/context")
        assert r_ctx1.status_code == 200
        ctx1 = r_ctx1.json()
        day1_place_ids = [s["place_id"] for s in ctx1["stops"]]
        assert castle_id in day1_place_ids
        assert chapel_id not in day1_place_ids
        assert len(ctx1["day"]["schedule_warnings"]) == 1
        warn_obj = ctx1["day"]["schedule_warnings"][0]
        assert "Cappella Antica" in warn_obj["message"]
        assert "17:30" in warn_obj["message"]

        # Проверяем День 3: Капелла стоит в Дне 3 со строгим fixed_time_slot == "17:30"!
        r_ctx3 = await client.get(f"/api/trips/{slug}/days/3/context")
        assert r_ctx3.status_code == 200
        ctx3 = r_ctx3.json()
        chapel_stops_d3 = [s for s in ctx3["stops"] if s["place_id"] == chapel_id]
        assert len(chapel_stops_d3) == 1
        assert chapel_stops_d3[0]["fixed_time_slot"] == "17:30"

        # Проверяем сохранение авторских заметок из документа в user_notes и оставление опциональной точки в пуле опций
        db = create_session_for_trip(slug)
        try:
            chapel_db = db.query(Place).filter(Place.id == chapel_id).first()
            assert chapel_db is not None
            assert "мраморную скульптуру" in (chapel_db.user_notes or "")

            opt_place = db.query(Place).filter(Place.name.ilike("%Холм ветров%")).first()
            assert opt_place is not None
            opt_in_stops = db.query(DayStop).filter(DayStop.place_id == opt_place.id).count()
            assert opt_in_stops == 0
        finally:
            db.close()

        # Проверяем скрытие информационной пометки в Дне 1
        r_dismiss = await client.delete(
            f"/api/trips/{slug}/days/1/schedule-warnings/{warn_obj['id']}"
        )
        assert r_dismiss.status_code == 200
        assert r_dismiss.json()["day"]["schedule_warnings"] == []
        assert routes_api_calls == 0
