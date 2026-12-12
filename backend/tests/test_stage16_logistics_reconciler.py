"""Тесты Этапа 16: универсальный Trip Logistics & Change Reconciler (Милан -> Флоренция), статус `cancelled`, каноническая склейка и сверка."""

import json
from pathlib import Path
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.main import app
from app.models import Booking, DayStop, Place, Ticket
from app.services.booking_dedup_and_places import find_canonical_place_match
from app.services.logistics_reconciler import reconcile_trip_integrity


@pytest.fixture(autouse=True)
def isolated_stage16_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` и отключает внешние вызовы."""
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
async def test_canonical_place_matching_suffixes_and_reconcile_integrity():
    """Проверяет:
    1) канонический матчинг `Galleria dell'Accademia` с вариантами `Accademia Gallery - Standard Tour`
       и `Ingresso Galleria dell'Accademia` в радиусе `< 350 м` без создания дублей;
    2) `reconcile_trip_integrity` склеивает уже существующие дубли мест и убирает дублирующие слоты.
    """
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "Florence Canonical Test",
                "trip_mode": "city",
                "base_city_name": "Firenze",
                "base_lat": 43.7696,
                "base_lng": 11.2558,
                "start_date": "2027-05-01",
                "end_date": "2027-05-03",
            },
        )
        slug = trip_resp.json()["slug"]

        canon = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={
                    "name": "Galleria dell'Accademia",
                    "lat": 43.7769,
                    "lng": 11.2587,
                    "categories": ["sight"],
                    "auto_enrich": False,
                },
            )
        ).json()

        with create_session_for_trip(slug) as db:
            m1 = find_canonical_place_match(
                db=db,
                name="Accademia Gallery - Standard Tour",
                lat=43.7775,
                lng=11.2590,
            )
            assert m1 is not None and m1.id == canon["id"]

            m2 = find_canonical_place_match(
                db=db,
                name="Ingresso Museo Galleria dell'Accademia",
                lat=43.7760,
                lng=11.2582,
            )
            assert m2 is not None and m2.id == canon["id"]

            # Искусственно создаем дубль места от ticket_sync и два слота в один день
            dup_pl = Place(
                slug="accademia-dup",
                name="Accademia Gallery - Standard Tour",
                lat=43.7772,
                lng=11.2589,
                day_number=0,
                sort_order=99,
                layer_category="attraction",
                is_optional=True,
                is_active_in_route=False,
                status="planned",
                visit_status="unvisited",
                source="ticket_sync",
            )
            db.add(dup_pl)
            db.flush()
            tk = Ticket(
                place_id=dup_pl.id,
                status="purchased",
                slot_date="2027-05-02",
                slot_time="17:00",
                cost_amount=16.0,
                cost_currency="EUR",
            )
            db.add(tk)
            db.commit()

        await client.post(
            f"/api/trips/{slug}/days/2/stops",
            json={"place_id": canon["id"], "fixed_time_slot": "10:00"},
        )
        await client.post(
            f"/api/trips/{slug}/days/2/stops",
            json={"place_id": canon["id"], "fixed_time_slot": "17:00"},
        )

        # Запускаем идемпотентную сверку целостности
        rec = reconcile_trip_integrity(slug, create_backup=True)
        assert rec["merged_duplicate_places"] == 1
        assert rec["removed_duplicate_stops"] == 1

        d2 = (await client.get(f"/api/trips/{slug}/days/2/context")).json()
        acc_stops = [s for s in d2["stops"] if "Accademia" in s["title"]]
        assert len(acc_stops) == 1
        assert acc_stops[0]["fixed_time_slot"] == "17:00"


@pytest.mark.asyncio
async def test_pre_arrival_sync_intercity_gap_milan_to_florence_and_slot_feasibility():
    """Проверяет универсальный синтетический сценарий:
    - старый рейс Дня 1 (2027-05-01) отменен (`status='cancelled'`), новый рейс прилетает в Милан (MXP)
      в День 2 (2027-05-02 13:00), отель и вечерний билет в 17:00 находятся во Флоренции (> 200 км);
    - `GET /logistics/reconciliation` выявляет пропущенный День 1, межгородской разрыв Milano -> Firenze
      и риск опоздания к слоту 17:00 с заездом в отель;
    - `POST /sync-pre-arrival`, `POST /intercity-transfer` и `POST /skip-checkin` корректно перестраивают план.
    """
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        trip_resp = await client.post(
            "/api/trips",
            json={
                "name": "Milan To Florence Transit",
                "trip_mode": "city",
                "base_city_name": "Firenze",
                "base_lat": 43.7696,
                "base_lng": 11.2558,
                "start_date": "2027-05-01",
                "end_date": "2027-05-03",
            },
        )
        slug = trip_resp.json()["slug"]

        # Старый отмененный рейс в День 1 (не должен создавать якорей!)
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "flight",
                "status": "cancelled",
                "title": "OLD AZ 101",
                "start_datetime": "2027-05-01T09:00",
            },
        )
        # Новый активный рейс прилетает в Милан MXP в День 2 в 13:00
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "flight",
                "status": "confirmed",
                "title": "LH 254",
                "origin_city": "Frankfurt",
                "origin_code": "FRA",
                "destination_city": "Milano",
                "destination_code": "MXP",
                "address": "Milan Malpensa Airport (MXP)",
                "lat": 45.6301,
                "lng": 8.7255,
                "start_datetime": "2027-05-02T11:00",
                "end_datetime": "2027-05-02T13:00",
            },
        )
        # Отель во Флоренции (02..03 мая)
        await client.post(
            f"/api/trips/{slug}/bookings",
            json={
                "booking_type": "accommodation",
                "status": "confirmed",
                "title": "Firenze Duomo Stay",
                "lat": 43.7731,
                "lng": 11.2560,
                "start_datetime": "2027-05-02T15:00",
                "end_datetime": "2027-05-03T10:00",
            },
        )

        # Прогулка в пропущенном Дне 1 + вечерний слот 17:00 во Флоренции в Дне 2
        p_d1 = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "Ponte Vecchio", "lat": 43.7679, "lng": 11.2531, "categories": ["sight"], "auto_enrich": False},
            )
        ).json()
        p_d2_slot = (
            await client.post(
                f"/api/trips/{slug}/places",
                json={"name": "Uffizi Gallery", "lat": 43.7677, "lng": 11.2553, "categories": ["sight"], "auto_enrich": False},
            )
        ).json()
        await client.post(f"/api/trips/{slug}/days/1/stops", json={"place_id": p_d1["id"]})
        await client.post(
            f"/api/trips/{slug}/days/2/stops",
            json={"place_id": p_d2_slot["id"], "fixed_time_slot": "17:00"},
        )

        recon = (await client.get(f"/api/trips/{slug}/logistics/reconciliation")).json()
        assert recon["pre_arrival"]["has_issues"] is True
        assert recon["pre_arrival"]["actual_arrival_date"] == "2027-05-02"
        assert len(recon["pre_arrival"]["skipped_days"]) == 1
        assert len(recon["intercity_gaps"]) == 1
        assert recon["intercity_gaps"][0]["distance_km"] > 200
        assert len(recon["slot_feasibility"]) == 1
        assert recon["slot_feasibility"][0]["place_name"] == "Uffizi Gallery"

        # 1. Синхронизируем пропущенный День 1 с новым временем прилета
        sync_res = (
            await client.post(
                f"/api/trips/{slug}/logistics/sync-pre-arrival",
                json={"cancel_impossible_bookings": True},
            )
        ).json()
        assert sync_res["updated_days"] == 1
        assert sync_res["returned_stops"] == 1

        # Ponte Vecchio не удалена из places
        all_pl = (await client.get(f"/api/trips/{slug}/places")).json()
        assert any(p["name"] == "Ponte Vecchio" for p in all_pl)

        # 2. Добавляем скоростной поезд Милан -> Флоренция
        tr_res = (
            await client.post(
                f"/api/trips/{slug}/logistics/intercity-transfer",
                json={
                    "day_number": 2,
                    "transfer_kind": "high_speed_train",
                    "departure_time": "13:50",
                    "status": "draft",
                },
            )
        ).json()
        assert "Скоростной поезд" in tr_res["booking"]["title"]
        assert tr_res["reconciliation"]["intercity_gaps"] == []

        # 3. Пропускаем заезд в отель перед слотом
        skip_res = (
            await client.post(f"/api/trips/{slug}/logistics/days/2/skip-checkin")
        ).json()
        assert skip_res["status"] == "ok"
        d2_ctx = (await client.get(f"/api/trips/{slug}/days/2/context")).json()
        assert all(s["stop_role"] != "checkin_hotel" for s in d2_ctx["stops"])
