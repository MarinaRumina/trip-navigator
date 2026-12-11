#!/usr/bin/env bash
# ==============================================================================
# Отказоустойчивый SSH-пайплайн деплоя TripPilot на Linux VPS (Docker + Nginx/Cloudflare)
#
# Поддерживаемые режимы (аргумент 1):
#   deploy    (по умолчанию) — строгая 6-фазная транзакция деплоя с тестами на образе-кандидате
#                              ДО остановки живого сервера, горячим бэкапом SQLite и Auto-Rollback.
#   verify                   — запуск post_deploy_verify.sh + изолированный прогон pytest на сервере.
#   rollback                 — принудительный ручной откат к trippilot:previous (и БД при RESTORE_DB=1).
#   env                      — безопасное обновление backend/.env (chmod 600) с авто-откатом конфига при сбое.
#   seed-data                — локальный WAL checkpoint, бэкап серверной data/, перенос локальной data/trips/
#                              (включая поездки, users.db и PDF-билеты tickets/) и проверка здоровья.
#   pull-data                — скачивание консистентного горячего слепка боевых БД и файлов с VPS на Mac.
# ==============================================================================

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ENV_DEPLOY_FILE="${ENV_DEPLOY_FILE:-${ROOT_DIR}/.env.deploy}"

if [[ -f "${ENV_DEPLOY_FILE}" ]]; then
  # shellcheck disable=SC1090
  set -a
  source "${ENV_DEPLOY_FILE}"
  set +a
fi

DEPLOY_HOST="${DEPLOY_HOST:-}"
DEPLOY_SSH_PORT="${DEPLOY_SSH_PORT:-22}"
DEPLOY_PATH="${DEPLOY_PATH:-/opt/trippilot}"
DEPLOY_PORT="${DEPLOY_PORT:-8085}"
DEPLOY_DOMAIN="${DEPLOY_DOMAIN:-trip.hevratit.co.il}"
ACTION="${1:-deploy}"

log_step() {
  echo ""
  echo "======================================================================"
  echo "[TripPilot Deploy] $*"
  echo "======================================================================"
}

log_info() {
  echo "[TripPilot] $*"
}

log_err() {
  echo "[TripPilot][ERROR] $*" >&2
}

require_deploy_config() {
  if [[ -z "${DEPLOY_HOST}" || "${DEPLOY_HOST}" == *"YOUR_VPS_IP"* ]]; then
    log_err "Не задан реальный DEPLOY_HOST."
    log_err "Создайте файл .env.deploy на основе .env.deploy.example и укажите DEPLOY_HOST=root@<IP_ВАШЕГО_VPS>."
    exit 1
  fi
}

SSH_OPTS=(
  -p "${DEPLOY_SSH_PORT}"
  -o BatchMode=yes
  -o ConnectTimeout=15
  -o StrictHostKeyChecking=accept-new
)

remote_ssh() {
  ssh "${SSH_OPTS[@]}" "${DEPLOY_HOST}" "$@"
}

rsync_to_remote() {
  rsync -az --delete \
    -e "ssh -p ${DEPLOY_SSH_PORT} -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new" \
    "$@"
}

rsync_from_remote() {
  rsync -az \
    -e "ssh -p ${DEPLOY_SSH_PORT} -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new" \
    "$@"
}

# ------------------------------------------------------------------------------
# Локальный фильтр тестов (Фаза 1)
# ------------------------------------------------------------------------------
run_phase1_local_tests() {
  log_step "Фаза 1/6: Локальный фильтр качества (pytest + Vitest + TypeScript/Vite build)"
  if [[ "${SKIP_LOCAL_TESTS:-0}" == "1" ]]; then
    log_info "SKIP_LOCAL_TESTS=1 — локальный прогон тестов пропущен (тесты всё равно обязательно пройдут на VPS в Фазе 3)."
    return 0
  fi

  log_info "Запуск локальных тестов бэкенда (pytest)..."
  (cd "${ROOT_DIR}/backend" && .venv/bin/pytest)

  log_info "Запуск локальных тестов фронтенда (Vitest)..."
  (cd "${ROOT_DIR}/frontend" && npm run test -- --run)

  log_info "Проверка типов TypeScript и production-сборки фронтенда (tsc && vite build)..."
  (cd "${ROOT_DIR}/frontend" && npm run build)

  log_info "Фаза 1 успешно завершена: все локальные тесты и сборка зеленые."
}

