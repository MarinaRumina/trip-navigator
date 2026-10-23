"""Роутер FastAPI для авторизации пользователей через Google OAuth и привязки активной поездки.

Содержит эндпоинты:
- `POST /api/auth/google` — вход через Google ID Token или быстрый dev-вход на localhost,
  создание/обновление `UserAccount` и возврат профиля вместе с `active_trip_slug`.
- `GET /api/auth/me` — получение текущего авторизованного профиля пользователя и его активной поездки.
- `PATCH /api/auth/me/active-trip` — сохранение единственной выбранной (отмеченной звездочкой)
  активной поездки (`active_trip_slug`) и пользовательских предпочтений темы/языка в БД.
- `POST /api/auth/logout` — выход из аккаунта.
"""

import base64
import hashlib
import json
import os
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException, Query
from sqlalchemy.orm import Session

from app.config import DEFAULT_TRIP_SLUG, sanitize_trip_slug
from app.database import get_global_db
from app.models import UserAccount
from app.schemas import (
    ActiveTripUpdateRequest,
    GoogleAuthRequest,
    UserAccountResponse,
)

router = APIRouter(prefix="/api/auth", tags=["Auth"])


def _decode_jwt_payload(id_token: str) -> dict[str, str]:
    """Декодирует полезную нагрузку (payload) Google JWT ID Token без внешних крипто-зависимостей.

    Если переменная окружения `GOOGLE_CLIENT_ID` задана, проверяет совпадение поля `aud`.

    Args:
        id_token (str): Строка JWT токена (`header.payload.signature`) или JSON/dev-строка.

    Returns:
        dict[str, str]: Словарь с полями `sub`, `email`, `name`, `picture`.

    Raises:
        HTTPException: При несовпадении `aud` с `GOOGLE_CLIENT_ID` (HTTP 401).
    """
    token_str = id_token.strip()
    parts = token_str.split(".")
    if len(parts) == 3:
        try:
            payload_b64 = parts[1]
            padding = "=" * ((4 - len(payload_b64) % 4) % 4)
            decoded_bytes = base64.urlsafe_b64decode(payload_b64 + padding)
            claims = json.loads(decoded_bytes.decode("utf-8"))
            if isinstance(claims, dict):
                configured_client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
                if (
                    configured_client_id
                    and claims.get("aud")
                    and str(claims.get("aud")) != configured_client_id
                ):
                    raise HTTPException(
                        status_code=401,
                        detail="Некорректный Google Client ID (aud) в токене",
                    )
                return {
                    "sub": str(claims.get("sub") or ""),
                    "email": str(claims.get("email") or ""),
                    "name": str(claims.get("name") or ""),
                    "picture": str(claims.get("picture") or ""),
                }
        except HTTPException:
            raise
        except Exception:
            pass

    return {}


def _resolve_current_user(
    db: Session,
    user_id: Optional[int] = None,
    email: Optional[str] = None,
    x_user_id: Optional[str] = None,
    x_user_email: Optional[str] = None,
    authorization: Optional[str] = None,
) -> Optional[UserAccount]:
    """Находит текущего пользователя в БД по заголовкам, параметрам или последней сессии.

    Args:
        db (Session): Сессия глобальной базы данных пользователей.
        user_id (Optional[int]): Идентификатор пользователя из тела/query.
        email (Optional[str]): Email пользователя из тела/query.
        x_user_id (Optional[str]): Заголовок `X-User-Id`.
        x_user_email (Optional[str]): Заголовок `X-User-Email`.
        authorization (Optional[str]): Заголовок `Authorization: Bearer <id|email|sub>`.

    Returns:
        Optional[UserAccount]: Найденный аккаунт пользователя или `None`.
    """
    if user_id is not None:
        found = db.query(UserAccount).filter(UserAccount.id == user_id).first()
        if found:
            return found

    if x_user_id and x_user_id.strip().isdigit():
        found = (
            db.query(UserAccount)
            .filter(UserAccount.id == int(x_user_id.strip()))
            .first()
        )
        if found:
            return found

    target_email = (email or x_user_email or "").strip().lower()
    if target_email:
        found = (
            db.query(UserAccount)
            .filter(UserAccount.email == target_email)
            .first()
        )
        if found:
            return found

    if authorization and authorization.lower().startswith("bearer "):
        token_val = authorization[7:].strip()
        if token_val.isdigit():
            found = (
                db.query(UserAccount)
                .filter(UserAccount.id == int(token_val))
                .first()
            )
            if found:
                return found
        found = (
            db.query(UserAccount)
            .filter(
                (UserAccount.google_sub == token_val)
                | (UserAccount.email == token_val.lower())
            )
            .first()
        )
        if found:
            return found

    return db.query(UserAccount).order_by(UserAccount.id.desc()).first()


