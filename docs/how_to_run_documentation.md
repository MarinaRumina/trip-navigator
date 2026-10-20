# 📖 Как запускать, просматривать и обновлять документацию проекта

В проекте **TripPilot** настроена многоуровневая система документации, охватывающая HTTP API, внутренние функции и классы Python, React-компоненты и хуки TypeScript, а также все модульные и интеграционные тесты.

---

## 1. Сводная таблица всех видов документации

| Вид документации | Инструмент | Как запустить / открыть | Адрес / Путь к файлу |
| :--- | :--- | :--- | :--- |
| **База знаний проекта (Markdown)** | Ручная + Авто-синхронизация | Открыть в IDE или GitHub | [`docs/README.md`](./README.md) |
| **Интерактивный REST API (Swagger UI)** | FastAPI OpenAPI | `make dev-backend` | `http://localhost:8000/docs` |
| **Спецификация REST API (ReDoc)** | FastAPI ReDoc | `make dev-backend` | `http://localhost:8000/redoc` |
| **Живой сервер документации Python + тестов** | `pdoc` | `make docs-serve-backend` | `http://localhost:8081` |
| **Статический HTML-справочник Backend + тестов** | `pdoc` | `make docs` (или `make docs-serve`) | [`docs/generated/backend/index.html`](./generated/backend/index.html) (`http://localhost:8082/backend/index.html`) |
| **Статический HTML-справочник Frontend + тестов** | `TypeDoc` | `make docs` (или `make docs-serve`) | [`docs/generated/frontend/index.html`](./generated/frontend/index.html) (`http://localhost:8082/frontend/index.html`) |

---

## 2. Генерация и просмотр автодокументации по коду и тестам (`pdoc` + `TypeDoc`)

### 2.1. Сборка всей статической HTML-документации одной командой
Из корня проекта выполните:
```bash
make docs
```
Эта команда последовательно выполняет:
1. `cd backend && .venv/bin/pdoc app tests -o ../docs/generated/backend` — извлекает Google-style Docstrings из всех модулей `backend/app/` (конфигурация, БД, модели, схемы, сервисы, роутеры) и всех тестовых модулей `backend/tests/test_*.py`, формируя статический сайт с полнотекстовым поиском в [`docs/generated/backend/index.html`](./generated/backend/index.html).
2. `cd frontend && npx typedoc` (конфигурация в [`frontend/typedoc.json`](../frontend/typedoc.json)) — извлекает JSDoc/TSDoc комментарии из всех компонентов (`src/components`), хуков (`src/hooks`), утилит (`src/utils`), словарей локализации (`src/i18n`), API-клиента (`src/api.ts`), типов (`src/types.ts`) и тестов (`src/__tests__`), формируя HTML-портал в [`docs/generated/frontend/index.html`](./generated/frontend/index.html).

### 2.2. Запуск локального веб-сервера для просмотра всей собранной документации
Чтобы открыть сгенерированные HTML-справочники бэкенда и фронтенда в браузере по HTTP:
```bash
make docs-serve
```
После запуска откройте в браузере:
- **Backend (`pdoc`):** `http://localhost:8082/backend/index.html`
- **Frontend (`TypeDoc`):** `http://localhost:8082/frontend/index.html`

### 2.3. Запуск живого сервера документации Python (`pdoc` с Hot Reload)
Если вы редактируете Python-код или тесты и хотите видеть изменения документации в реальном времени:
```bash
make docs-serve-backend
```
Сервер запустится по адресу `http://localhost:8081`.

---

## 3. Интерактивная документация FastAPI (Swagger UI & ReDoc)

При запущенном сервере бэкенда (`make dev-backend`):
- **Swagger UI (`http://localhost:8000/docs`)** позволяет интерактивно вызывать любой эндпоинт (`/api/trips`, `/calculate-route`, `/gps-ping`, `/expenses`, `/chat`), просматривать схемы запросов/ответов Pydantic v2 и читать описания роутов.
- **ReDoc (`http://localhost:8000/redoc`)** предоставляет удобное трехколоночное представление контрактов API.

---

## 4. Правила поддержания документации в актуальном состоянии (`Living Documentation Mandate`)

Согласно вечным инженерным стандартам проекта ([`.antigravityrules`](../.antigravityrules) и [`.agent/rules/engineering_standards.md`](../.agent/rules/engineering_standards.md)):
1. **Каждая новая функция, компонент, хук или тест** в коде обязательно снабжается понятным русскоязычным Docstring / JSDoc.
2. **При любом изменении функциональности, архитектуры, формул или тестов** разработчик или ИИ-агент обязан **в рамках того же шага**:
   - Обновить соответствующие тематические файлы в папке `docs/*.md` ([`architecture_and_implemented_modules.md`](./architecture_and_implemented_modules.md), [`financial_calculations_and_currency.md`](./financial_calculations_and_currency.md), [`theming_and_rtl_guidelines.md`](./theming_and_rtl_guidelines.md), [`run_tests.md`](./run_tests.md)).
   - Вызвать команду `make docs` и убедиться, что HTML-справочники в `docs/generated/backend` и `docs/generated/frontend` пересобрались без единой ошибки.
