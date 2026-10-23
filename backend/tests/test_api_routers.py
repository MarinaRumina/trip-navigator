"""Интеграционные тесты для всех FastAPI-роутеров (`trips`, `places`, `routing`, `geo`, `expenses`, `ai`)."""

from pathlib import Path
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE
from app.main import app
from app.routers.expenses import convert_to_base_currency
from app.services import gemini_agent

TEST_KML = b"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2">
  <Document>
    <Folder>
      <name>\xd0\x94\xd0\xb5\xd0\xbd\xd1\x8c 1 - \xd0\xa2\xd0\xb0\xd1\x82\xd1\x80\xd1\x8b</name>
      <Placemark>
        <name>Tatranska Lomnica</name>
        <description>Mountain resort</description>
        <Point><coordinates>20.2797,49.1653,0</coordinates></Point>
      </Placemark>
    </Folder>
  </Document>
</kml>
"""


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует файловое хранилище поездок во временную директорию для каждого теста."""
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    yield
    _ENGINE_CACHE.clear()


def test_convert_to_base_currency_math_and_edge_cases():
    """Проверяет точность мультивалютной конвертации (EUR, USD, ILS) и защиту от деления на ноль."""
    rates = {"EUR": 1.0, "USD": 1.08, "ILS": 4.0}
    assert convert_to_base_currency(50.0, "EUR", rates, "EUR") == (50.0, 1.0)
    assert convert_to_base_currency(400.0, "ILS", rates, "EUR") == (100.0, 4.0)
    assert convert_to_base_currency(108.0, "USD", rates, "EUR") == (100.0, 1.08)

    # Защита от нулевого курса (fallback к DEFAULT_FX_RATES)
    assert convert_to_base_currency(400.0, "ILS", {"ILS": 0}, "EUR") == (100.0, 4.0)

    with pytest.raises(ValueError):
        convert_to_base_currency(0, "EUR", rates, "EUR")


@pytest.mark.asyncio
async def test_trips_and_kml_import_and_stats_export():
    """Проверяет создание поездки, загрузку KML-карты, обновление context.md и экспорт отчета."""
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.get("/api/trips")
        assert resp.status_code == 200
        assert any(t["slug"] == "slovakia-2026" for t in resp.json())

        create_resp = await client.post(
            "/api/trips",
            json={
                "name": "Австрия 2027",
                "slug": "austria-2027",
                "base_currency": "EUR",
                "start_date": "2027-05-01",
                "end_date": "2027-05-07",
            },
        )
        assert create_resp.status_code == 200
        assert create_resp.json()["slug"] == "austria-2027"

        kml_resp = await client.post(
            "/api/trips/slovakia-2026/import-kml",
            files={"file": ("map.kml", TEST_KML, "application/vnd.google-earth.kml+xml")},
            data={"updated_by": "Марина"},
        )
        assert kml_resp.status_code == 200
        assert kml_resp.json()["created"] == 1

        stats_resp = await client.get("/api/trips/slovakia-2026/stats-export")
        assert stats_resp.status_code == 200
        assert "markdown_report" in stats_resp.json()