# ------------------------------------------------------------------------------
# Безопасная синхронизация исходного кода на VPS без затрагивания данных и секретов (Фаза 2)
# ------------------------------------------------------------------------------
run_phase2_safe_rsync() {
  log_step "Фаза 2/6: Безопасный rsync исходников на ${DEPLOY_HOST}:${DEPLOY_PATH}"
  remote_ssh "mkdir -p '${DEPLOY_PATH}/data/trips' '${DEPLOY_PATH}/logs' '${DEPLOY_PATH}/backups' '${DEPLOY_PATH}/backend'"

  rsync_to_remote \
    --exclude 'data/' \
    --exclude 'backend/data/' \
    --exclude '*.db' \
    --exclude '*.db-wal' \
    --exclude '*.db-shm' \
    --exclude '*.bak' \
    --exclude 'backend/.env' \
    --exclude 'backend/.env.*' \
    --exclude '.env' \
    --exclude '.env.deploy' \
    --exclude '.env.*' \
    --include '.env.example' \
    --include '.env.deploy.example' \
    --exclude 'backups/' \
    --exclude 'logs/' \
    --exclude 'node_modules/' \
    --exclude 'frontend/node_modules/' \
    --exclude 'frontend/dist/' \
    --exclude '.venv/' \
    --exclude 'backend/.venv/' \
    --exclude '.git/' \
    --exclude '__pycache__/' \
    --exclude '.pytest_cache/' \
    --exclude 'docs/generated/' \
    "${ROOT_DIR}/" "${DEPLOY_HOST}:${DEPLOY_PATH}/"

  remote_ssh "chmod +x '${DEPLOY_PATH}/scripts/deploy.sh' '${DEPLOY_PATH}/scripts/post_deploy_verify.sh' && if [ ! -f '${DEPLOY_PATH}/backend/.env' ]; then touch '${DEPLOY_PATH}/backend/.env' && chmod 600 '${DEPLOY_PATH}/backend/.env'; fi"
  log_info "Фаза 2 завершена: код доставлен, боевая папка data/ и backend/.env неприкосновенны."
}

