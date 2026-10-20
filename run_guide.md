# Проверить конкретную функцию бэкенда: pytest -k "test_kml_upsert"

# Проверить все функции бэкенда по очереди с подробным отчетом: pytest -v

# Проверить фронтенд: npm run test (или npx vitest run -t "имя функции").

# Документация по всем функциям бэкенда с подробными описаниями:
# http://localhost:8000/docs (Swagger UI)
# http://localhost:8000/redoc (ReDoc)

# Запустить абсолютно все тесты (Backend + Frontend)
make test

# Запустить отдельный тест бэкенда по имени функции
make test-k K="test_calculate_sunset_winter_time_switch"

# Запустить отдельный тест фронтенда по названию сценария
make test-t T="отображает конфликт заката"