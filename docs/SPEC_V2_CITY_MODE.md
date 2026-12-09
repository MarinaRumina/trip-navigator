# TripPilot 2.0: City & Hybrid Edition — Архитектурная спецификация (ТЗ)

**Файл:** `docs/SPEC_V2_CITY_MODE.md`  
**Ветка разработки:** `feature/city-mode-v2`  
**Статус:** Approved for MVP Implementation  
**Базовый стек:** Python 3.11+ / FastAPI, SQLite (WAL mode), React + TypeScript + Tailwind CSS, Gemini API, Astral, Docker Compose.

---

## 1. Цели релиза и архитектурная концепция

Перевод `TripPilot` с линейной автомобильной модели (`OSRM`-цепочка точек) на гибридную архитектуру с поддержкой режима городских и комбинированных поездок (`trip_mode: "city" | "roadtrip"`), с сохранением обратной совместимости для прошлых поездок (Словакия 2026) и существующих модулей (мультивалютные расходы, Telegram-бот для чеков, расчет светового дня `Astral`, темы Dark/Light, локализация RU/HE с поддержкой LTR/RTL).

### Ключевые принципы v2.0:
1. **Сегментная маршрутизация вместо единой нитки:** маршрут дня строится как цепочка попарных переходов `Stop A -> RouteLeg A-B -> Stop B` с индивидуальным выбором транспорта (`walk` | `transit` | `taxi`) и вложенными транзитными точками (`via`).
2. **Контекстная карта выбранного Дня $N$:** разделение объектов на активный план дня, релевантные опции и отдельный приглушенный слой недоступных/закрытых/посещенных мест.
3. **Мультикатегорийность и принудительное обогащение:** любая точка может совмещать несколько категорий (например, старинное кафе = `food_snack` + `sight`), а ИИ-проверку расписания, ограничений доступа и истории можно вызвать принудительно для любого узла (включая перевалы, переходы и станции транспорта).
4. **Достоверная логистика из первоисточников:** автоимпорт реальных броней (перелеты, отели, билеты) из Gmail и Google Calendar с приоритетом над черновыми заметками, плюс верификация часов работы и времени последнего входа (`last_entry`) по официальным сайтам.
5. **Стабильный UX без скачков зума:** единое окно планирования (*Split-View* на десктопе / 3-уровневый *Bottom Sheet* на смартфоне) и лаконичный полевой режим «В поездке» (`Walk Mode`).

---

## 2. Инфраструктура, Деплой и Внешние API

### 2.1. Хостинг и окружение
* **Прод-сервер:** развертывание через `Docker Compose` на VPS за HTTPS-прокси (Cloudflare / Nginx) — наличие SSL обязательно для работы Browser Geolocation API (GPS), PWA Service Worker (офлайн-билеты) и Google OAuth 2.0 Redirect URIs.
* **Хранение данных:** персистентный Docker-volume для файла БД SQLite (`WAL`, `busy_timeout = 5000`) и директории `storage/tickets/` (кэш PDF и изображений QR-кодов).

### 2.2. Интеграции Google Cloud Platform
Проект в Google Cloud Console (OAuth Consent Screen в статусе **Testing** со списком разрешенных `Test users` — позволяет использовать `readonly`-скоупы почты и календаря для личной группы без внешнего аудита).

* **Подключаемые API:**
  1. `Maps JavaScript API` — основной городской рендер карты (векторные пины `AdvancedMarkerElement`, слои станций метро, фуникулеров, причалов).
  2. `Places API (New)` — живой поиск (`Autocomplete`), координаты, базовые часы работы (включая перерывы на сиесту), рейтинг, URL официального сайта.
  3. `Routes API` — попарный расчет переходов (`WALK`, `TRANSIT` с расписанием линий, `DRIVE`), полилайны и время в пути.
  4. `Elevation API` — расчет набора/сброса высоты на пеших сегментах.
  5. `Google Calendar API` (`calendar.readonly`) и `Gmail API` (`gmail.readonly`) — поиск и парсинг подтвержденных броней жилья, рейсов и билетов на даты поездки.
* **Контроль расходов API:** настройка квот и Budget Alerts в Google Cloud Console + агрессивное серверное кэширование результатов `Places`, `Routes` и `Elevation` в SQLite.
* **Резервный движок карт:** сохранение адаптера `Leaflet / OpenStreetMap` с возможностью переключения провайдера (`google` $\leftrightarrow$ `leaflet`) в настройках поездки или панели карты.

---

## 3. Авторизация и Управление участниками поездок

Разделение глобальной регистрации в системе и участия в конкретной поездке:
* **Аутентификация:** вход через `Sign in with Google` (проверка `id_token` на бэкенде FastAPI $\rightarrow$ выдача JWT в `httpOnly` cookie). Дополнительный фильтр `ALLOWED_EMAILS` в `.env` (или подтверждение администратором) блокирует посторонние аккаунты.
* **Членство в поездке (`trip_members`):**
  * Пользователь видит только те поездки, куда он добавлен.
  * Роли: `owner` (полный доступ и управление составом), `editor` (редактирование маршрута, билетов, расходов), `viewer` (просмотр маршрута онлайн).
  * Модуль мультивалютных расходов делит траты строго между участниками текущей поездки.
  * Миграция v1 $\rightarrow$ v2 маппит старые записи `device_profiles` на реальные `user_id`.

---

## 4. Каналы импорта и ввода данных

1. **Автоимпорт броней из Gmail и Google Calendar (`Booking Sync`):**
   * Запрос событий календаря и писем с вложениями в окне дат поездки (плюс запас по датам покупки билетов) по фильтрам бронирований (`Booking.com`, `Agoda`, `Airbnb`, авиакомпании, `Trenitalia`, билетные кассы).
   * Извлечение через Gemini структурированного JSON: тип брони (`flight`, `accommodation`, `train`, `event_ticket`), точное название, адрес/координаты, даты и время `check-in / check-out` или вылета/прилета, код брони (PNR), стоимость и вложенные файлы PDF/QR.
   * **Приоритет подтвержденных броней:** жилье со статусом `confirmed_booking` автоматически привязывается к соответствующим ночам поездки как точка старта/финиша дня. Если на эти даты в черновиках значился другой отель, интерфейс выводит предупреждение о конфликте с предложением заменить черновик подтвержденной бронью.
   * Альтернативный вход для чужих писем: пересылка письма или PDF-файла в Telegram-бота поездки.
