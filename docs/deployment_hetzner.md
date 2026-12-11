# 🚀 Production-деплой TripPilot на `https://trip.hevratit.co.il` (Hetzner / Linux VPS)

Руководство по первичной настройке и отказоустойчивому управлению production-инфраструктурой проекта **TripPilot** на Linux VPS (Ubuntu / Debian с Docker, Nginx и Cloudflare) через [`Makefile`](../Makefile), [`scripts/deploy.sh`](../scripts/deploy.sh) и [`scripts/post_deploy_verify.sh`](../scripts/post_deploy_verify.sh).

---

## 1. Архитектура отказоустойчивого деплоя (Zero-Broken-Release + Auto-Rollback)

1. **Единый Multi-stage контейнер (`Dockerfile` + `docker-compose.prod.yml`):**
   - **Stage 1 (`frontend-builder`, `node:20-alpine`):** выполняет `npm ci`, запускает все фронтенд-тесты `npm run test -- --run` (`Vitest`) и собирает `npm run build` (`tsc && vite build`). Если падает хотя бы один тест или проверка типов — сборка образа прерывается до остановки боевого сервера.
   - **Stage 2 (`runtime`, `python:3.11-slim`):** содержит `curl`, `sqlite3`, зависимости Python (`FastAPI`, `Uvicorn`, `pytest`, `httpx`), код `backend/` (включая `backend/tests/`) и собранный `frontend/dist`.
   - FastAPI раздает и REST API (`/api/*`), и фото (`/uploads/*`), и собранный SPA (`/assets/*`, корневую статику и SPA-фоллбэк `index.html` через [`backend/app/services/spa_static.py`](../backend/app/services/spa_static.py)).
   - Uvicorn запускается с `--proxy-headers --forwarded-allow-ips=*` на `127.0.0.1:8085:8000`, корректно распознавая `X-Forwarded-Proto: https` от Nginx/Cloudflare для формирования `redirect_uri=https://trip.hevratit.co.il/api/auth/google/callback` и установки флага `Secure` на `httpOnly` cookie `trippilot_session`.

2. **6-фазная транзакция деплоя (`make deploy`):**
   - **Фаза 1 (Локальный фильтр):** прогон локальных `pytest`, `Vitest` и `npm run build` на Mac до отправки файлов (можно пропустить только через `SKIP_LOCAL_TESTS=1`, серверные тесты в Фазе 3 всё равно обязательны).
   - **Фаза 2 (Безопасный `rsync`):** доставка кода на VPS с жестким исключением `data/`, `*.db*`, `backend/.env`, `.env*`, `backups/`, `logs/`, `node_modules/`, `.venv/`, `.git/`.
   - **Фаза 3 (Тесты на `trippilot:candidate` ДО остановки live-контейнера):** сборка `trippilot:candidate` (внутри проходит `Vitest` + `vite build`) и изолированный запуск всех бэкенд-тестов в одноразовом контейнере без монтирования боевой базы:
     ```bash
     docker run --rm -e TRIPS_DATA_DIR=/tmp/test_data trippilot:candidate pytest
     ```
     При любой ошибке `trippilot:candidate` удаляется, а живой контейнер `trippilot:latest` продолжает работать без единой секунды простоя.
   - **Фаза 4 (Горячий бэкап предыдущей версии и SQLite):** сохранение рабочего образа `trippilot:latest` в `trippilot:previous` и атомарный онлайн-слепок всех `.db` через `sqlite3 <db> ".backup ..."` (плюс копия `places/`, `uploads/`, `tickets/`) в `backups/pre_deploy_<timestamp>/` (ротация последних 5 релизных бэкапов).
   - **Фаза 5 (Cutover):** тегирование `trippilot:candidate -> trippilot:latest` и переключение `docker compose -f docker-compose.prod.yml up -d --no-build --remove-orphans`.
   - **Фаза 6 (Живая верификация + Auto-Rollback):** запуск [`scripts/post_deploy_verify.sh`](../scripts/post_deploy_verify.sh) (`healthy`, `GET /`, SPA-роут, загрузка JS-бандла `/assets/*.js`, валидность `/api/public-config` без утечки серверных секретов, `GET /api/auth/me -> 401`, `PRAGMA quick_check;` всех БД, запись в `/app/data/trips` и внешний HTTPS). При падении любой проверки на Фазе 5 или 6 автоматически печатаются последние 80 строк логов и выполняется **`rollback_on_failure`**: возврат образа `trippilot:previous`, восстановление пред-деплойного слепка SQLite (с сохранением сбойной копии в `backups/failed_<timestamp>/`) и проверка выхода предыдущей версии на `HTTP 200`.

---

## 2. Первый запуск на `https://trip.hevratit.co.il` (Пошагово)

