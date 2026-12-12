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
   - Полный реестр всех 90 активных тестов бэкенда (+1 временно пропущенный тест живой рассылки Telegram) в [`backend/tests/`](../backend/tests/) и 56 тестов фронтенда в [`frontend/src/__tests__/`](../frontend/src/__tests__/) с описанием проверяемых сценариев (включая сводку погоды и брифинг City Mode v2 по реальным `day_stops` и координатам города поездки без хардкода Словакии, высококонтрастный `AuthGateOverlay` для обеих тем, заезд в отель `checkin_hotel` сразу после аэропорта прилета, раздачу собранного SPA из `frontend/dist`, работу `X-Forwarded-Proto: https` для Google OAuth `redirect_uri` и `Secure` `httpOnly` cookie `trippilot_session`, компактную карточку пина на карте на 100% ширины без пустого правого поля и единую нижнюю строку для удаления и «Детали», кнопку навигации к жилью в `HeaderBar` перед «Где машина?» с 3 способами передвижения `Пешком` / `Транспорт` / `Машина / Такси` и умным приоритетом при смене жилья, автоматические якоря Аэропорта/Вокзала с терминалом и номером рейса и остановки аренды авто `car_rental` на прилете и вылете, многострочные названия без `truncate`, синхронную подсветку и `scrollIntoView` в «Пуле опций», защиту удаленных точек от повторного импорта и однострочный `RouteLegCard`).
   - Шпаргалка команд для запуска всех тестов сразу (`make test`), по модулям или по имени одной конкретной функции (`make test-k`, `make test-t`).

5. **[Как запускать и обновлять автодокументацию](./how_to_run_documentation.md)**
   - Интерактивная документация REST API: FastAPI Swagger UI (`http://localhost:8000/docs`) и ReDoc (`http://localhost:8000/redoc`).
   - Автодокументация Python-кода и тестов через `pdoc` ([`docs/generated/backend/index.html`](./generated/backend/index.html) и живой сервер `make docs-serve-backend`).
   - Автодокументация React-компонентов, хуков и тестов через `TypeDoc` ([`docs/generated/frontend/index.html`](./generated/frontend/index.html)).
   - Регламент «Живой документации» (`Living Documentation Mandate`).

6. **[Управление серверами разработки (`make start` / `stop` / `restart` / `status`)](./server_management.md)**
   - Единые команды запуска, остановки, перезапуска и проверки статуса Backend (`:8000`) и Frontend (`:5173`) через [`Makefile`](../Makefile) и [`scripts/dev_servers.sh`](../scripts/dev_servers.sh).
   - Расположение логов (`logs/backend.log`, `logs/frontend.log`) и регламент `Server Lifecycle Mandate`.

7. **[Production-деплой на `https://trip.hevratit.co.il` (Docker + Nginx + Auto-Rollback)](./deployment_hetzner.md)**
   - Multi-stage [`Dockerfile`](../Dockerfile), [`docker-compose.prod.yml`](../docker-compose.prod.yml) и конфиг Nginx [`deploy/nginx/trip.hevratit.co.il.conf`](../deploy/nginx/trip.hevratit.co.il.conf).
   - Строгий 6-фазный SSH-пайплайн [`scripts/deploy.sh`](../scripts/deploy.sh) и верификатор [`scripts/post_deploy_verify.sh`](../scripts/post_deploy_verify.sh): прогон всех `Vitest` и `pytest` на образе-кандидате до остановки боевого контейнера, онлайн-бэкап SQLite и автоматический откат (`Auto-Rollback`) при сбое.
   - Команды эксплуатации: `make deploy`, `make deploy-verify`, `make deploy-rollback`, `make deploy-env`, `make deploy-seed-data`, `make pull-prod-data`.

---

## ⚙️ Вечные инженерные стандарты проекта

Правила разработки зафиксированы в корневом файле [`.antigravityrules`](../.antigravityrules) и продублированы в [`.agent/rules/engineering_standards.md`](../.agent/rules/engineering_standards.md). Любое изменение кода или формул обязано сопровождаться синхронным обновлением тестов (`make test`), файлов в `docs/` и пересборкой автосправочников (`make docs`).
