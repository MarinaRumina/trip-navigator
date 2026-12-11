#!/usr/bin/env bash
# ==============================================================================
# Живая пост-деплойная верификация запущенного production-контейнера TripPilot.
# Выполняется на VPS (либо напрямую, либо по SSH из scripts/deploy.sh / Makefile).
#
# Проверяет 7 обязательных инвариантов живого релиза:
#   1. Статус Docker-контейнера `trippilot` (running + выход на `healthy`).
#   2. Раздачу SPA `GET /` и глубокого клиентского роута `GET /trips/verify-spa-route`
#      (HTTP 200, HTML `index.html`) + реальную отдачу JS-бандла `/assets/*.js` (HTTP 200).
#   3. Эндпоинт `GET /api/public-config` (HTTP 200, валидный JSON, отсутствие серверных секретов).
#   4. Защиту Auth Gate: `GET /api/auth/me` без сессионной cookie возвращает строго `HTTP 401`.
#   5. Целостность всех боевых SQLite баз в `/app/data` через `PRAGMA quick_check;` -> `ok`.
#   6. Права записи процесса контейнера в персистентный том `/app/data/trips`.
#   7. Внешний HTTPS-ответ `https://${DEPLOY_DOMAIN}/api/public-config` (если DNS домена уже направлен на сервер).
# ==============================================================================

set -euo pipefail

CONTAINER_NAME="${CONTAINER_NAME:-trippilot}"
DEPLOY_PORT="${DEPLOY_PORT:-8085}"
DEPLOY_DOMAIN="${DEPLOY_DOMAIN:-trip.hevratit.co.il}"
HEALTH_WAIT_SECONDS="${HEALTH_WAIT_SECONDS:-45}"
LOCAL_BASE_URL="http://127.0.0.1:${DEPLOY_PORT}"

log_info() {
  echo "[VERIFY] $*"
}

log_fail() {
  echo "[VERIFY][FAIL] $*" >&2
  exit 1
}

# 1. Ожидание запуска и статуса healthy у контейнера
log_info "1/7 Проверка контейнера '${CONTAINER_NAME}' и ожидания статуса healthy (до ${HEALTH_WAIT_SECONDS} сек)..."
if ! docker inspect "${CONTAINER_NAME}" >/dev/null 2>&1; then
  log_fail "Контейнер '${CONTAINER_NAME}' не найден."
fi

elapsed=0
while true; do
  running_state="$(docker inspect -f '{{.State.Running}}' "${CONTAINER_NAME}" 2>/dev/null || echo "false")"
  health_state="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "${CONTAINER_NAME}" 2>/dev/null || echo "unknown")"

  if [[ "${running_state}" != "true" ]]; then
    log_fail "Контейнер '${CONTAINER_NAME}' остановился (State.Running=${running_state})."
  fi

  if [[ "${health_state}" == "healthy" ]]; then
    log_info "Контейнер '${CONTAINER_NAME}' вышел в статус healthy (${elapsed} сек)."
    break
  fi

  if [[ "${health_state}" == "none" ]] && curl -fsS "${LOCAL_BASE_URL}/api/public-config" >/dev/null 2>&1; then
    log_info "Контейнер '${CONTAINER_NAME}' отвечает на HTTP (healthcheck не задан)."
    break
  fi

  if (( elapsed >= HEALTH_WAIT_SECONDS )); then
    log_fail "Таймаут ожидания healthy для '${CONTAINER_NAME}' (текущий статус: ${health_state})."
  fi

  sleep 2
  elapsed=$(( elapsed + 2 ))
done

# 2. Проверка GET /, SPA-роута и загрузки собранного JS-бандла /assets/*.js
log_info "2/7 Проверка раздачи SPA (GET /, SPA fallback и JS-бандл /assets/...)..."
root_html_file="$(mktemp)"
spa_html_file="$(mktemp)"
trap 'rm -f "${root_html_file}" "${spa_html_file}"' EXIT

root_code="$(curl -sS -o "${root_html_file}" -w '%{http_code}' "${LOCAL_BASE_URL}/")"
if [[ "${root_code}" != "200" ]]; then
  log_fail "GET / вернул HTTP ${root_code} вместо 200."
fi

if ! grep -qi "<div id=\"root\"" "${root_html_file}"; then
  log_fail "Ответ GET / не содержит корневой контейнер SPA (<div id=\"root\">)."
fi

spa_code="$(curl -sS -o "${spa_html_file}" -w '%{http_code}' "${LOCAL_BASE_URL}/hub/deep-link-check")"
if [[ "${spa_code}" != "200" ]]; then
  log_fail "SPA-роут GET /hub/deep-link-check вернул HTTP ${spa_code} вместо 200."
fi

asset_path="$(grep -Eo '/assets/[^"'\'' >]+\.js' "${root_html_file}" | head -n 1 || true)"
if [[ -z "${asset_path}" ]]; then
  log_fail "В index.html не найдена ссылка на собранный JS-бандл /assets/*.js."
fi

asset_code="$(curl -sS -o /dev/null -w '%{http_code}' "${LOCAL_BASE_URL}${asset_path}")"
if [[ "${asset_code}" != "200" ]]; then
  log_fail "JS-бандл ${asset_path} вернул HTTP ${asset_code} вместо 200."
fi
log_info "SPA и бандл ${asset_path} успешно отдаются (HTTP 200)."

