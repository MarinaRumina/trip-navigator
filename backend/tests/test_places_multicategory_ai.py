"""Тесты мультикатегорий мест, экономичного Google Places API (FieldMask + Quota Guard) и ИИ-обогащения."""

import json
from pathlib import Path
from typing import Any
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE
from app.main import app
from app.services import gemini_agent
from app.services.google_maps_service import (
    PLACE_DETAILS_FIELD_MASK,
    PLACES_SEARCH_FIELD_MASK,
    parse_google_opening_hours,
)


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` и отключает реальные ключи Google API по умолчанию."""
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    monkeypatch.delenv("GOOGLE_MAPS_SERVER_API_KEY", raising=False)
    yield tmp_path / "trips"
    _ENGINE_CACHE.clear()


def test_economical_field_mask_excludes_expensive_skus_and_parses_siesta():
    """Проверяет, что `X-Goog-FieldMask` не содержит дорогих полей (`reviews`, `editorialSummary`, `atmosphere`), а парсер извлекает сиесту."""
    forbidden_expensive_fields = (
        "reviews",
        "editorialSummary",
        "generativeSummary",
        "atmosphere",
        "curbsidePickup",
        "currentOpeningHours",
    )
    for mask in (PLACES_SEARCH_FIELD_MASK, PLACE_DETAILS_FIELD_MASK):
        for forbidden in forbidden_expensive_fields:
            assert forbidden not in mask

    # Парсинг двойного интервала сиесты в понедельник (day=1: 09:00-13:30 и 16:00-20:00)
    raw_hours = {
        "periods": [
            {"open": {"day": 1, "hour": 9, "minute": 0}, "close": {"day": 1, "hour": 13, "minute": 30}},
            {"open": {"day": 1, "hour": 16, "minute": 0}, "close": {"day": 1, "hour": 20, "minute": 0}},
        ]
    }
    logistics = parse_google_opening_hours(raw_hours)
    assert len(logistics.weekly_hours["mon"]) == 2
    assert logistics.weekly_hours["mon"][0].open_time == "09:00"
    assert logistics.weekly_hours["mon"][0].close_time == "13:30"
    assert logistics.weekly_hours["mon"][1].open_time == "16:00"
    assert logistics.weekly_hours["mon"][1].close_time == "20:00"
    assert "tue" in logistics.closed_weekdays


@pytest.mark.asyncio
async def test_google_places_search_fieldmask_cache_and_quota_guard(monkeypatch: pytest.MonkeyPatch):
    """Проверяет передачу строгого `X-Goog-FieldMask`, 30-дневный кэш и блокировку HTTP 429 в `google-search`."""
    monkeypatch.setenv("GOOGLE_MAPS_SERVER_API_KEY", "test-server-key-no-network")
    monkeypatch.setenv("GOOGLE_PLACES_DAILY_LIMIT", "1")

    captured_headers: list[dict[str, str]] = []

    class FakeResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict[str, Any]:
            return {
                "places": [
                    {
                        "id": "ChIJ_Caffe_Gambrinus",
                        "displayName": {"text": "Gran Caffè Gambrinus"},
                        "formattedAddress": "Via Chiaia 1, 80132 Napoli NA",
                        "location": {"latitude": 40.8369, "longitude": 14.2487},
                        "websiteUri": "https://grancaffegambrinus.com",
                        "types": ["cafe", "tourist_attraction"],
                        "regularOpeningHours": {
                            "periods": [
                                {"open": {"day": 1, "hour": 7, "minute": 0}, "close": {"day": 1, "hour": 23, "minute": 0}}
                            ]
                        },
                    }
                ]
            }

    original_post = httpx.AsyncClient.post

    async def fake_httpx_post(self, url: str, headers: dict[str, str] | None = None, json: Any = None, **kwargs):
        if "places.googleapis.com" in str(url):
            captured_headers.append(dict(headers or {}))
            return FakeResponse()
        return await original_post(self, url, headers=headers, json=json, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_httpx_post)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/trips",
            json={
                "name": "Неаполь Квоты",
                "slug": "naples-quota",
                "start_date": "2027-06-01",
                "end_date": "2027-06-03",
            },
        )

        # 1-й запрос идет в мокнутый Places API (1/1 лимит) и передает точный X-Goog-FieldMask
        r1 = await client.get("/api/trips/naples-quota/places/google-search", params={"q": "Gambrinus"})
        assert r1.status_code == 200
        assert r1.json()["count"] == 1
        assert r1.json()["results"][0]["google_place_id"] == "ChIJ_Caffe_Gambrinus"
        assert len(captured_headers) == 1
        assert captured_headers[0]["X-Goog-FieldMask"] == PLACES_SEARCH_FIELD_MASK

        # Повторный идентичный запрос берется из google_api_cache без сетевого вызова и без ошибки 429
        r1_cached = await client.get("/api/trips/naples-quota/places/google-search", params={"q": "Gambrinus"})
        assert r1_cached.status_code == 200
        assert len(captured_headers) == 1

        # 2-й новый запрос превышает лимит GOOGLE_PLACES_DAILY_LIMIT=1 -> Quota Guard возвращает HTTP 429!
        r2_blocked = await client.get("/api/trips/naples-quota/places/google-search", params={"q": "Museo Cappella Sansevero"})
        assert r2_blocked.status_code == 429
        assert len(captured_headers) == 1


@pytest.mark.asyncio
async def test_multicategories_user_notes_isolation_locked_fields_and_force_enrich(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет мультикатегории, неприкосновенность `user_notes` и `locked_fields`, матрицу автообогащения и `ForceEnrich` на станции транспорта / `via`."""
    ai_calls: list[str] = []

    async def fake_nominatim(lat: float, lng: float) -> str:
        return "Napoli, Piazza Montesanto"

    async def fake_website_snippet(url: str | None, max_chars: int = 6000) -> str:
        if url and "sansevero" in url:
            return "Museo Cappella Sansevero: open 09:00-19:00, closed Tuesday, last admission 30 min before closing. Ticket 10 EUR."
        if url and "anm.it" in url:
            return "Funicolare di Montesanto: first train 07:00, last train 22:00, frequency every 10 min."
        return ""

    async def fake_ai_meta(prompt: str, system_context: str, **kwargs) -> gemini_agent.AIResponse:
        ai_calls.append(prompt)
        if "Funicolare" in prompt or "Фуникулер" in prompt:
            payload = {
                "logistics": {
                    "weekly_hours": {"mon": [{"open_time": "07:00", "close_time": "22:00"}]},
                    "closed_weekdays": [],
                    "last_entry_offset_min": 5,
                    "seasonal_or_gated": True,
                    "access_restrictions": [
                        "Первый рейс 07:00, последний рейс 22:00 (интервал 10 мин)",
                        "Ночное закрытие станции после 22:00",
                    ],
                    "adult_ticket_price": "1.30 €",
                },
                "ai_practical_tips": "- Валидируйте билет TIC перед турникетом\n- Садитесь в первый вагон для панорамного вида",
                "ai_story": "Исторический фуникулер Монтесанто соединяет старый центр с холмом Вомеро с 1891 года.",
            }
        else:
            payload = {
                "logistics": {
                    "weekly_hours": {
                        "mon": [
                            {"open_time": "09:00", "close_time": "13:30"},
                            {"open_time": "15:30", "close_time": "19:00"},
                        ]
                    },
                    "closed_weekdays": ["tue"],
                    "last_entry_offset_min": 20,  # Попытается перезаписать заблокированные пользователем 45 мин!
                    "adult_ticket_price": "12 €",
                    "reservation_required": True,
                },
                "ai_practical_tips": "- Покупайте слот онлайн заранее\n- Фотосъемка внутри запрещена",
                "ai_story": "Капелла Сан-Северо знаменита мраморной скульптурой «Христос под плащаницей».",
            }
        return gemini_agent.AIResponse(
            text=json.dumps(payload, ensure_ascii=False),
            model_used="gemini: mock-2.5-flash",
            is_error=False,
        )

    monkeypatch.setattr("app.services.logistics_agent.fetch_nominatim_verified_address", fake_nominatim)
    monkeypatch.setattr("app.services.logistics_agent.fetch_official_website_snippet", fake_website_snippet)
    monkeypatch.setattr("app.services.logistics_agent.ask_ai_navigator_with_meta", fake_ai_meta)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await client.post(
            "/api/trips",
            json={
                "name": "Неаполь Городской",
                "slug": "naples-city",
                "trip_mode": "city",
                "start_date": "2027-04-10",
                "end_date": "2027-04-12",
            },
        )

        # 1. Создание чистой транзитной via-точки (categories=[]) и станции транспорта НЕ запускает тяжелый ИИ автоматически!
        via_resp = await client.post(
            "/api/trips/naples-city/places",
            json={
                "name": "Проход через переулок Spaccanapoli",
                "lat": 40.8490,
                "lng": 14.2560,
                "categories": [],
            },
        )
        assert via_resp.status_code == 200
        assert via_resp.json()["categories"] == []
        assert via_resp.json()["layer_category"] == "waypoint"

        funicular_resp = await client.post(
            "/api/trips/naples-city/places",
            json={
                "name": "Фуникулер Монтесанто (Funicolare di Montesanto)",
                "lat": 40.8472,
                "lng": 14.2458,
                "categories": ["transport"],
                "official_website": "https://www.anm.it/funicolare",
                "user_notes": "Личная заметка: купить суточный проездной у киоска",
            },
        )
        assert funicular_resp.status_code == 200
        funicular_id = funicular_resp.json()["id"]
        assert len(ai_calls) == 0  # Авто-ИИ не тратился на via и transport!

        # 2. Создание мультикатегорийной точки ["food_snack", "sight"] (primary="food_snack") с auto_enrich=False для теста ручной блокировки
        chapel_resp = await client.post(
            "/api/trips/naples-city/places",
            json={
                "name": "Капелла Сан-Северо и историческое кафе",
                "lat": 40.8493,
                "lng": 14.2549,
                "categories": ["food_snack", "sight"],
                "primary_category": "food_snack",
                "official_website": "https://www.museosansevero.it",
                "user_notes": "Секретная семейная заметка — НЕ ТРОГАТЬ ИИ!",
                "auto_enrich": False,
            },
        )
        assert chapel_resp.status_code == 200
        chapel_data = chapel_resp.json()
        chapel_id = chapel_data["id"]
        # Совместимость со старым layer_category для roadtrip
        assert chapel_data["layer_category"] == "snack"
        assert chapel_data["categories"] == [
            {"category": "food_snack", "is_primary": True},
            {"category": "sight", "is_primary": False},
        ]

        # 3. Пользователь вручную правит last_entry_offset_min = 45 -> ключ автоматически блокируется в locked_fields
        patch_resp = await client.patch(
            f"/api/trips/naples-city/places/{chapel_id}",
            json={"logistics": {"last_entry_offset_min": 45}},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["logistics"]["last_entry_offset_min"] == 45
        assert "last_entry_offset_min" in patch_resp.json()["locked_fields"]
        assert patch_resp.json()["verification_source"] == "user_manual"

        # 4. Принудительное ИИ-обогащение Капеллы: сайт читается, но user_notes и last_entry_offset_min=45 остаются нетронутыми!
        enrich_chapel = await client.post(
            f"/api/trips/naples-city/places/{chapel_id}/enrich",
            json={
                "enrich_logistics": True,
                "enrich_practical_tips": True,
                "enrich_story": True,
            },
        )
        assert enrich_chapel.status_code == 200
        enriched = enrich_chapel.json()
        assert enriched["user_notes"] == "Секретная семейная заметка — НЕ ТРОГАТЬ ИИ!"
        assert enriched["logistics"]["last_entry_offset_min"] == 45  # Защищено locked_fields!
        assert enriched["logistics"]["adult_ticket_price"] == "12 €"  # Незаблокированное поле обновилось от ИИ
        assert enriched["logistics"]["closed_weekdays"] == ["tue"]
        assert len(enriched["logistics"]["weekly_hours"]["mon"]) == 2  # Сиеста сохранена
        assert enriched["verification_source"] == "official_site_ai"
        assert "Покупайте слот онлайн" in (enriched["ai_practical_tips"] or "")
        assert "Христос под плащаницей" in (enriched["ai_story"] or "")

        # 5. Принудительный вызов ForceEnrich на станции транспорта (фуникулере) и транзитной via-точке!
        enrich_funicular = await client.post(
            f"/api/trips/naples-city/places/{funicular_id}/enrich",
            json={
                "enrich_logistics": True,
                "enrich_practical_tips": True,
                "enrich_story": True,
            },
        )
        assert enrich_funicular.status_code == 200
        f_body = enrich_funicular.json()
        assert f_body["user_notes"] == "Личная заметка: купить суточный проездной у киоска"
        assert any("последний рейс 22:00" in r for r in f_body["logistics"]["access_restrictions"])
        assert "1891" in (f_body["ai_story"] or "")

        # Превращение транзитной via-точки в полноценное место с загрузкой инфо (promote_via_to_place=True)
        via_id = via_resp.json()["id"]
        enrich_via = await client.post(
            f"/api/trips/naples-city/places/{via_id}/enrich",
            json={
                "enrich_logistics": True,
                "enrich_practical_tips": True,
                "enrich_story": True,
                "promote_via_to_place": True,
            },
        )
        assert enrich_via.status_code == 200
        assert enrich_via.json()["categories"] == [{"category": "sight", "is_primary": True}]
        assert enrich_via.json()["ai_story"] is not None
