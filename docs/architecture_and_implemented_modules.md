# 🏗️ Архитектура и реализованные модули проекта TripPilot

Документ описывает полную структуру хранения данных, схему SQLite, бизнес-сервисы бэкенда на FastAPI и модульную архитектуру фронтенда на React 18 + TypeScript + Tailwind CSS + Leaflet.

---

## 1. Архитектура хранения: File-First + Изолированный SQLite (WAL) на каждую поездку

Каждая поездка живет в собственной изолированной директории `data/trips/{trip_slug}/` (по умолчанию — [`data/trips/slovakia-2026/`](../data/trips/slovakia-2026/)):

- `data/trips/{trip_slug}/trip.db` — база данных SQLite в режиме `PRAGMA journal_mode=WAL` для безопасного конкурентного доступа с нескольких устройств семьи.
- `data/trips/{trip_slug}/source_map.kml` — резервная копия оригинального KML-файла, загруженного из Google My Maps.
- [`data/trips/slovakia-2026/context.md`](../data/trips/slovakia-2026/context.md) — глобальный контекст поездки, внутренний профиль группы и строгий запрет на упоминание имен участников и марки авто в генерируемом тексте.
- `data/trips/{trip_slug}/chat_history.md` — вечный человекочитаемый Markdown-архив всех вопросов и ответов ИИ-Штурмана.
- `data/trips/{trip_slug}/places/{place_slug}.md` — индивидуальный Markdown-файл для каждой точки маршрута с историей, легендами, советами и заметками для чтения вслух через голосовой синтезатор.
- `data/trips/{trip_slug}/uploads/` — загруженные участниками фотографии локаций.