2. **Синхронизация со списком сохраненных мест Google Maps:**
   * Импорт по публичной ссылке папки («Поделиться списком») с сохранением пользовательских заметок из Google Maps.
   * Кнопка `Обновить список` догружает только новые точки (дельта по `google_place_id` / координатам), не затирая изменения в существующих карточках.
3. **Ручной ввод и поиск внутри приложения:**
   * Поисковая строка с `Google Places Autocomplete`.
   * Установка произвольного пина тапом по карте («Точка на карте») для видовых площадок, троп, перевалов или переулков без карточки в Google.
4. **Быстрый шеринг через Telegram-бота:** отправка ссылки из мобильного приложения Google Maps сразу добавляет точку в пул «Опции» активной поездки.

---

## 5. Мультикатегорийная модель мест и Матрица ИИ-обогащения

### 5.1. Изоляция текстовых и логистических полей
Чтобы исключить взаимную перезапись данных разными функциями (проблема v1.0), карточка `Place` хранит 4 строго разделенных блока:
1. `user_notes` — личные заметки пользователя (из списка Google Maps или введенные вручную). Никогда не изменяются автоматикой.
2. `logistics_json` — расписание по дням недели (с поддержкой двойных интервалов сиесты), `last_entry_offset_min`, выходные дни, погодные/сезонные/ночные ограничения доступа, цены и URL официальной кассы. Ручная правка любого поля добавляет ключ в `locked_fields_json`, защищая его от перезаписи агентом.
3. `ai_practical_tips` — краткая прикладная выжимка (2–4 пункта: правила входа, гардероб/рюкзаки, где вход без очереди, лучший ракурс и время света, что попробовать в меню).
4. `ai_story` — развернутый историко-культурный рассказ ИИ-гида для чтения и TTS-озвучки на месте.

### 5.2. Справочник категорий (многие-ко-многим) и Матрица обогащения

Точка может иметь **несколько категорий одновременно** (например, `["food_snack", "sight"]` для исторического кафе или `["entertainment", "sight"]` для оперного театра). При совмещении категорий карточка объединяет их UI-панели, отображается на всех соответствующих слоях карты, а автообогащение срабатывает по **наиболее высокому приоритету** из назначенных категорий.

| Код категории | Назначение / Примеры | Слой на карте | Авто-запрос Google Places | Авто-агент логистики (оф. сайт, `last_entry`, ограничения) | Авто-генерация ИИ-гида (`tips` / `story`) | Принудительный вызов ИИ по кнопке `[✨]` |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **`sight`** | Музеи, храмы, руины, дворцы, парки | План / Опции | Да | **Да (авто)** | `tips` — авто; `story` — для точек в плане или по клику | Полный (логистика + история) |
| **`entertainment`** | Театры, концерты, шоу, выставки | План / Опции / Развлечения | Да | **Да (авто: сеансы, билеты)** | `tips` — авто; `story` — по клику | Полный |
| **`viewpoint`** | Смотровые площадки, фото-споты | План / Опции | Координаты + базовые данные | По умолчанию нет (кроме платных террас) | `tips` (ракурс, свет/закат) — авто для точек в плане | Полный (проверка закрытия калиток + история) |
| **`food_meal`** | Рестораны, траттории, пиццерии (обед/ужин) | Еда (`🍕`) | Да (часы, сиеста, сайт, рейтинг) | Нет | Короткий гастро-профиль (1–2 строки: специалитет) | Проверка условий бронирования + история места |
| **`food_snack`** | Кофейни, кондитерские, джелатерии, стритфуд | Еда (`☕`) | Да (часы, сиеста, рейтинг) | Нет | Короткий гастро-профиль (что брать) | Проверка расписания + история места |
| **`shopping`** | Магазины, рынки, ремесленные лавки | Покупки | Да (часы, сиеста) | Нет | Нет | Проверка расписания и нюансов |
| **`road_pass`** | Перевалы, закрываемые лестницы, тропы, туннели | Инфраструктура / Маршрут | Только геометрия / координаты | Авто — если помечен флагом `seasonal_or_gated` | Нет | **Проверка перекрытий** (погода, сезон, ночь) + справка |
| **`transport`** | Вокзалы, метро, фуникулеры, причалы, парковки | Транспорт | Базовые данные станции | Нет (берется из Routes API на сегменте) | Нет | **Проверка первого/последнего рейса**, интервалов и сбоев |
| **`luggage`** | Камеры хранения багажа | Инфраструктура | Да (часы работы) | Нет | Нет | Проверка условий приема и цен |
| **`toilet`** | Общественные туалеты (ручные + OSM Overpass) | Туалеты | Базовые часы / статус | Нет | Нет | Доступно, но по умолчанию скрыто в меню `...` |
| *Роль `via` без категорий* | Чистая транзитная точка («пройти по этой улице») | Маршрут (мелкий узел) | Только координаты | Нет | Нет | **Доступно вручную:** превратить в полноценную точку и загрузить инфо |

---

## 6. Схема базы данных (SQLite WAL — Миграция v2.0)

Существующие таблицы `expenses`, `exchange_rates`, `audit_logs` сохраняются и связываются с `users` и `trips`. Ниже — новые и модернизируемые таблицы.

