# 📚 База знаний и документация проекта TripPilot

Добро пожаловать в центральный навигатор по документации **TripPilot** — коллаборативного PWA-навигатора, динамического планировщика маршрута OSRM, гео-трекера посещений, ИИ-аудиогида на базе Gemini 3.8 Flash + Google Search Grounding и мультивалютного калькулятора расходов.

---

## 🧭 Оглавление документации (`docs/`)

1. **[Архитектура и реализованные модули](./architecture_and_implemented_modules.md)**
   - Файловая архитектура хранения (`File-First + SQLite WAL per Trip` в `data/trips/{trip_slug}/`).
   - Схема всех таблиц базы данных SQLite ([`backend/app/models.py`](../backend/app/models.py)), включая `WeatherCache` и индикаторы `has_wc` / `has_coffee`.
   - Бизнес-сервисы бэкенда: KML-парсер с неразрушающим Upsert, маршрутизатор OSRM + расчет зимнего заката `astral`, живой почасовой погодный радар Open-Meteo (`weather_service.py`), утренняя сводка и авто-рассылка в Telegram / WhatsApp (`notifications.py`), мульти-девайс GPS-консенсус и Stay-Point детектор, цепочка ИИ-моделей Gemini + резервный API с гастро-разговорником.
   - Модульные роутеры FastAPI и компонентная архитектура фронтенда (React 18 + Leaflet).

2. **[Финансовые расчеты и мультивалютная конвертация](./financial_calculations_and_currency.md)**
   - Спецификация базовой валюты поездки (`EUR`) и валют оплаты (`EUR`, `USD`, `ILS`).
   - Формулы конвертации в [`convert_to_base_currency`](../backend/app/routers/expenses.py#L22-L66), правила округления и агрегации бюджета без «валютных иллюзий».
   - Защита от краевых случаев (`Edge Cases`: деление на ноль, некорректные суммы, отсутствующие курсы).

3. **[Темы оформления (Light/Dark) и поддержка RTL (Иврит)](./theming_and_rtl_guidelines.md)**
   - Архитектура семантических цветовых токенов (`color-scheme: light dark`, `light-dark()`, CSS-переменные) и предотвращение FOUC.
   - Правила двунаправленной верстки (`dir="ltr"` для русского языка и `dir="rtl"` для иврита) на логических свойствах Tailwind (`ms-*`, `me-*`, `ps-*`, `pe-*`, `start-*`, `end-*`, `text-start`, `text-end`).

4. **[Каталог тестов и руководство по запуску (`pytest` & `Vitest`)](./run_tests.md)**
   - Полный реестр всех 81 активного теста бэкенда (+1 временно пропущенный тест живой рассылки Telegram) в [`backend/tests/`](../backend/tests/) и 45 тестов фронтенда в [`frontend/src/__tests__/`](../frontend/src/__tests__/) с описанием проверяемых сценариев (включая центрирование выбранной точки относительно видимой незакрытой области карты при открытой правой панели описания `PlaceDetailSheet` в LTR/RTL, по-дневный структурный разбор длинных путеводителей без превращения цен/подпунктов «Как добраться»/шапок в `Place` и без записи ориентировочного времени прогулки в `fixed_time_slot`, очистку дня и полный сброс импорта расписания, коррекцию exclusive `end.date` цельнодневных событий Google Calendar и математику пересечения ночей без ложных конфликтов в день переезда, IPv4-транспорт и OSM-фоллбэк POI в радиусе 30 м, портальный поповер «Отель» без обрезки, разбор многостраничных PDF-билетов и `Auth Gate` с 30-дневной `httpOnly` сессией).
   - Шпаргалка команд для запуска всех тестов сразу (`make test`), по модулям или по имени одной конкретной функции (`make test-k`, `make test-t`).

5. **[Как запускать и обновлять автодокументацию](./how_to_run_documentation.md)**
   - Интерактивная документация REST API: FastAPI Swagger UI (`http://localhost:8000/docs`) и ReDoc (`http://localhost:8000/redoc`).
   - Автодокументация Python-кода и тестов через `pdoc` ([`docs/generated/backend/index.html`](./generated/backend/index.html) и живой сервер `make docs-serve-backend`).
   - Автодокументация React-компонентов, хуков и тестов через `TypeDoc` ([`docs/generated/frontend/index.html`](./generated/frontend/index.html)).
   - Регламент «Живой документации» (`Living Documentation Mandate`).

6. **[Управление серверами разработки (`make start` / `stop` / `restart` / `status`)](./server_management.md)**
   - Единые команды запуска, остановки, перезапуска и проверки статуса Backend (`:8000`) и Frontend (`:5173`) через [`Makefile`](../Makefile) и [`scripts/dev_servers.sh`](../scripts/dev_servers.sh).
   - Расположение логов (`logs/backend.log`, `logs/frontend.log`) и регламент `Server Lifecycle Mandate`.

---

## ⚙️ Вечные инженерные стандарты проекта

Правила разработки зафиксированы в корневом файле [`.antigravityrules`](../.antigravityrules) и продублированы в [`.agent/rules/engineering_standards.md`](../.agent/rules/engineering_standards.md). Любое изменение кода или формул обязано сопровождаться синхронным обновлением тестов (`make test`), файлов в `docs/` и пересборкой автосправочников (`make docs`).
