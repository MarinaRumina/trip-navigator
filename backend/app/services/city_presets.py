"""Справочник базовых городов для мгновенного автопоиска координат и часового пояса (`timezone`) в Визарде создания поездки за 0 вызовов платных API."""

from typing import Any
import httpx

from app.config import NOMINATIM_BASE_URL

CITY_PRESETS: list[dict[str, Any]] = [
    {"city": "Неаполь", "aliases": "napoli naples италия נאפולי איטליה", "country": "Италия", "lat": 40.8518, "lng": 14.2681, "timezone": "Europe/Rome"},
    {"city": "Рим", "aliases": "roma rome италия רומא איטליה", "country": "Италия", "lat": 41.9028, "lng": 12.4964, "timezone": "Europe/Rome"},
    {"city": "Милан", "aliases": "milano milan италия מילאנו איטליה", "country": "Италия", "lat": 45.4642, "lng": 9.1900, "timezone": "Europe/Rome"},
    {"city": "Флоренция", "aliases": "firenze florence италия פירנצה איטליה", "country": "Италия", "lat": 43.7696, "lng": 11.2558, "timezone": "Europe/Rome"},
    {"city": "Венеция", "aliases": "venezia venice италия ונציה איטליה", "country": "Италия", "lat": 45.4408, "lng": 12.3155, "timezone": "Europe/Rome"},
    {"city": "Сорренто", "aliases": "sorrento амальфи италия סורנטו אמלפי איטליה", "country": "Италия", "lat": 40.6263, "lng": 14.3758, "timezone": "Europe/Rome"},
    {"city": "Париж", "aliases": "paris франция פריז צרפת", "country": "Франция", "lat": 48.8566, "lng": 2.3522, "timezone": "Europe/Paris"},
    {"city": "Ницца", "aliases": "nice франция ניס צרפת", "country": "Франция", "lat": 43.7102, "lng": 7.2620, "timezone": "Europe/Paris"},
    {"city": "Барселона", "aliases": "barcelona испания ברצלונה ספרד", "country": "Испания", "lat": 41.3874, "lng": 2.1686, "timezone": "Europe/Madrid"},
    {"city": "Мадрид", "aliases": "madrid испания מדריד ספרד", "country": "Испания", "lat": 40.4168, "lng": -3.7038, "timezone": "Europe/Madrid"},
    {"city": "Лиссабон", "aliases": "lisboa lisbon португалия ליסבון פורטוגל", "country": "Португалия", "lat": 38.7223, "lng": -9.1393, "timezone": "Europe/Lisbon"},
    {"city": "Порту", "aliases": "porto португалия פורטו פורטוגל", "country": "Португалия", "lat": 41.1579, "lng": -8.6291, "timezone": "Europe/Lisbon"},
    {"city": "Прага", "aliases": "prague praha чехия פראג צ'כיה", "country": "Чехия", "lat": 50.0755, "lng": 14.4378, "timezone": "Europe/Prague"},
    {"city": "Вена", "aliases": "vienna wien австрия וינה אוסטריה", "country": "Австрия", "lat": 48.2082, "lng": 16.3738, "timezone": "Europe/Vienna"},
    {"city": "Будапешт", "aliases": "budapest венгрия בודפשט הונגריה", "country": "Венгрия", "lat": 47.4979, "lng": 19.0402, "timezone": "Europe/Budapest"},
    {"city": "Братислава", "aliases": "bratislava словакия ברטיסלבה סלובקיה", "country": "Словакия", "lat": 48.1486, "lng": 17.1077, "timezone": "Europe/Bratislava"},
    {"city": "Краков", "aliases": "krakow kraków польша קרקוב פולין", "country": "Польша", "lat": 50.0647, "lng": 19.9450, "timezone": "Europe/Warsaw"},
    {"city": "Берлин", "aliases": "berlin германия ברלין גרמניה", "country": "Германия", "lat": 52.5200, "lng": 13.4050, "timezone": "Europe/Berlin"},
    {"city": "Мюнхен", "aliases": "munich muenchen münchen германия מינכן גרמניה", "country": "Германия", "lat": 48.1351, "lng": 11.5820, "timezone": "Europe/Berlin"},
    {"city": "Амстердам", "aliases": "amsterdam нидерланды אמסטרדם הולנד", "country": "Нидерланды", "lat": 52.3676, "lng": 4.9041, "timezone": "Europe/Amsterdam"},
    {"city": "Лондон", "aliases": "london великобритания לונדון בריטניה אנגליה", "country": "Великобритания", "lat": 51.5072, "lng": -0.1276, "timezone": "Europe/London"},
    {"city": "Афины", "aliases": "athens греция אתונה יוון", "country": "Греция", "lat": 37.9838, "lng": 23.7275, "timezone": "Europe/Athens"},
    {"city": "Стамбул", "aliases": "istanbul турция איסטנבול טורקיה", "country": "Турция", "lat": 41.0082, "lng": 28.9784, "timezone": "Europe/Istanbul"},
    {"city": "Тбилиси", "aliases": "tbilisi грузия טביליסי גאורגיה", "country": "Грузия", "lat": 41.7151, "lng": 44.8271, "timezone": "Asia/Tbilisi"},
    {"city": "Тель-Авив", "aliases": "tel aviv tel-aviv израиль תל אביב תל-אביב ישראל", "country": "Израиль", "lat": 32.0853, "lng": 34.7818, "timezone": "Asia/Jerusalem"},
    {"city": "Иерусалим", "aliases": "jerusalem израиль ירושלים ישראל", "country": "Израиль", "lat": 31.7683, "lng": 35.2137, "timezone": "Asia/Jerusalem"},
    {"city": "Хайфа", "aliases": "haifa израиль חיפה ישראל", "country": "Израиль", "lat": 32.7940, "lng": 34.9896, "timezone": "Asia/Jerusalem"},
    {"city": "Токио", "aliases": "tokyo япония טוקיו יפן", "country": "Япония", "lat": 35.6762, "lng": 139.6503, "timezone": "Asia/Tokyo"},
    {"city": "Дубай", "aliases": "dubai оаэ דובאי", "country": "ОАЭ", "lat": 25.2048, "lng": 55.2708, "timezone": "Asia/Dubai"},
    {"city": "Нью-Йорк", "aliases": "new york сша ניו יורק ארהב", "country": "США", "lat": 40.7128, "lng": -74.0060, "timezone": "America/New_York"},
]