```sql
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 1. Пользователи (Google OAuth)
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    google_sub TEXT UNIQUE NOT NULL,
    email TEXT UNIQUE NOT NULL,
    display_name TEXT NOT NULL,
    avatar_url TEXT,
    google_refresh_token_enc TEXT,          -- Опционально (зашифровано) для синхронизации Gmail/Calendar
    preferred_lang TEXT DEFAULT 'ru',       -- 'ru' | 'he' | 'en'
    is_approved INTEGER DEFAULT 1,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 2. Поездки (расширение таблицы trips)
CREATE TABLE IF NOT EXISTS trips (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    trip_mode TEXT NOT NULL DEFAULT 'city', -- 'city' | 'roadtrip'
    map_provider TEXT NOT NULL DEFAULT 'google', -- 'google' | 'leaflet'
    base_city_name TEXT,
    base_lat REAL,
    base_lng REAL,
    timezone TEXT NOT NULL DEFAULT 'Europe/Rome',
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    default_currency TEXT DEFAULT 'EUR',
    google_saved_list_url TEXT,
    last_list_sync_at DATETIME,
    last_booking_sync_at DATETIME,
    created_by INTEGER REFERENCES users(id),
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 3. Участники конкретной поездки
CREATE TABLE IF NOT EXISTS trip_members (
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'editor',    -- 'owner' | 'editor' | 'viewer'
    invite_token TEXT,
    joined_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (trip_id, user_id)
);

-- 4. Подтвержденные брони (жилье, перелеты, поезда из Gmail/Calendar или вручную)
CREATE TABLE IF NOT EXISTS bookings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    booking_type TEXT NOT NULL,             -- 'accommodation' | 'flight' | 'train' | 'ferry' | 'other'
    status TEXT NOT NULL DEFAULT 'confirmed', -- 'confirmed' | 'draft' | 'cancelled'
    source TEXT NOT NULL DEFAULT 'manual',  -- 'gmail' | 'gcal' | 'telegram' | 'manual'
    source_message_id TEXT,                 -- Дедупликация при повторном импорте
    title TEXT NOT NULL,                    -- Напр., точное название апартаментов или рейс Wizz Air
    confirmation_code TEXT,
    provider_name TEXT,                     -- Booking.com, Wizz Air, Trenitalia...
    address TEXT,
    lat REAL,
    lng REAL,
    google_place_id TEXT,
    start_datetime DATETIME NOT NULL,       -- Check-in или вылет
    end_datetime DATETIME,                  -- Check-out или прилет
    price_amount REAL,
    price_currency TEXT,
    attachment_path TEXT,                   -- Локальный путь к PDF/QR ваучера
    external_url TEXT,
    raw_extracted_json TEXT,
    notes TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 5. Дни поездки
CREATE TABLE IF NOT EXISTS trip_days (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    day_number INTEGER NOT NULL,            -- 1, 2, 3...
    trip_date DATE NOT NULL,
    title TEXT,                             -- Напр., "Исторический центр" или "Геркуланум и Салерно"
    day_start_time TEXT DEFAULT '09:30',    -- HH:MM
    start_booking_id INTEGER REFERENCES bookings(id), -- Авто-привязка утреннего отеля/рейса
    end_booking_id INTEGER REFERENCES bookings(id),   -- Авто-привязка вечернего отеля/рейса
    weather_cache_json TEXT,                -- Почасовой прогноз базового города + время заката (Astral)
    weather_updated_at DATETIME,
    UNIQUE(trip_id, day_number),
    UNIQUE(trip_id, trip_date)
);

-- 6. Универсальный справочник мест поездки (План + Пул опций + Инфраструктура)
CREATE TABLE IF NOT EXISTS places (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    google_place_id TEXT,
    name TEXT NOT NULL,
    local_name TEXT,                        -- Итальянское/местное название для поиска и вывесок
    address TEXT,
    lat REAL NOT NULL,
    lng REAL NOT NULL,
    environment TEXT DEFAULT 'mixed',       -- 'indoor' | 'outdoor' | 'mixed'
    default_duration_min INTEGER DEFAULT 60,
    official_website TEXT,
    google_maps_url TEXT,
    photo_url TEXT,

    -- Изолированные блоки данных (никогда не перезаписывают друг друга)
    user_notes TEXT,                        -- Личные заметки (неприкосновенны для ИИ)
    logistics_json TEXT,                    -- Часы по дням, сиеста, last_entry_min, ограничения погоды/ночи, цены
    locked_fields_json TEXT DEFAULT '[]',   -- Список ключей, измененных вручную (защита от перезаписи)
    ai_practical_tips TEXT,                 -- Краткая шпаргалка (вход, ракурс, гастро-совет)
    ai_story TEXT,                          -- Полный рассказ ИИ-гида для чтения/озвучки

    verification_source TEXT DEFAULT 'none',-- 'none' | 'google_places' | 'official_site_ai' | 'user_manual'
    ai_verified_at DATETIME,

    -- Глобальный статус посещения в рамках всей поездки
    visit_status TEXT DEFAULT 'unvisited',  -- 'unvisited' | 'visited' | 'skipped'
    visited_at DATETIME,
    visited_on_day_id INTEGER REFERENCES trip_days(id),

    source TEXT DEFAULT 'manual',           -- 'google_list' | 'search' | 'map_pin' | 'telegram' | 'osm'
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- 7. Мультикатегории точек (связь многие-ко-многим)
CREATE TABLE IF NOT EXISTS place_categories (
    place_id INTEGER NOT NULL REFERENCES places(id) ON DELETE CASCADE,
    category TEXT NOT NULL,                 -- 'sight'|'viewpoint'|'entertainment'|'food_meal'|'food_snack'|
                                            -- 'shopping'|'transport'|'road_pass'|'toilet'|'luggage'
    is_primary INTEGER DEFAULT 0,           -- Определяет главную иконку пина, если категорий несколько
    PRIMARY KEY (place_id, category)
);

-- 8. Упорядоченные остановки в плане конкретного дня (всё, чего нет здесь — лежит в слое "Опции")
CREATE TABLE IF NOT EXISTS day_stops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day_id INTEGER NOT NULL REFERENCES trip_days(id) ON DELETE CASCADE,
    place_id INTEGER REFERENCES places(id) ON DELETE CASCADE,
    booking_id INTEGER REFERENCES bookings(id) ON DELETE CASCADE, -- Для якорных точек отеля/аэропорта
    order_index INTEGER NOT NULL,           -- Порядок посещения: 0, 1, 2...
    stop_role TEXT DEFAULT 'visit',         -- 'anchor_start' | 'visit' | 'meal' | 'anchor_end'
    planned_duration_min INTEGER DEFAULT 60,
    fixed_time_slot TEXT,                   -- HH:MM (если куплен билет на точное время)
    calculated_eta TEXT,                    -- HH:MM (авторасчет)
    calculated_etd TEXT,                    -- HH:MM (время выхода к следующей точке)
    local_weather_json TEXT,                -- Заполняется автоматически, если точка > 10 км от базы
    validation_warnings_json TEXT DEFAULT '[]' -- Конфликты: closed, siesta, missed_last_entry, rain_outdoor, already_visited
);

-- 9. Попарные переходы между соседними точками дня (Legs)
CREATE TABLE IF NOT EXISTS route_legs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    day_id INTEGER NOT NULL REFERENCES trip_days(id) ON DELETE CASCADE,
    from_stop_id INTEGER NOT NULL REFERENCES day_stops(id) ON DELETE CASCADE,
    to_stop_id INTEGER NOT NULL REFERENCES day_stops(id) ON DELETE CASCADE,
    transport_mode TEXT NOT NULL DEFAULT 'walk', -- 'walk' | 'transit' | 'taxi'
    duration_min INTEGER,
    distance_m INTEGER,
    elevation_gain_m INTEGER,               -- Набор высоты (подсветка крутых подъемов в гору)
    encoded_polyline TEXT,
    transit_details_json TEXT,              -- Линии метро/фуникулера/поезда, время первого и последнего рейса
    leg_warnings_json TEXT DEFAULT '[]',    -- Напр., "После последнего поезда Circumvesuviana", "Перевал закрыт"
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(from_stop_id, to_stop_id)
);

-- 10. Вложенные транзитные точки внутри перехода (via-waypoints)
CREATE TABLE IF NOT EXISTS leg_via_points (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    leg_id INTEGER NOT NULL REFERENCES route_legs(id) ON DELETE CASCADE,
    place_id INTEGER NOT NULL REFERENCES places(id) ON DELETE CASCADE, -- Полноценный Place с правом вызвать [✨ Инфо]
    order_index INTEGER NOT NULL,
    pause_duration_min INTEGER DEFAULT 0    -- 0 мин для чистого прохода, 5-15 мин для фото на смотровой
);

-- 11. Хранилище билетов (Ticket Vault с офлайн-кэшированием)
CREATE TABLE IF NOT EXISTS tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    trip_id INTEGER NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    place_id INTEGER NOT NULL REFERENCES places(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'not_required', -- 'not_required' | 'need_to_buy' | 'purchased'
    slot_date DATE,
    slot_time TEXT,                         -- HH:MM
    cost_amount REAL,
    cost_currency TEXT DEFAULT 'EUR',
    expense_id INTEGER,                     -- Связь с записью в таблице расходов TripPilot
    booking_url TEXT,                       -- Ссылка на официальную кассу или бронь
    file_path TEXT,                         -- Локальный PDF или PNG/JPG с QR-кодом
    qr_payload TEXT,                        -- Распознанная строка QR для мгновенного рендера офлайн
    notes TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
```

