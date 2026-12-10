# 🧪 Каталог тестов и руководство по запуску (`pytest` & `Vitest`)

Проект **TripPilot** следует строгому подходу **Test-Driven Development (TDD)**. Каждая бизнес-функция, сервис, роутер, хук и ключевой UI-компонент покрыты автоматическими тестами:
- **Backend:** 76 модульных и интеграционных тестов (+1 временно пропущенный тест живой рассылки Telegram) на базе `pytest`, `pytest-asyncio` и `httpx.AsyncClient`.
- **Frontend:** 40 модульных и компонентных тестов на базе `Vitest`, `@testing-library/react` и `jsdom`.

---

## 1. Шпаргалка команд запуска тестов (CLI & Makefile)

### Запуск из корня проекта через `Makefile`:
```bash
# 1. Запустить абсолютно все тесты (Backend + Frontend)
make test

# 2. Запустить только все тесты бэкенда (22 теста)
make test-backend

# 3. Запустить только все тесты фронтенда (11 тестов)
make test-frontend

# 4. Запустить один конкретный тест или модуль бэкенда по имени/подстроке:
make test-k K="test_calculate_sunset_winter_time_switch"
make test-k K="test_kml_importer"

# 5. Запустить один конкретный тест фронтенда по названию сценария:
make test-t T="отображает конфликт заката"
make test-t T="HeaderBar"
```

### Прямой запуск через `pytest` и `npm test`:
```bash
# Бэкенд: запуск одного файла или одной функции
cd backend && .venv/bin/pytest tests/test_routing.py
cd backend && .venv/bin/pytest tests/test_geo_tracker.py -k "test_stay_cluster_auto_checkin_and_checkout"

# Фронтенд: запуск одного тестового файла или сценария по имени
cd frontend && npx vitest run src/__tests__/utils_and_hooks.test.tsx
cd frontend && npx vitest run -t "очищает Markdown-разметку"
```

---

## 2. Полный каталог тестов Бэкенда (`backend/tests/`)

