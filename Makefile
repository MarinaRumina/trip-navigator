.PHONY: test test-backend test-frontend test-k test-t start stop restart status dev-backend dev-frontend docs docs-backend docs-frontend docs-serve-backend docs-serve deploy deploy-verify deploy-rollback deploy-env deploy-seed-data pull-prod-data

PYTHON := backend/.venv/bin/pytest

## Запустить бэкенд (:8000) и фронтенд (:5173) в фоновом режиме с проверкой готовности
start:
	@bash scripts/dev_servers.sh start

## Остановить все процессы бэкенда (:8000) и фронтенда (:5173) и очистить PID-файлы
stop:
	@bash scripts/dev_servers.sh stop

## Перезапустить оба сервера с предварительной проверкой сборки фронтенда
restart:
	@bash scripts/dev_servers.sh restart

## Проверить статус серверов бэкенда и фронтенда
status:
	@bash scripts/dev_servers.sh status

## Запустить абсолютно все тесты (Backend + Frontend)
test: test-backend test-frontend

## Запустить все тесты бэкенда (pytest)
test-backend:
	cd backend && .venv/bin/pytest

## Запустить конкретный тест или модуль бэкенда: make test-k K="test_slugify"
test-k:
	cd backend && .venv/bin/pytest -k "$(K)" -v

## Запустить все тесты фронтенда (Vitest)
test-frontend:
	cd frontend && npm test -- --run

## Запустить конкретный тест фронтенда по имени: make test-t T="HeaderBar"
test-t:
	cd frontend && npm test -- --run -t "$(T)"

## Сгенерировать полную HTML-автодокументацию по коду и тестам (Backend pdoc + Frontend TypeDoc)
docs: docs-backend docs-frontend
	@echo "✅ Автодокументация успешно сгенерирована:"
	@echo "   - Backend (pdoc):    docs/generated/backend/index.html"
	@echo "   - Frontend (TypeDoc): docs/generated/frontend/index.html"

## Сгенерировать статическую HTML-документацию бэкенда и его тестов через pdoc
docs-backend:
	mkdir -p docs/generated/backend
	cd backend && .venv/bin/pdoc app tests -o ../docs/generated/backend

## Сгенерировать статическую HTML-документацию фронтенда и его тестов через TypeDoc
docs-frontend:
	mkdir -p docs/generated/frontend
	cd frontend && npx typedoc

## Запустить живой сервер документации Python (pdoc) на http://localhost:8081
docs-serve-backend:
	cd backend && .venv/bin/pdoc app tests --host 0.0.0.0 --port 8081

## Раздать собранную статическую документацию (Backend + Frontend) на http://localhost:8082 и вывести все ссылки
docs-serve:
	@echo "📚 Доступные разделы документации проекта TripPilot:"
	@echo "   1. База знаний Markdown:        docs/README.md"
	@echo "   2. Backend API (Swagger UI):    http://localhost:8000/docs"
	@echo "   3. Backend API (ReDoc):         http://localhost:8000/redoc"
	@echo "   4. Статика Backend (pdoc):      http://localhost:8082/backend/index.html"
	@echo "   5. Статика Frontend (TypeDoc):  http://localhost:8082/frontend/index.html"
	cd docs/generated && /opt/homebrew/bin/python3.12 -m http.server 8082

## Запуск бэкенда в режиме разработки
dev-backend:
	cd backend && .venv/bin/uvicorn app.main:app --reload --port 8000

## Запуск фронтенда в режиме разработки
dev-frontend:
	cd frontend && npm run dev

## Полный безопасный production-деплой на VPS (Фазы 1-6: тесты на candidate до остановки live, бэкап SQLite и Auto-Rollback)
deploy:
	@bash scripts/deploy.sh deploy

## Живая проверка здоровья боевого контейнера (post_deploy_verify.sh) + изолированный прогон pytest на сервере
deploy-verify:
	@bash scripts/deploy.sh verify

## Ручной откат к предыдущему образу trippilot:previous (с опцией RESTORE_DB=1 для восстановления БД) и проверкой здоровья
deploy-rollback:
	@bash scripts/deploy.sh rollback

## Безопасная загрузка backend/.env (chmod 600) на VPS с перезапуском и авто-откатом конфига при сбое проверки
deploy-env:
	@bash scripts/deploy.sh env

## Локальный WAL checkpoint, бэкап серверной data/, перенос локальной data/trips/ (поездки, users.db, tickets/) и верификация
deploy-seed-data:
	@bash scripts/deploy.sh seed-data

## Скачивание консистентного онлайн-бэкапа живых данных с VPS на Mac в backups/prod_<timestamp>/
pull-prod-data:
	@bash scripts/deploy.sh pull-data