---

## 7. Бизнес-логика Карты, Слоев и Движка валидации

### 7.1. Контекстная фильтрация слоев в выбранный День $N$
1. **План на день (`Plan Layer`, вкл. по умолчанию):** все `day_stops` выбранного дня (пронумерованные маркеры `1..K`) + якорные точки активного жилья (`start_booking_id` / `end_booking_id`) и рейсов этого дня. В день смены апартаментов автоматически отображаются утренний отель выезда, вечерний отель заезда и предложение включить слой камер хранения багажа (`luggage`).
2. **Актуальные опции (`Active Options Layer`, вкл. по умолчанию):** точки с категориями `sight`, `viewpoint`, `entertainment`, которые:
   * не стоят в плане выбранного дня;
   * имеют `visit_status == 'unvisited'`;
   * **открыты** в дату/день недели Дня $N$;
   * не имеют критического погодного/сезонного запрета в этот день.
3. **Неактуальные и закрытые (`Muted / Inactive Layer`, выкл. по умолчанию):** приглушенные серые пины с коротким бейджем причины:
   * `Закрыто` (выходной день по расписанию);
   * `Дождь / Закрыт проход` (`outdoor`-локация или закрытый перевал/парк при ливне/шторме);
   * `✓ День X` (уже посещено в один из предыдущих дней).
4. **Категорийные слои (`Food: Meal / Snack`, `Shopping`, `Transport`, `Toilets`, `Luggage`):** независимые тумблеры. Мультикатегорийная точка видна на карте, пока включен **хотя бы один** из принадлежащих ей слоев. На пине такой точки рендерится основная иконка + мини-индикатор второй категории.
5. **Линия маршрута (`Route Layer`):** составная линия из `route_legs` дня с визуальным кодированием: пунктир (пешком), сплошная контрастная линия с бейджами линий (общественный транспорт), отдельная цветовая линия (такси/авто).

### 7.2. Контроллер зума (фикс проблемы v1.0)
* Запрещены реактивные `useEffect(() => map.fitBounds(...), [places, selectedId])`.
* `fitBounds` вызывается **только** при переключении вкладки дня (`day_id`) или по явному нажатию кнопки `[⛶ Показать весь день]`.
* Клик по пину на карте открывает карточку без изменения уровня зума.
* Клик по элементу списка делает мягкий `panTo`; зум увеличивается до уличного уровня (`15–16`) только если текущий зум был обзорным (`< 14`).

