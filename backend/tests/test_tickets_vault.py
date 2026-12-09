"""Тесты хранилища билетов (`Ticket Vault`), загрузки/офлайн-раздачи PDF/QR, связки с `expenses` и `fixed_time_slot`."""

from pathlib import Path
import httpx
from httpx import ASGITransport
import pytest

from app.database import _ENGINE_CACHE, create_session_for_trip
from app.main import app
from app.models import DayStop, TripDay


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Изолирует `DATA_DIR` во временной директории pytest."""
    _ENGINE_CACHE.clear()
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "trips"))
    yield tmp_path / "trips"
    _ENGINE_CACHE.clear()


@pytest.mark.asyncio
async def test_ticket_vault_expense_sync_fixed_time_slot_and_offline_file():
    """Проверяет CRUD билета, авто-создание/обновление `Expense` с `payment_date`, синхронизацию `day_stops.fixed_time_slot` и PWA-кэш файла."""
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        u_resp = await client.post(
            "/api/auth/google",
            json={"email": "marina@example.com", "name": "Марина"},
        )
        uid = u_resp.json()["id"]

        await client.post(
            "/api/trips",
            headers={"X-User-Id": str(uid)},
            json={
                "name": "Неаполь Билеты 2027",
                "slug": "naples-tickets",
                "start_date": "2027-04-10",
                "end_date": "2027-04-12",
            },
        )

        # Создаем музей и добавляем его в day_stops Дня 2 (2027-04-11) без фиксированного времени
        pl_resp = await client.post(
            "/api/trips/naples-tickets/places",
            json={
                "name": "Геркуланум (Parco Archeologico di Ercolano)",
                "lat": 40.8058,
                "lng": 14.3481,
                "categories": ["sight"],
                "auto_enrich": False,
            },
        )
        place_id = pl_resp.json()["id"]

        with create_session_for_trip("naples-tickets") as db:
            day2 = db.query(TripDay).filter(TripDay.trip_date == "2027-04-11").one()
            stop = DayStop(
                day_id=day2.id,
                place_id=place_id,
                order_index=1,
                stop_role="visit",
                planned_duration_min=150,
                fixed_time_slot=None,
            )
            db.add(stop)
            db.commit()
            stop_id = stop.id

        # 1. Создаем купленный билет (120 ILS -> 30.00 EUR, sync_to_expenses=True, payment_date='2027-03-01', slot='10:30')
        t_resp = await client.post(
            "/api/trips/naples-tickets/tickets",
            json={
                "place_id": place_id,
                "status": "purchased",
                "slot_date": "2027-04-11",
                "slot_time": "10:30",
                "cost_amount": 120.0,
                "cost_currency": "ILS",
                "sync_to_expenses": True,
                "payment_date": "2027-03-01",
                "paid_by_user_id": uid,
                "qr_payload": "ERCOLANO-QR-2027-1030",
                "booking_url": "https://ercolano.beniculturali.it",
            },
        )
        assert t_resp.status_code == 200
        t_data = t_resp.json()
        ticket_id = t_data["id"]
        assert t_data["expense_id"] is not None
        assert t_data["qr_payload"] == "ERCOLANO-QR-2027-1030"

        # Проверяем, что day_stops.fixed_time_slot автоматически синхронизировался в '10:30'
        with create_session_for_trip("naples-tickets") as db:
            refreshed_stop = db.query(DayStop).filter(DayStop.id == stop_id).one()
            assert refreshed_stop.fixed_time_slot == "10:30"

        # Проверяем созданный мультивалютный расход в expenses и дату оплаты payment_date
        exp_summary = (await client.get("/api/trips/naples-tickets/expenses")).json()
        assert len(exp_summary["items"]) == 1
        linked_exp = exp_summary["items"][0]
        assert linked_exp["id"] == t_data["expense_id"]
        assert linked_exp["amount_original"] == 120.0
        assert linked_exp["currency_original"] == "ILS"
        assert linked_exp["amount_base"] == 30.0  # 120 ILS / 4.0 = 30.00 EUR
        assert linked_exp["payment_date"] == "2027-03-01"

        # 2. Обновляем слот времени на '11:15' и сумму на 36 EUR -> обновляется тот же Expense (без дубля) и DayStop!
        patch_t = await client.patch(
            f"/api/trips/naples-tickets/tickets/{ticket_id}",
            json={
                "slot_time": "11:15",
                "cost_amount": 36.0,
                "cost_currency": "EUR",
                "payment_date": "2027-03-05",
            },
        )
        assert patch_t.status_code == 200
        assert patch_t.json()["expense_id"] == linked_exp["id"]

        exp_after = (await client.get("/api/trips/naples-tickets/expenses")).json()
        assert len(exp_after["items"]) == 1
        assert exp_after["items"][0]["amount_base"] == 36.0
        assert exp_after["items"][0]["payment_date"] == "2027-03-05"

        with create_session_for_trip("naples-tickets") as db:
            assert db.query(DayStop).filter(DayStop.id == stop_id).one().fixed_time_slot == "11:15"

        # 3. Загрузка недопустимого исполняемого файла отклоняется с HTTP 400
        bad_file = await client.post(
            f"/api/trips/naples-tickets/tickets/{ticket_id}/file",
            files={"file": ("malware.exe", b"MZ_executable_bytes", "application/octet-stream")},
        )
        assert bad_file.status_code == 400

        # 4. Загрузка валидного PDF-билета и чтение с заголовками кэширования для PWA Offline Mode
        valid_pdf = b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\n%%EOF"
        up_resp = await client.post(
            f"/api/trips/naples-tickets/tickets/{ticket_id}/file",
            files={"file": ("ercolano_pass.pdf", valid_pdf, "application/pdf")},
            data={"qr_payload": "ERCOLANO-QR-UPDATED-1115"},
        )
        assert up_resp.status_code == 200
        assert up_resp.json()["file_path"].startswith("tickets/ticket_")
        assert up_resp.json()["qr_payload"] == "ERCOLANO-QR-UPDATED-1115"

        dl_resp = await client.get(f"/api/trips/naples-tickets/tickets/{ticket_id}/file")
        assert dl_resp.status_code == 200
        assert dl_resp.content == valid_pdf
        assert dl_resp.headers["content-type"].startswith("application/pdf")
        assert "immutable" in dl_resp.headers["cache-control"]
        assert dl_resp.headers["x-trippilot-offline-cache"] == "ticket-vault"

        # Удаление билета очищает запись и файл
        del_resp = await client.delete(f"/api/trips/naples-tickets/tickets/{ticket_id}")
        assert del_resp.status_code == 200
        list_after = (await client.get("/api/trips/naples-tickets/tickets")).json()
        assert list_after == []