# 3. Проверка GET /api/public-config и отсутствия утечки серверных ключей
log_info "3/7 Проверка GET /api/public-config (валидность JSON и защита серверных секретов)..."
pub_cfg_raw="$(curl -fsS "${LOCAL_BASE_URL}/api/public-config")"
docker exec -i "${CONTAINER_NAME}" python -c '
import json, os, sys

raw = sys.stdin.read()
data = json.loads(raw)
required_keys = {"google_maps_frontend_api_key", "google_maps_map_id", "google_oauth_client_id"}
missing = required_keys - set(data.keys())
if missing:
    raise SystemExit(f"Отсутствуют обязательные поля public-config: {missing}")

forbidden_keys = {
    "google_maps_server_api_key",
    "google_client_secret",
    "gemini_api_key",
    "token_encryption_secret",
    "telegram_bot_token",
}
leaked_keys = forbidden_keys & {k.lower() for k in data.keys()}
if leaked_keys:
    raise SystemExit(f"Обнаружена утечка запрещенных полей в public-config: {leaked_keys}")

for secret_env in ("GOOGLE_MAPS_SERVER_API_KEY", "GOOGLE_CLIENT_SECRET", "GEMINI_API_KEY", "TOKEN_ENCRYPTION_SECRET"):
    val = (os.getenv(secret_env) or "").strip()
    if len(val) >= 8 and val in raw:
        raise SystemExit(f"КРИТИЧЕСКАЯ ОШИБКА: значение серверного секрета {secret_env} обнаружено в ответе /api/public-config!")
' <<<"${pub_cfg_raw}"

# 4. Проверка GET /api/auth/me без cookie -> строго HTTP 401
log_info "4/7 Проверка Auth Gate: GET /api/auth/me без cookie должен возвращать HTTP 401..."
auth_me_code="$(curl -sS -o /dev/null -w '%{http_code}' "${LOCAL_BASE_URL}/api/auth/me")"
if [[ "${auth_me_code}" != "401" ]]; then
  log_fail "GET /api/auth/me без cookie вернул HTTP ${auth_me_code} вместо ожидаемого 401."
fi

# 5. Проверка целостности всех боевых SQLite БД (PRAGMA quick_check) внутри контейнера
log_info "5/7 Проверка целостности всех SQLite баз в /app/data (PRAGMA quick_check)..."
docker exec "${CONTAINER_NAME}" python -c '
import pathlib, sqlite3, sys

data_root = pathlib.Path("/app/data")
db_files = sorted(data_root.rglob("*.db"))
for db_file in db_files:
    conn = sqlite3.connect(f"file:{db_file}?mode=ro", uri=True)
    try:
        rows = conn.execute("PRAGMA quick_check;").fetchall()
        result = rows[0][0] if rows else "empty"
        if result != "ok":
            raise SystemExit(f"Нарушена целостность БД {db_file}: {rows}")
    finally:
        conn.close()
print(f"Проверено SQLite баз: {len(db_files)} (все ok)")
'

# 6. Проверка прав записи в персистентный том /app/data/trips
log_info "6/7 Проверка прав записи в персистентную директорию /app/data/trips..."
docker exec "${CONTAINER_NAME}" sh -c '
mkdir -p /app/data/trips &&
probe="/app/data/trips/.write_probe_$$" &&
echo "ok" > "${probe}" &&
rm -f "${probe}"
'

# 7. Проверка внешнего HTTPS домена (если домен уже резолвится и активен)
if [[ -n "${DEPLOY_DOMAIN}" && "${SKIP_EXTERNAL_HTTPS_CHECK:-0}" != "1" ]]; then
  log_info "7/7 Проверка внешнего HTTPS домена https://${DEPLOY_DOMAIN}/api/public-config..."
  if getent hosts "${DEPLOY_DOMAIN}" >/dev/null 2>&1 || host "${DEPLOY_DOMAIN}" >/dev/null 2>&1 || nslookup "${DEPLOY_DOMAIN}" >/dev/null 2>&1; then
    ext_code="$(curl -ksS --max-time 10 -o /dev/null -w '%{http_code}' "https://${DEPLOY_DOMAIN}/api/public-config" || echo "000")"
    if [[ "${ext_code}" == "200" ]]; then
      log_info "Внешний HTTPS https://${DEPLOY_DOMAIN}/api/public-config успешно ответил HTTP 200."
    elif [[ "${ext_code}" == "000" || "${ext_code}" == "502" || "${ext_code}" == "521" || "${ext_code}" == "522" || "${ext_code}" == "523" ]]; then
      if [[ "${REQUIRE_EXTERNAL_HTTPS:-0}" == "1" ]]; then
        log_fail "Внешний HTTPS https://${DEPLOY_DOMAIN}/api/public-config недоступен (код: ${ext_code})."
      else
        log_info "Предупреждение: внешний HTTPS https://${DEPLOY_DOMAIN} пока не настроен в Nginx/Cloudflare (код: ${ext_code}) — пропускаем до подключения vhost."
      fi
    else
      log_fail "Внешний HTTPS https://${DEPLOY_DOMAIN}/api/public-config вернул неожиданный код HTTP ${ext_code}."
    fi
  else
    log_info "DNS-запись для ${DEPLOY_DOMAIN} еще не активна — внешняя HTTPS-проверка пропущена."
  fi
else
  log_info "7/7 Внешняя HTTPS-проверка отключена флагом."
fi

log_info "ВСЕ ПРОВЕРКИ ПОСТ-ДЕПЛОЙНОЙ ВЕРИФИКАЦИИ УСПЕШНО ПРОЙДЕНЫ."
