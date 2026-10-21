#!/usr/bin/env bash
# Скрипт единого управления серверами разработки TripPilot (Backend FastAPI :8000 + Frontend Vite :5173)
# Команды: start | stop | restart | status

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="${ROOT_DIR}/logs"
BACKEND_PID_FILE="${LOG_DIR}/backend.pid"
FRONTEND_PID_FILE="${LOG_DIR}/frontend.pid"
BACKEND_LOG="${LOG_DIR}/backend.log"
FRONTEND_LOG="${LOG_DIR}/frontend.log"

mkdir -p "${LOG_DIR}"

kill_port_processes() {
  local port="$1"
  local pids=""
  if command -v lsof >/dev/null 2>&1; then
    pids="$(lsof -ti :"${port}" 2>/dev/null || true)"
  fi
  if [[ -n "${pids}" ]]; then
    for pid in ${pids}; do
      kill "${pid}" 2>/dev/null || true
    done
    sleep 0.4
    for pid in ${pids}; do
      if kill -0 "${pid}" 2>/dev/null; then
        kill -9 "${pid}" 2>/dev/null || true
      fi
    done
  fi
}

stop_servers() {
  echo "[TripPilot] Останавливаем серверы бэкенда (:8000) и фронтенда (:5173)..."

  if [[ -f "${BACKEND_PID_FILE}" ]]; then
    local bpid
    bpid="$(cat "${BACKEND_PID_FILE}" 2>/dev/null || true)"
    if [[ -n "${bpid}" ]] && kill -0 "${bpid}" 2>/dev/null; then
      kill "${bpid}" 2>/dev/null || true
    fi
    rm -f "${BACKEND_PID_FILE}"
  fi

  if [[ -f "${FRONTEND_PID_FILE}" ]]; then
    local fpid
    fpid="$(cat "${FRONTEND_PID_FILE}" 2>/dev/null || true)"
    if [[ -n "${fpid}" ]] && kill -0 "${fpid}" 2>/dev/null; then
      kill "${fpid}" 2>/dev/null || true
    fi
    rm -f "${FRONTEND_PID_FILE}"
  fi

  kill_port_processes 8000
  kill_port_processes 5173
  pkill -f "uvicorn app.main:app" 2>/dev/null || true
  pkill -f "vite.*5173" 2>/dev/null || true
  sleep 0.3

  echo "[TripPilot] Оба сервера остановлены, PID-файлы очищены."
}

start_servers() {
  stop_servers

  echo "[TripPilot] Запускаем Backend (FastAPI / Uvicorn) на порту 8000..."
  (
    cd "${ROOT_DIR}/backend"
    nohup .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000 < /dev/null > "${BACKEND_LOG}" 2>&1 &
    echo $! > "${BACKEND_PID_FILE}"
  )

  local ready=0
  for _ in {1..30}; do
    if curl -sf "http://127.0.0.1:8000/api/health" >/dev/null 2>&1; then
      ready=1
      break
    fi
    sleep 0.25
  done

  if [[ "${ready}" -eq 1 ]]; then
    echo "[TripPilot] Backend готов: http://localhost:8000 (PID $(cat "${BACKEND_PID_FILE}"))"
  else
    echo "[TripPilot] Внимание: Backend еще инициализируется, проверьте ${BACKEND_LOG}"
  fi

  echo "[TripPilot] Запускаем Frontend (Vite) на порту 5173..."
  (
    cd "${ROOT_DIR}/frontend"
    nohup ./node_modules/.bin/vite --host 0.0.0.0 --port 5173 < /dev/null > "${FRONTEND_LOG}" 2>&1 &
    echo $! > "${FRONTEND_PID_FILE}"
  )

  local fready=0
  for _ in {1..30}; do
    if curl -sf "http://127.0.0.1:5173" >/dev/null 2>&1; then
      fready=1
      break
    fi
    sleep 0.25
  done

  if [[ "${fready}" -eq 1 ]]; then
    echo "[TripPilot] Frontend готов: http://localhost:5173 (PID $(cat "${FRONTEND_PID_FILE}"))"
  else
    echo "[TripPilot] Внимание: Frontend еще инициализируется, проверьте ${FRONTEND_LOG}"
  fi

  status_servers
}

status_servers() {
  echo "------------------------------------------------------------"
  echo "Статус серверов TripPilot:"
  if curl -sf "http://127.0.0.1:8000/api/health" >/dev/null 2>&1; then
    local bpid=""
    if command -v lsof >/dev/null 2>&1; then
      bpid="$(lsof -ti :8000 2>/dev/null | tr '\n' ' ' || true)"
    fi
    echo "  [RUNNING] Backend API:  http://localhost:8000 (PID: ${bpid:-active}) | Лог: logs/backend.log"
  else
    echo "  [STOPPED] Backend API:  порт 8000 свободен"
  fi

  if curl -sf "http://127.0.0.1:5173" >/dev/null 2>&1; then
    local fpid=""
    if command -v lsof >/dev/null 2>&1; then
      fpid="$(lsof -ti :5173 2>/dev/null | tr '\n' ' ' || true)"
    fi
    echo "  [RUNNING] Frontend UI:  http://localhost:5173 (PID: ${fpid:-active}) | Лог: logs/frontend.log"
  else
    echo "  [STOPPED] Frontend UI:  порт 5173 свободен"
  fi
  echo "------------------------------------------------------------"
}

restart_servers() {
  stop_servers
  echo "[TripPilot] Проверяем сборку фронтенда (npm run build)..."
  (cd "${ROOT_DIR}/frontend" && npm run build >/dev/null)
  start_servers
}

ACTION="${1:-status}"
case "${ACTION}" in
  start)
    start_servers
    ;;
  stop)
    stop_servers
    ;;
  restart)
    restart_servers
    ;;
  status)
    status_servers
    ;;
  *)
    echo "Использование: $0 {start|stop|restart|status}"
    exit 1
    ;;
esac