# ------------------------------------------------------------------------------
# Серверные фазы 3–6 (выполняются атомарно на VPS с защитой trap / Auto-Rollback)
# ------------------------------------------------------------------------------
run_remote_phases_3_to_6() {
  log_step "Фазы 3–6: Сборка и тесты на trippilot:candidate -> Бэкап -> Cutover -> Верификация / Auto-Rollback"

  remote_ssh \
    "DEPLOY_PATH='${DEPLOY_PATH}' DEPLOY_PORT='${DEPLOY_PORT}' DEPLOY_DOMAIN='${DEPLOY_DOMAIN}' bash -s" <<'REMOTE_SCRIPT'
set -euo pipefail

cd "${DEPLOY_PATH}"
TIMESTAMP="$(date -u +%Y%m%d_%H%M%S)"
PRE_BACKUP_DIR="${DEPLOY_PATH}/backups/pre_deploy_${TIMESTAMP}"
FAILED_BACKUP_DIR="${DEPLOY_PATH}/backups/failed_${TIMESTAMP}"
HAS_PREVIOUS=0

if docker image inspect trippilot:latest >/dev/null 2>&1; then
  HAS_PREVIOUS=1
fi

echo "----------------------------------------------------------------------"
echo "[Фаза 3/6] Сборка образа-кандидата trippilot:candidate (включая Vitest + tsc + vite build)..."
echo "           Живой контейнер trippilot:latest продолжает работать без остановки."
echo "----------------------------------------------------------------------"
if ! docker build -t trippilot:candidate .; then
  echo "[Фаза 3][ABORT] Сборка trippilot:candidate или фронтенд-тесты Vitest упали!" >&2
  docker rmi -f trippilot:candidate >/dev/null 2>&1 || true
  echo "Живой контейнер trippilot:latest и база /app/data НЕ останавливались и НЕ модифицировались." >&2
  exit 1
fi

echo "----------------------------------------------------------------------"
echo "[Фаза 3/6] Изолированный прогон всех бэкенд-тестов pytest на trippilot:candidate"
echo "           (одноразовый контейнер БЕЗ монтирования боевой папки /app/data)..."
echo "----------------------------------------------------------------------"
if ! docker run --rm -e TRIPS_DATA_DIR=/tmp/test_data trippilot:candidate pytest; then
  echo "[Фаза 3][ABORT] Бэкенд-тесты pytest на образе trippilot:candidate упали!" >&2
  docker rmi -f trippilot:candidate >/dev/null 2>&1 || true
  echo "Живой контейнер trippilot:latest и база /app/data НЕ останавливались и НЕ модифицировались." >&2
  exit 1
fi
echo "[Фаза 3/6] Успешно: весь набор Vitest и pytest прошел на образе-кандидате."

# Функция консистентного онлайн-слепка всех SQLite БД через sqlite3 .backup
create_sqlite_snapshot() {
  local target_dir="$1"
  mkdir -p "${target_dir}"
  if [[ ! -d "${DEPLOY_PATH}/data" ]]; then
    return 0
  fi

  # Копируем не-БД артефакты поездок (Markdown-гиды places/, фото uploads/, PDF-билеты tickets/)
  rsync -a \
    --exclude '*.db' \
    --exclude '*.db-wal' \
    --exclude '*.db-shm' \
    "${DEPLOY_PATH}/data/" "${target_dir}/data/"

  # Для каждого .db файла выполняем атомарный горячий онлайн-бэкап через sqlite3 внутри образа
  docker run --rm \
    -v "${DEPLOY_PATH}/data:/src_data:ro" \
    -v "${target_dir}/data:/dst_data" \
    --entrypoint python \
    trippilot:candidate -c '
import pathlib, sqlite3, subprocess

src_root = pathlib.Path("/src_data")
dst_root = pathlib.Path("/dst_data")
count = 0
for db_path in sorted(src_root.rglob("*.db")):
    rel = db_path.relative_to(src_root)
    out_path = dst_root / rel
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if out_path.exists():
        out_path.unlink()
    subprocess.run(["sqlite3", str(db_path), f".backup {out_path}"], check=True)
    conn = sqlite3.connect(str(out_path))
    try:
        chk = conn.execute("PRAGMA quick_check;").fetchone()[0]
        if chk != "ok":
            raise RuntimeError(f"Backup quick_check failed for {out_path}: {chk}")
    finally:
        conn.close()
    count += 1
print(f"[Backup] Создан консистентный онлайн-слепок SQLite баз: {count}")
'
}

echo "----------------------------------------------------------------------"
echo "[Фаза 4/6] Пред-релизный бэкап рабочей версии (HAS_PREVIOUS=${HAS_PREVIOUS}) и SQLite..."
echo "----------------------------------------------------------------------"
if [[ "${HAS_PREVIOUS}" == "1" ]]; then
  docker tag trippilot:latest trippilot:previous
  echo "[Фаза 4/6] Рабочий образ сохранен как trippilot:previous."
  create_sqlite_snapshot "${PRE_BACKUP_DIR}"
  echo "[Фаза 4/6] Слепок данных и tickets/ сохранен в ${PRE_BACKUP_DIR}."

  # Храним последние 5 пред-релизных бэкапов pre_deploy_*
  ls -1dt "${DEPLOY_PATH}"/backups/pre_deploy_* 2>/dev/null | tail -n +6 | xargs -r rm -rf
else
  echo "[Фаза 4/6] Предыдущий образ trippilot:latest отсутствует (первичный деплой, HAS_PREVIOUS=0)."
fi

rollback_on_failure() {
  local fail_stage="$1"
  echo "" >&2
  echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!" >&2
  echo "[AUTO-ROLLBACK] Обнаружен сбой на этапе: ${fail_stage}" >&2
  echo "Последние 80 строк логов сбойного контейнера trippilot:" >&2
  echo "----------------------------------------------------------------------" >&2
  docker logs --tail 80 trippilot 2>&1 || true
  echo "----------------------------------------------------------------------" >&2

  if [[ "${HAS_PREVIOUS}" == "1" ]]; then
    echo "[AUTO-ROLLBACK] Останавливаем сбойный контейнер..." >&2
    DEPLOY_PORT="${DEPLOY_PORT}" docker compose -f docker-compose.prod.yml down --remove-orphans || docker rm -f trippilot >/dev/null 2>&1 || true

    if [[ -d "${DEPLOY_PATH}/data" ]]; then
      echo "[AUTO-ROLLBACK] Сохраняем сбойную копию данных для диагностики в ${FAILED_BACKUP_DIR}..." >&2
      mkdir -p "${FAILED_BACKUP_DIR}"
      cp -a "${DEPLOY_PATH}/data" "${FAILED_BACKUP_DIR}/data" || true
    fi

    if [[ -d "${PRE_BACKUP_DIR}/data" ]]; then
      echo "[AUTO-ROLLBACK] Восстанавливаем пред-деплойный слепок SQLite и файлов из ${PRE_BACKUP_DIR}..." >&2
      rm -rf "${DEPLOY_PATH}/data"
      mkdir -p "${DEPLOY_PATH}/data"
      cp -a "${PRE_BACKUP_DIR}/data/." "${DEPLOY_PATH}/data/"
    fi

    echo "[AUTO-ROLLBACK] Восстанавливаем предыдущий рабочий образ trippilot:previous -> trippilot:latest..." >&2
    docker tag trippilot:previous trippilot:latest
    DEPLOY_PORT="${DEPLOY_PORT}" docker compose -f docker-compose.prod.yml up -d --no-build --remove-orphans

    echo "[AUTO-ROLLBACK] Проверяем, что предыдущий рабочий контейнер снова отвечает HTTP 200..." >&2
    recovered=0
    for _ in $(seq 1 20); do
      code="$(curl -sS -o /dev/null -w '%{http_code}' "http://127.0.0.1:${DEPLOY_PORT}/api/public-config" || echo "000")"
      if [[ "${code}" == "200" ]]; then
        recovered=1
        break
      fi
      sleep 2
    done

    docker rmi -f trippilot:candidate >/dev/null 2>&1 || true

    if [[ "${recovered}" == "1" ]]; then
      echo "ДЕПЛОЙ ОТМЕНЕН: выполнен автоматический откат к предыдущей рабочей версии, сайт продолжает работать" >&2
    else
      echo "ДЕПЛОЙ ОТМЕНЕН: выполнен откат к trippilot:previous, но контейнер требует ручной проверки (HTTP != 200)!" >&2
    fi
    exit 1
  else
    echo "[AUTO-ROLLBACK] Первый деплой (HAS_PREVIOUS=0): аккуратно останавливаем неисправный контейнер..." >&2
    DEPLOY_PORT="${DEPLOY_PORT}" docker compose -f docker-compose.prod.yml down --remove-orphans || docker rm -f trippilot >/dev/null 2>&1 || true
    docker rmi -f trippilot:latest trippilot:candidate >/dev/null 2>&1 || true
    echo "ПЕРВИЧНЫЙ ДЕПЛОЙ ОСТАНОВЛЕН на этапе '${fail_stage}': изучите логи контейнера выше и проверьте backend/.env." >&2
    exit 1
  fi
}

echo "----------------------------------------------------------------------"
echo "[Фаза 5/6] Переключение (Cutover): trippilot:candidate -> trippilot:latest..."
echo "----------------------------------------------------------------------"
docker tag trippilot:candidate trippilot:latest
if ! DEPLOY_PORT="${DEPLOY_PORT}" docker compose -f docker-compose.prod.yml up -d --no-build --remove-orphans; then
  rollback_on_failure "Фаза 5 (docker compose up)"
fi

echo "----------------------------------------------------------------------"
echo "[Фаза 6/6] Живая пост-деплой верификация (post_deploy_verify.sh)..."
echo "----------------------------------------------------------------------"
if ! DEPLOY_PORT="${DEPLOY_PORT}" DEPLOY_DOMAIN="${DEPLOY_DOMAIN}" bash "${DEPLOY_PATH}/scripts/post_deploy_verify.sh"; then
  rollback_on_failure "Фаза 6 (post_deploy_verify.sh)"
fi

docker rmi trippilot:candidate >/dev/null 2>&1 || true
docker image prune -f >/dev/null 2>&1 || true
echo ""
echo "======================================================================"
echo "ДЕПЛОЙ УСПЕШНО ЗАВЕРШЕН И ВЕРИФИЦИРОВАН: https://${DEPLOY_DOMAIN}"
echo "======================================================================"
REMOTE_SCRIPT
}