### 7.3. Каскадный пересчет таймлайна и Валидатор конфликтов
При изменении времени старта дня, длительности остановки, порядка точек или режима транспорта на любом `Leg` запускается каскадный пересчет `ETA / ETD`:
* **Проверка 1 (Окно работы и сиеста):** попадает ли интервал `[ETA, ETD]` в рабочие часы объекта на эту дату и не пересекает ли дневной перерыв (например, `13:30–16:00`).
* **Проверка 2 (Последний вход — `Last Entry`):** `ETA <= (ClosingTime - last_entry_offset_min)`. Если музей работает до `19:00`, а последний вход в `18:00`, прибытие в `18:10` помечается как критическая ошибка.
* **Проверка 3 (Доступность сегмента и транспорта):** проверка часов курсирования общественного транспорта на сегменте `TRANSIT` (предупреждение о последнем поезде/фуникулере) и открытости транзитных `via`-точек (ночное/погодное закрытие ворот, парков, перевалов), а также подсветка пеших подъемов с набором высоты `> 60 м`.
* **Проверка 4 (Кросс-дневной статус):** если точка в плане Дня 4 получает статус `visited` в День 2 (вручную или через геофенсинг), в таймлайне Дня 4 карточка помечается плашкой: *«🔄 Уже посещено в День 2 — перестройте участок»*.

### 7.4. Генератор точечных решений при конфликте
Под проблемной точкой в таймлайне выводятся кнопки быстрых действий, рассчитанные конкретно для этого узла:
1. **Ускорить переход:** если замена `walk` $\rightarrow$ `taxi` или `transit` на предыдущем сегменте позволяет успеть до `last_entry` / сиесты — показать кнопку `[Сменить переход на Такси (-25 мин, успеете к 16:45)]`.
2. **Рокировка внутри дня:** если соседняя точка в плане открыта дольше — предложить `[Поменять местами с точкой #N]`.
3. **Замена из пула опций:** подобрать 2–3 ближайшие точки из слоя «Актуальные опции», которые открыты в это время, подходят по погоде (`indoor` при дожде) и близки по длительности.

### 7.5. Живая навигация «Только следующий шаг»
Кнопка `[🧭 В путь]` у любой точки или текущего сегмента формирует Deep Link в нативное приложение Google Maps:
* `origin` = текущие GPS-координаты смартфона (не предыдущая точка по плану);
* `destination` = координаты целевой точки (`google_place_id` + `lat,lng`);
* `waypoints` = координаты всех `leg_via_points` данного перехода;
* `travelmode` = выбранный на этом сегменте режим (`walking` | `transit` | `driving`).

---

## 8. Погода и Световой день

* **Городская шкала дня:** в шапке дня отображается компактная почасовая лента погоды базового города (`09:00`, `12:00`, `15:00`, `18:00`, `21:00` — температура, осадки, ветер) + точное время сумерек и заката через `Astral`.
* **Выездные локации:** если `day_stop` удален от `base_lat/lng` более чем на `10 км` или отличается по высоте более чем на `300 м` (выезды в Геркуланум, к Везувию, в Салерно), для этого блока таймлайна автоматически подтягивается и выводится локальный бейдж погоды на час `ETA`.

---

## 9. Требования к UX/UI и структура экранов

1. **Режим планирования (Desktop Split-View / Mobile 3-Snap Bottom Sheet):**
   * Верхняя панель: выбор Дня (`Обзор`, `День 1`, `День 2`...), почасовая лента погоды + закат, переключатель `Планирование` $\leftrightarrow$ `В поездке`.
   * Горизонтальная лента чипсов-слоев поверх верха карты + иконка выбора движка карты (`G` / `OSM`) и кнопка `[⛶ Весь день]`.
   * Панель списка с двумя быстрыми вкладками: **`Маршрут дня`** (карточки `Stop` и `Leg` с Drag-and-Drop) и **`Пул опций`** (с фильтрами по категориям и поиском/`+ Добавить место`).
   * Карточка деталей места открывается поверх боковой панели / в шторке без ухода с карты: содержит переключатель категорий, блоки `Мои заметки`, `Часы и Билеты (Ticket Vault)`, `Шпаргалка`, `История ИИ-гида (с аудио)` и кнопки `[✨ Проверить расписание/ограничения]` и `[📖 Загрузить историю]`.
2. **Полевой режим «В поездке» (`Walk Mode`):**
   * Скрывает редакторы и второстепенные настройки.
   * Крупная карточка текущего/следующего шага с обратным отсчетом до `last_entry` или заката.
   * Четыре главные кнопки под один палец: **`[🧭 Навигация]`**, **`[🎟️ Билет / QR (Офлайн)]`**, **`[🎧 Аудио-гид]`**, **`[✓ Посещено]`**.
   * Плавающая кнопка **`[⏱️ Свободный час / Что рядом?]`** — фильтрует собственные «Опции» и «Еду/Кофе» в радиусе 15 минут пешком от текущего GPS, которые открыты прямо сейчас.

---

## 10. Структура модулей в репозитории (`TripPilot 2.0`)

Архитектура строго опирается на действующую структуру проекта `trip-navigator` (`File-First + изолированный SQLite WAL в data/trips/{trip_slug}/trip.db` + глобальная БД пользователей `data/trips/users.db`) и принцип **SRP / No God Files** (ориентир до 200–250 строк на модуль, без монолитных файлов).

