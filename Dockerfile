# ==============================================================================
# Stage 1: frontend-builder — установка зависимостей, прогон всех Vitest-тестов
#          и сборка TypeScript + Vite SPA в frontend/dist
#          (при падении любого UI-теста или ошибки типов сборка прерывается)
# ==============================================================================
FROM node:20-alpine AS frontend-builder

WORKDIR /build/frontend

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci

COPY frontend/ ./
RUN npm run test -- --run && npm run build


# ==============================================================================
# Stage 2: runtime — Python 3.11 + FastAPI + Uvicorn + sqlite3 + curl + pytest
#          Раздает и REST API (/api/*), и собранный SPA (/app/frontend/dist)
# ==============================================================================
FROM python:3.11-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/app/data/trips \
    FRONTEND_DIST_DIR=/app/frontend/dist

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl \
        sqlite3 \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app/backend

COPY backend/requirements.txt ./requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

# Копируем исходный код бэкенда вместе с backend/tests/ для изолированного прогона pytest на образе-кандидате
COPY backend/ /app/backend/

# Копируем проверенную и собранную статику SPA из Stage 1
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

RUN mkdir -p /app/data/trips /app/logs

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/api/public-config >/dev/null || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