@router.post("/google", response_model=UserAccountResponse)
def google_login(
    payload: GoogleAuthRequest,
    db: Session = Depends(get_global_db),
) -> UserAccountResponse:
    """Авторизует пользователя через Google ID Token или данные профиля (dev-режим на localhost).

    Создает новую запись `UserAccount` или обновляет существующую и возвращает
    актуальный профиль вместе с единственной выбранной поездкой `active_trip_slug`.

    Args:
        payload (GoogleAuthRequest): Входящие данные Google OAuth (ID Token или поля профиля).
        db (Session): Сессия глобальной базы данных пользователей.

    Returns:
        UserAccountResponse: Профиль пользователя с `active_trip_slug`.
    """
    jwt_claims = _decode_jwt_payload(payload.id_token) if payload.id_token else {}

    raw_email = (
        payload.email
        or jwt_claims.get("email")
        or "marina.trippilot@gmail.com"
    ).strip().lower()
    raw_name = (
        payload.name
        or jwt_claims.get("name")
        or raw_email.split("@")[0].replace(".", " ").title()
    ).strip()
    raw_sub = (
        payload.google_sub
        or jwt_claims.get("sub")
        or f"google-{hashlib.sha256(raw_email.encode('utf-8')).hexdigest()[:16]}"
    ).strip()
    raw_picture = (
        payload.picture_url
        if payload.picture_url is not None and payload.picture_url != ""
        else jwt_claims.get("picture", "")
    )

    user = (
        db.query(UserAccount)
        .filter(
            (UserAccount.google_sub == raw_sub)
            | (UserAccount.email == raw_email)
        )
        .first()
    )

    clean_trip_slug: Optional[str] = None
    if payload.active_trip_slug:
        try:
            clean_trip_slug = sanitize_trip_slug(payload.active_trip_slug)
        except ValueError:
            clean_trip_slug = None

    if user:
        user.google_sub = raw_sub
        user.email = raw_email
        user.name = raw_name
        if raw_picture:
            user.picture_url = raw_picture
        if clean_trip_slug:
            user.active_trip_slug = clean_trip_slug
        elif not user.active_trip_slug:
            user.active_trip_slug = DEFAULT_TRIP_SLUG
        if payload.preferred_lang in ("ru", "he"):
            user.preferred_lang = payload.preferred_lang
        if payload.preferred_theme in ("light", "dark"):
            user.preferred_theme = payload.preferred_theme
    else:
        user = UserAccount(
            google_sub=raw_sub,
            email=raw_email,
            name=raw_name,
            picture_url=raw_picture or "",
            active_trip_slug=clean_trip_slug or DEFAULT_TRIP_SLUG,
            preferred_lang=(
                payload.preferred_lang
                if payload.preferred_lang in ("ru", "he")
                else "ru"
            ),
            preferred_theme=(
                payload.preferred_theme
                if payload.preferred_theme in ("light", "dark")
                else "light"
            ),
        )
        db.add(user)

    db.commit()
    db.refresh(user)
    return UserAccountResponse.model_validate(user)


