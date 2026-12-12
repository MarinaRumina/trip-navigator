"""Тесты Этапа 15: интерактивное разрешение совпадений броней, сдвиг дат без потери точек, транзитный прилет >50 км и WebP-скриншоты."""

import json
from pathlib import Path
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.main import app
from app.models import Booking, DayStop, Place, Ticket
from app.services.gemini_agent import AIResponse


@pytest.fixture(autouse=True)
def isolated_stage15_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` и отключает внешние запросы."""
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
async def test_interactive_conflict_resolution_replace_and_keep_both(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет возврат `resolution_required=True` при переносе времени билета (10:00 -> 17:00)
    с тем же `confirmation_code`, сценарий «Заменить старую запись новой» и сценарий «Оставить все».
    """
    async def fake_ai_ticket(
        prompt: str,
        system_context: str,
        use_google_search: bool = True,
        expect_json: bool = False,
        inline_document: tuple[str, bytes] | None = None,
    ) -> AIResponse:
        _ = (system_context, use_google_search, expect_json, inline_document)
        slot_t = "17:00" if "17:00" in prompt else ("19:00" if "19:00" in prompt else "10:00")
        return AIResponse(
            text=json.dumps(
                {
                    "is_booking": True,
                    "booking_type": "event_ticket",
                    "status": "confirmed",
                    "title": "Museo Cappella Sansevero",
                    "place_name": "Museo Cappella Sansevero",
                    "confirmation_code": "SAN-100",
                    "start_datetime": f"2026-12-13T{slot_t}",
                    "slot_date": "2026-12-13",
                    "slot_time": slot_t,
                    "price_amount": 24.0,
                    "price_currency": "EUR",
                    "lat": 40.8492,
                    "lng": 14.2548,
                },
                ensure_ascii=False,
            ),
            model_used="gemini: gemini-2.5-flash",
            is_error=False,
        )

    monkeypatch.setattr("app.services.booking_sync_service.ask_ai_navigator_with_meta", fake_ai_ticket)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "Resolve Import Conflicts",
                "trip_mode": "city",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2026-12-12",
                "end_date": "2026-12-15",
            },
        )
        slug = trip_resp.json()["slug"]

        # 1. Первый билет на 10:00
        r1 = await client.post(
            f"/api/trips/{slug}/bookings/import-document",
            data={"raw_text": "Sansevero Ticket SAN-100 2026-12-13 10:00", "source": "manual"},
        )
        assert r1.status_code == 200
        assert r1.json()["resolution_required"] is False
        old_id = r1.json()["booking"]["id"]

        # 2. Обновленный ваучер с тем же кодом SAN-100 на 17:00 -> интерактивный конфликт!
        r2 = await client.post(
            f"/api/trips/{slug}/bookings/import-document",
            data={"raw_text": "Updated Sansevero Ticket SAN-100 2026-12-13 17:00", "source": "manual"},
        )
        assert r2.status_code == 200
        r2_data = r2.json()
        assert r2_data["resolution_required"] is True
        assert len(r2_data["existing_candidates"]) == 1
        assert r2_data["existing_candidates"][0]["id"] == old_id
        assert any("17:00" in d for d in r2_data["changed_fields_summary"])

        # 3. Пользователь выбирает «Заменить старую запись новой»
        res_replace = await client.post(
            f"/api/trips/{slug}/bookings/resolve-import",
            json={
                "keep_existing_ids": [],
                "remove_existing_ids": [old_id],
                "include_new": True,
                "proposed_booking": r2_data["proposed_booking"],
            },
        )
        assert res_replace.status_code == 200
        items_after_replace = res_replace.json()["items"]
        assert len(items_after_replace) == 1
        new_id = items_after_replace[0]["id"]
        assert items_after_replace[0]["start_datetime"] == "2026-12-13T17:00"

        with create_session_for_trip(slug) as db:
            tk = db.query(Ticket).one()
            assert tk.slot_time == "17:00"
            stops = db.query(DayStop).filter(DayStop.place_id == tk.place_id).all()
            assert len(stops) == 1
            assert stops[0].fixed_time_slot == "17:00"

        # 4. Еще один билет на 19:00 -> пользователь выбирает «Оставить все»
        r3 = await client.post(
            f"/api/trips/{slug}/bookings/import-document",
            data={"raw_text": "Evening Sansevero Ticket SAN-100 2026-12-13 19:00", "source": "manual"},
        )
        assert r3.json()["resolution_required"] is True
        res_keep_all = await client.post(
            f"/api/trips/{slug}/bookings/resolve-import",
            json={
                "keep_existing_ids": [new_id],
                "remove_existing_ids": [],
                "include_new": True,
                "proposed_booking": r3.json()["proposed_booking"],
            },
        )
        assert res_keep_all.status_code == 200
        assert len(res_keep_all.json()["items"]) == 2
        with create_session_for_trip(slug) as db:
            stops = db.query(DayStop).filter(DayStop.fixed_time_slot.isnot(None)).all()
            assert sorted(s.fixed_time_slot for s in stops) == ["17:00", "19:00"]


@pytest.mark.asyncio
async def test_shift_trip_dates_renumbers_days_and_returns_cancelled_places_to_pool():
    """Проверяет `PATCH /api/trips/{slug}/dates`:
    - сдвиг старта с 12.12 на 13.12 сохраняет точки/слоты 13.12 на новой позиции Д1;
    - точки отмененного 12.12 остаются в `places` (пуле опций);
    - устаревший рейс 12.12 попадает в `outdated_bookings`.
    """
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "Shift Dates Test",
                "trip_mode": "city",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2026-12-12",
                "end_date": "2026-12-15",
            },
        )
        slug = trip_resp.json()["slug"]

        cafe_d1 = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "First Day Cafe", "lat": 40.84, "lng": 14.25, "categories": ["food_snack"], "auto_enrich": False},
            )
        ).json()
        museum_d2 = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "Museum Day 2", "lat": 40.85, "lng": 14.26, "categories": ["sight"], "auto_enrich": False},
            )
        ).json()

        await client.post(f"/api/trips/{slug}/days/1/stops", json={"place_id": cafe_d1["id"]})
        await client.post(
            f"/api/trips/{slug}/days/2/stops",
            json={"place_id": museum_d2["id"], "fixed_time_slot": "11:00"},
        )
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "flight",
                "status": "confirmed",
                "title": "OLD-FLIGHT 12.12",
                "start_datetime": "2026-12-12T10:00",
            },
        )

        shift_resp = await client.patch(
            f"/api/trips/{slug}/dates",
            json={"new_start_date": "2026-12-13", "new_end_date": "2026-12-16"},
        )
        assert shift_resp.status_code == 200
        s_data = shift_resp.json()
        assert s_data["start_date"] == "2026-12-13"
        assert s_data["end_date"] == "2026-12-16"
        assert s_data["cancelled_dates"] == ["2026-12-12"]
        assert s_data["returned_to_pool_count"] == 1
        assert s_data["returned_place_names"] == ["First Day Cafe"]
        assert len(s_data["outdated_bookings"]) == 1
        assert s_data["outdated_bookings"][0]["title"] == "OLD-FLIGHT 12.12"

        # Проверяем, что 2026-12-13 стал Д1 и сохранил Museum Day 2 со слотом 11:00
        d1_ctx = (await client.get(f"/api/trips/{slug}/days/1/context")).json()
        assert d1_ctx["day"]["trip_date"] == "2026-12-13"
        assert any(
            st["title"] == "Museum Day 2" and st["fixed_time_slot"] == "11:00"
            for st in d1_ctx["stops"]
        )
        # First Day Cafe осталась в places и в слое пула опций (не удалена!)
        all_places_resp = (await client.get(f"/api/trips/{slug}/places")).json()
        assert any(pl["name"] == "First Day Cafe" for pl in all_places_resp)
        assert any(
            pl["name"] == "First Day Cafe"
            for pl in d1_ctx["category_layers"].get("food_snack", [])
        )


@pytest.mark.asyncio
async def test_transit_arrival_other_city_over_50km_and_manual_train_chain():
    """Проверяет прилет в аэропорт другого города (>50 км от отеля, FCO -> Неаполь):
    1) название аэропорта прилета берется из destination_city/code (не подменяется базовым городом);
    2) при > 50 км в режиме transit оценка переезда реалистичная (>= 120 мин с буфером);
    3) добавление планируемого переезда `train` (`draft`) строит полную транзитную цепочку старта дня.
    """
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "Transit Arrival Test",
                "trip_mode": "city",
                "base_city_name": "Napoli",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2026-12-12",
                "end_date": "2026-12-14",
            },
        )
        slug = trip_resp.json()["slug"]

        # Прилет в Рим FCO (lat 41.8003, lng 12.2389 — ~195 км от Неаполя!)
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "flight",
                "status": "confirmed",
                "title": "LY 385",
                "origin_city": "Tel Aviv",
                "origin_code": "TLV",
                "destination_city": "Roma",
                "destination_code": "FCO",
                "address": "Aeroporto di Roma Fiumicino (FCO)",
                "lat": 41.8003,
                "lng": 12.2389,
                "start_datetime": "2026-12-12T10:30",
                "end_datetime": "2026-12-12T13:15",
            },
        )
        # Отель в Неаполе
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Napoli Central Hotel",
                "lat": 40.8400,
                "lng": 14.2490,
                "start_datetime": "2026-12-12T16:00",
                "end_datetime": "2026-12-14T10:00",
            },
        )
        # Добавляем вечернюю прогулочную точку
        p_walk = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "Via Toledo Walk", "lat": 40.8415, "lng": 14.2495, "categories": ["sight"], "auto_enrich": False},
            )
        ).json()
        await client.post(f"/api/trips/{slug}/days/1/stops", json={"place_id": p_walk["id"]})

        ctx1 = (await client.get(f"/api/trips/{slug}/days/1/context")).json()
        assert "Fiumicino" in ctx1["stops"][0]["title"] or "FCO" in ctx1["stops"][0]["title"]
        assert ctx1["legs"][0]["transport_mode"] == "transit"
        assert ctx1["legs"][0]["duration_min"] >= 120

        # Добавляем планируемый переезд (draft train Roma Termini -> Napoli Centrale)
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "train",
                "status": "draft",
                "title": "Frecciarossa Roma -> Napoli",
                "origin_city": "Roma Termini",
                "destination_city": "Napoli Centrale",
                "lat": 41.9009,
                "lng": 12.5020,
                "dropoff_lat": 40.8527,
                "dropoff_lng": 14.2725,
                "start_datetime": "2026-12-12T14:30",
                "end_datetime": "2026-12-12T15:40",
            },
        )

        ctx2 = (await client.get(f"/api/trips/{slug}/days/1/context")).json()
        titles = [s["title"] for s in ctx2["stops"]]
        assert len(titles) >= 6
        assert "Roma Termini" in titles[1]
        assert "Napoli Centrale" in titles[2]
        assert ctx2["stops"][3]["stop_role"] == "checkin_hotel"
        assert titles[4] == "Via Toledo Walk"
        assert ctx2["stops"][-1]["stop_role"] == "anchor_end"


@pytest.mark.asyncio
async def test_webp_screenshot_import_with_empty_text(monkeypatch: pytest.MonkeyPatch):
    """Проверяет импорт сжатого на клиенте `image/webp` скриншота рейса при полностью пустом `raw_text`."""
    seen_mimes: list[str] = []

    async def fake_ai_webp(
        prompt: str,
        system_context: str,
        use_google_search: bool = True,
        expect_json: bool = False,
        inline_document: tuple[str, bytes] | None = None,
    ) -> AIResponse:
        _ = (prompt, system_context, use_google_search, expect_json)
        if inline_document:
            seen_mimes.append(inline_document[0])
        return AIResponse(
            text=json.dumps(
                {
                    "is_booking": True,
                    "booking_type": "flight",
                    "status": "confirmed",
                    "title": "W6 1234",
                    "origin_city": "Tel Aviv",
                    "origin_code": "TLV",
                    "destination_city": "Roma",
                    "destination_code": "FCO",
                    "start_datetime": "2026-12-12T08:15",
                    "end_datetime": "2026-12-12T11:00",
                },
                ensure_ascii=False,
            ),
            model_used="gemini: gemini-2.5-flash",
            is_error=False,
        )

    monkeypatch.setattr("app.services.booking_sync_service.ask_ai_navigator_with_meta", fake_ai_webp)

    webp_bytes = b"RIFF\x24\x00\x00\x00WEBPVP8 \x18\x00\x00\x00\x30\x01\x00\x9d\x01\x2a\x01\x00\x01\x00\x02\x00"
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "WebP Flight Import",
                "trip_mode": "city",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2026-12-12",
                "end_date": "2026-12-14",
            },
        )
        slug = trip_resp.json()["slug"]

        resp = await client.post(
            f"/api/trips/{slug}/bookings/import-document",
            files={"file": ("flight_snap.webp", webp_bytes, "image/webp")},
            data={"source": "manual"},
        )
        assert resp.status_code == 200
        assert resp.json()["booking"]["title"] == "W6 1234"
        assert resp.json()["booking"]["destination_code"] == "FCO"
        assert seen_mimes == ["image/webp"]


@pytest.mark.asyncio
async def test_reimport_schedule_after_date_shift_replaces_old_plan_preserves_bookings_and_matches_by_date(
    monkeypatch: pytest.MonkeyPatch,
):
    """Проверяет повторный импорт расписания после сдвига дат (`12.12..15.12` -> `13.12..15.12`):
    - в режиме `rebuild` старые точки и заголовки Расписания А полностью заменяются на Расписание Б;
    - дни с явными датами (`13.12`, `14.12`) маппятся на актуальные `TripDay` по календарной дате;
    - подтвержденные брони (отель и билет на 17:00) сохраняются на своих местах.
    """
    async def fake_ai_sched(
        prompt: str,
        system_context: str,
        use_google_search: bool = True,
        expect_json: bool = False,
        inline_document: tuple[str, bytes] | None = None,
    ) -> AIResponse:
        _ = (system_context, use_google_search, expect_json, inline_document)
        section_part = prompt.split("ТЕКСТ СЕКЦИИ ДНЯ")[-1]
        if "Old Place A" in section_part:
            items = [
                {"day_number": 1, "name": "Old Place A", "lat": 40.841, "lng": 14.251, "category": "sight", "notes": "Старая заметка А"}
            ]
        elif "Old Place B" in section_part:
            items = [
                {"day_number": 2, "name": "Old Place B", "lat": 40.842, "lng": 14.252, "category": "sight", "notes": "Старая заметка B"}
            ]
        elif "San Martino" in section_part:
            items = [
                {"day_number": 1, "name": "San Martino Viewpoint", "lat": 40.843, "lng": 14.253, "category": "sight", "notes": "Новое описание C"}
            ]
        else:
            items = [
                {"day_number": 2, "name": "Museo Archeologico", "lat": 40.853, "lng": 14.263, "category": "sight", "notes": "Новое описание D"}
            ]
        return AIResponse(
            text=json.dumps({"items": items}, ensure_ascii=False),
            model_used="gemini: gemini-2.5-flash",
            is_error=False,
        )

    monkeypatch.setattr("app.services.schedule_doc_importer.ask_ai_navigator_with_meta", fake_ai_sched)

    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "Reimport Schedule Test",
                "trip_mode": "city",
                "base_lat": 40.8518,
                "base_lng": 14.2681,
                "start_date": "2026-12-12",
                "end_date": "2026-12-15",
            },
        )
        slug = trip_resp.json()["slug"]

        # Отель 12..15 и купленный билет в музей на 14.12 в 17:00
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Napoli Stay",
                "lat": 40.840,
                "lng": 14.249,
                "start_datetime": "2026-12-12T15:00",
                "end_datetime": "2026-12-15T10:00",
            },
        )
        pl_sansevero = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "Cappella Sansevero", "lat": 40.8492, "lng": 14.2548, "categories": ["sight"], "auto_enrich": False},
            )
        ).json()
        await client.post(
            f"/api/trips/{slug}/tickets",
            json={
                "place_id": pl_sansevero["id"],
                "status": "purchased",
                "slot_date": "2026-12-14",
                "slot_time": "17:00",
            },
        )
        await client.post(
            f"/api/trips/{slug}/days/3/stops",
            json={"place_id": pl_sansevero["id"], "fixed_time_slot": "17:00"},
        )

        # 1. Импорт Расписания А
        sched_a = "День 1 (12.12): Старая тема А\n- Old Place A (40.841, 14.251)\nДень 2 (13.12): Старая тема B\n- Old Place B (40.842, 14.252)"
        prev_a = (await client.post(f"/api/trips/{slug}/schedule-import/preview", data={"raw_text": sched_a})).json()
        await client.post(
            f"/api/trips/{slug}/schedule-import/apply",
            json={
                "items": prev_a["items"],
                "apply_mode": "rebuild",
                "day_titles": prev_a["day_titles"],
            },
        )

        # 2. Сдвиг дат поездки 12.12..15.12 -> 13.12..15.12
        await client.patch(
            f"/api/trips/{slug}/dates",
            json={"new_start_date": "2026-12-13", "new_end_date": "2026-12-15"},
        )

        # 3. Импорт Расписания Б с явными датами 13.12 и 14.12
        sched_b = "13.12 — Новая тема дня 1\n- San Martino Viewpoint (40.843, 14.253)\n14.12 — День музея\n- Museo Archeologico (40.853, 14.263)"
        prev_b = (await client.post(f"/api/trips/{slug}/schedule-import/preview", data={"raw_text": sched_b})).json()
        apply_b = await client.post(
            f"/api/trips/{slug}/schedule-import/apply",
            json={
                "items": prev_b["items"],
                "apply_mode": "rebuild",
                "day_titles": prev_b["day_titles"],
            },
        )
        assert apply_b.status_code == 200

        # Проверяем Д1 (2026-12-13): старые точки/заголовки исчезли, записалось Расписание Б + сохранен отель
        d1_ctx = (await client.get(f"/api/trips/{slug}/days/1/context")).json()
        assert d1_ctx["day"]["trip_date"] == "2026-12-13"
        assert "Новая тема дня 1" in (d1_ctx["day"]["title"] or "")
        d1_titles = [s["title"] for s in d1_ctx["stops"]]
        assert "Old Place A" not in d1_titles
        assert "Old Place B" not in d1_titles
        assert "San Martino Viewpoint" in d1_titles
        assert d1_ctx["stops"][0]["stop_role"] == "anchor_start"

        # Проверяем Д2 (2026-12-14): записалась Museo Archeologico И сохранился купленный билет на 17:00
        d2_ctx = (await client.get(f"/api/trips/{slug}/days/2/context")).json()
        assert d2_ctx["day"]["trip_date"] == "2026-12-14"
        d2_titles = [s["title"] for s in d2_ctx["stops"]]
        assert "Museo Archeologico" in d2_titles
        assert any(
            s["title"] == "Cappella Sansevero" and s["fixed_time_slot"] == "17:00"
            for s in d2_ctx["stops"]
        )