### 2.1. [`backend/tests/test_database.py`](../backend/tests/test_database.py) (4 теста)
1. [`test_sanitize_trip_slug`](../backend/tests/test_database.py#L29-L35) — проверяет защиту от Path Traversal (`../etc/passwd` $\to$ `etcpasswd`) и отклонение пустых идентификаторов.
2. [`test_get_trip_dir_creates_subfolders`](../backend/tests/test_database.py#L38-L43) — проверяет автоматическое создание изолированной папки поездки и подпапок `places/` и `uploads/`.
3. [`test_sqlite_wal_mode_and_initial_seed`](../backend/tests/test_database.py#L46-L65) — проверяет включение режима `PRAGMA journal_mode=WAL` в SQLite и начальное предзаполнение `TripSettings` и 8 категорий `ExpenseCategory`.
4. [`test_place_crud_and_audit_log`](../backend/tests/test_database.py#L68-L88) — проверяет сохранение точки `Place` и запись действия участника в `AuditLog`.

### 2.2. [`backend/tests/test_kml_importer.py`](../backend/tests/test_kml_importer.py) (7 тестов)
5. [`test_slugify_and_number_suffix`](../backend/tests/test_kml_importer.py#L75-L82) — проверяет генерацию безопасного файлового идентификатора и извлечение базового номера `X.Y` и буквенного суффикса (`a/а/б`).
6. [`test_haversine_meters`](../backend/tests/test_kml_importer.py#L85-L92) — проверяет точность расчета расстояния в метрах по формуле гаверсинуса.
7. [`test_extract_links_and_clean_text`](../backend/tests/test_kml_importer.py#L95-L103) — проверяет извлечение HTML-ссылок, plain-URL и очистку текста описания из KML.
8. [`test_detect_day_and_category`](../backend/tests/test_kml_importer.py#L106-L112) — проверяет автоматическое определение номера дня и категории слоя (`main`, `entertainment`, `food`, `optional`, `hotel`) по имени папки `<Folder>`.
9. [`test_analyze_place_semantics_categories_and_durations`](../backend/tests/test_kml_importer.py#L115-L225) — проверяет семантический классификатор `analyze_place_semantics` (включая отсутствие выдуманных цен у `Zliechovská anomália` и слой `shopping` для ТЦ/супермаркетов).
10. [`test_import_kml_parking_walk_chain_and_branches`](../backend/tests/test_kml_importer.py#L228-L335) — проверяет связку `Парковка (driving) -> Пешком -> Замок (walking)`, ветки `ОПЦ 1` vs `ОПЦ 2`, честное извлечение цены на 1 взрослого человека из описания KML и неразрушающий повторный Upsert.
11. [`test_batch_ai_enrichment_and_price_per_person`](../backend/tests/test_kml_importer.py#L337-L415) — проверяет пакетное ИИ-обогащение `enrich_places_batch_with_ai` и нормализацию цен на 1 взрослого человека (`format_price_per_person`).

### 2.3. [`backend/tests/test_gemini_agent.py`](../backend/tests/test_gemini_agent.py) (7 тестов)
11. [`test_load_trip_context_reads_file_or_default`](../backend/tests/test_gemini_agent.py#L10-L18) — проверяет чтение файла `context.md` и возврат дефолтного системного промпта при его отсутствии.
12. [`test_reload_env_variables_and_normalize_backup_url`](../backend/tests/test_gemini_agent.py#L21-L39) — проверяет принятие `AQ....`-ключей, очистку кавычек и авто-дополнение `/chat/completions` в `BACKUP_BASE_URL`.
13. [`test_ask_ai_navigator_retries_same_model_without_google_search`](../backend/tests/test_gemini_agent.py#L42-L71) — проверяет автоматический повтор запроса к той же модели Gemini **без `google_search`** и возврат `model_used="gemini: gemini-2.5-flash"`.
14. [`test_aq_key_vertexai_express_mode`](../backend/tests/test_gemini_agent.py#L75-L103) — проверяет инициализацию `genai.Client(vertexai=True, api_key=...)` для ключей с префиксом `AQ.`.
15. [`test_ask_ai_navigator_reports_all_errors_from_gemini_and_backup`](../backend/tests/test_gemini_agent.py#L107-L152) — проверяет вывод полного списка `errors_log` (и по моделям Gemini, и по моделям Groq Backup), если все попытки завершились неудачей.
16. [`test_groq_live_model_discovery_and_400_json_retry`](../backend/tests/test_gemini_agent.py#L156-L234) — проверяет авто-обнаружение живых моделей Groq через `GET /models` (фильтрацию `whisper`/`guard`, приоритетную сортировку `qwen/qwen3.8-27b`) и авто-повтор без `response_format` при `400 Bad Request`.
17. [`test_summarize_gemini_skip_reason`](../backend/tests/test_gemini_agent.py#L244-L250) — проверяет извлечение точного HTTP-кода и причины отказа Google API (`ACCESS_TOKEN_TYPE_UNSUPPORTED`) для диагностического бейджа `model_used`.
18. [`test_last_working_gemini_model_cache_and_thinking_budget_zero`](../backend/tests/test_gemini_agent.py#L254-L280) — проверяет кэширование рабочей модели Gemini в `_LAST_WORKING_GEMINI_MODEL` и установку `thinking_budget=0` / `max_output_tokens=1200`.

### 2.4. [`backend/tests/test_routing.py`](../backend/tests/test_routing.py) (10 тестов)
16. [`test_time_parsing_helpers`](../backend/tests/test_routing.py#L27-L31) — проверяет перевод времени `HH:MM` в минуты от полуночи и обратно.
17. [`test_calculate_sunset_winter_time_switch`](../backend/tests/test_routing.py#L34-L40) — проверяет астрономический расчет заката через `astral` до и после перехода Европы на зимнее время (24.10.2026 vs 25.10.2026).
18. [`test_always_adds_planned_duration_and_day_start_origin`](../backend/tests/test_routing.py#L44-L102) — проверяет, что каждая активная точка с `planned_duration_min > 0` прибавляет свое время к `ETA` (`ETD = ETA + planned_duration_min`), далекий GPS ($> 150$ км) игнорируется, а `Day 2` стартует от финальной точки `Day 1`.
19. [`test_calculate_day_route_and_conflicts_and_what_if`](../backend/tests/test_routing.py#L106-L168) — проверяет каскадный расчет `ETA`/`ETD`, детекцию конфликта закрытия/заката, расчет крюка `detour_delta_min` в режиме «Примерить в маршрут» и фильтрацию аварийных 2-точечных прямых линий в `RouteLegCache`.
20. [`test_smart_geo_insertion_between_nearest_stops_and_across_days`](../backend/tests/test_routing.py#L171-L245) — проверяет умную гео-вставку новой точки между ближайшими пунктами маршрута по минимальному крюку $\Delta d$, выбор лучших дней (`suggest_insertions_across_days`) и SQLite-кэш сегментов OSRM (`RouteLegCache`).
21. [`test_what_if_inserts_optional_place_in_middle_by_sort_order_not_at_end`](../backend/tests/test_routing.py#L253-L299) — проверяет, что в режиме `What-If` (`preview_place_id`) опциональная точка (`1.7б`) встраивается ровно между соседними точками дня (`1.6` и `1.11`) по своему `sort_order`, а не в самый конец маршрута.
22. [`test_walking_elevation_and_day8_airport_deadline`](../backend/tests/test_routing.py#L306-L378) — проверяет расчет пешего подъема в гору ($3.5\text{ км/ч}$ + штраф $+2.5\text{ мин}$ за $+10\text{ м}$ набора высоты, предупреждение `Подъем +40 м`) и критический дедлайн возврата машины в аэропорт Братиславы в День 8 (`14:30`, предупреждение при `ETA > 14:15`).
23. [`test_deterministic_routing_includes_close_stops_and_3km_walk_rule`](../backend/tests/test_routing.py#L381-L455) — проверяет детерминированный роутер: честное включение всех активных точек (включая близкие парковки `< 500 м` вроде `1.4б. Парковка возле кладбища`), отсутствие выдуманных промежуточных обходных координат и виртуальных 44-минутных пеших возвратов, а также правило `walking` (пешком ТОЛЬКО если `transport_mode == "walking"` И расстояние $\le 3$ км, иначе `driving`).
24. [`test_driving_from_walking_stop_starts_from_parking_and_uses_db_elevation`](../backend/tests/test_routing.py#L494-L606) — проверяет цепочку `1.4а (авто) -> 1.4 (пешком) -> 1.4б (авто) -> 1.5а (авто)`: выезд на авто после пешей точки (`1.4. Замок Бецков`) строится от парковки (`1.4а`) непосредственно в `1.4б`, после чего новым автомобильным якорем становится `1.4б`, и следующий сегмент `1.4б -> 1.5а` стартует строго из координат `1.4б`, а набор высоты берется мгновенно из поля `Place.elevation_m` в БД.
25. [`test_unloop_day_route_2opt_fixes_trnava_loop_and_protects_linked_pairs`](../backend/tests/test_routing.py#L572-L699) — проверяет 2-opt распутывание возвратных петель `unloop_day_route_2opt` (сценарий Дня 1 с Трнавой между парковкой Бецкова `1.4а` и Замком Бецков `1.4`), защиту связанных пар от разрыва и строгую вставку `insert_place_after_anchor`.

### 2.5. [`backend/tests/test_geo_tracker.py`](../backend/tests/test_geo_tracker.py) (4 теста)
21. [`test_multi_device_consensus_and_manual_override`](../backend/tests/test_geo_tracker.py#L22-L46) — проверяет выбор телефона с наилучшей точностью `accuracy_meters` среди участников и приоритет ручной поправки (`is_manual_override=True`).
22. [`test_stay_cluster_auto_checkin_and_checkout`](../backend/tests/test_geo_tracker.py#L50-L85) — проверяет автоматический Check-in при нахождении в радиусе 250 м $\ge 4$ минут и автоматический Check-out с расчетом `actual_duration_min` при отъезде $> 400$ м.
23. [`test_stay_cluster_unplanned_stop_deduplication_and_fuel_filter`](../backend/tests/test_geo_tracker.py#L89-L161) — проверяет строгую дедупликацию в радиусе 350 м по всем статусам `UnconfirmedStop` (`pending`, `discarded`, `promoted_to_place`) и разным устройствам, а также фильтрацию АЗС (`amenity=fuel`).
24. [`test_format_nominatim_place_description_roads_pois_and_addresses`](../backend/tests/test_geo_tracker.py#L165-L215) — проверяет умное форматирование ответа Nominatim: превращение числового номера дороги `"1753"` в `"Дорога / Трасса № 1753 (в районе Cimenná)"`, добавление префиксов категорий для замков и ресторанов (`"Достопримечательность / Замок: ..."`, `"Кафе / Ресторан: ..."`) и форматирование почтовых адресов (`"Адрес: ..."`).

### 2.6. [`backend/tests/test_api_routers.py`](../backend/tests/test_api_routers.py) (10 интеграционных тестов)
24. [`test_convert_to_base_currency_math_and_edge_cases`](../backend/tests/test_api_routers.py#L35-L46) — проверяет математику конвертации `EUR`, `USD`, `ILS`, защиту от нулевого курса и отклонение нулевых сумм.
25. [`test_trips_and_kml_import_and_stats_export`](../backend/tests/test_api_routers.py#L49-L82) — проверяет HTTP-эндпоинты списка и создания поездок, загрузки KML-файла и экспорта сводного отчета.
26. [`test_places_guide_routing_and_hotels`](../backend/tests/test_api_routers.py#L85-L185) — проверяет создание точки с умной гео-вставкой между соседними пунктами, `POST /suggest-insertions`, `PUT /days/{day}/reorder`, `DELETE /places/{id}`, `GET /reverse-geocode`, чтение `.md` гида, перенос точки на другой день, расчет маршрута и генерацию ссылок на отели.
27. [`test_expenses_parking_gps_and_ai_chat`](../backend/tests/test_api_routers.py#L188-L240) — проверяет создание мультивалютного расхода с кастомной категорией, сохранение парковки и отправку сообщения в чат с ИИ-штурманом.
28. [`test_google_auth_and_single_active_trip_star`](../backend/tests/test_api_routers.py#L510-L567) — проверяет регистрацию/вход через Google (`POST /api/auth/google`), чтение профиля (`GET /api/auth/me`), привязку единственной активной поездки со звездочкой (`PATCH /api/auth/me/active-trip`) и фильтрацию сводного отчета по конкретному дню (`GET /api/trips/{slug}/stats-export?day_number=1`).

### 2.7. [`backend/tests/test_weather_and_briefing.py`](../backend/tests/test_weather_and_briefing.py) (5 тестов, 1 временно пропущен `@pytest.mark.skip`)
28. [`test_wmo_weather_code_precipitation_intensity_and_wc_coffee_inference`](../backend/tests/test_weather_and_briefing.py#L43-L89) — проверяет декодирование кодов WMO Open-Meteo, классификацию интенсивности осадков в `мм/ч` (`classify_precipitation`) и авто-определение наличия туалета и кофе (`infer_wc_and_coffee`).
29. [`test_weather_service_caching_and_day_weather_endpoint`](../backend/tests/test_weather_and_briefing.py#L92-L183) — проверяет почасовой прогноз `GET /days/{day}/weather`, 30-минутный кэш в памяти и таблице `WeatherCache`, а также генерацию предупреждения о дожде на открытой точке (`rain_warning`).
30. [`test_morning_briefing_generation_and_text_formatting`](../backend/tests/test_weather_and_briefing.py#L187-L259) — проверяет генерацию сводки погоды `GET /days/{day}/briefing` (режимы `trip_date` и `today`), исключение уже посещенных точек (`status == "visited"`) из `share_text`, ограничение длины текста для `t.me/share/url` до `<= 1500` символов и разбивку длинных сообщений `split_telegram_message_chunks`.
31. [`test_morning_briefing_telegram_auto_detect_and_dispatch`](../backend/tests/test_weather_and_briefing.py#L262-L494) — временно помечен `@pytest.mark.skip(reason="Telegram send tests temporarily disabled")` для предотвращения отправки тестовых сообщений в Telegram.
32. [`test_parking_timer_pitstops_and_gastro_prompt`](../backend/tests/test_weather_and_briefing.py#L497-L548) — проверяет сохранение таймера парковки (`duration_min` в `POST /parking`), поиск санитарных остановок (`WC + Кофе`) в радиусе 5 км `GET /pitstops` и включение раздела «Что заказать здесь (Шпаргалка по меню)» в промпт генерации гида для кафе/колыб.

### 2.8. [`backend/tests/test_migrations_v2.py`](../backend/tests/test_migrations_v2.py) (4 теста миграции БД v2, Quota Guard и блокировки полей)
43. [`test_v1_to_v2_migration_backup_preservation_and_idempotency`](../backend/tests/test_migrations_v2.py#L173-L270) — проверяет `PRAGMA wal_checkpoint(FULL)`, создание резервных копий `users.db.v1.bak` и `trip.db.v1.bak`, разделение `GlobalBase` и `TripBase`, маппинг исторических имен `PARTICIPANTS` в `trip_members`, сохранение `trip_mode='roadtrip'` и `map_provider='leaflet'` для `slovakia-2026`, авто-бэкфилл `trip_days`, однократное копирование `.md` в `ai_story`, заполнение `place_categories` и идемпотентность повторного запуска мигратора.
44. [`test_new_city_trip_defaults_and_relational_v2_graph`](../backend/tests/test_migrations_v2.py#L274-L370) — проверяет создание новой городской поездки v2 (`trip_mode='city'`, `map_provider='google'`, `timezone='Europe/Rome'`) и целостность графа таблиц `Booking -> TripDay -> DayStop -> RouteLeg -> Ticket`.
45. [`test_quota_guard_cache_hit_and_hard_cap_429`](../backend/tests/test_migrations_v2.py#L374-L448) — проверяет работу `execute_with_quota_guard`: возврат ответа из `google_api_cache` без списания лимита, атомарный инкремент `google_api_usage` и жесткую блокировку `QuotaExceededError` (`HTTP 429`) без обращения к серверам Google при достижении дневного лимита.
46. [`test_locked_fields_protection_and_multicategory_enrichment_matrix`](../backend/tests/test_migrations_v2.py#L451-L498) — проверяет защиту ручных правок расписания и `last_entry_offset_min` через `merge_logistics_respecting_locks` и расчет приоритетов матрицы автообогащения для мультикатегорийных точек (`["food_snack", "sight"]`).

### 2.9. [`backend/tests/test_auth_and_members.py`](../backend/tests/test_auth_and_members.py) (4 интеграционных теста авторизации, ролей, публичного конфига и взаиморасчетов)
47. [`test_allowed_emails_filter_and_is_approved_flag`](../backend/tests/test_auth_and_members.py) — проверяет блокировку посторонних аккаунтов через `ALLOWED_EMAILS` и `is_approved=False` (`HTTP 403`).
48. [`test_google_offline_oauth_consent_and_encrypted_refresh_token`](../backend/tests/test_auth_and_members.py) — проверяет генерацию OAuth ссылки (`access_type=offline`, `prompt=consent`, `calendar.readonly`, `gmail.readonly`) и обратимое шифрование `refresh_token` в `user_accounts.google_refresh_token_enc`.
49. [`test_trip_members_roles_invites_and_expense_splitting`](../backend/tests/test_auth_and_members.py) — проверяет авто-назначение `owner` создателю поездки, добавление участников по email и `invite_token`, защиту единственного `owner` и точное деление мультивалютных расходов (`member_balances`, `settlements`) строго между участниками поездки.
50. [`test_public_config_exposes_only_frontend_keys_never_server_secrets`](../backend/tests/test_auth_and_members.py) — проверяет, что `GET /api/public-config` отдает только публичные фронтенд-ключи карт и OAuth, никогда не раскрывая `GOOGLE_MAPS_SERVER_API_KEY` или `GOOGLE_CLIENT_SECRET`.

### 2.10. [`backend/tests/test_places_multicategory_ai.py`](../backend/tests/test_places_multicategory_ai.py) (3 теста мультикатегорий, Google Places FieldMask и ForceEnrich)
50. [`test_economical_field_mask_excludes_expensive_skus_and_parses_siesta`](../backend/tests/test_places_multicategory_ai.py) — проверяет отсутствие дорогих полей (`reviews`, `editorialSummary`, `atmosphere`) в `X-Goog-FieldMask` и парсинг двойных интервалов сиесты из `regularOpeningHours`.
51. [`test_google_places_search_fieldmask_cache_and_quota_guard`](../backend/tests/test_places_multicategory_ai.py) — проверяет передачу `X-Goog-FieldMask` в `GET /places/google-search`, 30-дневное кэширование в `google_api_cache` и блокировку `HTTP 429` при исчерпании дневного лимита `Quota Guard`.
52. [`test_multicategories_user_notes_isolation_locked_fields_and_force_enrich`](../backend/tests/test_places_multicategory_ai.py) — проверяет мультикатегорийный CRUD с синхронизацией `layer_category`, экономию ИИ при создании `via` / `transport`, неприкосновенность `user_notes` и `locked_fields_json` при повторном обогащении и работу `POST /places/{id}/enrich` на станции фуникулера и транзитной `via`-точке.

### 2.11. [`backend/tests/test_bookings_and_imports.py`](../backend/tests/test_bookings_and_imports.py) (3 теста `.env`, импорта броней Gmail/Calendar/PDF и списков Google Maps)
53. [`test_deterministic_dotenv_priority_and_expense_payment_date`](../backend/tests/test_bookings_and_imports.py) — проверяет приоритет `backend/.env` (`override=True`) над корневым `.env` (`override=False`) и сохранение `payment_date` в таблице `expenses`.
54. [`test_booking_sync_dedup_apartment_changeover_and_draft_conflicts`](../backend/tests/test_bookings_and_imports.py) — проверяет импорт броней из Gmail, Google Calendar и PDF-ваучеров, дедупликацию `(source, source_message_id)` до обращения к LLM, расстановку `start_booking_id` / `end_booking_id` в день смены апартаментов и детекцию конфликта с черновым отелем.
55. [`test_google_saved_list_delta_sync_bulk_defer_autocomplete_and_map_pin`](../backend/tests/test_bookings_and_imports.py) — проверяет дельта-синхронизацию списка Google Maps без перезаписи `user_notes` и `locked_fields`, отложенное обогащение при импорте `> 10` точек, `Autocomplete` с `session_token` и создание `map_pin` за 0 внешних запросов.

### 2.12. [`backend/tests/test_tickets_vault.py`](../backend/tests/test_tickets_vault.py) (1 комплексный тест Ticket Vault)
56. [`test_ticket_vault_expense_sync_fixed_time_slot_and_offline_file`](../backend/tests/test_tickets_vault.py) — проверяет CRUD билета в `Ticket Vault`, авто-создание/обновление связанного расхода в `expenses` с `payment_date`, синхронизацию `day_stops.fixed_time_slot`, валидацию форматов и раздачу PDF с заголовками кэширования для PWA Offline Mode.

### 2.13. [`backend/tests/test_city_timeline_and_legs.py`](../backend/tests/test_city_timeline_and_legs.py) (3 теста попарных `route_legs`, таймлайна, слоев Дня N и радара `nearby-now`)
57. [`test_google_routes_modes_time_bucketing_via_pause_steep_climb_and_quota_fallback`](../backend/tests/test_city_timeline_and_legs.py) — проверяет `walk`/`transit`/`taxi` (`TRAFFIC_UNAWARE`), бакетирование кэша `transit`, паузы на `via`-точках, подъем `> 60 м` (`steep_climb`) и Haversine-фоллбэк при `QuotaExceededError`.
58. [`test_cascade_timeline_siesta_last_entry_last_train_cross_day_visited_and_suggested_fixes`](../backend/tests/test_city_timeline_and_legs.py) — проверяет день смены жилья, конфликты `siesta_overlap`, `missed_last_entry`, `after_last_transit`, кросс-дневной `already_visited_other_day`, Deep Link живой навигации и генерацию точечных `suggested_fixes` (`switch_leg_mode`, `swap_stops`, `replace_with_option`).
60. [`test_day_context_layers_remote_excursion_weather_nearby_now_and_roadtrip_compat`](../backend/tests/test_city_timeline_and_legs.py) — проверяет `DayContextMapLayers` (`active_options` vs `muted_places`), локальный прогноз погоды для выездной локации `> 10 км`, радар `nearby-now` и отсутствие регрессий на `slovakia-2026` (`roadtrip`).

### 2.14. [`backend/tests/test_stage6_hub_kml_draft_routes.py`](../backend/tests/test_stage6_hub_kml_draft_routes.py) (4 теста Этапа 6: Trip Hub, KMZ в City, автогруппировка, `Draft Leg Mode` и транслитерация/пред-одобрение участников)
61. [`test_no_forced_slovakia_trip_and_city_presets_lookup`](../backend/tests/test_stage6_hub_kml_draft_routes.py) — проверяет отсутствие насильного создания `slovakia-2026` при чистом старте или наличии других поездок, а также автопоиск координат и `timezone` города через `GET /api/trips/city-presets`.
62. [`test_kmz_import_into_city_trip_options_pool_and_local_auto_grouping`](../backend/tests/test_stage6_hub_kml_draft_routes.py) — проверяет импорт сжатого `.kmz` архива в пул опций `city`-поездки с записью описаний в `user_notes` и локальную автогруппировку по дням (`POST /days/auto-group-draft`) с учетом `closed_weekdays`.
63. [`test_draft_leg_mode_zero_google_calls_on_mutations_and_exact_route_on_demand`](../backend/tests/test_stage6_hub_kml_draft_routes.py) — доказывает строгие `0` сетевых вызовов к `routes.googleapis.com` и `maps.googleapis.com/maps/api/elevation` при серии `POST /stops`, `PUT /stops/reorder` и `move-to-day` (`estimation_source='draft_haversine'`), и точный расчет полилайна только по явному `POST /days/{day}/calculate-exact-route`.
64. [`test_create_cyrillic_naples_trip_with_owner_duplicate_and_pending_member_oauth_link`](../backend/tests/test_stage6_hub_kml_draft_routes.py) — проверяет транслитерацию кириллического названия (`"Неаполь 12-2026"` -> `"neapol-12-2026"`, `"Неаполь"` -> `"neapol"`), отсутствие `IntegrityError` при передаче email владельца в `member_emails`, создание пред-одобренного `pending:` аккаунта для второго участника и его бесшовную привязку при первом входе через Google OAuth.

### 2.15. [`backend/tests/test_stage7_oauth_list_crud_i18n.py`](../backend/tests/test_stage7_oauth_list_crud_i18n.py) (4 теста Этапа 7: иврит/диакритика, OAuth Callback, `409`/`PATCH`/`DELETE` поездок и парсинг `entitylist/getlist` + `HTTP 422`)
65. [`test_transliterate_hebrew_including_final_letters_and_european_diacritics`](../backend/tests/test_stage7_oauth_list_crud_i18n.py) — проверяет транслитерацию иврита (`א–ת`, включая конечные буквы `ך, ם, ן, ף, ץ`) и снятие европейской диакритики (`Čičmany`, `Kraków`, `Łódź`, `München Straße`) в читаемые ASCII-slug.
66. [`test_google_oauth_callback_exchanges_code_merges_pending_and_redirects`](../backend/tests/test_stage7_oauth_list_crud_i18n.py) — проверяет `GET /api/auth/google/callback`: обмен `code`, склейку `pending:` аккаунта с реальным профилем Google, сохранение `google_refresh_token_enc` и `302 RedirectResponse` обратно во фронтенд (`/?oauth_connected=1&trip=...`).
67. [`test_duplicate_trip_name_409_conflict_edit_dates_preserving_stops_and_delete`](../backend/tests/test_stage7_oauth_list_crud_i18n.py) — проверяет `HTTP 409 Conflict` при дубликате названия поездки, успешное создание дубликата с `confirm_duplicate=True`, редактирование параметров и дат (`PATCH /api/trips/{slug}`) с сохранением `day_stops` при сокращении дней и полное удаление поездки (`DELETE /api/trips/{slug}`).
68. [`test_google_saved_list_returns_422_on_empty_extraction_and_parses_entitylist`](../backend/tests/test_stage7_oauth_list_crud_i18n.py) — проверяет возврат `HTTP 422` при `0` извлеченных мест из ссылки Google Maps и разбор реального формата `/maps/preview/entitylist/getlist` с XSSI-префиксом `)]}'` и сохранением комментария на иврите строго в `user_notes`.

### 2.16. [`backend/tests/test_stage7_finetuning.py`](../backend/tests/test_stage7_finetuning.py) (3 теста Fine-tuning Этапа 7: Auth Gate, 30-дневная сессия, дедупликация броней, входные билеты Gmail и свободный график дня)
69. [`test_auth_gate_30day_cookie_and_legacy_fake_accounts_cleanup`](../backend/tests/test_stage7_finetuning.py) — проверяет возврат `HTTP 401` без сессии (`Auth Gate`), установку 30-дневной `httpOnly` cookie `trippilot_session` и автоперенос прав `owner`, членства и расходов с технических legacy-заглушек (`*@trippilot.local`, `*.trippilot@gmail.com`) на реальный аккаунт владельца без затрагивания приглашенных `pending:` участников.
70. [`test_semantic_booking_dedup_places_sync_and_gmail_ticket_pipeline`](../backend/tests/test_stage7_finetuning.py) — проверяет семантическую склейку дублей между Gmail и Google Calendar (по PNR, номеру рейса и близости координат жилья), автосинхронизацию подтвержденного жилья и аэропортов в `places` на карте, а также скачивание PDF-билета из вложения Gmail в `Ticket Vault`, синхронизацию цены в `expenses` (`payment_date`) и автовставку точки в `day_stops` нужного дня со слотом `fixed_time_slot`.
71. [`test_flexible_day_backward_deadlines_flight_bounds_and_unlimited_place_reuse`](../backend/tests/test_stage7_finetuning.py) — проверяет свободный график без обязательных часов (`day_start_time = None`, `planned_duration_min = None`), обратный дедлайн `latest_exit_time` до жесткого слота и до выезда в аэропорт в последний день, предупреждение `cannot_fit_before_slot` и трехкратное добавление одного жилья в маршрут одного дня с картой `planned_days_by_place_id`.

### 2.17. [`backend/tests/test_stage8_pdf_and_map_poi.py`](../backend/tests/test_stage8_pdf_and_map_poi.py) (3 теста Этапа 8: разбор многостраничных PDF-билетов через `pypdf` + inline PDF в Gemini, общеевропейский поиск Gmail и детали нативных POI карты)
72. [`test_european_date_normalization_and_multilingual_gmail_query`](../backend/tests/test_stage8_pdf_and_map_poi.py) — проверяет конвертацию европейских дат `DD/MM/YYYY - HH:MM` и наличие общеевропейских ключевых слов бронирований (`prenotazione`, `conferma`, `biglietteria`, `ingresso`, `ordine`, `reserva`, `entrada`, `billet`) в фильтре Gmail.
73. [`test_import_two_page_pdf_ticket_creates_single_day_stop_vault_ticket_and_summed_expense`](../backend/tests/test_stage8_pdf_and_map_poi.py) — проверяет разбор реального двухстраничного сжатого PDF-билета со слоговым переносом названия, датой `14/12/2026 - 17:30` и двумя билетами по `12.00 EUR`: передачу `inline_document=("application/pdf", ...)` в Gemini, создание **одной** остановки `DayStop` в день `2026-12-14` с `fixed_time_slot = "17:30"`, сохранение PDF и кодов билетов в `Ticket Vault`, правила входа в `ai_practical_tips` и запись суммарного расхода `24.00 EUR` с `payment_date = 2026-12-10`.
74. [`test_google_native_poi_details_endpoint_uses_cache_and_infers_category`](../backend/tests/test_stage8_pdf_and_map_poi.py) — проверяет `GET /places/google-details` для клика по нативному POI на подложке Google Maps с автоопределением категории по `types`.
75. [`test_place_details_field_masks_never_have_places_prefix`](../backend/tests/test_stage8_pdf_and_map_poi.py) — проверяет отсутствие префикса `places.` в масках одиночного запроса `GET /v1/places/{place_id}` (`PLACE_DETAILS_FIELD_MASK`, `RICH_POI_DETAILS_FIELD_MASK`).
76. [`test_accommodation_booking_overrides_default_sight_category_and_keeps_user_notes`](../backend/tests/test_stage8_pdf_and_map_poi.py) — проверяет переопределение дефолтной категории `sight` на `accommodation` (`is_primary=True`) с сохранением `user_notes` и исключением жилья из пула музеев `active_options`.

### 2.18. [`backend/tests/test_stage9_poi_and_schedule_import.py`](../backend/tests/test_stage9_poi_and_schedule_import.py) (5 тестов Этапа 9: IPv4 + OSM POI фоллбэк, `.docx`/Google Docs, по-дневный парсер путеводителей без мусора и `fixed_time_slot`, коррекция exclusive `end.date` Google Calendar и математика пересечения ночей)
77. [`test_ipv4_transport_and_osm_poi_fallback_with_sqlite_cache`](../backend/tests/test_stage9_poi_and_schedule_import.py) — проверяет привязку серверного клиента Google к IPv4 (`local_address='0.0.0.0'`) и бесплатный резервный эндпоинт `GET /places/osm-fallback` (Overpass 30 м + Nominatim, часы работы с сиестой и кэширование в `google_api_cache`).
78. [`test_docx_and_google_docs_url_extraction_and_closed_doc_422`](../backend/tests/test_stage9_poi_and_schedule_import.py) — проверяет извлечение параграфов и таблиц из `word/document.xml` файла `.docx`, экспорт текста по ссылке Google Docs (`/document/d/{ID}/export?format=txt`) и возврат ошибки при закрытом доступе.
79. [`test_schedule_import_cross_language_matching_booking_priority_and_zero_routes_api`](../backend/tests/test_stage9_poi_and_schedule_import.py) — проверяет поток `Preview -> Apply`: кросс-языковой матчинг русских названий документа с локальными пинами карты, `0` вызовов `routes.googleapis.com` (`Draft Leg Mode`), сохранение авторских советов в `user_notes`, оставление опциональных мест в пуле опций и безусловный приоритет купленного билета (точка остается в дне билета со слотом `17:30`, а в дне из документа появляется информационная пометка `schedule_warnings` с поддержкой удаления).
80. [`test_gcal_all_day_exclusive_dates_and_changeover_day_zero_false_conflicts`](../backend/tests/test_stage9_poi_and_schedule_import.py) — проверяет коррекцию exclusive `end.date` цельнодневных событий отелей из Google Calendar (`12..17 -> 12..16`, `16..18 -> 16..17`), приоритет точных часов из Gmail, защиту точек подтвержденного жилья в `places` (`< 250 м`) от ложного конфликта `draft_place_hotel` и корректный день смены жилья (`is_accommodation_change_day = True`, `0` конфликтов).
81. [`test_per_day_schedule_parser_filters_junk_prices_merges_notes_ignores_walk_times_as_fixed_slots_and_clears_day`](../backend/tests/test_stage9_poi_and_schedule_import.py) — проверяет разбиение большого гида на вводную шапку (`context.md`) и изолированные секции дней, фильтрацию фраз «Как добраться:...», цен «15 € (+2 € сад)» и отвергнутого капсульного отеля, прямое чтение встроенных координат `(lat, lng)` за `0` вызовов геокодера, отсутствие записи ориентировочного времени прогулки в `fixed_time_slot`, а также работу `DELETE /days/{day}/stops` и `POST /schedule-import/reset`.

---

## 3. Полный каталог тестов Фронтенда (`frontend/src/__tests__/`)

### 3.1. [`frontend/src/__tests__/utils_and_hooks.test.tsx`](../frontend/src/__tests__/utils_and_hooks.test.tsx) (7 тестов)
1. [`testBuildNavigationLinksScenario`](../frontend/src/__tests__/utils_and_hooks.test.tsx#L19-L24) — проверяет генерацию навигационных ссылок 1-клик для Waze, Google Maps и Mapy.cz.
2. [`testStripMarkdownForSpeechScenario`](../frontend/src/__tests__/utils_and_hooks.test.tsx#L29-L34) — проверяет очистку Markdown-разметки перед озвучиванием в `window.speechSynthesis`.
3. [`testCalculateDistanceMetersScenario`](../frontend/src/__tests__/utils_and_hooks.test.tsx#L39-L42) — проверяет расчет расстояния в метрах на клиенте.
4. [`testGetDirectionForLocaleScenario`](../frontend/src/__tests__/utils_and_hooks.test.tsx#L47-L51) — проверяет возврат `ltr` для русского языка и `rtl` для иврита.
5. [`testUseThemeAndDirectionScenario`](../frontend/src/__tests__/utils_and_hooks.test.tsx#L56-L71) — проверяет переключение темы Light/Dark и установку `dir="rtl"` на `document.documentElement`.
6. [`testUseSpeechGuideScenario`](../frontend/src/__tests__/utils_and_hooks.test.tsx#L76-L91) — проверяет запуск и остановку голосового плеера `useSpeechGuide`.
7. [`testParkingTimerAndGastroCheatSheetScenario`](../frontend/src/__tests__/utils_and_hooks.test.tsx#L190-L255) — проверяет расчет таймера оплаченной парковки (`computeParkingTimerState` / `useParkingTimer`), триггер 15-минутного `Persistent Toast` с кнопкой «Пешком к машине» и гастро-шпаргалку (`gastroCheatSheet.ts`).

### 3.2. [`frontend/src/__tests__/components.test.tsx`](../frontend/src/__tests__/components.test.tsx) (7 тестов)
8. [`testHeaderBarAndParkingScenario`](../frontend/src/__tests__/components.test.tsx#L277-L460) — проверяет строго однострочную верстку `HeaderBar` (`flex items-center justify-between flex-nowrap h-14`, `z-[700]`), прижатие блока инструментов вправо (`ms-auto flex items-center gap-1.5`) вплотную перед кнопкой выбора поездки и профилем, мобильное выпадающее меню инструментов `[•••]` (`header-mobile-tools-menu` с `z-[900]`), единую кнопку парковки `Где [Car]?`, круглую кнопку профиля пользователя `UserMenuPopover`, единый список поездок `TripsSubmenuList` и меню текущей поездки `TripActionsMenu`.
9. [`testUnplannedStopsBarScenario`](../frontend/src/__tests__/components.test.tsx#L443-L483) — проверяет плавающий Zero-CLS баннер обнаруженных 4+ минутных остановок и кнопку сохранения в маршрут.
10. [`testDayTimelineConflictResolutionScenario`](../frontend/src/__tests__/components.test.tsx#L488-L809) — проверяет управление выдвижной панелью маршрута за выступающий язычок (Drag Handle: `bottom-sheet-drag-handle` с `w-12 h-1.5 rounded-full` и `desktop-sidebar-toggle-btn` с `h-12 w-1.5 rounded-full`) со стопами `0%`, `30%`, `50%`, `75%`, `100%` (`getNextSheetSnapOnTap`, `resolveSheetSnapFromDrag`, отсутствие кнопок процентов `sheet-snap-*` и открытие из `0%` сразу на `50%`), 3-строчную карточку `DayStopCard`, инлайн-переименование по карандашику, удаление по корзине, отображение конфликта заката/закрытия, индикатора крюка What-If (`+25 мин крюк`) и вызов 3 кнопок решения.
11. [`testPlaceCardModalTabsScenario`](../frontend/src/__tests__/components.test.tsx#L814-L843) — проверяет открытие модального окна локации, загрузку `.md` гида и переключение вкладок «Впечатления» и «Расходы».
12. [`testChatAndStatsModalsScenario`](../frontend/src/__tests__/components.test.tsx#L848-L929) — проверяет отправку сообщения в шторку `GeminiChatDrawer`, сохранение ответа из архива в заметки места и отображение отчета в `StatsExportModal`.
13. [`testMapPreviewOverlayAndMarkdownRendererScenario`](../frontend/src/__tests__/components.test.tsx#L934-L1036) — проверяет чистый рендеринг `MarkdownRenderer`, диалог подтверждения названия с кнопкой очистки `✕` (`end-2`), выбор дня гео-вставки и меню навигаторов `Поехать сюда` в `MapPreviewOverlay`.
14. [`testStage2WeatherBriefingParkingGastroScenario`](../frontend/src/__tests__/components.test.tsx#L1086-L1670) — проверяет карточку сохраненной парковки с крупной кнопкой `[Пешком к машине]` в `ParkingModal`, размещение кнопок `Рядом со мной` и `[Кофе + М|Ж по пути]` в блоке инструментов `HeaderBar`, отображение дат без года на кнопках дней (`Д1 • 24.10`, `Д22 • 14.11`), компактную кнопку календаря `TripCalendarPopover` без слова «Календарь» (с белой иконкой в активном состоянии, `z-[900]` и подсветкой сегодняшней даты `todayIso` с `ring-2 ring-primary` и бейджем «Сегодня»), единый стиль 4 кнопок `MapFloatingControls` (`Поиск`, `Прицел`, `+`, `−` с `z-[400]` и абсолютным раскрытием строки поиска без сдвига нижних кнопок), карусель `HorizontalDragScroll` с захватом поверх кнопок и блокировкой случайного клика в `onClickCapture`, погодный радар `WeatherBadge`, окно «Сводка погоды» (`MorningBriefingModal`), `TelegramSettingsModal` и гастро-шпаргалку в `PlaceCardModal`.

### 3.3. [`frontend/src/__tests__/city_layers_and_zoom.test.tsx`](../frontend/src/__tests__/city_layers_and_zoom.test.tsx) (4 теста City Mode: зум и мультикатегории)
15–16. `Фикс зума карты (useMapZoomLock)` — проверяют полное отсутствие вызовов `fitBounds` и отсутствие сброса зума `17 -> 15` при клике на пин (`source='pin'`) или карточку в списке (`source='list'`), а также вызов `fitBounds` строго при смене активного дня или нажатии кнопки «Весь день».
17–18. `Контекстные слои Дня N и мультикатегорийность` — проверяют видимость мультикатегорийной точки (`["food_snack", "sight"]`) при включении хотя бы одного её слоя, рендер вторичного индикатора `pin-secondary-cat`, серый слой `muted` и интерактивность `CityLayerChipsBar`.

### 3.4. [`frontend/src/__tests__/city_timeline_and_tickets.test.tsx`](../frontend/src/__tests__/city_timeline_and_tickets.test.tsx) (4 теста City Mode: переходы, конфликты, Autocomplete и офлайн-билеты)
19–20. `RouteLegCard и разрешение конфликтов suggested_fixes` — проверяют переключение режима транспорта на сегменте, предупреждение крутого подъема `steep_climb` (`+84 м`), кросс-дневной статус «Уже посещено в День 1» и применение `suggested_fixes` в 1 клик.
21. `Places Autocomplete с единым session_token` — проверяет, что `OptionsPoolTab` передает строго один и тот же `session_token` на все нажатия клавиш в сессии поиска и сбрасывает его только после выбора конкретной подсказки.
22. `Ticket Vault и офлайн Cache Storage API` — проверяет сохранение загруженного PDF/QR билета в браузерный `Cache Storage API` (`trippilot-ticket-vault-v2`) и его успешное открытие в авиарежиме при отключенной сети.

### 3.5. [`frontend/src/__tests__/trip_hub_and_draft_routes.test.tsx`](../frontend/src/__tests__/trip_hub_and_draft_routes.test.tsx) (5 тестов Этапа 6: Trip Hub, Архив, Визард, единый Импорт из шапки и Draft Leg Mode)
23–24. `Умный выбор стартовой поездки и Архив` — проверяют `resolveInitialTripEntry` (текущая поездка на сегодняшнем дне, ближайшая будущая на Дне 1, только архивные или 0 поездок -> `Trip Hub`), открытие архивной поездки строго на Дне 1 и скрытие live-GPS маркеров по умолчанию (`toggle-archived-gps-btn`).
25–27. `Визард создания поездки, единый Импорт и UI чернового/точного маршрута` — проверяют переход Шаг 1 -> Шаг 2 (вкладки Список Google, `KML / KMZ`, Отели и Рейсы) в `CreateTripWizardModal`, открытие универсальной модалки `Импорт мест и броней` из меню шапки `TripActionsMenu` в режиме `city`, кнопку «Рассчитать точный маршрут» с бейджем черновых переходов, перенос остановки в другой день и кнопку «Черновая автогруппировка по дням».

### 3.6. [`frontend/src/__tests__/stage7_ux_errors_and_crud.test.tsx`](../frontend/src/__tests__/stage7_ux_errors_and_crud.test.tsx) (4 теста Этапа 7: разбор `detail` без сырого JSON, контекстные кнопки импорта, диалог `409` и редактирование/удаление поездки)
28. `извлекает чистый текст detail из JSON-ответов FastAPI и массивов Pydantic без сырого JSON` — проверяет `extractApiErrorMessage` на строковом `detail`, вложенном объекте `409 Conflict` и массиве ошибок валидации Pydantic.
29. `показывает «Загрузить список» / «Загрузить брони» до первой синхронизации и «Обновить...» после нее` — проверяет контекстные названия кнопок, бейдж подключения Google OAuth и блокировку кнопки импорта броней до подключения аккаунта.
30. `при HTTP 409 Conflict в Визарде показывает диалог дубликата и отправляет confirm_duplicate=true по подтверждению` — проверяет диалог выбора «Открыть существующую» vs «Создать еще одну с таким же именем» в `CreateTripWizardModal`.
31. `редактирует параметры и удаляет поездку с подтверждением в TripSettingsEditModal` — проверяет сохранение параметров `PATCH /api/trips/{slug}` и двухшаговое удаление поездки `DELETE /api/trips/{slug}`.

### 3.7. [`frontend/src/__tests__/stage7_finetuning_ui.test.tsx`](../frontend/src/__tests__/stage7_finetuning_ui.test.tsx) (5 тестов Fine-tuning Этапа 7: AuthGateOverlay, иконки броней, свободный график, мульти-использование мест и 100% непрозрачные чипсы)
32. `рендерит обязательный экран входа AuthGateOverlay с проверкой сессии и кнопкой входа через Google` — проверяет экран входа поверх размытого фона, состояние проверки сессии и вывод ошибок доступа.
33. `отображает профильные SVG-иконки по типу брони (flight, train, ferry, accommodation, event_ticket) и кнопку склейки дублей` — проверяет рендер векторных иконок `Plane`, `TrainFront`, `Ship`, `BedDouble`, `Ticket` и действие «Склеить дубли».
34. `рендерит свободный график дня, обратный дедлайн до жесткого слота и повторное использование жилья в одном дне` — проверяет бейдж «Свободный график», границы рейсов прилета/вылета, плашку «Выйти не позже HH:MM, чтобы успеть к слоту ...», окно «после HH:MM» и уникальные ключи `stop.id` при повторном добавлении жилья.
35. `сохраняет запланированные места в Пуле опций с бейджем В плане: Д1, Д3 и фильтрует их по кнопке Скрыть уже в плане` — проверяет сохранение точек в пуле для многократного использования и работу переключателя фильтрации.
36. `использует 100% непрозрачные семантические токены чипсов слоев и лаконичные подписи кнопок` — проверяет отсутствие полупрозрачности (`bg-card`, `bg-primary text-primary-foreground`) и лаконичные подписи (`Багаж`, `Опции`, `Закрытые`, `Еда`, `Кофе`, `Досуг`, `Импорт`).

### 3.8. [`frontend/src/__tests__/stage8_toasts_and_map_add.test.tsx`](../frontend/src/__tests__/stage8_toasts_and_map_add.test.tsx) (3 теста Этапа 8: многострочные тосты без `truncate`, клик по нативному POI Google Maps и быстрое добавление любых пинов с карты)
37. `рендерит длинный многострочный текст ошибки в AiToastBanner без truncate и поддерживает копирование` — проверяет `whitespace-pre-wrap break-words`, `max-h-48 overflow-y-auto` и кнопку копирования текста ошибки.
38. `перехватывает клик по нативному event.placeId (event.stop) и рендерит богатую карточку POI с рейтингом, часами сиесты и без + +` — проверяет подавление стандартного баббла Google, рендер рейтинга, статуса «Открыто сейчас», двойного окна сиесты и отсутствие дублирования `+ +` в кнопках `В Д2` / `В опции`.
39. `показывает кнопки В Д{N} без двойных плюсов для наших пинов ЛЮБЫХ категорий и кнопку Точка в панели слоев` — проверяет карточку `MapQuickAddPlaceCard` для всех слоев/категорий и кнопку `Точка`.
40. `держит слой Багаж выключенным по умолчанию и отображает активный Отель по дате дня (включая день смены жилья)` — проверяет `DEFAULT_ENABLED_CITY_LAYERS.luggage === false` и контрол `DayHotelQuickPopover` в `CityDayTopBar` с прямой навигацией в 1 клик и двумя отелями в день переезда.

### 3.9. [`frontend/src/__tests__/stage9_popover_poi_and_schedule.test.tsx`](../frontend/src/__tests__/stage9_popover_poi_and_schedule.test.tsx) (4 теста Этапа 9: портальный поповер «Отель» без обрезки, OSM-фоллбэк POI, импорт расписания `Preview -> Apply` и кнопки очистки дня / сброса импорта)
41. `зажимает координату left поповера DayHotelQuickPopover строго внутри window.innerWidth (>= 12px) в LTR и RTL и рендерит через portal в document.body` — проверяет `computeClampedPopoverPosition` на левом/правом краю и узком мобильном экране (LTR + RTL) и монтирование `position: fixed` карточки через `createPortal(..., document.body)`.
42. `отображает карточку POI с данными из OSM / браузерного SDK без красного баннера ошибки при отказе серверного ключа` — проверяет отсутствие `native-poi-error-banner` и показ бейджа `OpenStreetMap` при успешном фоллбэке.
43. `выполняет двухшаговый поток Разобрать расписание -> Применить к маршруту и отображает пометку о приоритете купленного билета в Дне N` — проверяет `ScheduleImportPanel` (`Preview -> Apply`) и кнопки `[Скрыть пометку]` / `[Добавить повторное посещение в День N]` в `CityDayTimelineTab`.
44. `поддерживает кнопки Сбросить импорт расписания в ScheduleImportPanel и Очистить день в CityDayTimelineTab` — проверяет двухшаговый сброс импорта расписания (`POST /schedule-import/reset`) и очистку остановок выбранного дня с сохранением купленных билетов (`DELETE /days/{day}/stops?keep_purchased_tickets=true`).
