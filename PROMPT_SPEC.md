# ROLE & OBJECTIVE
You are a Principal Full-Stack Architect. Build a complete, production-ready, mobile-first collaborative web application (PWA) called **"TripPilot"** (starting with the default trip `"slovakia-2026"` / `"Словакия 2026"`).
The app is a real-time travel navigator, dynamic route planner, geofenced visit tracker, AI audio guide (powered by Gemini API `gemini-3.8-flash` + Google Search Grounding), and multi-currency expense tracker for a family road trip.

# TECH STACK
- **Backend:** Python 3.11+, FastAPI, SQLAlchemy (SQLite in WAL mode for safe concurrency), Pydantic v2, `google-genai` SDK (using `gemini-3.8-flash` as primary, falling back to `gemini-3.6-flash` and `gemini-3.5-flash-lite`, plus optional OpenAI-compatible backup for Qwen/DeepSeek), `xml.etree.ElementTree` (for KML parsing), `httpx` (for async OSRM routing & Nominatim reverse geocoding), `astral` (for exact astronomical sunset calculation by lat/lng & date).
- **Frontend:** React 18 (Vite), TypeScript, Tailwind CSS, `react-leaflet` + `leaflet` (OpenStreetMap tiles), `lucide-react` (icons).
- **Storage Architecture (File-First + SQLite per Trip):**
  Each trip lives in its own isolated folder inside `data/trips/{trip_slug}/`:
  - `data/trips/{trip_slug}/trip.db` — SQLite database for structured state, timings, expenses, and logs.
  - `data/trips/{trip_slug}/source_map.kml` — saved original KML file from Google My Maps.
  - `data/trips/{trip_slug}/context.md` — global trip context, family preferences, and history fed into Gemini's system instruction.
  - `data/trips/{trip_slug}/places/{place_slug}.md` — individual Markdown file for EACH place containing stories, legends, tips, and user notes.
  - `data/trips/{trip_slug}/uploads/` — compressed user photos attached to places.

---

# ENGINEERING STANDARDS, ARCHITECTURE & TESTING MANDATE

1. **Modular Architecture & No "God Files":**
   - Strictly enforce Single Responsibility Principle (SRP) across Python and TypeScript.
   - Keep files concise and focused (target < 250 lines per file).
   - **Backend:** Do NOT dump all routes into `main.py`. Split FastAPI endpoints into dedicated routers inside `backend/app/routers/` (`trips.py`, `places.py`, `routing.py`, `geo.py`, `expenses.py`, `ai.py`).
   - **Frontend:** Extract business logic, geolocation watchers, and API state into custom hooks (`frontend/src/hooks/`) and keep UI components modular inside `frontend/src/components/`.

2. **Theming (Light/Dark) & Full RTL (Hebrew) Support:**
   - Use semantic color tokens in Tailwind (e.g., `bg-surface`, `text-primary`, `border-muted` mapped to CSS variables for Light and Dark modes).
   - **Strict Logical Properties for RTL:** NEVER use physical directional classes (`ml-*`, `mr-*`, `pl-*`, `pr-*`, `left-*`, `right-*`, `text-left`, `text-right`). ALWAYS use logical properties (`ms-*`, `me-*`, `ps-*`, `pe-*`, `start-*`, `end-*`, `text-start`, `text-end`) so the UI mirrors seamlessly when switching between Russian (`dir="ltr"`) and Hebrew (`dir="rtl"`).

3. **Comprehensive Documentation (Auto-Docs Ready):**
   - **Every single application function, endpoint, React component, custom hook, and test function MUST have a clear, detailed docstring** (Python PEP 257 / Google style docstrings; TypeScript JSDoc `/** ... */`).
   - Describe in plain, clear language: purpose of the function, parameters, return values, and side effects so documentation generators (FastAPI OpenAPI, pdoc/MkDocs, TypeDoc) and developers can immediately understand what every function does.