```text
trip-navigator/
├── Makefile                                     # Единые команды: make test, make docs, make start/stop/status
├── docker-compose.yml                           # Оркестрация контейнеров и персистентных volume
├── data/
│   └── trips/
│       ├── users.db                             # Глобальная SQLite WAL БД аккаунтов (user_accounts, trip_members)
│       ├── slovakia-2026/                       # Поездка v1 (trip_mode = 'roadtrip', полная обратная совместимость)
│       └── {city_trip_slug}/                    # Поездка v2 (trip_mode = 'city' | 'roadtrip')
│           ├── trip.db                          # Изолированная SQLite WAL БД конкретной поездки
│           ├── context.md                       # Контекст поездки и правила маршрутизации
│           ├── places/                          # Индивидуальные Markdown-гиды ({place_slug}.md)
│           ├── uploads/                         # Фотографии локаций
│           └── tickets/                         # Локальное хранилище PDF и QR-изображений (Ticket Vault)
├── backend/
│   ├── app/
│   │   ├── main.py                              # Инициализация FastAPI, lifespan и подключение роутеров
│   │   ├── config.py                            # Пути data/trips/{trip_slug}/, переменные окружения, константы
│   │   ├── database.py                          # Пул движков SQLAlchemy (WAL) для trip.db и users.db
│   │   ├── migrations_v2.py                     # Идемпотентная миграция схемы SQLite v1 -> v2 (с .v1.bak и сохранением roadtrip)
│   │   ├── models.py                            # Базовые ORM-модели v1 + разделение GlobalBase / TripBase
│   │   ├── models_v2.py                         # ORM-модели v2 (TripMember, GoogleApiUsage, Booking, TripDay, DayStop, RouteLeg, LegViaPoint, PlaceCategory, Ticket, GoogleApiCache)
│   │   ├── schemas.py                           # Базовые Pydantic-схемы v1
│   │   ├── place_logistics_schemas.py           # Матрица мультикатегорий, PlaceLogistics с сиестой и merge_logistics_respecting_locks
│   │   ├── schemas_v2.py                        # Pydantic-схемы v2 (брони, сегменты Legs, участники, билеты)
│   │   ├── weather_schemas.py                   # Pydantic-схемы погодного радара и сводок
│   │   ├── routers/
│   │   │   ├── auth.py                          # Google OAuth 2.0 (ALLOWED_EMAILS, is_approved, offline consent + encrypted refresh_token)
│   │   │   ├── trips.py                         # CRUD поездок (trip_mode, map_provider, авто-роль owner), KML-импорт, stats-export
│   │   │   ├── trip_members.py                  # Участники поездки и роли (owner / editor / viewer, invite_token)
│   │   │   ├── bookings.py                      # CRUD броней, автоимпорт Gmail/Calendar (/sync-google) и PDF/текста (/import-document)
│   │   │   ├── places.py                        # CRUD точек, слои (PlaceLayer), мультикатегории, матрица автообогащения, map_pin
│   │   │   ├── places_v2.py                     # Google Search, Autocomplete (session_token), дельта-импорт списков (/sync-google-list) и ForceEnrich
│   │   │   ├── itinerary_v2.py                  # Дни (trip_days), остановки (day_stops), попарные route_legs, via, DayContextMapLayers и nearby-now
│   │   │   ├── routing.py                       # Автомобильный роутер v1 (OSRM, What-If, 2-opt unloop, hotel-links)
│   │   │   ├── route_groups.py                  # Непрерывные участки маршрута (RouteSegmentGroup)
│   │   │   ├── tickets.py                       # Ticket Vault: CRUD билетов, загрузка/офлайн-раздача PDF/QR, связь с Expense и fixed_time_slot
│   │   │   ├── expenses.py                      # Мультивалютные расходы (EUR/USD/ILS, payment_date) с делением и балансом по trip_members
│   │   │   ├── ai.py                            # Чат штурмана и генерация/дополнение гидов
│   │   │   ├── geo.py                           # GPS-консенсус, Stay-Point детектор, парковки, reverse-geocode
│   │   │   └── weather.py                       # Почасовой радар Open-Meteo, сводки и настройки Telegram-бота
│   │   └── services/
│   │       ├── quota_guard.py                   # Жесткий предохранитель дневных квот GCP (google_api_cache + google_api_usage Hard Cap 429)
│   │       ├── oauth_crypto.py                  # Шифрование refresh_token (PBKDF2 + HMAC-SHA256) и обмен OAuth code для Gmail/Calendar
│   │       ├── google_maps_service.py           # Клиент Places API (New): Search, Details и Autocomplete (sessionToken) с X-Goog-FieldMask
│   │       ├── google_routes_service.py         # Клиент Routes API v2 (computeRoutes), бакетированный кэш, уклон >60м и Haversine-фоллбэк
│   │       ├── booking_sync_service.py          # Чтение Gmail/Calendar/PDF, дедупликация до LLM, расстановка отелей и детектор конфликтов
│   │       ├── google_list_sync.py              # Неразрушающий дельта-импорт списков сохраненных мест Google Maps и порог массовой загрузки
│   │       ├── logistics_agent.py               # Скрапинг оф. сайтов + верификация часов, сиесты, last_entry и перекрытий с защитой locked_fields
│   │       ├── timeline_engine.py               # Каскадный расчет ETA/ETD по цепочке Stop->Leg->Stop, 5 валидаторов конфликтов и suggested_fixes
│   │       ├── city_weather_and_layers.py       # Городская и выездная погода (>10 км / >300 м), Astral, фильтрация слоев Дня N и радар nearby-now
│   │       ├── qr_ticket_service.py             # Хранение и валидация файлов ваучеров, связка с expenses и синхронизация fixed_time_slot
│   │       ├── gemini_agent.py                  # Ядро вызовов Gemini / Vertex AI / Groq fallback
│   │       ├── place_context.py                 # Промпты ИИ-гида (разделение на ai_practical_tips и ai_story)
│   │       ├── place_metadata.py                # Пакетное обогащение метаданных, цен и WC/Coffee
│   │       ├── place_layers.py                  # Сидинг системных слоев и маппинг мультикатегорий v2
│   │       ├── routing.py                       # Линейный OSRM-маршрутизатор для поездок с trip_mode = 'roadtrip'
│   │       ├── context_routing.py               # Правила коридоров и обхода автобанов из context.md
│   │       ├── elevation_walking.py             # Кэш высот Open-Meteo и расчет уклонов на пеших сегментах
│   │       ├── geo_insert.py                    # Гео-вставка по минимальному крюку и 2-opt оптимизация
│   │       ├── geo_tracker.py                   # Мульти-девайс GPS-консенсус и Stay-Point кластеризация
│   │       ├── kml_importer.py                  # Импорт KML-карт (для roadtrip и архивных маршрутов)
│   │       ├── kml_branches_and_parking.py      # Анализ веток и связок «Парковка -> Объект»
│   │       ├── weather_service.py               # Городская почасовая шкала и выездная погода (>10 км / >300 м) + Astral
│   │       └── notifications.py                 # Утренние/вечерние сводки и интеграция с Telegram Bot API
│   └── tests/
│       ├── test_database.py                     # Базовые тесты WAL, сидинга и CRUD
│       ├── test_migrations_v2.py                # [NEW] Тесты миграции v1 -> v2 и сохранности поездки slovakia-2026
│       ├── test_auth_and_members.py             # [NEW] Тесты Google OAuth, JWT cookie и ролей trip_members
│       ├── test_bookings_and_imports.py         # [NEW] Тесты парсинга броней Gmail/GCal и синхронизации Google Lists
│       ├── test_city_timeline_and_legs.py       # [NEW] Тесты цепочки Stop->Leg->Stop, сиесты, last_entry и генератора решений
│       ├── test_places_multicategory_ai.py      # [NEW] Тесты мультикатегорий, изоляции 4 текстовых блоков и locked_fields
│       ├── test_tickets_vault.py                # [NEW] Тесты Ticket Vault, QR payload и связки с расходами
│       ├── test_api_routers.py                  # Интеграционные тесты существующих REST-эндпоинтов
│       ├── test_routing.py                      # Тесты автомобильного роутера OSRM (roadtrip)
│       ├── test_kml_importer.py                 # Тесты KML-импортера
│       ├── test_gemini_agent.py                 # Тесты ИИ-клиента и резервных моделей
│       ├── test_geo_tracker.py                  # Тесты GPS-трекера и Nominatim
│       └── test_weather_and_briefing.py         # Тесты погоды Open-Meteo и Telegram-сводок
├── frontend/
│   └── src/
│       ├── App.tsx                              # Корневой координатор состояния (переключение roadtrip / city / walkmode)
│       ├── api.ts                               # Базовый REST-клиент v1
│       ├── services/                            # [NEW] Модульные API-клиенты для доменов v2
│       │   ├── cityItineraryApi.ts              # Запросы trip_days, day_stops, route_legs, via-точек и валидации
│       │   ├── bookingsAndImportsApi.ts         # Запросы синхронизации Gmail/Calendar, Google Lists и Places Autocomplete
│       │   └── ticketsApi.ts                    # Запросы Ticket Vault и офлайн-кэша билетов
│       ├── types.ts                             # Базовые TypeScript-интерфейсы v1
│       ├── types/
│       │   └── cityMode.ts                      # [NEW] Строгие типы v2 (TripMode, Booking, RouteLeg, Ticket, PlaceCategory)
│       ├── hooks/
│       │   ├── useThemeAndDirection.ts          # Управление темой Light/Dark и направлением LTR/RTL (ru/he)
│       │   ├── useGeoTracker.ts                 # Отслеживание GPS-координат смартфона
│       │   ├── useMapZoomLock.ts                # [NEW] Контроллер стабильного зума (fitBounds только по смене дня или кнопке)
│       │   ├── useOfflineTicketsCache.ts        # [NEW] Кэширование PDF и QR-билетов в Cache Storage / IndexedDB для авиарежима
│       │   ├── useAiTasks.ts                    # Фоновый менеджер ИИ-задач и уведомлений
│       │   ├── useParkingTimer.ts               # Таймер парковки (для roadtrip)
│       │   └── useSpeechGuide.ts                # Синтез речи TTS для чтения ai_story
│       ├── utils/
│       │   ├── navigationLinks.ts               # Генератор Deep Links (включая живой шаг GPS -> via -> destination с travelmode)
│       │   ├── cityLayerFilters.ts              # [NEW] Чистые функции фильтрации слоев Дня N (Plan / Active Options / Muted)
│       │   ├── gastroCheatSheet.ts              # Гастро-шпаргалка для точек еды
│       │   └── env.ts                           # Определение окружения
│       ├── i18n/
│       │   └── translations.ts                  # Словари локализации RU (LTR) и HE (RTL) без эмодзи
│       ├── components/
│       │   ├── HeaderBar.tsx                    # Верхняя панель инструментов, выбор поездки и профиль UserMenuPopover
│       │   ├── MapView.tsx                      # Существующий фасад карты (интегрируемый с провайдерами Google / Leaflet)
│       │   ├── MapViewportController.tsx        # Контроллер камеры без реактивных авто-скачков зума
│       │   ├── DayTimelineSheet.tsx             # Боковая панель (Split-View) / мобильная шторка (Bottom Sheet)
│       │   ├── DayStopCard.tsx                  # Карточка остановки таймлайна
│       │   ├── ConflictDecisionCard.tsx         # Базовая карточка разрешения конфликтов
│       │   ├── PlaceCardModal.tsx               # Модальное окно / шторка деталей локации
│       │   ├── CityModeWorkspace.tsx            # Единое рабочее пространство City Mode (постоянно смонтированная карта + Split-View / 3-snap Bottom Sheet)
│       │   ├── hub/                             # Стартовый хаб поездок, архив и двухшаговый Визард создания поездки
│       │   │   ├── TripHubView.tsx              # Экран Trip Hub на фоне карты (активные/будущие поездки и Архив прошлых поездок)
│       │   │   └── CreateTripWizardModal.tsx    # 2-шаговый визард (параметры + автопоиск города -> импорт Google List / KML-KMZ / Броней)
│       │   ├── map/                             # Подкомпоненты гибридного движка карт v2
│       │   │   ├── MapViewport.tsx              # Постоянно смонтированный фасад карты с мягким фоллбэком Google Maps -> Leaflet
│       │   │   ├── GoogleMapAdapter.tsx         # Адаптер Google Maps JS API + векторные мультикатегорийные пины
│       │   │   ├── LeafletCityMapAdapter.tsx    # Адаптер Leaflet/OSM с кодированием полилайнов и строгим замком зума
│       │   │   ├── CategoryIconBadge.tsx        # SVG-справочник категорий Lucide (Zero Emoji) и генератор HTML маркеров
│       │   │   └── CityLayerChipsBar.tsx        # Горизонтальная лента чипсов слоев Дня N + переключатель G/OSM + [Весь день]
│       │   ├── itinerary/                       # Подкомпоненты сегментного городского маршрута
│       │   │   ├── CityDayTopBar.tsx            # Шапка дня: дни, почасовая погода + Astral закат, индикатор переезда/багажа, Walk Mode
│       │   │   ├── CityDayTimelineTab.tsx       # Цепочка Stop -> RouteLeg -> Stop с Drag-and-Drop, слотами и выездной погодой
│       │   │   ├── RouteLegCard.tsx             # Карточка перехода A->B (Walk / Transit / Taxi, набор высоты, линии метро, via-точки)
│       │   │   ├── CityConflictActions.tsx      # Точечные кнопки решений (смена на Такси, рокировка точек, замена из Опций)
│       │   │   ├── OptionsPoolTab.tsx           # Вкладка «Пул опций» с Places Autocomplete (единый session_token) и пином на карте
│       │   │   └── TripImportsAndMembersModal.tsx # Синхронизация списков Google Maps, броней Gmail/Calendar/PDF и участников trip_members
│       │   ├── place/                           # Изолированные блоки карточки места v2
│       │   │   ├── PlaceDetailSheet.tsx         # Оверлей карточки места (мультикатегории, user_notes, замки locked_fields, ForceEnrich, TTS)
│       │   │   └── TicketVaultBlock.tsx         # Управление билетами, загрузка PDF/QR и офлайн-просмотр из Cache Storage API
│       │   └── walkmode/                        # Полевой интерфейс «В поездке» (Walk Mode)
│       │       ├── WalkModeHUD.tsx              # Крупный экран текущего шага с таймером до last_entry / заката и 4 кнопками под один палец
│       │       └── NearbyFreeHourModal.tsx      # Модальное окно «Свободный час / Что открыто рядом (15 мин пешком)»
│       └── __tests__/
│           ├── utils_and_hooks.test.tsx         # Существующие тесты утилит и хуков
│           ├── components.test.tsx              # Существующие тесты UI-компонентов (roadtrip)
│           ├── city_layers_and_zoom.test.tsx    # Тесты фильтрации слоев Дня N, мультикатегорий и блокировки скачков зума
│           ├── city_timeline_and_tickets.test.tsx # Тесты RouteLegCard, suggested_fixes, session_token в Autocomplete и офлайн Cache Storage
│           └── trip_hub_and_draft_routes.test.tsx # Тесты Trip Hub, архива, Визарда создания поездки и чернового режима переходов Draft Leg Mode
└── docs/
    ├── README.md                                # Оглавление базы знаний проекта
    ├── SPEC_V2_CITY_MODE.md                     # Архитектурная спецификация TripPilot 2.0
    ├── architecture_and_implemented_modules.md  # Живая документация реализованных модулей и схемы БД
    ├── financial_calculations_and_currency.md   # Правила мультивалютной конвертации без FX-иллюзий
    ├── theming_and_rtl_guidelines.md            # Семантические токены тем, правила RTL (иврит) и Zero Emoji Policy
    └── run_tests.md                             # Полный реестр тестов pytest и Vitest
```