# ------------------------------------------------------------------------------
# Дополнительные операционные команды Makefile
# ------------------------------------------------------------------------------
run_remote_verify() {
  require_deploy_config
  log_step "Проверка боевого сервера ${DEPLOY_HOST} (post_deploy_verify.sh + изолированный pytest)"
  remote_ssh \
    "cd '${DEPLOY_PATH}' && DEPLOY_PORT='${DEPLOY_PORT}' DEPLOY_DOMAIN='${DEPLOY_DOMAIN}' bash scripts/post_deploy_verify.sh && echo '[VERIFY] Запуск изолированного pytest на образе trippilot:latest...' && docker run --rm -e TRIPS_DATA_DIR=/tmp/test_data trippilot:latest pytest"
}

run_manual_rollback() {
  require_deploy_config
  local restore_db="${RESTORE_DB:-0}"
  log_step "Ручной откат на ${DEPLOY_HOST} к trippilot:previous (RESTORE_DB=${restore_db})"

  remote_ssh \
    "DEPLOY_PATH='${DEPLOY_PATH}' DEPLOY_PORT='${DEPLOY_PORT}' DEPLOY_DOMAIN='${DEPLOY_DOMAIN}' RESTORE_DB='${restore_db}' bash -s" <<'REMOTE_ROLLBACK'
set -euo pipefail
cd "${DEPLOY_PATH}"

if ! docker image inspect trippilot:previous >/dev/null 2>&1; then
  echo "[ROLLBACK][ERROR] На сервере отсутствует образ trippilot:previous — откатываться некуда." >&2
  exit 1
fi

DEPLOY_PORT="${DEPLOY_PORT}" docker compose -f docker-compose.prod.yml down --remove-orphans || true

if [[ "${RESTORE_DB}" == "1" ]]; then
  latest_backup="$(ls -1dt "${DEPLOY_PATH}"/backups/pre_deploy_* 2>/dev/null | head -n 1 || true)"
  if [[ -z "${latest_backup}" || ! -d "${latest_backup}/data" ]]; then
    echo "[ROLLBACK][ERROR] RESTORE_DB=1 запрошен, но ни один бэкап backups/pre_deploy_*/data не найден." >&2
    exit 1
  fi
  ts="$(date -u +%Y%m%d_%H%M%S)"
  if [[ -d "${DEPLOY_PATH}/data" ]]; then
    mkdir -p "${DEPLOY_PATH}/backups/before_manual_rollback_${ts}"
    cp -a "${DEPLOY_PATH}/data" "${DEPLOY_PATH}/backups/before_manual_rollback_${ts}/data"
  fi
  echo "[ROLLBACK] Восстанавливаем БД и файлы поездок из ${latest_backup}..."
  rm -rf "${DEPLOY_PATH}/data"
  mkdir -p "${DEPLOY_PATH}/data"
  cp -a "${latest_backup}/data/." "${DEPLOY_PATH}/data/"
fi

docker tag trippilot:previous trippilot:latest
DEPLOY_PORT="${DEPLOY_PORT}" docker compose -f docker-compose.prod.yml up -d --no-build --remove-orphans
DEPLOY_PORT="${DEPLOY_PORT}" DEPLOY_DOMAIN="${DEPLOY_DOMAIN}" bash "${DEPLOY_PATH}/scripts/post_deploy_verify.sh"
echo "[ROLLBACK] Откат к trippilot:previous успешно выполнен и проверен."
REMOTE_ROLLBACK
}