@pytest.mark.asyncio
async def test_places_guide_routing_and_hotels(monkeypatch: pytest.MonkeyPatch):
    """Проверяет CRUD точек, гео-привязку Nominatim в промпте гида, защиту .md от ошибок ИИ (HTTP 502), маршрут OSRM и отели."""
    captured_prompts: list[str] = []

    async def fake_nominatim(lat: float, lng: float) -> str:
        return "Город/нас. пункт: Братислава | Улица: Ivanská cesta 18085/83"

    async def fake_ai_meta(prompt: str, system_context: str, **kwargs) -> gemini_agent.AIResponse:
        captured_prompts.append(prompt)
        return gemini_agent.AIResponse(
            text="Легенда о замке от Gemini",
            model_used="groq: qwen/qwen3.8-27b | Причина пропуска Gemini: HTTP 401 (ACCESS_TOKEN_TYPE_UNSUPPORTED)",
            is_error=False,
        )

    monkeypatch.setattr(
        "app.services.place_context.fetch_nominatim_verified_address",
        fake_nominatim,
    )
    monkeypatch.setattr("app.routers.places.ask_ai_navigator_with_meta", fake_ai_meta)
    monkeypatch.setattr("app.routers.ai.ask_ai_navigator_with_meta", fake_ai_meta)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        p_resp = await client.post(
            "/api/trips/slovakia-2026/places",
            json={
                "name": "Замок Девин",
                "lat": 48.1739,
                "lng": 16.9791,
                "day_number": 1,
                "layer_category": "main",
                "is_unplanned": True,
                "generate_ai_guide": True,
                "created_by": "Дима",
            },
        )
        assert p_resp.status_code == 200
        # create_place больше не блокирует ответ ожиданием ИИ, а запускает генерацию в BackgroundTasks
        assert any("ФАКТИЧЕСКИЙ АДРЕС ПО КООРДИНАТАМ (OpenStreetMap): Город/нас. пункт: Братислава" in pr for pr in captured_prompts)
        assert any("ЗАПРЕЩЕНО упоминать имена участников" in pr for pr in captured_prompts)
        place_id = p_resp.json()["id"]

        # Проверяем явный вызов generate-guide, возвращающий model_used
        gen_resp = await client.post(
            f"/api/trips/slovakia-2026/places/{place_id}/generate-guide",
            json={"mode": "generate", "user_name": "Марина"},
        )
        assert gen_resp.status_code == 200
        assert "ACCESS_TOKEN_TYPE_UNSUPPORTED" in gen_resp.json()["model_used"]

        # Проверяем дописывание заметки из чата ИИ в places/{slug}.md (append=True)
        append_resp = await client.put(
            f"/api/trips/slovakia-2026/places/{place_id}/guide",
            json={
                "markdown_content": "Совет из чата: парковка у южных ворот бесплатная.",
                "updated_by": "Марина",
                "append": True,
            },
        )
        assert append_resp.status_code == 200
        assert "Из беседы с ИИ-Штурманом" in append_resp.json()["markdown_content"]
        assert "Легенда о замке от Gemini" in append_resp.json()["markdown_content"]

        guide_resp = await client.get(
            f"/api/trips/slovakia-2026/places/{place_id}/guide"
        )
        assert "Легенда о замке от Gemini" in guide_resp.json()["markdown_content"]

        # Проверяем, что при ошибке ИИ возвращается HTTP 502, а .md файл НЕ портится текстом ошибки
        async def failing_ai_meta(prompt: str, system_context: str, **kwargs) -> gemini_agent.AIResponse:
            return gemini_agent.AIResponse(
                text="Не удалось получить ответ от ИИ-штурмана. Ошибка сети",
                model_used=None,
                is_error=True,
            )

        monkeypatch.setattr("app.routers.ai.ask_ai_navigator_with_meta", failing_ai_meta)
        err_gen = await client.post(
            f"/api/trips/slovakia-2026/places/{place_id}/generate-guide",
            json={"mode": "generate", "user_name": "Марина"},
        )
        assert err_gen.status_code == 502
        guide_after_err = await client.get(
            f"/api/trips/slovakia-2026/places/{place_id}/guide"
        )
        assert "Легенда о замке от Gemini" in guide_after_err.json()["markdown_content"]
        assert "Не удалось получить ответ" not in guide_after_err.json()["markdown_content"]

        # Перенос точки на День 3
        patch_resp = await client.patch(
            f"/api/trips/slovakia-2026/places/{place_id}",
            json={"postponed_to_day": 3, "updated_by": "Марина"},
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["day_number"] == 3
        assert patch_resp.json()["postponed_from_day"] == 1

        # Расчет маршрута Дня 3
        route_resp = await client.post(
            "/api/trips/slovakia-2026/calculate-route",
            json={"day_number": 3, "start_time": "09:00"},
        )
        assert route_resp.status_code == 200
        assert len(route_resp.json()["stops"]) == 1

        # Поиск отелей на вечер
        hotel_resp = await client.get(
            "/api/trips/slovakia-2026/hotel-links?day_number=3&adults=4"
        )
        assert hotel_resp.status_code == 200
        assert "booking.com" in hotel_resp.json()["booking_url"]

        # Проверяем умную гео-вставку (между двумя точками), Drag-and-Drop reorder и удаление точки
        p_a = await client.post(
            "/api/trips/slovakia-2026/places",
            json={
                "name": "Братислава Старт",
                "lat": 48.1486,
                "lng": 17.1077,
                "day_number": 2,
                "sort_order": 1,
                "is_active_in_route": True,
            },
        )
        p_b = await client.post(
            "/api/trips/slovakia-2026/places",
            json={
                "name": "Тренчин Финиш",
                "lat": 48.8945,
                "lng": 18.0450,
                "day_number": 2,
                "sort_order": 2,
                "is_active_in_route": True,
            },
        )
        # Пьештяни между Братиславой и Тренчином (без указания sort_order!)
        p_mid = await client.post(
            "/api/trips/slovakia-2026/places",
            json={
                "name": "Пьештяни Набережная",
                "lat": 48.5918,
                "lng": 17.8272,
                "day_number": 2,
                "is_active_in_route": True,
            },
        )
        assert p_mid.status_code == 200
        assert p_mid.json()["sort_order"] == 2

        # Запрос кандидатов гео-вставки по всем дням
        sugg_resp = await client.post(
            "/api/trips/slovakia-2026/suggest-insertions",
            json={"lat": 48.5918, "lng": 17.8272, "top_k": 3},
        )
        assert sugg_resp.status_code == 200
        assert len(sugg_resp.json()["candidates"]) >= 1

        # Drag-and-Drop изменение порядка точек Дня 2
        id_a = p_a.json()["id"]
        id_mid = p_mid.json()["id"]
        id_b = p_b.json()["id"]
        reorder_resp = await client.put(
            "/api/trips/slovakia-2026/days/2/reorder",
            json={"place_ids": [id_b, id_mid, id_a], "updated_by": "Марина"},
        )
        assert reorder_resp.status_code == 200
        reordered_ids = [item["id"] for item in reorder_resp.json()]
        assert reordered_ids == [id_b, id_mid, id_a]

        # Удаление точки из маршрута
        del_place_resp = await client.delete(
            f"/api/trips/slovakia-2026/places/{id_mid}"
        )
        assert del_place_resp.status_code == 200
        assert del_place_resp.json()["status"] == "deleted"

        # Обратное геокодирование координат клика на карте
        rev_resp = await client.get(
            "/api/trips/slovakia-2026/reverse-geocode?lat=48.5918&lng=17.8272"
        )
        assert rev_resp.status_code == 200
        assert "name" in rev_resp.json()
        assert "suggested_layer_category" in rev_resp.json()

        # Динамические слои точек (PlaceLayer): получение предзаполненных и создание своего слоя
        layers_resp = await client.get("/api/trips/slovakia-2026/layers")
        assert layers_resp.status_code == 200
        layer_slugs = [l["slug"] for l in layers_resp.json()]
        for expected_slug in ("attraction", "viewpoint", "parking", "waypoint", "snack", "meal", "hotel", "entertainment", "logistics"):
            assert expected_slug in layer_slugs

        new_layer_resp = await client.post(
            "/api/trips/slovakia-2026/layers",
            json={
                "title_ru": "Винные погреба",
                "icon_name": "wine",
                "color_hex": "#9333ea",
                "default_duration_min": 50,
                "default_transport_mode": "driving",
            },
        )
        assert new_layer_resp.status_code == 200
        assert new_layer_resp.json()["title_ru"] == "Винные погреба"
        assert new_layer_resp.json()["is_system"] is False

        # Группировка участков маршрута (RouteSegmentGroup) с поддержкой общих граничных точек [A, B, C] и [C, D]
        p_c = await client.post(
            "/api/trips/slovakia-2026/places",
            json={
                "name": "Бецков Стыковочная",
                "lat": 48.7911,
                "lng": 17.8981,
                "day_number": 2,
                "sort_order": 3,
                "is_active_in_route": True,
            },
        )
        p_d = await client.post(
            "/api/trips/slovakia-2026/places",
            json={
                "name": "Бойнице Финал",
                "lat": 48.7799,
                "lng": 18.5775,
                "day_number": 2,
                "sort_order": 4,
                "is_active_in_route": True,
            },
        )
        id_c = p_c.json()["id"]
        id_d = p_d.json()["id"]

        grp1_resp = await client.post(
            "/api/trips/slovakia-2026/route-groups",
            json={
                "day_number": 2,
                "title": "Участок 1 (до Бецкова)",
                "color": "#3b82f6",
                "place_ids": [id_b, id_a, id_c],
            },
        )
        assert grp1_resp.status_code == 200
        grp1_id = grp1_resp.json()["id"]
        assert id_c in grp1_resp.json()["place_ids"]

        # Вторая группа включает ту же граничную точку id_c!
        grp2_resp = await client.post(
            "/api/trips/slovakia-2026/route-groups",
            json={
                "day_number": 2,
                "title": "Участок 2 (от Бецкова до Бойнице)",
                "color": "#10b981",
                "place_ids": [id_c],
            },
        )
        assert grp2_resp.status_code == 200
        grp2_id = grp2_resp.json()["id"]

        # Добавляем id_d во вторую группу через PATCH (add_place_id)
        patch_grp2 = await client.patch(
            f"/api/trips/slovakia-2026/route-groups/{grp2_id}",
            json={"add_place_id": id_d, "is_collapsed": True},
        )
        assert patch_grp2.status_code == 200
        assert patch_grp2.json()["place_ids"] == [id_c, id_d]
        assert patch_grp2.json()["is_collapsed"] is True

        # Проверяем, что точка id_c одновременно числится в обеих группах
        list_grps = await client.get("/api/trips/slovakia-2026/route-groups?day_number=2")
        assert list_grps.status_code == 200
        assert len(list_grps.json()) == 2
        assert id_c in list_grps.json()[0]["place_ids"]
        assert id_c in list_grps.json()[1]["place_ids"]

        # Удаление точки из конкретной группы (remove_place_id) и разгруппировка
        rem_from_grp1 = await client.patch(
            f"/api/trips/slovakia-2026/route-groups/{grp1_id}",
            json={"remove_place_id": id_a},
        )
        assert id_a not in rem_from_grp1.json()["place_ids"]

        del_grp = await client.delete(
            f"/api/trips/slovakia-2026/route-groups/{grp1_id}"
        )
        assert del_grp.status_code == 200
        assert del_grp.json()["status"] == "deleted"

        # Проверяем insert_after_place_id (строгую вставку после точки A) и автоматическое включение промежуточных точек в участок
        p_after_a = await client.post(
            "/api/trips/slovakia-2026/places",
            json={
                "name": "Трасса строго после Братиславы",
                "lat": 48.3666,
                "lng": 17.5944,
                "day_number": 2,
                "insert_after_place_id": id_a,
                "layer_category": "waypoint",
                "is_active_in_route": True,
            },
        )
        assert p_after_a.status_code == 200
        id_after_a = p_after_a.json()["id"]

        # Вызываем POST /days/2/unloop для распутывания петель
        unloop_resp = await client.post(
            "/api/trips/slovakia-2026/days/2/unloop",
            json={"updated_by": "Марина"},
        )
        assert unloop_resp.status_code == 200
        assert len(unloop_resp.json()) >= 4

        # Создаем участок только по крайним точкам [id_b, id_d] -> промежуточные точки обязаны войти автоматически без пропусков!
        cont_grp_resp = await client.post(
            "/api/trips/slovakia-2026/route-groups",
            json={
                "day_number": 2,
                "title": "Участок: #1 Тренчин → #5 Бойнице",
                "color": "#f59e0b",
                "place_ids": [id_b, id_d],
            },
        )
        assert cont_grp_resp.status_code == 200
        cont_ids = cont_grp_resp.json()["place_ids"]
        assert id_after_a in cont_ids
        assert id_c in cont_ids
        assert id_a in cont_ids
        assert len(cont_ids) == 5




@pytest.mark.asyncio
async def test_expenses_parking_gps_and_ai_chat(monkeypatch: pytest.MonkeyPatch):
    """Проверяет мультивалютные расходы, парковку «Пешком к машине», GPS-трекинг и ИИ-чат."""

    async def fake_ai_meta(prompt: str, system_context: str, **kwargs) -> gemini_agent.AIResponse:
        return gemini_agent.AIResponse(
            text="Рекомендую заехать в колыбу рядом!",
            model_used="groq: qwen/qwen3.8-27b",
            is_error=False,
        )

    monkeypatch.setattr("app.routers.ai.ask_ai_navigator_with_meta", fake_ai_meta)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Добавление расхода в шекелях (ILS) с кастомной категорией
        exp_resp = await client.post(
            "/api/trips/slovakia-2026/expenses",
            json={
                "day_number": 1,
                "title": "Обед в колыбе",
                "category": "Дегустация сыра",
                "amount_original": 200.0,
                "currency_original": "ILS",
                "created_by": "Светлана",
            },
        )
        assert exp_resp.status_code == 200
        assert exp_resp.json()["amount_base"] == 50.0  # 200 ILS / 4.0 = 50 EUR

        cats_resp = await client.get("/api/trips/slovakia-2026/expense-categories")
        assert "Дегустация сыра" in cats_resp.json()

        # Сохранение парковки
        park_resp = await client.post(
            "/api/trips/slovakia-2026/parking",
            json={
                "lat": 48.7790,
                "lng": 18.5770,
                "note": "У входа в парк, сектор B",
                "user_name": "Дима",
            },
        )
        assert park_resp.status_code == 200
        assert park_resp.json()["layer_category"] == "parking"

        # Отправка сообщения в ИИ-чат
        chat_resp = await client.post(
            "/api/trips/slovakia-2026/chat",
            json={
                "user_name": "Вика",
                "message": "Где вкусно поесть рядом?",
                "current_lat": 48.7790,
                "current_lng": 18.5770,
                "active_day": 1,
            },
        )
        assert chat_resp.status_code == 200
        assert "колыбу" in chat_resp.json()["reply"]
        assert chat_resp.json()["model_used"] == "groq: qwen/qwen3.8-27b"
        msg_id = chat_resp.json()["message"]["id"]

        # Поиск по архиву чата через параметр q
        hist_resp = await client.get("/api/trips/slovakia-2026/chat?q=колыбу")
        assert hist_resp.status_code == 200
        assert len(hist_resp.json()) == 1
        assert hist_resp.json()[0]["model_used"] == "groq: qwen/qwen3.8-27b"

        # Удаление одного сообщения и очистка чата
        del_one = await client.delete(f"/api/trips/slovakia-2026/chat/{msg_id}")
        assert del_one.status_code == 200
        assert del_one.json()["status"] == "deleted"

        clear_resp = await client.delete("/api/trips/slovakia-2026/chat")
        assert clear_resp.status_code == 200
        assert clear_resp.json()["status"] == "cleared"


@pytest.mark.asyncio
async def test_google_auth_and_single_active_trip_star():
    """Проверяет авторизацию через Google (`POST /api/auth/google`), получение профиля (`GET /api/auth/me`)
    и сохранение единственной активной поездки со звездочкой (`PATCH /api/auth/me/active-trip`).
    """
    import base64
    import json

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # До входа GET /api/auth/me возвращает 401
        unauth_resp = await client.get("/api/auth/me")
        assert unauth_resp.status_code == 401

        # 1. Вход через JWT ID Token от Google Identity Services
        fake_jwt_payload = base64.urlsafe_b64encode(
            json.dumps(
                {
                    "sub": "google-sub-777",
                    "email": "marina@gmail.com",
                    "name": "Марина",
                    "picture": "https://example.com/avatar.png",
                }
            ).encode("utf-8")
        ).decode("utf-8").rstrip("=")
        fake_id_token = f"eyJhbGciOiJSUzI1NiJ9.{fake_jwt_payload}.signature"

        login_resp = await client.post(
            "/api/auth/google",
            json={
                "id_token": fake_id_token,
                "preferred_lang": "ru",
                "preferred_theme": "dark",
            },
        )
        assert login_resp.status_code == 200
        user_data = login_resp.json()
        assert user_data["google_sub"] == "google-sub-777"
        assert user_data["email"] == "marina@gmail.com"
        assert user_data["name"] == "Марина"
        assert user_data["picture_url"] == "https://example.com/avatar.png"
        assert user_data["active_trip_slug"] == "slovakia-2026"
        assert user_data["preferred_theme"] == "dark"

        # 2. Проверка GET /api/auth/me
        me_resp = await client.get("/api/auth/me")
        assert me_resp.status_code == 200
        assert me_resp.json()["email"] == "marina@gmail.com"
        assert me_resp.json()["active_trip_slug"] == "slovakia-2026"

        # 3. Переключение единственной активной поездки (звездочки) через PATCH /api/auth/me/active-trip
        patch_resp = await client.patch(
            "/api/auth/me/active-trip",
            json={
                "active_trip_slug": "austria-2027",
                "preferred_lang": "he",
            },
        )
        assert patch_resp.status_code == 200
        assert patch_resp.json()["active_trip_slug"] == "austria-2027"
        assert patch_resp.json()["preferred_lang"] == "he"

        # Повторное переключение заменяет предыдущую активную поездку (только 1 активная!)
        patch_resp2 = await client.patch(
            "/api/auth/me/active-trip",
            json={"active_trip_slug": "tatras-spring-2027"},
        )
        assert patch_resp2.status_code == 200
        assert patch_resp2.json()["active_trip_slug"] == "tatras-spring-2027"

        # Проверяем, что GET /api/auth/me хранит именно последнюю выбранную поездку
        me_after = await client.get("/api/auth/me")
        assert me_after.status_code == 200
        assert me_after.json()["active_trip_slug"] == "tatras-spring-2027"