def infer_timezone_from_coords(lat: float, lng: float) -> str:
    """Быстрая эвристика IANA часового пояса по координатам без внешних платных вызовов."""
    if 29.0 <= lat <= 34.0 and 34.0 <= lng <= 36.5:
        return "Asia/Jerusalem"
    if 35.0 <= lat <= 42.5 and 19.0 <= lng <= 30.0:
        return "Europe/Athens"
    if 36.0 <= lat <= 43.0 and -10.5 <= lng <= -6.0:
        return "Europe/Lisbon"
    if 49.5 <= lat <= 60.0 and -8.0 <= lng <= 1.8:
        return "Europe/London"
    if 35.0 <= lat <= 70.0 and -5.0 <= lng <= 22.5:
        return "Europe/Rome"
    if 35.0 <= lat <= 45.0 and 26.0 <= lng <= 45.0:
        return "Europe/Istanbul"
    if 39.0 <= lat <= 44.0 and 40.0 <= lng <= 50.0:
        return "Asia/Tbilisi"
    return "UTC"


async def search_city_presets(query: str) -> list[dict[str, Any]]:
    """Ищет город в локальном справочнике `CITY_PRESETS`, а при отсутствии совпадений обращается к бесплатному Nominatim."""
    q = (query or "").strip().lower()
    if not q:
        return [
            {
                "city": item["city"],
                "country": item["country"],
                "lat": item["lat"],
                "lng": item["lng"],
                "timezone": item["timezone"],
            }
            for item in CITY_PRESETS[:8]
        ]

    matches = [
        {
            "city": item["city"],
            "country": item["country"],
            "lat": item["lat"],
            "lng": item["lng"],
            "timezone": item["timezone"],
        }
        for item in CITY_PRESETS
        if q in item["city"].lower()
        or q in item["country"].lower()
        or q in item["aliases"]
    ]
    if matches:
        return matches[:8]

    # Бесплатный фоллбэк через OpenStreetMap Nominatim (0 платных квот Google)
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(
                f"{NOMINATIM_BASE_URL.rstrip('/')}/search",
                params={"q": query.strip(), "format": "json", "limit": 5},
                headers={"User-Agent": "TripPilot/2.0", "Accept-Language": "ru,he,en"},
            )
            if resp.status_code == 200:
                out: list[dict[str, Any]] = []
                for row in resp.json() or []:
                    lat = float(row["lat"])
                    lng = float(row["lon"])
                    disp = str(row.get("display_name") or query.strip())
                    parts = [p.strip() for p in disp.split(",")]
                    out.append(
                        {
                            "city": parts[0],
                            "country": parts[-1] if len(parts) > 1 else "",
                            "lat": round(lat, 5),
                            "lng": round(lng, 5),
                            "timezone": infer_timezone_from_coords(lat, lng),
                        }
                    )
                return out
    except Exception:
        pass
    return []