run_deploy_env() {
  require_deploy_config
  local local_env="${ROOT_DIR}/backend/.env"
  if [[ ! -f "${local_env}" ]]; then
    log_err "Локальный файл секретов ${local_env} не найден."
    exit 1
  fi

  log_step "Безопасная загрузка backend/.env на ${DEPLOY_HOST} (chmod 600 + авто-откат конфига при сбое)"
  remote_ssh "mkdir -p '${DEPLOY_PATH}/backend' '${DEPLOY_PATH}/backups' && if [ -f '${DEPLOY_PATH}/backend/.env' ]; then cp -a '${DEPLOY_PATH}/backend/.env' '${DEPLOY_PATH}/backups/.env.prev' && chmod 600 '${DEPLOY_PATH}/backups/.env.prev'; fi"

  scp -P "${DEPLOY_SSH_PORT}" "${local_env}" "${DEPLOY_HOST}:${DEPLOY_PATH}/backend/.env.new"

  remote_ssh \
    "DEPLOY_PATH='${DEPLOY_PATH}' DEPLOY_PORT='${DEPLOY_PORT}' DEPLOY_DOMAIN='${DEPLOY_DOMAIN}' bash -s" <<'REMOTE_ENV'
set -euo pipefail
cd "${DEPLOY_PATH}"
chmod 600 backend/.env.new
mv backend/.env.new backend/.env

# Если контейнер уже собран на сервере — перезапускаем и проверяем post_deploy_verify.sh с авто-откатом конфига
if docker image inspect trippilot:latest >/dev/null 2>&1; then
  if ! (DEPLOY_PORT="${DEPLOY_PORT}" docker compose -f docker-compose.prod.yml up -d --force-recreate --no-build && \
        DEPLOY_PORT="${DEPLOY_PORT}" DEPLOY_DOMAIN="${DEPLOY_DOMAIN}" bash "${DEPLOY_PATH}/scripts/post_deploy_verify.sh"); then
    echo "[DEPLOY-ENV][ROLLBACK] Новый backend/.env привел к ошибке проверки! Откатываем предыдущий конфиг..." >&2
    docker logs --tail 50 trippilot >&2 || true
    if [[ -f backups/.env.prev ]]; then
      cp -a backups/.env.prev backend/.env
      chmod 600 backend/.env
      DEPLOY_PORT="${DEPLOY_PORT}" docker compose -f docker-compose.prod.yml up -d --force-recreate --no-build
      DEPLOY_PORT="${DEPLOY_PORT}" DEPLOY_DOMAIN="${DEPLOY_DOMAIN}" bash "${DEPLOY_PATH}/scripts/post_deploy_verify.sh"
      echo "[DEPLOY-ENV][ROLLBACK] Предыдущий рабочий backend/.env успешно восстановлен." >&2
    fi
    exit 1
  fi
  echo "[DEPLOY-ENV] Новый backend/.env применен, контейнер перезапущен и успешно прошел верификацию."
else
  echo "[DEPLOY-ENV] Файл backend/.env (chmod 600) загружен. Образ trippilot:latest еще не собран — запустите make deploy."
fi
REMOTE_ENV
}