4. **Mandatory Automated & Granular Testing:**
   - Every backend service and router must have corresponding unit/integration tests in `backend/tests/` using `pytest` and `pytest-asyncio`.
   - Every frontend utility, hook, and key component must have tests in `frontend/src/__tests__/` using `Vitest`.
   - Configure test runners so tests can be executed **individually by function name** (e.g., `pytest -k "test_function_name"` or `npm test -- -t "test name"`), **by module**, or **all at once**.
   - **Execution & Maintenance Rule:** Run tests after generating each module to verify it works. Whenever any application code is modified or refactored, update the corresponding tests immediately and re-run them.

---

# DIRECTORY STRUCTURE TO GENERATE
```text
trip-navigator/
├── docker-compose.yml
├── .env.example
├── data/
│   └── trips/
│       └── slovakia-2026/
│           ├── context.md
│           ├── places/
│           └── uploads/
├── backend/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── app/
│       ├── main.py
│       ├── config.py
│       ├── database.py          # Dynamic SQLite connection per trip_slug (PRAGMA journal_mode=WAL)
│       ├── models.py            # SQLAlchemy models
│       ├── schemas.py           # Pydantic schemas
│       └── services/
│           ├── kml_importer.py  # USE EXACT CODE PROVIDED AT THE BOTTOM OF THIS SPEC
│           ├── routing.py       # OSRM API integration, detour simulator, sunset & closing conflict detector
│           ├── gemini_agent.py  # USE EXACT CODE PROVIDED AT THE BOTTOM OF THIS SPEC
│           └── geo_tracker.py   # Multi-device GPS consensus & Stay-Point cluster detector
└── frontend/
    ├── Dockerfile
    ├── package.json
    ├── vite.config.ts
    ├── public/
    │   └── manifest.json        # PWA support for mobile Home Screen installation
    └── src/
        ├── App.tsx
        ├── api.ts
        ├── types.ts
        └── components/
            ├── HeaderBar.tsx         # Trip selector ("Словакия 2026" + create new), Active User selector, Parking Pin button, Budget summary
            ├── MapView.tsx           # Leaflet map, custom category markers + labels, layer toggles, dim primary route toggle, click-to-add, GPS correction pin
            ├── DayTimelineSheet.tsx  # Split-view / Bottom sheet: checkboxes for real-time route simulation, OSRM ETAs, conflict resolution modal
            ├── PlaceCardModal.tsx    # 3 tabs: 1) Guide (.md + Gemini Search + Web Speech TTS Audio), 2) Reviews/Photos/Check-in edit, 3) Multi-currency Expenses
            ├── UnplannedStopsBar.tsx # Notification banner to confirm/discard detected 4+ min stay clusters
            ├── GeminiChatDrawer.tsx  # AI Co-pilot aware of context.md, current GPS, route state, and nearby places
            └── StatsExportModal.tsx  # Daily & Full Trip report generator (visited vs skipped, durations, expenses, export to MD/JSON)
```

---

# DATABASE SCHEMA (`models.py` inside each trip's `trip.db`)

1. **`TripSettings`**
   - `id`, `name` (default `"Словакия 2026"`), `slug` (default `"slovakia-2026"`), `base_currency` (default `"EUR"`), `start_date` (default `"2026-10-24"`), `end_date` (default `"2026-10-31"`), `fx_rates_json` (cached rates for `EUR`, `USD`, `ILS`).