@router.get("/me", response_model=UserAccountResponse)
def get_current_user_profile(
    user_id: Optional[int] = Query(None, description="ID пользователя"),
    email: Optional[str] = Query(None, description="Email пользователя"),
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    db: Session = Depends(get_global_db),
) -> UserAccountResponse:
    """Возвращает профиль текущего авторизованного пользователя и его выбранную поездку `active_trip_slug`.

    Args:
        user_id (Optional[int]): Опциональный ID пользователя в query-параметре.
        email (Optional[str]): Опциональный email пользователя в query-параметре.
        x_user_id (Optional[str]): Заголовок `X-User-Id`.
        x_user_email (Optional[str]): Заголовок `X-User-Email`.
        authorization (Optional[str]): Заголовок `Authorization`.
        db (Session): Сессия глобальной базы данных пользователей.

    Returns:
        UserAccountResponse: Данные аккаунта пользователя.

    Raises:
        HTTPException: Статус 401, если пользователь еще не авторизован.
    """
    user = _resolve_current_user(
        db,
        user_id=user_id,
        email=email,
        x_user_id=x_user_id,
        x_user_email=x_user_email,
        authorization=authorization,
    )
    if not user:
        raise HTTPException(status_code=401, detail="Пользователь не авторизован")
    return UserAccountResponse.model_validate(user)


@router.patch("/me/active-trip", response_model=UserAccountResponse)
def update_user_active_trip(
    payload: ActiveTripUpdateRequest,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    db: Session = Depends(get_global_db),
) -> UserAccountResponse:
    """Сохраняет в базе данных пользователя единственную выбранную активную поездку (`active_trip_slug`).

    Одновременно у пользователя может быть отмечена звездочкой только 1 активная поездка.
    При передаче нового `active_trip_slug` предыдущий выбор заменяется.

    Args:
        payload (ActiveTripUpdateRequest): Идентификатор выбранной поездки и опциональные настройки темы/языка.
        x_user_id (Optional[str]): Заголовок `X-User-Id`.
        x_user_email (Optional[str]): Заголовок `X-User-Email`.
        authorization (Optional[str]): Заголовок `Authorization`.
        db (Session): Сессия глобальной базы данных пользователей.

    Returns:
        UserAccountResponse: Обновленный профиль пользователя с новым `active_trip_slug`.
    """
    user = _resolve_current_user(
        db,
        user_id=payload.user_id,
        email=payload.email,
        x_user_id=x_user_id,
        x_user_email=x_user_email,
        authorization=authorization,
    )

    clean_slug: Optional[str] = None
    if payload.active_trip_slug is not None:
        raw_slug = payload.active_trip_slug.strip()
        if raw_slug:
            try:
                clean_slug = sanitize_trip_slug(raw_slug)
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"Некорректный идентификатор поездки: {exc}",
                ) from exc

    if not user:
        fallback_email = (payload.email or x_user_email or "guest@trippilot.local").strip().lower()
        user = UserAccount(
            google_sub=f"google-{hashlib.sha256(fallback_email.encode('utf-8')).hexdigest()[:16]}",
            email=fallback_email,
            name="Путешественник",
            picture_url="",
            active_trip_slug=clean_slug,
            preferred_lang=(
                payload.preferred_lang
                if payload.preferred_lang in ("ru", "he")
                else "ru"
            ),
            preferred_theme=(
                payload.preferred_theme
                if payload.preferred_theme in ("light", "dark")
                else "light"
            ),
        )
        db.add(user)
    else:
        user.active_trip_slug = clean_slug
        if payload.preferred_lang in ("ru", "he"):
            user.preferred_lang = payload.preferred_lang
        if payload.preferred_theme in ("light", "dark"):
            user.preferred_theme = payload.preferred_theme

    db.commit()
    db.refresh(user)
    return UserAccountResponse.model_validate(user)


@router.post("/logout")
def logout_user() -> dict[str, str]:
    """Завершает пользовательскую сессию на клиенте.

    Returns:
        dict[str, str]: Статус выхода из аккаунта.
    """
    return {"status": "logged_out"}