run_seed_data() {
  require_deploy_config
  local local_trips_dir="${ROOT_DIR}/data/trips"
  if [[ ! -d "${local_trips_dir}" ]]; then
    log_err "Локальная папка данных ${local_trips_dir} не найдена."
    exit 1
  fi

  log_step "Локальный PRAGMA wal_checkpoint(TRUNCATE) + перенос data/trips/ (поездки, users.db, tickets/) на VPS"
  "${ROOT_DIR}/backend/.venv/bin/python" - "${local_trips_dir}" <<'PY'
import pathlib, sqlite3, sys

trips_root = pathlib.Path(sys.argv[1])
db_files = sorted(trips_root.rglob("*.db"))
for db_file in db_files:
    conn = sqlite3.connect(str(db_file))
    try:
        conn.execute("PRAGMA busy_timeout=5000;")
        res = conn.execute("PRAGMA wal_checkpoint(TRUNCATE);").fetchone()
        chk = conn.execute("PRAGMA quick_check;").fetchone()[0]
        if chk != "ok":
            raise SystemExit(f"Ошибка целостности локальной БД {db_file}: {chk}")
        print(f"  [WAL Checkpoint] {db_file.relative_to(trips_root)} -> checkpoint={res}, quick_check={chk}")
    finally:
        conn.close()
print(f"Локально подготовлено SQLite баз к переносу: {len(db_files)}")
PY

  local ts
  ts="$(date -u +%Y%m%d_%H%M%S)"
  log_info "Создаем резервную копию текущей серверной папки data/ в backups/before_seed_${ts} и останавливаем запись на время сидинга..."
  remote_ssh "mkdir -p '${DEPLOY_PATH}/data/trips' '${DEPLOY_PATH}/backups' && \
    if [ -d '${DEPLOY_PATH}/data/trips' ] && [ \"\$(ls -A '${DEPLOY_PATH}/data/trips' 2>/dev/null)\" ]; then \
      cp -a '${DEPLOY_PATH}/data' '${DEPLOY_PATH}/backups/before_seed_${ts}'; \
    fi && \
    if docker inspect trippilot >/dev/null 2>&1; then \
      cd '${DEPLOY_PATH}' && DEPLOY_PORT='${DEPLOY_PORT}' docker compose -f docker-compose.prod.yml stop trippilot || true; \
    fi"

  log_info "Переносим локальные поездки (включая neapol-122026, slovakia-2026, users.db и PDF-билеты tickets/)..."
  rsync -az \
    -e "ssh -p ${DEPLOY_SSH_PORT} -o BatchMode=yes -o ConnectTimeout=15 -o StrictHostKeyChecking=accept-new" \
    --exclude '.DS_Store' \
    --exclude '*.db-wal' \
    --exclude '*.db-shm' \
    --exclude '*.bak' \
    "${local_trips_dir}/" "${DEPLOY_HOST}:${DEPLOY_PATH}/data/trips/"

  remote_ssh "cd '${DEPLOY_PATH}' && \
    if docker image inspect trippilot:latest >/dev/null 2>&1; then \
      DEPLOY_PORT='${DEPLOY_PORT}' docker compose -f docker-compose.prod.yml up -d --no-build && \
      DEPLOY_PORT='${DEPLOY_PORT}' DEPLOY_DOMAIN='${DEPLOY_DOMAIN}' bash '${DEPLOY_PATH}/scripts/post_deploy_verify.sh'; \
    else \
      echo '[SEED-DATA] Данные загружены в ${DEPLOY_PATH}/data/trips. Запустите make deploy для старта контейнера.'; \
    fi"
}