2. **`Place`**
   - `id` (PK), `slug` (unique, maps to `places/{slug}.md`), `kml_feature_id` (nullable, for Upsert matching)
   - `name` (str), `lat` (float), `lng` (float)
   - `day_number` (int, nullable — `1..8` or `0` for unassigned/global layer)
   - `sort_order` (int — order within the day's route)
   - `layer_category` (str: `"main"`, `"optional"`, `"food"`, `"entertainment"`, `"hotel"`, `"parking"`)
   - `status` (str: `"planned"`, `"visited"`, `"skipped"`, `"postponed"`)
   - `is_active_in_route` (bool — controlled by the real-time checkbox in Day Timeline)
   - `is_unplanned` (bool — `True` if added on the fly via map click, search, or stay-cluster detection)
   - `skip_reason` (str, nullable — e.g., "Не успели до закрытия", "Устали", "Погода", or custom input)
   - `postponed_from_day` (int, nullable), `postponed_to_day` (int, nullable)
   - `open_time` (str, `"09:00"`, nullable), `close_time` (str, `"17:00"`, nullable), `requires_daylight` (bool, default `True` for nature/castles)
   - `planned_duration_min` (int, default `60`)
   - `external_links_json` (JSON list of `{title, url}` extracted from KML description + auto-generated Google Maps place URL)
   - `arrived_at` (datetime, nullable), `departed_at` (datetime, nullable), `actual_duration_min` (int, nullable)
   - `rating` (int 1-5, nullable), `user_review` (text, nullable)
   - `created_by` (str), `updated_by` (str), `updated_at` (datetime)

3. **`UnconfirmedStop`** (Background Stay-Point Cluster Buffer)
   - `id`, `lat`, `lng`, `started_at`, `ended_at`, `duration_min`, `suggested_name` (from Nominatim), `status` (`"pending"`, `"promoted_to_place"`, `"discarded"`), `detected_by_user`

4. **`Expense`**
   - `id`, `place_id` (FK, nullable), `day_number` (int)
   - `title` (str), `category` (str), `amount_original` (float), `currency_original` (`"EUR"`, `"USD"`, `"ILS"`)
   - `amount_base` (float — auto-converted to trip `base_currency` EUR), `exchange_rate_used` (float)
   - `created_by` (str), `created_at` (datetime)

5. **`ExpenseCategory`**
   - `id`, `name` (unique). Pre-seed with: `["Еда", "Перекусы", "Билеты", "Покупки", "Парковка", "Топливо", "Сувениры", "Ночлег"]`. Any custom category typed by a user is automatically inserted here.

6. **`DeviceLocation`** (Multi-user GPS consensus & Manual Override)
   - `user_name` (PK), `lat`, `lng`, `accuracy_meters` (float), `is_manual_override` (bool), `updated_at` (datetime)

7. **`AuditLog` & `ChatMessage`**
   - Track every change (`user_name`, `action_type`, `description`, `timestamp`) and chat history with Gemini.

---

# CORE FEATURES & EXACT BUSINESS LOGIC TO IMPLEMENT

### 1. Smart KML Import & Non-Destructive Upsert (`kml_importer.py`)
- Endpoint `POST /api/trips/{trip_slug}/import-kml` accepts a `.kml` file, saves a backup copy as `source_map.kml`, and parses `<Folder>` tags as Days or Layers using the exact implementation provided below.

### 2. Split-View Day Planner, Checkboxes & Real-Time "What-If" Detour Simulator (`routing.py`)
- When viewing a specific Day tab (`День 1` [24.10], `День 2` [25.10], etc.), display a split screen (Map + Checklist Timeline).
- Each place in the checklist has an interactive checkbox (`is_active_in_route`).
- Toggling any checkbox (or clicking `"Примерить в маршрут"` on a place from the Food/Entertainment/Optional layer) immediately calls `POST /api/trips/{trip_slug}/calculate-route`:
  - Uses free OSRM API (`https://router.project-osrm.org/route/v1/driving/...`) to get exact road geometry, driving minutes, and distance between active stops starting from current group location (or Day start time e.g. `09:00`).
  - Returns cascading `ETA` (arrival time) and `ETD` (`ETA + planned_duration_min`) for every stop in the chain, plus the **Detour Delta** (e.g., `+35 мин крюк`, `сдвиг следующих точек на +1ч 35м`).
- **Smart Dimming & Conflict Resolution Modal:**
  - Calculate astronomical sunset for the coordinate & date using `astral` (note: on Oct 25, 2026 Europe switches to winter time, so sunset in Slovakia is ~16:40–16:50).
  - If `ETA + planned_duration_min > close_time` OR (`requires_daylight == True` and `ETA + 30 min > sunset_time`), highlight the stop with a warning badge and trigger a Conflict Decision Card with 3 actions:
    1. **"Всё равно едем" (Force Keep):** Keeps checkbox active and suppresses warning.
    2. **"Пропускаем" (Skip):** Sets `status = "skipped"`, `is_active_in_route = False`, auto-fills `skip_reason = "Не успеваем до закрытия / темноты"` (with option to edit reason or pick from list + custom input), removes from route line.
    3. **"Переносим" (Postpone to another day):** Evaluates minimum detour distance against other days' centroids, highlights the best recommended day & slot, keeps a semi-transparent grey marker on the current day with badge `"Перенесено на День X"`, and adds the stop to Day X.
- Provide a toggle `"Показать пропущенные (Skipped)"` at the bottom of the day list so any skipped stop can be inspected and restored to the route in 1 click.

### 3. Map Layers, Primary Route Dimming & On-the-Fly Unplanned Stops (`MapView.tsx`)
- Horizontal Day Tabs (`Все дни`, `День 1`..`День 8`, `Рядом со мной`).
- Layer filter chips: `🏰 Основной план` (always on, with a `"Приглушить основной план (40% opacity)"` toggle when inspecting extra layers), `🌿 Опционально`, `🧀 Развлечения / Мастер-классы`, `🥟 Еда и перекусы`, `🛏️ Ночлег`.
- **Map Click or Search Bar:**
  - Users can search via Nominatim/Gemini or long-press any point on the map.
  - Shows a preview pin with two actions:
    1. `"+ Добавить в маршрут (Unplanned)"` -> asks user confirmation, creates `Place` with `is_unplanned = True`, and auto-generates `places/{slug}.md` via Gemini.
    2. `"🚗 Сразу поехать сюда (Waze / Google Maps)"` -> opens navigation deep link AND automatically inserts the point into today's route as `is_unplanned = True`.
- **1-Click Navigation Deep Links on every Place & Route:**
  - **Waze:** `https://waze.com/ul?ll={lat},{lng}&navigate=yes`
  - **Google Maps:** `https://www.google.com/maps/dir/?api=1&destination={lat},{lng}&travelmode=driving`
  - **Mapy.cz (Hiking/Trails):** `https://mapy.cz/zakladni?x={lng}&y={lat}&z=16`

### 4. Battery-Friendly Multi-Device GPS & Stay-Point Cluster Detector (`geo_tracker.py`)
- **Zero Battery Drain Rule:** Frontend uses `navigator.geolocation.watchPosition` with `enableHighAccuracy: false`, `maximumAge: 45000`, and throttles server heartbeats (`POST /api/trips/{trip_slug}/gps-ping`) to once every 60 seconds or when displacement > 100 meters.
- **Multi-Device Consensus & Manual Fix:**
  - Server stores latest ping per `user_name` (Participants: `"Марина"`, `"Дима"`, `"Вика"`, `"Светлана"`). Active group position is determined by the freshest ping with the best `accuracy_meters` (or manual override).
  - Include a `"🎯 Поправить геопозицию"` button on the map: allows dragging the group avatar or snapping it to a specific place if mountain GPS drifts.
- **Stay-Point Cluster Algorithm (Not `speed == 0`!):**
  - Detect when all GPS pings over a rolling window of **>= 4 minutes** remain within a **250-meter radius**.
  - **Case A (Matches a Planned Place within 250m):** Automatically check in (`status = "visited"`, `arrived_at = cluster_start_time`). When the user moves > 400m away, record `departed_at` and compute `actual_duration_min`. Show a toast allowing 1-click edit/undo of the check-in.
  - **Case B (Unplanned Stop — Photo stop / Scenic view):** Filter out highway traffic lights and gas stations (ignore clusters < 4 mins or where Nominatim/OSM tag is `highway=services` or `amenity=fuel`). Silently save the cluster into `UnconfirmedStop` table with start/end timestamps and coordinates. Display a non-intrusive banner `"📍 Замечены незапланированные остановки (N)"` so users can promote them to visited places later.

### 5. Place Card: Markdown File Sync, Gemini Grounded Guide & Audio Storyteller (`PlaceCardModal.tsx`)
- **Tab 1: 📖 Гид (`places/{slug}.md`):**
  - Reads/writes directly to `data/trips/{trip_slug}/places/{slug}.md`.
  - If the `.md` file is empty when opened, immediately offer `"✨ Сгенерировать живой гид через Gemini"`. Even if text exists, show `"✨ Дополнить через Gemini"` and `"✏️ Редактировать вручную"`.
  - **🔊 Audio Guide ("Слушать рассказ"):** Include a Play/Pause/Stop audio player using browser `window.speechSynthesis` (Russian voice) with clean Markdown stripping.
- **Tab 2: ⭐ Впечатления и Тайминг:** Edit `arrived_at`, `departed_at`, `status`, `skip_reason`, star rating, text notes, and photo upload.
- **Tab 3: 💶 Расходы (Multi-Currency):** Default currency `EUR`, with per-entry override (`EUR`, `USD`, `ILS`). Category selector with pre-seeded list + custom category input.

### 6. Quick Utility Features
- **📌 Save Parking ("Где мы припарковались"):** 1-click button in header saves current GPS coordinates, timestamp, and optional note, placing a Car Pin on the map with a `"Пешком к машине"` button.
- **🛏️ Last-Minute Hotel Finder ("Поиск ночлега на вечер"):** Button in Day view takes the coordinates of the final active stop of the day and generates 1-click deep links to Booking.com and Google Hotels for 4 adults.
- **👥 User Attribution:** Simple user switcher in the header (`"Марина"`, `"Дима"`, `"Вика"`, `"Светлана"`). Every action records `created_by`.
- **📊 Trip & Daily Report Export:** Summary by day and full trip of planned vs. actual durations, visited + unplanned stops, skipped places with reasons, and financial totals.

---

# EXACT CODE FOR SPECIFIC BACKEND FILES

## File 1: `backend/app/services/gemini_agent.py`
Use this exact implementation for the AI service (supports `gemini-3.8-flash` -> `gemini-3.6-flash` -> `gemini-3.5-flash-lite` + optional OpenRouter/Groq backup):

```python
import os
import httpx
from pathlib import Path
from google import genai
from google.genai import types

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")

# Цепочка бесплатных моделей из Google AI Studio по приоритету
GEMINI_FALLBACK_CHAIN = [
    os.getenv("GEMINI_MODEL", "gemini-3.8-flash"),
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
]

# Опциональный внешний бесплатный резерв (OpenRouter / Groq для Qwen или DeepSeek)
BACKUP_API_KEY = os.getenv("BACKUP_API_KEY", "")
BACKUP_BASE_URL = os.getenv("BACKUP_BASE_URL", "[https://openrouter.ai/api/v1/chat/completions](https://openrouter.ai/api/v1/chat/completions)")
BACKUP_MODEL = os.getenv("BACKUP_MODEL", "qwen/qwen-2.5-72b-instruct:free")

client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None


def load_trip_context(trip_dir: Path) -> str:
    context_file = trip_dir / "context.md"
    if context_file.exists():
        return context_file.read_text(encoding="utf-8")
    return "Ты — умный штурман и гид семейной поездки по Словакии."


async def ask_ai_navigator(
    prompt: str,
    system_context: str,
    use_google_search: bool = True,
    expect_json: bool = False
) -> str:
    """
    Вызывает цепочку бесплатных моделей Gemini (3.8 Flash -> 3.6 Flash -> 3.5 Flash Lite)
    с поддержкой Google Search Grounding, а при отказе переключается на резервный API.
    """
    if client:
        for model_name in GEMINI_FALLBACK_CHAIN:
            try:
                config = types.GenerateContentConfig(
                    system_instruction=system_context,
                    temperature=0.3 if expect_json else 0.7,
                )
                if use_google_search and not expect_json:
                    config.tools = [{"google_search": {}}]
                elif expect_json:
                    config.response_mime_type = "application/json"

                response = client.models.generate_content(
                    model=model_name,
                    contents=prompt,
                    config=config
                )
                if response and response.text:
                    return response.text
            except Exception as e:
                print(f"[AI Fallback] Модель {model_name} вернула ошибку ({e}), пробуем следующую...")

    if BACKUP_API_KEY:
        try:
            headers = {
                "Authorization": f"Bearer {BACKUP_API_KEY}",
                "Content-Type": "application/json"
            }
            payload = {
                "model": BACKUP_MODEL,
                "messages": [
                    {"role": "system", "content": system_context},
                    {"role": "user", "content": prompt}
                ],
                "temperature": 0.5
            }
            if expect_json:
                payload["response_format"] = {"type": "json_object"}

            async with httpx.AsyncClient(timeout=30.0) as http_client:
                resp = await http_client.post(BACKUP_BASE_URL, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()
                return data["choices"][0]["message"]["content"]
        except Exception as e:
            print(f"[AI Backup Error] Ошибка резервного API ({BACKUP_MODEL}): {e}")

    return "Не удалось получить ответ от ИИ-штурмана. Проверьте подключение к интернету или ключ GEMINI_API_KEY в файле .env."
```

## File 2: `backend/app/services/kml_importer.py`
Use this exact implementation for KML parsing and non-destructive Upsert:

```python
import re
import json
import unicodedata
import xml.etree.ElementTree as ET
from math import radians, cos, sin, asin, sqrt
from pathlib import Path
from sqlalchemy.orm import Session
from app.models import Place

KML_NS = {"kml": "[http://www.opengis.net/kml/2.2](http://www.opengis.net/kml/2.2)"}


def slugify(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).strip().lower()
    value = re.sub(r"[^\w\s-]", "", value)
    return re.sub(r"[-\s]+", "_", value)[:60] or "place"


def haversine_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000
    dlat, dlon = radians(lat2 - lat1), radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * r * asin(sqrt(a))


def extract_links_and_clean_text(raw_html: str, lat: float, lng: float, name: str):
    links = []
    clean_text = raw_html or ""

    if raw_html:
        for match in re.finditer(r'<a[^>]+href=["\'](https?://[^"\']+)["\'][^>]*>(.*?)</a>', raw_html, re.I | re.S):
            url, label = match.group(1).strip(), re.sub(r"<[^>]+>", "", match.group(2)).strip()
            links.append({"title": label or "Ссылка из карты", "url": url})

        existing_urls = {l["url"] for l in links}
        for url_match in re.finditer(r'(https?://[^\s<>"\']+)', raw_html):
            url = url_match.group(1).rstrip(".,;)")
            if url not in existing_urls:
                links.append({"title": "Внешняя ссылка", "url": url})
                existing_urls.add(url)

        clean_text = re.sub(r"<br\s*/?>", "\n", clean_text, flags=re.I)
        clean_text = re.sub(r"<[^>]+>", "", clean_text).strip()

    links.append({
        "title": "Открыть в Google Maps",
        "url": f"[https://www.google.com/maps/search/?api=1&query=](https://www.google.com/maps/search/?api=1&query=){lat},{lng}"
    })
    return links, clean_text


def detect_day_and_category(folder_name: str):
    fname = folder_name.lower()
    day_match = re.search(r"(?:день|day)\s*(\d+)|^(\d+)\s*(?:день|day|\.)", fname)
    day_num = int(day_match.group(1) or day_match.group(2)) if day_match else 0

    if any(w in fname for w in ["еда", "колыб", "ресторан", "кафе", "обед", "food"]):
        return day_num, "food"
    if any(w in fname for w in ["развлеч", "сыр", "лошад", "терм", "активн", "мастер", "fun"]):
        return day_num, "entertainment"
    if any(w in fname for w in ["ночлег", "отел", "апарт", "жилье", "hotel", "sleep"]):
        return day_num, "hotel"
    if any(w in fname for w in ["опци", "запас", "альтерн", "optional"]):
        return day_num, "optional"
    return day_num, "main"


def import_kml_to_trip(db: Session, trip_dir: Path, kml_bytes: bytes, updated_by: str = "System"):
    trip_dir.mkdir(parents=True, exist_ok=True)
    places_dir = trip_dir / "places"
    places_dir.mkdir(parents=True, exist_ok=True)

    (trip_dir / "source_map.kml").write_bytes(kml_bytes)

    root = ET.fromstring(kml_bytes)
    existing_places = db.query(Place).all()

    stats = {"created": 0, "updated": 0, "total_parsed": 0}

    for folder in root.findall(".//kml:Folder", KML_NS):
        folder_name_el = folder.find("kml:name", KML_NS)
        folder_name = folder_name_el.text.strip() if folder_name_el is not None and folder_name_el.text else "Основной"
        day_number, category = detect_day_and_category(folder_name)

        for idx, pm in enumerate(folder.findall("kml:Placemark", KML_NS), start=1):
            name_el = pm.find("kml:name", KML_NS)
            coord_el = pm.find(".//kml:Point/kml:coordinates", KML_NS)
            if name_el is None or coord_el is None or not coord_el.text:
                continue

            name = name_el.text.strip()
            parts = coord_el.text.strip().split(",")
            if len(parts) < 2:
                continue
            lng, lat = float(parts[0]), float(parts[1])

            desc_el = pm.find("kml:description", KML_NS)
            raw_desc = desc_el.text if desc_el is not None and desc_el.text else ""
            links, clean_desc = extract_links_and_clean_text(raw_desc, lat, lng, name)

            stats["total_parsed"] += 1

            matched_place = next(
                (p for p in existing_places if p.name.lower() == name.lower() or haversine_meters(p.lat, p.lng, lat, lng) < 50),
                None
            )

            if matched_place:
                matched_place.lat = lat
                matched_place.lng = lng
                if day_number > 0 and matched_place.status != "postponed":
                    matched_place.day_number = day_number
                matched_place.external_links_json = json.dumps(links, ensure_ascii=False)
                matched_place.updated_by = updated_by
                stats["updated"] += 1
            else:
                base_slug = f"d{day_number}_{slugify(name)}" if day_number else slugify(name)
                slug = base_slug
                counter = 2
                while any(p.slug == slug for p in existing_places):
                    slug = f"{base_slug}_{counter}"
                    counter += 1

                new_place = Place(
                    slug=slug,
                    name=name,
                    lat=lat,
                    lng=lng,
                    day_number=day_number,
                    sort_order=idx,
                    layer_category=category,
                    status="planned",
                    is_active_in_route=(category == "main"),
                    is_unplanned=False,
                    external_links_json=json.dumps(links, ensure_ascii=False),
                    created_by=updated_by,
                    updated_by=updated_by
                )
                db.add(new_place)
                existing_places.append(new_place)
                stats["created"] += 1

                md_path = places_dir / f"{slug}.md"
                if not md_path.exists():
                    md_content = f"# {name}\n\n"
                    if clean_desc:
                        md_content += f"## Заметки из карты\n{clean_desc}\n\n"
                    md_path.write_text(md_content, encoding="utf-8")

    db.commit()
    return stats
```