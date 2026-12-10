#!/usr/bin/env bash
# Скрипт единого управления серверами разработки TripPilot (Backend FastAPI :8000 + Frontend Vite :5173)
# Команды: start | stop | restart | status
# Поддерживает полную отвязку процессов от терминала (setsid / start_new_session=True + SIGHUP ignore),
# чтобы фоновые серверы выживали после закрытия subshell агента в macOS.

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
LOG_DIR="${ROOT_DIR}/logs"
BACKEND_PID_FILE="${LOG_DIR}/backend.pid"
FRONTEND_PID_FILE="${LOG_DIR}/frontend.pid"
BACKEND_LOG="${LOG_DIR}/backend.log"
FRONTEND_LOG="${LOG_DIR}/frontend.log"
PYTHON_BIN="${ROOT_DIR}/backend/.venv/bin/python"

mkdir -p "${LOG_DIR}"

spawn_detached_daemon() {
  local workdir="$1"
  local pid_file="$2"
  local log_file="$3"
  shift 3

  "${PYTHON_BIN}" - "${workdir}" "${pid_file}" "${log_file}" "$@" <<'PY'
import os
import signal
import subprocess
import sys

workdir = sys.argv[1]
pid_file = sys.argv[2]
log_file = sys.argv[3]
cmd = sys.argv[4:]

# Двойной fork + setsid отвязывает демон от управляющего терминала и subshell агента
pid = os.fork()
if pid > 0:
    os._exit(0)

os.setsid()
signal.signal(signal.SIGHUP, signal.SIG_IGN)

pid2 = os.fork()
if pid2 > 0:
    os._exit(0)

os.chdir(workdir)
clean_env = dict(os.environ)
for proxy_key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
    clean_env.pop(proxy_key, None)
clean_env["NO_PROXY"] = "localhost,127.0.0.1,::1"
clean_env["no_proxy"] = "localhost,127.0.0.1,::1"
with open(log_file, "ab", buffering=0) as lf:
    proc = subprocess.Popen(
        cmd,
        cwd=workdir,
        env=clean_env,
        stdin=subprocess.DEVNULL,
        stdout=lf,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        close_fds=True,
    )
    with open(pid_file, "w", encoding="utf-8") as pf:
        pf.write(str(proc.pid))
os._exit(0)
PY
}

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
  if curl -sf "http://localhost:8000/api/trips" >/dev/null 2>&1; then
    echo "[TripPilot] Backend уже запущен на http://localhost:8000 — обновляем timestamps для --reload."
    touch "${ROOT_DIR}/backend/app/main.py"
  else
    echo "[TripPilot] Запускаем отвязанный Backend (uvicorn --reload) на порту 8000..."
    spawn_detached_daemon \
      "${ROOT_DIR}/backend" \
      "${BACKEND_PID_FILE}" \
      "${BACKEND_LOG}" \
      "${ROOT_DIR}/backend/.venv/bin/uvicorn" app.main:app --reload --host 0.0.0.0 --port 8000
  fi

  if curl -sf "http://localhost:5173" >/dev/null 2>&1; then
    echo "[TripPilot] Frontend уже запущен на http://localhost:5173 (HMR активен)."
  else
    echo "[TripPilot] Запускаем отвязанный Frontend (Vite) на порту 5173..."
    spawn_detached_daemon \
      "${ROOT_DIR}/frontend" \
      "${FRONTEND_PID_FILE}" \
      "${FRONTEND_LOG}" \
      "${ROOT_DIR}/frontend/node_modules/.bin/vite" --host 0.0.0.0 --port 5173
  fi

  sleep 2

  for _ in {1..20}; do
    if curl -sf "http://localhost:8000/api/trips" >/dev/null 2>&1 && curl -sf "http://localhost:5173" >/dev/null 2>&1; then
      break
    fi
    sleep 0.25
  done

  status_servers
}

status_servers() {
  echo "------------------------------------------------------------"
  echo "Статус серверов TripPilot:"
  if curl -sf "http://localhost:8000/api/trips" >/dev/null 2>&1; then
    local bpid=""
    if command -v lsof >/dev/null 2>&1; then
      bpid="$(lsof -ti :8000 2>/dev/null | tr '\n' ' ' || true)"
    fi
    echo "  [RUNNING] Backend API:  http://localhost:8000/api/trips (PID: ${bpid:-active}) | Лог: logs/backend.log"
  else
    echo "  [STOPPED] Backend API:  порт 8000 свободен"
  fi

  if curl -sf "http://localhost:5173" >/dev/null 2>&1; then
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
