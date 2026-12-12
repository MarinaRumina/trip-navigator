"""Главный модуль FastAPI-приложения TripPilot.

Подключает модульные роутеры (`trips`, `places`, `routing`, `geo`, `expenses`, `ai`),
настраивает CORS и раздачу загруженных фотографий, а также инициализирует
стартовый маршрут поездки по умолчанию `slovakia-2026`.
"""

import asyncio
from contextlib import asynccontextmanager
import json
import os
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from app.config import DEFAULT_TRIP_SLUG, get_trip_dir
from app.database import create_session_for_trip
from app.models import Place
from app.routers import (
    ai,
    auth,
    bookings,
    expenses,
    geo,
    itinerary_v2,
    logistics,
    places,
    places_v2,
    routing,
    tickets,
    trip_members,
    trips,
    weather,
)
from app.services.notifications import morning_briefing_scheduler_loop
from app.services.place_metadata import infer_wc_and_coffee
from app.services.spa_static import register_spa_static_routes

INITIAL_SLOVAKIA_PLACES = [
    {
        "slug": "d1_bojnice_castle",
        "name": "Бойницкий замок (Bojnický zámok)",
        "lat": 48.7799,
        "lng": 18.5775,
        "day_number": 1,
        "sort_order": 1,
        "layer_category": "attraction",
        "open_time": "09:00",
        "close_time": "17:00",
        "requires_daylight": True,
        "planned_duration_min": 120,
        "rating": 4.8,
        "reviews_count": 21400,
        "price_level": "14–16 €",
        "guide": "# Бойницкий замок\n\nОдин из самых сказочных замков Словакии XII века с подземной травертиновой пещерой и старейшей липой короля Матьяша.",
    },
    {
        "slug": "d1_cicmany_village",
        "name": "Деревня Чичманы (Čičmany)",
        "lat": 48.9565,
        "lng": 18.5169,
        "day_number": 1,
        "sort_order": 2,
        "layer_category": "attraction",
        "open_time": "09:00",
        "close_time": "16:30",
        "requires_daylight": True,
        "planned_duration_min": 75,
        "rating": 4.7,
        "reviews_count": 5600,
        "price_level": "8 €",
        "guide": "# Деревня Чичманы\n\nУникальная горная деревня с расписными деревянными домами, украшенными белым геометрическим орнаментом.",
    },
    {
        "slug": "d2_orava_castle",
        "name": "Оравский Град (Oravský hrad)",
        "lat": 49.2617,
        "lng": 19.3583,
        "day_number": 2,
        "sort_order": 1,
        "layer_category": "attraction",
        "open_time": "09:00",
        "close_time": "16:30",
        "requires_daylight": True,
        "planned_duration_min": 120,
        "rating": 4.8,
        "reviews_count": 19500,
        "price_level": "10–13 €",
        "guide": "# Оравский Град\n\nОрлиное гнездо на 112-метровой скале над рекой Орава. Здесь снимали классический фильм «Носферату» (1922).",
    },
    {
        "slug": "d3_strbske_pleso",
        "name": "Штрбске-Плесо (Štrbské Pleso)",
        "lat": 49.1223,
        "lng": 20.0583,
        "day_number": 3,
        "sort_order": 1,
        "layer_category": "attraction",
        "open_time": "07:00",
        "close_time": "18:00",
        "requires_daylight": True,
        "planned_duration_min": 120,
        "rating": 4.9,
        "reviews_count": 18400,
        "price_level": "Бесплатно",
        "guide": "# Штрбске-Плесо\n\nЖивописное ледниковое озеро в Высоких Татрах на высоте 1346 метров с панорамной круговой тропой.",
    },
    {
        "slug": "food_sala_krajinka",
        "name": "Сыроварня и колыба Salaš Krajinka",
        "lat": 49.0928,
        "lng": 19.2456,
        "day_number": 2,
        "sort_order": 2,
        "layer_category": "snack",
        "open_time": "08:00",
        "close_time": "19:00",
        "requires_daylight": False,
        "planned_duration_min": 60,
        "rating": 4.7,
        "reviews_count": 14800,
        "price_level": "€–€€",
        "guide": (
            "# Salaš Krajinka\n\n"
            "Знаменитая ферма-сыроварня у Ружомберока: свежий овечий сыр, брынзовые галушки и горячая выпечка.\n\n"
            "## Что заказать здесь (Шпаргалка по меню)\n"
            "- **Bryndzové halušky so slaninou** — традиционные словацкие картофельные галушки с овечьей брынзой и хрустящими шкварками (~8.50–10 € / чел.)\n"
            "- **Domáca kapustnica** — густой наваристый суп из квашеной капусты с копчеными колбасками и лесными грибами (~5.50 € / чел.)\n"
            "- **Čerstvý ovčí syr & Korbačiky** — свежий фермерский овечий сыр и копченые сырные косички из собственной сыроварни (~4–6 €)\n"
            "- **Teplé oškvarkové pagáče** — горячие слоеные булочки со шкварками прямо из дровяной печи (~1.80 €)\n"
        ),
    },
    {
        "slug": "fun_besenova_thermal",
        "name": "Термальный парк Bešeňová",
        "lat": 49.0992,
        "lng": 19.4448,
        "day_number": 2,
        "sort_order": 3,
        "layer_category": "entertainment",
        "open_time": "10:00",
        "close_time": "21:00",
        "requires_daylight": False,
        "planned_duration_min": 150,
        "rating": 4.5,
        "reviews_count": 16200,
        "price_level": "34–39 €",
        "guide": "# Термальный парк Bešeňová\n\nГеотермальные бассейны под открытым небом — идеально после прохладного осеннего дня в горах.",
    },
]