### Шаг 1. Настройка DNS и Google Cloud Console
1. В **Cloudflare DNS** добавьте `A`-запись (или `AAAA`) для поддомена `trip.hevratit.co.il` на IP вашего VPS (режим SSL/TLS в Cloudflare: **Full** или **Full (strict)**).
2. В **Google Cloud Console**:
   - В настройках **OAuth 2.0 Client ID**:
     - Добавьте в *Authorized JavaScript origins*: `https://trip.hevratit.co.il`
     - Добавьте в *Authorized redirect URIs*: `https://trip.hevratit.co.il/api/auth/google/callback`
   - В настройках фронтенд-ключа **Google Maps Frontend API Key** (`HTTP referrers`) разрешите `https://trip.hevratit.co.il/*`.
   - В настройках серверного ключа **Google Maps Server API Key** (`IP addresses`) добавьте IPv4-адрес вашего VPS.

### Шаг 2. Локальный конфиг подключения `.env.deploy`
На вашем Mac создайте `.env.deploy` (файл игнорируется Git):
```bash
cp .env.deploy.example .env.deploy
```
Заполните реальный IP/хост вашего сервера:
```dotenv
DEPLOY_HOST=root@<IP_ВАШЕГО_VPS>
DEPLOY_SSH_PORT=22
DEPLOY_PATH=/opt/trippilot
DEPLOY_PORT=8085
DEPLOY_DOMAIN=trip.hevratit.co.il
```

### Шаг 3. Проверьте `backend/.env` перед загрузкой на сервер
Убедитесь, что в локальном `backend/.env` заданы:
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`
- `GOOGLE_OAUTH_REDIRECT_URI=https://trip.hevratit.co.il/api/auth/google/callback`
- `FRONTEND_ORIGIN=https://trip.hevratit.co.il`
- `TOKEN_ENCRYPTION_SECRET=<длинный_случайный_секрет>`
- `ALLOWED_EMAILS=<список_разрешенных_email_через_запятую>`
- `GOOGLE_MAPS_FRONTEND_API_KEY`, `GOOGLE_MAPS_MAP_ID`, `GOOGLE_MAPS_SERVER_API_KEY`, `GEMINI_API_KEY`

### Шаг 4. Загрузка секретов, стартовых поездок и первый деплой
С вашего Mac из корня проекта выполните:
```bash
# 1. Загрузить backend/.env на сервер с правами chmod 600
make deploy-env

# 2. Выполнить полный деплой (сборка, прогон всех тестов на сервере, запуск и верификация)
make deploy

# 3. Перенести локальные поездки (включая neapol-122026, slovakia-2026, users.db и PDF-билеты tickets/)
make deploy-seed-data
```

### Шаг 5. Подключение конфига Nginx на VPS
На сервере активируйте виртуальный хост из [`deploy/nginx/trip.hevratit.co.il.conf`](../deploy/nginx/trip.hevratit.co.il.conf):
```bash
ssh root@<IP_ВАШЕГО_VPS> "
  cp /opt/trippilot/deploy/nginx/trip.hevratit.co.il.conf /etc/nginx/sites-available/trip.hevratit.co.il.conf &&
  ln -sf /etc/nginx/sites-available/trip.hevratit.co.il.conf /etc/nginx/sites-enabled/trip.hevratit.co.il.conf &&
  nginx -t && systemctl reload nginx
"
```
*(Если домен работает с прямым TLS или Cloudflare Full Strict — выпустите сертификат командой `certbot --nginx -d trip.hevratit.co.il` на сервере).*

После этого выполните контрольную проверку всего контура (включая внешний HTTPS):
```bash
make deploy-verify
```

---

## 3. Справочник команд эксплуатации и отката (`Makefile`)

| Команда | Что делает |
| :--- | :--- |
| `make deploy` | Полный безопасный цикл релиза (Фазы 1–6) с прогоном всех тестов на `trippilot:candidate` до остановки рабочего сервиса, горячим бэкапом SQLite и автоматическим откатом при любом сбое. |
| `SKIP_LOCAL_TESTS=1 make deploy` | Ускоренная отправка с пропуском локального прогона на Mac (серверные `Vitest` + `tsc` + `pytest` на образе-кандидате в Фазе 3 всё равно выполняются в полном объеме). |
| `make deploy-verify` | Запускает на VPS `scripts/post_deploy_verify.sh` + изолированный прогон `pytest` внутри `trippilot:latest` без затрагивания боевых данных. |
| `make deploy-rollback` | Принудительный ручной откат контейнера к предыдущему образу `trippilot:previous` с проверкой здоровья. |
| `RESTORE_DB=1 make deploy-rollback` | Принудительный откат и кода (`trippilot:previous`), и баз данных SQLite + файлов поездок из последнего пред-релизного слепка `backups/pre_deploy_*/`. |
| `make deploy-env` | Загружает обновленный `backend/.env` (`chmod 600`), перезапускает контейнер и автоматически откатывает `.env` к предыдущей версии, если `post_deploy_verify.sh` не прошел. |
| `make deploy-seed-data` | Делает локальный `PRAGMA wal_checkpoint(TRUNCATE);` на всех `.db`, сохраняет бэкап серверной `data/`, переносит локальную `data/trips/` (поездки, `users.db`, `tickets/`) на VPS и запускает `post_deploy_verify.sh`. |
| `make pull-prod-data` | Создает на VPS горячий консистентный слепок всех живых SQLite БД (`sqlite3 .backup`) и файлов поездок и скачивает их на Mac в `backups/prod_<timestamp>/`. |