run_pull_prod_data() {
  require_deploy_config
  local ts
  ts="$(date -u +%Y%m%d_%H%M%S)"
  local local_backup_dir="${ROOT_DIR}/backups/prod_${ts}"
  local remote_tmp_dir="/tmp/trippilot_pull_${ts}"

  log_step "Скачивание консистентного горячего бэкапа живых данных с ${DEPLOY_HOST} в ${local_backup_dir}"
  mkdir -p "${local_backup_dir}"

  remote_ssh "DEPLOY_PATH='${DEPLOY_PATH}' REMOTE_TMP='${remote_tmp_dir}' bash -s" <<'REMOTE_PULL'
set -euo pipefail
mkdir -p "${REMOTE_TMP}/data"
if [[ ! -d "${DEPLOY_PATH}/data" ]]; then
  echo "[PULL][ERROR] На сервере отсутствует директория ${DEPLOY_PATH}/data" >&2
  exit 1
fi

rsync -a \
  --exclude '*.db' \
  --exclude '*.db-wal' \
  --exclude '*.db-shm' \
  "${DEPLOY_PATH}/data/" "${REMOTE_TMP}/data/"

if docker image inspect trippilot:latest >/dev/null 2>&1; then
  docker run --rm \
    -v "${DEPLOY_PATH}/data:/src_data:ro" \
    -v "${REMOTE_TMP}/data:/dst_data" \
    --entrypoint python \
    trippilot:latest -c '
import pathlib, subprocess
src_root = pathlib.Path("/src_data")
dst_root = pathlib.Path("/dst_data")
for db_path in sorted(src_root.rglob("*.db")):
    out_path = dst_root / db_path.relative_to(src_root)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["sqlite3", str(db_path), f".backup {out_path}"], check=True)
'
else
  # Фоллбэк на хостовый sqlite3 или прямое копирование, если контейнер еще ни разу не запускался
  while IFS= read -r -d '' db_file; do
    rel="${db_file#${DEPLOY_PATH}/data/}"
    mkdir -p "$(dirname "${REMOTE_TMP}/data/${rel}")"
    if command -v sqlite3 >/dev/null 2>&1; then
      sqlite3 "${db_file}" ".backup '${REMOTE_TMP}/data/${rel}'"
    else
      cp -a "${db_file}" "${REMOTE_TMP}/data/${rel}"
    fi
  done < <(find "${DEPLOY_PATH}/data" -name '*.db' -print0)
fi
REMOTE_PULL

  rsync_from_remote "${DEPLOY_HOST}:${remote_tmp_dir}/data/" "${local_backup_dir}/data/"
  remote_ssh "rm -rf '${remote_tmp_dir}'"
  log_info "Живые данные успешно сохранены на Mac в: ${local_backup_dir}/data/"
}

# ------------------------------------------------------------------------------
# Диспетчер команд
# ------------------------------------------------------------------------------
case "${ACTION}" in
  deploy)
    require_deploy_config
    run_phase1_local_tests
    run_phase2_safe_rsync
    run_remote_phases_3_to_6
    ;;
  verify)
    run_remote_verify
    ;;
  rollback)
    run_manual_rollback
    ;;
  env)
    run_deploy_env
    ;;
  seed-data)
    run_seed_data
    ;;
  pull-data)
    run_pull_prod_data
    ;;
  *)
    echo "Использование: $0 {deploy|verify|rollback|env|seed-data|pull-data}" >&2
    exit 1
    ;;
esac