def seed_default_slovakia_trip_if_empty() -> None:
    """Предзаполняет поездку `slovakia-2026` стартовыми точками и гидами при первом запуске."""
    trip_dir = get_trip_dir(DEFAULT_TRIP_SLUG, create_if_missing=True)
    with create_session_for_trip(DEFAULT_TRIP_SLUG) as db:
        if db.query(Place).count() > 0:
            return
        for item in INITIAL_SLOVAKIA_PLACES:
            links = [
                {
                    "title": "Открыть в Google Maps",
                    "url": f"https://www.google.com/maps/search/?api=1&query={item['lat']},{item['lng']}",
                }
            ]
            has_wc, has_coffee = infer_wc_and_coffee(
                item["name"], item["guide"], item["layer_category"]
            )
            place = Place(
                slug=item["slug"],
                name=item["name"],
                lat=item["lat"],
                lng=item["lng"],
                day_number=item["day_number"],
                sort_order=item["sort_order"],
                layer_category=item["layer_category"],
                status="planned",
                is_active_in_route=(item["layer_category"] == "attraction"),
                is_unplanned=False,
                open_time=item["open_time"],
                close_time=item["close_time"],
                requires_daylight=item["requires_daylight"],
                planned_duration_min=item["planned_duration_min"],
                rating=item.get("rating"),
                reviews_count=item.get("reviews_count"),
                price_level=item.get("price_level"),
                has_wc=has_wc,
                has_coffee=has_coffee,
                external_links_json=json.dumps(links, ensure_ascii=False),
                created_by="Марина",
                updated_by="Марина",
            )
            db.add(place)
            md_path = trip_dir / "places" / f"{item['slug']}.md"
            if not md_path.exists():
                md_path.write_text(item["guide"] + "\n", encoding="utf-8")
        db.commit()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Жизненный цикл FastAPI: запускает фоновый планировщик утренней сводки без насильного создания демо-поездки."""
    scheduler_task: asyncio.Task | None = None
    if not os.getenv("PYTEST_CURRENT_TEST"):
        scheduler_task = asyncio.create_task(morning_briefing_scheduler_loop())
    try:
        yield
    finally:
        if scheduler_task is not None:
            scheduler_task.cancel()


app = FastAPI(
    title="TripPilot API",
    description="Коллаборативный навигатор путешествий (City Mode v2 & Roadtrip), ИИ-гид и трекер бюджета.",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(trips.router)
app.include_router(trip_members.router)
app.include_router(bookings.router)
app.include_router(logistics.router)
app.include_router(tickets.router)
app.include_router(itinerary_v2.router)
app.include_router(places_v2.router)
app.include_router(places.router)
app.include_router(places.layers_router)
app.include_router(places.route_groups_router)
app.include_router(routing.router)
app.include_router(weather.router)
app.include_router(geo.router)
app.include_router(expenses.router)
app.include_router(ai.router)


@app.get("/api/health")
def health_check() -> dict[str, str]:
    """Проверка работоспособности сервера TripPilot API."""
    return {"status": "ok", "service": "TripPilot Backend"}


@app.get("/api/public-config")
def get_public_client_config() -> dict[str, str]:
    """Отдает строго публичные клиентские параметры карт и OAuth без раскрытия серверных секретов.

    Позволяет фронтенду инициализировать Google Maps JS API (`Map ID`, публичный Referrer-restricted ключ)
    и Google Sign-In без дублирования ключей в `frontend/.env`. Серверные секреты
    (`GOOGLE_MAPS_SERVER_API_KEY`, `GOOGLE_CLIENT_SECRET`, `GEMINI_API_KEY`) никогда не включаются в ответ.
    """
    return {
        "google_maps_frontend_api_key": os.getenv("GOOGLE_MAPS_FRONTEND_API_KEY", "").strip(),
        "google_maps_map_id": os.getenv("GOOGLE_MAPS_MAP_ID", "").strip(),
        "google_oauth_client_id": os.getenv("GOOGLE_CLIENT_ID", "").strip(),
    }


@app.get("/uploads/{trip_slug}/{filename}")
def serve_uploaded_photo(trip_slug: str, filename: str):
    """Отдает загруженную пользователем фотографию из папки `data/trips/{trip_slug}/uploads/`."""
    file_path = get_trip_dir(trip_slug, create_if_missing=False) / "uploads" / filename
    if not file_path.exists():
        return {"error": "File not found"}
    return FileResponse(file_path)


register_spa_static_routes(app)