Управление путями и защита от Path Traversal реализованы в [`backend/app/config.py`](../backend/app/config.py#L40-L98) (функции [`get_data_root`](../backend/app/config.py#L40-L54), [`sanitize_trip_slug`](../backend/app/config.py#L57-L71), [`get_trip_dir`](../backend/app/config.py#L74-L98)), а пул движков SQLAlchemy с автоматической настройкой `WAL` и сидингом справочников — в [`backend/app/database.py`](../backend/app/database.py#L31-L120).

---

## 2. Схема базы данных (`backend/app/models.py`)

Все ORM-модели описаны в [`backend/app/models.py`](../backend/app/models.py):

| Модель | Таблица | Назначение и ключевые поля |
| :--- | :--- | :--- |
| [`TripSettings`](../backend/app/models.py#L31-L55) | `trip_settings` | Настройки поездки: `name`, `slug`, `base_currency` (`EUR`), `start_date` (`2026-10-24`), `end_date` (`2026-10-31`), `fx_rates_json`. |
| [`Place`](../backend/app/models.py#L58-L140) | `places` | Локация маршрута: `slug`, `name`, `lat`, `lng`, `day_number` (`0..8`), `sort_order`, `layer_category` (`attraction`, `viewpoint`, `parking`, `waypoint`, `snack`, `meal`, `hotel`, `entertainment`, `shopping`, `logistics` или кастомный слой), `is_optional`, `branch_group`, `branch_option` (`1` или `2`), `transport_mode` (`driving`, `walking`, `transit`, `cycling`, `pass_through`), `linked_place_id`, `status` (`planned`, `visited`, `skipped`, `postponed`), `is_active_in_route`, `is_unplanned`, `skip_reason`, `postponed_from_day`, `postponed_to_day`, `open_time`, `close_time`, `requires_daylight`, `planned_duration_min`, `arrived_at`, `departed_at`, `actual_duration_min`, `rating` (Float `★ 4.8`), `reviews_count`, `price_level` (стоимость билета или чека **строго на 1 взрослого человека**), `metadata_verified_at`, `user_review`, `photos_json`, `force_keep_despite_conflict`. |
| [`PlaceLayer`](../backend/app/models.py#L195-L215) | `place_layers` | Справочник динамических слоев / типов точек маршрута (10 предзаполненных системных слоев, включая `viewpoint` — «Фото-стопы» и `shopping` — «Покупки», + пользовательские слои): `slug`, `title_ru`, `title_he`, `icon_name`, `color_hex`, `default_duration_min`, `default_transport_mode`, `is_system`. |
| [`ElevationCache`](../backend/app/models.py#L345-L362) | `elevation_cache` | Постоянный SQLite-кэш высот рельефа над уровнем моря (Open-Meteo Elevation API без захардкоженных справочников стран) для расчета пеших подъемов в гору: `lat_r`, `lng_r`, `elevation_m`. |
| [`UnconfirmedStop`](../backend/app/models.py#L123-L147) | `unconfirmed_stops` | Буфер обнаруженных фоновых остановок ($\ge 4$ мин в радиусе 250 м): `lat`, `lng`, `started_at`, `ended_at`, `duration_min`, `suggested_name`, `status` (`pending`, `promoted_to_place`, `discarded`), `detected_by_user`. |
| [`Expense`](../backend/app/models.py#L150-L176) | `expenses` | Мультивалютный расход: `place_id`, `day_number`, `title`, `category`, `amount_original`, `currency_original` (`EUR`, `USD`, `ILS`), `amount_base` (в `EUR`), `exchange_rate_used`, `created_by`. |
| [`ExpenseCategory`](../backend/app/models.py#L179-L190) | `expense_categories` | Справочник категорий расходов (предзаполнен 8 базовыми категориями + автоматически пополняется пользовательскими). |
| [`DeviceLocation`](../backend/app/models.py#L193-L212) | `device_locations` | Последняя координата каждого участника (`user_name` PK, `lat`, `lng`, `accuracy_meters`, `is_manual_override`, `updated_at`). |
| [`GpsPing`](../backend/app/models.py#L215-L234) | `gps_pings` | Временной ряд GPS-пингов для работы скользящего окна Stay-Point кластеризации. |
| [`AuditLog`](../backend/app/models.py#L237-L254) | `audit_logs` | Журнал всех действий участников (`user_name`, `action_type`, `description`, `timestamp`). |
| [`ChatMessage`](../backend/app/models.py#L270-L289) | `chat_messages` | История сообщений чата с ИИ-штурманом Gemini (`role`: `user` / `assistant`, `model_used`, `timestamp`). |
| [`RouteLegCache`](../backend/app/models.py#L292-L320) | `route_leg_cache` | Постоянный SQLite-кэш сегментов маршрута OSRM между парами координат (`from_lat_r`, `from_lng_r`, `to_lat_r`, `to_lng_r` с точностью $10^{-4}$ градуса): `drive_min`, `distance_km`, `coords_json`. |

---

## 3. Сервисы бэкенда (`backend/app/services/`)

### 3.1. Умный семантический импорт KML, дедупликация подпунктов и неразрушающий Upsert ([`kml_importer.py`](../backend/app/services/kml_importer.py))
- [`slugify`](../backend/app/services/kml_importer.py#L34-L38) — транслитерация и нормализация русских/словацких названий в безопасные имена `.md` файлов.
- [`haversine_meters`](../backend/app/services/kml_importer.py#L41-L49) — точный расчет расстояния на сфере в метрах.
- [`extract_number_and_suffix`](../backend/app/services/kml_importer.py#L52-L64) — извлечение базового номера `X.Y` и буквенного суффикса (`a/а/б/в`) из названия точки.
- [`extract_links_and_clean_text`](../backend/app/services/kml_importer.py#L67-L105) — извлечение `<a href>` и plain-URL из HTML-описаний KML + добавление поисковой ссылки Google Maps.
- [`detect_day_and_category`](../backend/app/services/kml_importer.py#L108-L130) — определение `day_number` строго по слоям `<Folder>` (по номеру/дате в названии или порядковому индексу папки маршрута) и базовой категории слоя.
- [`analyze_place_semantics`](../backend/app/services/kml_importer.py#L133-L270) — регистронезависимый семантический классификатор (RU/SK/EN) без привязки к тегам:
  - **Старт / Аэропорт / Машина / Финиш** (`[старт`, `аэропорт`, `letisko`, `[машина`, `edencars`, `[финиш`, `возврат авто`): `0 мин`, `requires_daylight = False`.
  - **Транзит / Дорога / Трасса** (`трасса`, `проезд через`, `съезд`, `серпантин`, `дорога`, `cesta`): `5 мин`, `requires_daylight = True`.
  - **Парковка** (`парковка`, `parking`, `parkovisko`, `стоянка`): `0 мин`, `requires_daylight = False`.
  - **Короткая остановка / Фото-поинт / Смотровая / Мост** (`фото`, `вид на`, `смотровая`, `vyhliadka`, `viewpoint`, `мост`, `виадук`, `аномалия`, `окно в прошлое`, `озеро`, `водопад`): `20 мин`, `requires_daylight = True`.
  - **Еда / Кафе / Колыба / Перекус / Сыр** (`перекус`, `обед`, `колыба`, `koliba`, `салаш`, `salaš`, `кафе`, `ресторан`, `шоколад`, `сыр`, `korbáčiky`, `пир`, `гусь`): `45 мин`, `layer_category = "food"`, `requires_daylight = False`.
  - **Ужин и Ночевка / Вечерний город / Отель** (`ужин`, `ночевка`, `ночлег`, `отель`, `hotel`, `penzión`, `площадь`, `námestie`, `вечер`): `60 мин` (ужин/вечер) или `0 мин` (ночевка), `requires_daylight = False`.
  - **Опциональные и альтернативные точки** (`опц`, `опция`, `альтернатива`, `optional`): `layer_category = "optional"`, `is_active_in_route = False`.
  - **Крупные локации** (`замок`, `град`, `hrad`, `zámok`, `усадьба`, `парк`, `пещера`, `терм`, `деревня`, `музей`): `60 мин`, `requires_daylight = True` (кроме вечерних терм).
- [`assign_branches_and_defaults`](../backend/app/services/kml_branches_and_parking.py#L91-L219), [`enrich_place_metadata`](../backend/app/services/place_metadata.py#L89-L150) и [`enrich_places_batch_with_ai`](../backend/app/services/place_metadata.py#L226-L384) — выполняют глубокий анализ веток (`branch_group`, `branch_option` с включением первой опции по умолчанию), связывают парковки и замки в цепочку `Парковка (driving) -> Объект (walking)` (с автоматической активацией парковки, если целевой замок активен в маршруте), не выдумывают шаблонных рейтингов/цен до ИИ-проверки и поддерживают пакетное ИИ-обогащение батчами по 10–15 точек через Gemini + `google_search` (с сохранением цен строго на 1 взрослого человека и штампа `metadata_verified_at`).

### 3.2. Маршрутизатор OSRM, Закон сохранения автомобиля, синхронизация с `context.md`, SQLite-кэш сегментов, умная гео-вставка, каскадные ETA/ETD и закат ([`routing.py`](../backend/app/services/routing.py), [`context_routing.py`](../backend/app/services/context_routing.py), [`geo_insert.py`](../backend/app/services/geo_insert.py))
- [`parse_context_routing_rules`](../backend/app/services/context_routing.py#L54-L119) и [`select_corridor_via_points`](../backend/app/services/context_routing.py#L122-L195) — парсят директивы `avoid_highways: true` и номера приоритетных региональных трасс (`507`, `504`, `61`, `9` и др.) из `context.md` и прокладывают маршрут по живописным региональным дорогам в обход автобанов `D1`/`R1`.
- [`_ensure_parking_before_long_walks`](../backend/app/services/routing.py#L455-L535) и [`_resolve_effective_stop_modes`](../backend/app/services/routing.py#L538-L595) — реализуют **Закон сохранения автомобиля**: запрещают междугородние пешие переходы $> 2.0$ км, автоматически активируют парковку перед пешим замком и начисляют пеший возврат к оставленной на парковке машине (`return_to_car_min`, `return_to_car_warning`), начиная следующий автомобильный переезд строго от координат парковки (`parked_car_place`).
- [`calculate_sunset_hhmm`](../backend/app/services/routing.py#L51-L58) — вычисляет астрономический закат по широте, долготе и дате через `astral` в часовом поясе `Europe/Bratislava` (учитывает переход Европы на зимнее время 25 октября 2026 г.).
- [`fetch_osrm_legs_and_geometry`](../backend/app/services/routing.py#L61-L155) — получает полилинию всего маршрута и геометрию каждого отдельного сегмента (`leg_coords` для переезда `A -> B`) из таблицы `RouteLegCache` в SQLite либо из основного сервера `router.project-osrm.org` с автоматическим переключением на резервное зеркало `https://routing.openstreetmap.de/routed-car/route/v1/driving/...`. Аварийные прямые линии (`len(geom) <= 2` при дистанции $> 150$ м) никогда не сохраняются в `RouteLegCache` и автоматически вычищаются при миграции БД.
- [`backfill_places_elevations`](../backend/app/services/elevation_walking.py#L140-L185) и поле `Place.elevation_m` в SQLite — пакетно запрашивают абсолютную высоту точек над уровнем моря в Open-Meteo Elevation API и сохраняют ее навсегда в таблицу `places.elevation_m`, чтобы расчет набора высоты (`Подъем +X м` / `Спуск -X м`) при пересчете маршрута происходил мгновенно из локальной БД без сетевых задержек.
- [`find_optimal_insertion_for_day`](../backend/app/services/geo_insert.py#L84-L185) и [`suggest_insertions_across_days`](../backend/app/services/geo_insert.py#L188-L216) — вычисляют оптимальную географическую позицию вставки новой точки между соседними пунктами маршрута по формуле минимального дополнительного крюка $\Delta d = (\text{dist}(A, \text{New}) + \text{dist}(\text{New}, B) - \text{dist}(A, B)) \times 1.35$, автоматически сдвигая `sort_order` последующих точек через [`shift_day_sort_orders_for_insertion`](../backend/app/services/geo_insert.py#L219-L234).
- [`resolve_day_origin`](../backend/app/services/routing.py#L185-L231) — определяет точку старта дня:
  - Использует текущий GPS (`start_lat`, `start_lng`) только если сегодняшняя дата совпадает с датой дня И расстояние до маршрута $< 150$ км.
  - **День 1** стартует от первой активной точки Дня 1 в `09:00`.
  - **День N ($N > 1$)** стартует от **финальной активной точки предыдущего дня (`Day N-1`)** (места ночевки/ужина) в `09:00` и считает утренний переезд до первой точки `Day N`.
- [`_insert_preview_place_into_route`](../backend/app/services/routing.py#L211-L261) и [`calculate_day_route`](../backend/app/services/routing.py#L315-L458) — реализуют строго детерминированный последовательный роутер без искусственных обходных координат:
  - Никогда не игнорируют и не отбрасывают близкие активные точки (`< 500 м`, например `1.4б. Парковка возле кладбища` у замка Бецков): каждая точка с `is_active_in_route = True` обязана участвовать в маршруте строго в порядке `sort_order`.
  - Сегмент `A -> B` считается пешим (`walking`) ТОЛЬКО если у точки `B` явно выбран режим `transport_mode == "walking"` И расстояние `A -> B` не превышает `3 км` (`3000 м`); во всех остальных случаях сегмент строится как автомобильный (`driving`).
  - Если точка отправления `A` является пешей (`transport_mode == "walking"`, например `1.4. Замок Бецков` на скале), а следующая точка `B` (`1.5a`) — автомобильной (`driving`), автомобильный маршрут в OSRM строится от координат последней автомобильной точки / привязанной парковки $P_{\text{car}}$ (`1.4а`) с прибавлением короткого пешего спуска от `A` к $P_{\text{car}}$, исключая прямые линии «по воздуху» со скал и пешеходных зон.
  - Для каждой активной точки маршрута прибавляют `planned_duration_min` к `ETA` (`ETD = ETA + planned_duration_min`), считают крюк `detour_delta_min` и конфликты с закрытием/закатом. При передаче `preview_place_id` (режим `What-If`) точка встраивается строго по своему `sort_order` внутри дня.

### 3.3. Мульти-девайс GPS-консенсус, Stay-Point детектор, умное геокодирование Nominatim и дедупликация 350 м ([`geo_tracker.py`](../backend/app/services/geo_tracker.py))
- [`format_nominatim_place_description`](../backend/app/services/geo_tracker.py#L43-L162) и [`reverse_geocode_nominatim`](../backend/app/services/geo_tracker.py#L165-L214) — выполняют обратный геокодинг (`extratags=1&namedetails=1&zoom=18`) и превращают сырой ответ Nominatim в понятное путешественнику описание с категорией (`formatted_title`, `place_type_label`):
  - **Дорога / Трасса** (`category == "highway"` или числовой индекс вроде `"1753"`): форматируется как `"Дорога / Трасса № 1753 (в районе Cimenná)"` или `"Автобан D1 (в районе Жилины)"` (никогда не возвращает голые цифры `"1753"`).
  - **Здание / Номер дома** (`building` / `house_number` без имени POI): `"Адрес: ул. Главная 12, Бойнице"`.
  - **Достопримечательности и бизнес (POI)**: добавляет префикс категории (`"Достопримечательность / Замок: Бецков"`, `"Кафе / Ресторан: Koliba pod Hradom (Бойнице)"`, `"Отель / Ночлег: ..."`, `"Смотровая площадка: ..."`, `"Музей / Экспозиция: ..."`, `"Церковь / Костел: ..."`).
- [`get_consensus_location`](../backend/app/services/geo_tracker.py#L217-L247) — определяет активную позицию группы: приоритет отдается ручной поправке (`is_manual_override`), иначе выбирается самый точный (`accuracy_meters`) свежий пинг среди телефонов участников.
- [`process_gps_ping`](../backend/app/services/geo_tracker.py#L277-L455):
  - Автоматически фиксирует выезд (`departed_at`, `actual_duration_min`), когда группа удаляется на $> 400$ м от посещенной локации.
  - Проверяет удержание координат в радиусе $\le 250$ м в течение $\ge 4$ минут (240 секунд):
    - **Сценарий А (Плановая точка $\le 250$ м):** Автоматический Check-in (`status="visited"`, `arrived_at`).
    - **Сценарий Б (Незапланированная остановка + строгая дедупликация 350 м):** Если в радиусе **350 метров** уже есть точка в `Place` или запись в `UnconfirmedStop` в **любом** статусе (`"pending"`, `"promoted_to_place"`, `"discarded"`), новый дубликат не создается ни с одного устройства, пока группа не отъедет дальше **1 км** (`1000 м`).

### 3.4. ИИ-штурман Gemini (`AQ....` Vertex AI Express), гео-привязка Nominatim и живое обнаружение моделей Groq ([`gemini_agent.py`](../backend/app/services/gemini_agent.py), [`place_context.py`](../backend/app/services/place_context.py))
- [`AIResponse`](../backend/app/services/gemini_agent.py#L61-L67) и [`summarize_gemini_skip_reason`](../backend/app/services/gemini_agent.py#L105-L128) — возвращают текст (`text`), точное имя сработавшей модели и диагностическую сводку причины пропуска Gemini (`model_used`, например `"groq: openai/gpt-oss-120b | Причина пропуска Gemini: HTTP 401 (ACCESS_TOKEN_TYPE_UNSUPPORTED)"`).
- [`fetch_nominatim_verified_address`](../backend/app/services/place_context.py#L21-L86) (с in-memory кэшем `_NOMINATIM_CACHE` по `(round(lat, 3), round(lng, 3))`), [`get_day_neighbors_context`](../backend/app/services/place_context.py#L89-L118) и [`build_place_guide_prompt`](../backend/app/services/place_context.py#L136-L195) — перед генерацией/дополнением гида запрашивают фактический адрес точки в OpenStreetMap Nominatim (`reverse?format=jsonv2&accept-language=ru,sk`), извлекают соседние точки дня (`prev_place_name -> next_place_name`) и исходные заметки из KML-карты, исключая географические галлюцинации модели, а также запрещают упоминание имен участников и марки авто в ответе.
- Ускорение ответов Gemini в 3–4 раза: кэширование последней успешно ответившей модели в `_LAST_WORKING_GEMINI_MODEL`, передача `thinking_config=types.ThinkingConfig(thinking_budget=0)` и `max_output_tokens=1200`.
- [`reload_env_variables`](../backend/app/services/gemini_agent.py#L84-L100) и [`normalize_backup_url`](../backend/app/services/gemini_agent.py#L74-L81) — динамически перезагружают `.env` (`override=True`), очищают кавычки/пробелы, поддерживают ключи `AQ....` и дополняют `BACKUP_BASE_URL` суффиксом `/chat/completions`.
- [`discover_live_groq_models`](../backend/app/services/gemini_agent.py#L280-L324) — выполняет `GET /models` к API Groq с заголовком `"User-Agent": "TripPilot/1.0"`, фильтрует только активные текстовые чат-модели (исключая `whisper`, `tts`, `guard`, `vision`, `embedding`, `playai`, `orpheus`) и сортирует их по приоритету качества (`llama-3.3-70b`, `qwen`, `deepseek`, `gemma2`, `llama-3.1`, затем остальные живые модели).
- [`ask_ai_navigator_with_meta`](../backend/app/services/gemini_agent.py#L327-L441) и [`ask_ai_navigator`](../backend/app/services/gemini_agent.py#L444-L457) — для ключей `AQ....` пробуют по очереди `genai.Client(vertexai=True, api_key=api_key)` (Vertex AI Express Mode), прямой REST-запрос к Vertex AI и стандартный клиент `genai.Client(api_key=api_key)` (с авто-повтором без `google_search`), а затем переключаются на обнаруженные живые модели Groq (с авто-повтором без `response_format` при `400 Bad Request`).

---

## 4. Модульные роутеры FastAPI (`backend/app/routers/`)

1. [`trips.py`](../backend/app/routers/trips.py) — список и создание поездок, редактирование `context.md`, импорт `.kml` и генерация сводного отчета `GET /api/trips/{trip_slug}/stats-export`.
2. [`places.py`](../backend/app/routers/places.py) — мгновенный CRUD точек маршрута (`POST /places` выполняется за $< 50$ мс без синхронного блокирования на Gemini API, ставя генерацию `.md` гида в `fastapi.BackgroundTasks`, включает умную гео-вставку `find_optimal_insertion_for_day` и удаление `DELETE /places/{place_id}` с перенумерацией `sort_order`), чтение/запись `places/{slug}.md` и загрузка фотографий в `uploads/`.
3. [`routing.py`](../backend/app/routers/routing.py) — расчет маршрута `POST /calculate-route`, подбор лучших кандидатов гео-вставки по всем дням `POST /suggest-insertions`, Drag-and-Drop переупорядочивание точек дня `PUT /days/{day_number}/reorder` и генератор ссылок на отели `GET /hotel-links`.
4. [`geo.py`](../backend/app/routers/geo.py) — прием `POST /gps-ping`, состояние `GET /gps-state`, обратный геокодинг клика по карте `GET /reverse-geocode`, подтверждение/отклонение незапланированных остановок и 1-клик сохранение парковки `POST /parking` («Пешком к машине»).
5. [`expenses.py`](../backend/app/routers/expenses.py) — мультивалютные расходы и категории.
6. [`ai.py`](../backend/app/routers/ai.py) — генерация и дополнение `.md` гидов (возвращает `HTTP 502` при сбое ИИ без порчи `.md` файла и передает `model_used`) и контекстный чат штурмана.
7. [`route_groups.py`](../backend/app/routers/route_groups.py) — CRUD-управление группами участков маршрута (`GET / POST / PATCH / DELETE /api/trips/{trip_slug}/route-groups`) с поддержкой общих граничных (стыковочных) точек между соседними группами (`[A -> B -> C]` в Группе 1 и `[C -> D -> E]` в Группе 2) через упорядоченный массив `place_ids_json`.

---

## 5. Архитектура фронтенда (`frontend/src/`)

- **Клиент API и типы:** [`api.ts`](../frontend/src/api.ts), [`types.ts`](../frontend/src/types.ts).
- **Утилиты и локализация:** [`utils/navigationLinks.ts`](../frontend/src/utils/navigationLinks.ts) (генератор ссылок Waze, Google Maps с поддержкой `origin` и `waypoints`, Mapy.cz, расчет статистики участка `computeRouteSegmentStats`, очистка Markdown для TTS, гаверсинус), [`utils/env.ts`](../frontend/src/utils/env.ts) (`isLocalDev()` для проверки локального запуска `localhost` / `127.0.0.1` / `DEV`), [`i18n/translations.ts`](../frontend/src/i18n/translations.ts) (русский `ltr` и иврит `rtl`).
- **Пользовательские хуки (`hooks/`):**
  - [`useThemeAndDirection.ts`](../frontend/src/hooks/useThemeAndDirection.ts)
  - [`useGeoTracker.ts`](../frontend/src/hooks/useGeoTracker.ts)
  - [`useSpeechGuide.ts`](../frontend/src/hooks/useSpeechGuide.ts)
  - [`useAiTasks.ts`](../frontend/src/hooks/useAiTasks.ts) (глобальный фоновый менеджер ИИ-задач с пошаговым секундомером `formatAiProgressStage` и очередью Toast-уведомлений)
- **Модульные компоненты (`components/`):** (строгое соблюдение **Zero Emoji Policy (SVG Icons Only)** и **Component Reuse Mandate (DRY UI)** — все иконки являются векторными SVG `lucide-react` без текстовых смайликов/эмодзи)
  - [`HeaderBar.tsx`](../frontend/src/components/HeaderBar.tsx) + [`AiEnrichProgressModal.tsx`](../frontend/src/components/AiEnrichProgressModal.tsx) (неблокирующий фоновый индикатор прогресса `ИИ-данные` со спиннером `Loader2` и мини-прогресс-баром прямо в шапке и компактной угловой плашке без блокировки карты и списка)
  - [`AiToastBanner.tsx`](../frontend/src/components/AiToastBanner.tsx) (двухуровневая система уведомлений с `popover="manual"`: **Тип А (`persistent: true`)** — постоянные уведомления для готовых ответов ИИ-Штурмана `[Открыть чат]`, ИИ-Гида `[Открыть гид]` и завершения фонового обновления `Обновление данных и высот завершено`; **Тип Б (`persistent: false`)** — быстрые информационные уведомления со встроенной кнопкой `[Отменить]` (`Undo2` SVG) для мгновенного отката удаления или перемещения точки)
  - [`NavigatorLogo.tsx`](../frontend/src/components/NavigatorLogo.tsx) (цветные SVG-логотипы, адаптивные кнопки навигаторов **Waze**, **Google Maps**, **Mapy.cz** и переиспользуемая выпадающая кнопка `NavigatorDropdownButton` `[В навигатор]` с SVG-стрелкой `ChevronDown` для отправки всего участка/группы со всеми промежуточными точками)
  - [`RouteGroupBar.tsx`](../frontend/src/components/RouteGroupBar.tsx) (`RouteMultiSelectBar`, `RouteGroupHeader`, `PlaceGroupBadges` — группировка участков маршрута с поддержкой общих граничных точек, цветными бейджами в стиле Chrome Tab Groups, сворачиванием/разворачиванием и выводом суммарного времени и километража `3 т. • 1 ч 12 м • 64 км`)
  - [`PlaceLayerSelector.tsx`](../frontend/src/components/PlaceLayerSelector.tsx) + [`BranchPresetBar.tsx`](../frontend/src/components/BranchPresetBar.tsx) (выпадающий селектор Слоя/Типа точки с созданием новых слоев `+ Создать новый слой...`, 1-клик переключатель режима движения `На авто` $\leftrightarrow$ `Пешком` $\leftrightarrow$ `Точка трассы` с SVG-иконками без эмодзи, бейджи рейтинга `4.8` и цен `€–€€€`, а также кнопки пресетов веток `[Вариант 1]` | `[Вариант 2]` | `[Включить оба]`)
  - [`MarkdownRenderer.tsx`](../frontend/src/components/MarkdownRenderer.tsx) (чистый рендерер заголовков, списков, жирного текста и инлайн-кода без сырых символов `**` и `###`)
  - [`MapView.tsx`](../frontend/src/components/MapView.tsx) + [`MapPreviewOverlay.tsx`](../frontend/src/components/MapPreviewOverlay.tsx) + [`MapToolbar.tsx`](../frontend/src/components/MapToolbar.tsx) + [`MapViewportController.tsx`](../frontend/src/components/MapViewportController.tsx) (сквозная порядковая нумерация `1, 2, 3...` внутри маркеров на карте, перетаскивание существующих маркеров `draggable={true}` с автообновлением координат/адреса/высоты и записью в стек `Undo`, широкий слой-ловушка кликов `weight: 22` для каждого сегмента `Leg A -> B`, кнопка `[Вся группа]`, перетаскиваемый `Shaping Point` и сбалансированный обзорный зум `zoom = 15` при фокусе на точке)
  - [`DayTimelineSheet.tsx`](../frontend/src/components/DayTimelineSheet.tsx) + [`DayStopCard.tsx`](../frontend/src/components/DayStopCard.tsx) + [`ConflictDecisionCard.tsx`](../frontend/src/components/ConflictDecisionCard.tsx) (сквозные бейджи `#1, #2, #3...` перед названием в карточке, стек отмены действий `undoStack` до 15 шагов с кнопкой `[Отменить]` и горячими клавишами `Ctrl+Z` / `Cmd+Z`, мульти-выбор без «залипания» при обычном клике, мгновенное снятие подсветки при развыборе группы и акцентная рамка контейнера в режиме выбора)
  - [`PlaceCardModal.tsx`](../frontend/src/components/PlaceCardModal.tsx) + [`PlaceGuideTab.tsx`](../frontend/src/components/PlaceGuideTab.tsx) + [`PlaceReviewsTab.tsx`](../frontend/src/components/PlaceReviewsTab.tsx) + [`PlaceExpensesTab.tsx`](../frontend/src/components/PlaceExpensesTab.tsx)
  - [`UnplannedStopsBar.tsx`](../frontend/src/components/UnplannedStopsBar.tsx) (плавающий Zero-CLS оверлей с клиентской дедупликацией в радиусе 350 м)
  - [`GeminiChatDrawer.tsx`](../frontend/src/components/GeminiChatDrawer.tsx) + [`ChatArchivePanel.tsx`](../frontend/src/components/ChatArchivePanel.tsx) (переключатель `Искать в интернете`, поиск по архиву бесед и кнопка `Сохранить ответ в заметки места`)
  - [`StatsExportModal.tsx`](../frontend/src/components/StatsExportModal.tsx)
