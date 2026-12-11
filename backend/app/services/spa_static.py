"""Сервис безопасной раздачи собранного фронтенда SPA (`frontend/dist`) из FastAPI.

Обеспечивает:
- Определение актуальной директории сборки фронтенда (`FRONTEND_DIST_DIR` или `<project_root>/frontend/dist`).
- Безопасную отдачу хешированных ассетов `/assets/*` (со строгим `Cache-Control: public, max-age=31536000, immutable`)
  и статических файлов корня (`favicon.svg`, `manifest.json`, `robots.txt` и др.) с защитой от Path Traversal.
- SPA-фоллбэк на `index.html` для любых клиентских маршрутов браузера без перехвата `/api/*` и `/uploads/*`.
"""

import mimetypes
import os
from pathlib import Path
from typing import Optional
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse

from app.config import BASE_PROJECT_DIR

DEFAULT_FRONTEND_DIST_DIR = BASE_PROJECT_DIR / "frontend" / "dist"


def get_frontend_dist_dir() -> Path:
    """Возвращает путь к директории собранного SPA-фронтенда (`frontend/dist`).

    Читает переменную окружения `FRONTEND_DIST_DIR` при каждом вызове, что позволяет
    изолированно тестировать раздачу статики и SPA-фоллбэк в `pytest` через `tmp_path`,
    не затрагивая рабочую сборку проекта.

    Returns:
        Path: Абсолютный путь к директории `frontend/dist`.
    """
    override = os.getenv("FRONTEND_DIST_DIR", "").strip()
    if override:
        return Path(override).resolve()
    return DEFAULT_FRONTEND_DIST_DIR.resolve()


def _resolve_safe_dist_file(dist_dir: Path, relative_path: str) -> Optional[Path]:
    """Разрешает относительный путь внутри `dist_dir` с жесткой проверкой против Path Traversal (`..`).

    Args:
        dist_dir (Path): Корневая директория `frontend/dist`.
        relative_path (str): Запрошенный относительный URL-путь.

    Returns:
        Optional[Path]: Путь к существующему файлу внутри `dist_dir` или `None`.
    """
    cleaned = (relative_path or "").lstrip("/")
    if not cleaned:
        return None
    dist_resolved = dist_dir.resolve()
    candidate = (dist_resolved / cleaned).resolve()
    if candidate == dist_resolved or dist_resolved not in candidate.parents:
        return None
    if candidate.is_file():
        return candidate
    return None


def register_spa_static_routes(app: FastAPI) -> None:
    """Подключает маршруты раздачи `/assets/*`, корневой статики и SPA-фоллбэка `index.html`.

    Важно: функция вызывается в самом конце `backend/app/main.py` после подключения всех
    API-роутеров (`/api/*`), документации (`/docs`, `/redoc`, `/openapi.json`) и `/uploads/*`,
    благодаря чему API-маршруты никогда не перекрываются SPA-фоллбэком.
    Если `frontend/dist/index.html` отсутствует (например, при чисто локальной разработке
    с отдельным Vite dev-сервером `:5173`), неизвестные маршруты корректно возвращают `HTTP 404`.

    Args:
        app (FastAPI): Экземпляр приложения FastAPI.
    """

    @app.get("/assets/{asset_path:path}", include_in_schema=False)
    def serve_frontend_asset(asset_path: str) -> FileResponse:
        """Отдает собранные JS/CSS/шрифтовые бандлы Vite из `frontend/dist/assets/` с долгим кэшированием."""
        dist_dir = get_frontend_dist_dir()
        target = _resolve_safe_dist_file(dist_dir, f"assets/{asset_path}")
        if target is None:
            raise HTTPException(status_code=404, detail="Static asset not found")
        media_type, _ = mimetypes.guess_type(str(target))
        headers = {"Cache-Control": "public, max-age=31536000, immutable"}
        return FileResponse(target, media_type=media_type, headers=headers)

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa_or_root_static(full_path: str) -> FileResponse:
        """Отдает статические файлы корня `frontend/dist` или `index.html` для клиентских маршрутов SPA."""
        normalized = (full_path or "").strip("/")

        # Никогда не перехватываем несуществующие /api/* или /uploads/* маршруты под видом HTML
        if normalized == "api" or normalized.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        if normalized == "uploads" or normalized.startswith("uploads/"):
            raise HTTPException(status_code=404, detail="Uploaded file not found")

        dist_dir = get_frontend_dist_dir()
        index_html = dist_dir / "index.html"
        if not dist_dir.is_dir() or not index_html.is_file():
            raise HTTPException(status_code=404, detail="Frontend build (frontend/dist) not found")

        if normalized:
            static_file = _resolve_safe_dist_file(dist_dir, normalized)
            if static_file is not None:
                media_type, _ = mimetypes.guess_type(str(static_file))
                return FileResponse(
                    static_file,
                    media_type=media_type,
                    headers={"Cache-Control": "public, max-age=3600"},
                )

            # Если запрошен отсутствующий файл с явным расширением внутри /assets — отдаем 404, а не HTML
            if normalized.startswith("assets/"):
                raise HTTPException(status_code=404, detail="Static asset not found")

        return FileResponse(
            index_html,
            media_type="text/html",
            headers={"Cache-Control": "no-cache"},
        )