---

## 11. Чек-лист готовности MVP (Acceptance Criteria)

- [x] Вход через Google поддерживает `ALLOWED_EMAILS` / `is_approved`; в поездку можно добавить участников по email / `invite_token` (`trip_members`).
- [x] Импорт из Gmail/Calendar и PDF-ваучеров подтягивает апартаменты и рейсы, выставляя жилье старта/финиша на каждый день (с учетом переезда между квартирами и детекцией конфликтов черновиков).
- [x] Импорт папки сохраненных мест Google Maps и ручной поиск `Places Autocomplete` (с единым `session_token`) создают точки без потери личных заметок `user_notes`.
- [x] Точке можно назначить 2+ категории, а кнопки принудительной ИИ-проверки расписания/ограничений и загрузки истории работают для любой точки, включая транзитные `via`-узлы и транспорт.
- [x] Зум карты остается неподвижным при кликах по пинам и открытии карточек (`useMapZoomLock`), а экземпляр карты постоянно смонтирован в DOM (`0` лишних `Map Load`).
- [x] В каждом переходе (`RouteLeg`) независимо переключается `Пешком / Транспорт / Такси`, пересчитывается `ETA` всего дня и подсвечиваются конфликты с выходными, сиестой, `last_entry` и последними рейсами транспорта с решениями `suggested_fixes` в 1 клик.
- [x] PDF и изображения QR-кодов из `Ticket Vault` кэшируются через `Cache Storage API` и открываются на смартфоне в авиарежиме.
- [x] Умный старт без хардкода `slovakia-2026` (`Trip Hub` + «Архив прошлых поездок» с открытием на Дне 1 и скрытыми по умолчанию live-GPS маркерами, двухшаговый Визард с импортом KML/KMZ, локальная автогруппировка по дням и черновой режим `Draft Leg Mode` с `0` вызовов Google API при перестановках до нажатия «Рассчитать точный маршрут»).

### Бэклог следующих этапов (`v2.x`)
- [ ] Динамическое получение официальных курсов валют в реальном времени + сохранение исторического курса на `payment_date` с офлайн-кэшем вместо зашитых констант в конфиге.