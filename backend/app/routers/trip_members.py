"""Модульный роутер управления составом участников поездки (`trip_members` в глобальной БД `users.db`).

Поддерживает ролевую модель доступа (`owner` | `editor` | `viewer`):
- `GET /api/trips/{trip_slug}/members` — список участников поездки с их профилями и ролями.
- `POST /api/trips/{trip_slug}/members` — добавление существующего пользователя по email (только `owner`).
- `POST /api/trips/{trip_slug}/members/invite-token` — генерация подписанного `invite_token` для поездки (`owner`).
- `POST /api/trips/{trip_slug}/members/accept-invite` — вступление авторизованного пользователя по `invite_token`.
- `DELETE /api/trips/{trip_slug}/members/{target_user_id}` — удаление участника из поездки (`owner` или сам участник).
"""

import base64
import hashlib
import hmac
import json
import os
import secrets
from typing import Optional
from fastapi import APIRouter, Cookie, Depends, Header, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import sanitize_trip_slug
from app.database import get_global_db
from app.models import TripMember, UserAccount
from app.routers.auth import resolve_current_user
from app.services.auth_session import SESSION_COOKIE_NAME
from app.schemas_v2 import (
    MemberRoleType,
    TripInviteAcceptRequest,
    TripInviteTokenCreateRequest,
    TripInviteTokenResponse,
    TripMemberDetailSchema,
    TripMemberInviteRequest,
    TripMemberRoleUpdateRequest,
)

router = APIRouter(prefix="/api/trips/{trip_slug}/members", tags=["Trip Members"])


def _get_invite_secret() -> bytes:
    """Возвращает байтовый ключ для криптографической подписи пригласительных токенов."""
    raw = (
        os.getenv("TOKEN_ENCRYPTION_SECRET", "").strip()
        or "trippilot-local-dev-secret-change-in-prod"
    )
    return raw.encode("utf-8")


def generate_signed_invite_token(trip_slug: str, role: MemberRoleType) -> str:
    """Формирует подписанный HMAC-SHA256 пригласительный токен для указанной поездки и роли.

    Args:
        trip_slug (str): Очищенный идентификатор поездки.
        role (MemberRoleType): Выдаваемая при вступлении роль (`editor` | `viewer` | `owner`).

    Returns:
        str: Токен формата `inv.<payload_b64>.<sig_b64>`.
    """
    payload_bytes = json.dumps(
        {
            "trip_slug": trip_slug,
            "role": role,
            "nonce": secrets.token_hex(8),
        },
        separators=(",", ":"),
    ).encode("utf-8")
    payload_b64 = base64.urlsafe_b64encode(payload_bytes).decode("ascii").rstrip("=")
    sig = hmac.new(_get_invite_secret(), payload_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig[:16]).decode("ascii").rstrip("=")
    return f"inv.{payload_b64}.{sig_b64}"


def verify_signed_invite_token(token: str, expected_trip_slug: str) -> MemberRoleType:
    """Проверяет подпись `invite_token` и соответствие идентификатору поездки `expected_trip_slug`.

    Args:
        token (str): Пригласительный токен `inv.<payload>.<sig>`.
        expected_trip_slug (str): Ожидаемый `trip_slug` поездки.

    Returns:
        MemberRoleType: Роль доступа из проверенного токена.

    Raises:
        HTTPException: Статус 400 при некорректной подписи, формате или несовпадении поездки.
    """
    parts = (token or "").strip().split(".")
    if len(parts) != 3 or parts[0] != "inv":
        raise HTTPException(status_code=400, detail="Некорректный формат invite_token")

    payload_b64, sig_b64 = parts[1], parts[2]
    expected_sig = hmac.new(
        _get_invite_secret(), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    expected_sig_b64 = base64.urlsafe_b64encode(expected_sig[:16]).decode("ascii").rstrip("=")
    if not hmac.compare_digest(sig_b64, expected_sig_b64):
        raise HTTPException(status_code=400, detail="Недействительная подпись invite_token")

    padding = "=" * ((4 - len(payload_b64) % 4) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Поврежденный invite_token") from exc

    if data.get("trip_slug") != expected_trip_slug:
        raise HTTPException(
            status_code=400,
            detail="Этот invite_token предназначен для другой поездки",
        )
    role = str(data.get("role") or "editor")
    if role not in ("owner", "editor", "viewer"):
        role = "editor"
    return role  # type: ignore[return-value]


def _serialize_member(member: TripMember, user: UserAccount) -> TripMemberDetailSchema:
    """Собирает `TripMemberDetailSchema` из записи членства и профиля пользователя."""
    role_val = member.role if member.role in ("owner", "editor", "viewer") else "editor"
    return TripMemberDetailSchema(
        trip_slug=member.trip_slug,
        user_id=user.id,
        email=user.email,
        name=user.name,
        picture_url=user.picture_url or "",
        role=role_val,  # type: ignore[arg-type]
        display_name_alias=member.display_name_alias,
        joined_at=member.joined_at,
    )


def _require_authenticated_user(
    db: Session,
    x_user_id: Optional[str],
    x_user_email: Optional[str],
    authorization: Optional[str],
    session_cookie: Optional[str] = None,
) -> UserAccount:
    """Возвращает текущего пользователя или выбрасывает HTTP 401."""
    user = resolve_current_user(
        db,
        x_user_id=x_user_id,
        x_user_email=x_user_email,
        authorization=authorization,
        session_cookie=session_cookie,
    )
    if not user:
        raise HTTPException(status_code=401, detail="Требуется авторизация пользователя")
    return user


def _require_trip_owner(db: Session, safe_slug: str, actor: UserAccount) -> TripMember:
    """Проверяет, что текущий пользователь имеет роль `owner` в поездке (или назначает первого владельца, если список пуст)."""
    existing_members = (
        db.query(TripMember).filter(TripMember.trip_slug == safe_slug).all()
    )
    if not existing_members:
        bootstrap_owner = TripMember(
            trip_slug=safe_slug,
            user_id=actor.id,
            role="owner",
            display_name_alias=actor.name,
        )
        db.add(bootstrap_owner)
        db.flush()
        return bootstrap_owner

    actor_membership = next(
        (m for m in existing_members if m.user_id == actor.id), None
    )
    if not actor_membership or actor_membership.role != "owner":
        raise HTTPException(
            status_code=403,
            detail="Управление участниками поездки доступно только владельцу (role='owner')",
        )
    return actor_membership


@router.get("", response_model=list[TripMemberDetailSchema])
def list_trip_members(
    trip_slug: str,
    db: Session = Depends(get_global_db),
) -> list[TripMemberDetailSchema]:
    """Возвращает всех участников указанной поездки вместе с их именами, аватарками, ролями и алиасами."""
    safe_slug = sanitize_trip_slug(trip_slug)
    rows = (
        db.query(TripMember, UserAccount)
        .join(UserAccount, UserAccount.id == TripMember.user_id)
        .filter(TripMember.trip_slug == safe_slug)
        .order_by(TripMember.joined_at.asc(), TripMember.user_id.asc())
        .all()
    )
    return [_serialize_member(member, user) for member, user in rows]


def ensure_or_invite_trip_member_by_email(
    db: Session,
    safe_slug: str,
    raw_email: str,
    role: str = "editor",
    display_name_alias: Optional[str] = None,
) -> tuple[TripMember, UserAccount]:
    """Добавляет участника по email в `trip_members`, при необходимости создавая пред-одобренный `pending:` аккаунт.

    Гарантии безопасности:
    1. Если пользователь еще не входил в систему — создает запись `UserAccount(google_sub='pending:<email>', is_approved=True)`,
       которая при первом реальном Google OAuth входе этого человека обновит `google_sub`, сохранив `user_id` и членство.
    2. Если указанный email уже является владельцем (`role == 'owner'`) данной поездки — сохраняет роль `owner`
       без дублирования записи и без `IntegrityError`.
    """
    target_email = (raw_email or "").strip().lower()
    if not target_email or "@" not in target_email:
        raise ValueError(f"Некорректный email участника: '{raw_email}'")

    role_clean = role if role in ("owner", "editor", "viewer") else "editor"
    alias_val = (
        display_name_alias.strip()
        if display_name_alias and display_name_alias.strip()
        else None
    )

    target_user = (
        db.query(UserAccount)
        .filter(func.lower(UserAccount.email) == target_email)
        .first()
    )
    if not target_user:
        derived_name = (
            alias_val
            or target_email.split("@")[0].replace(".", " ").replace("_", " ").title()
            or target_email
        )
        target_user = UserAccount(
            google_sub=f"pending:{target_email}",
            email=target_email,
            name=derived_name,
            picture_url="",
            active_trip_slug=safe_slug,
            preferred_lang="ru",
            preferred_theme="light",
            is_approved=True,
        )
        db.add(target_user)
        db.flush()

    member = (
        db.query(TripMember)
        .filter(
            TripMember.trip_slug == safe_slug,
            TripMember.user_id == target_user.id,
        )
        .first()
    )
    if member:
        # Никогда не понижаем существующего владельца (owner), если его email передан повторно в списке участников
        if member.role != "owner":
            member.role = role_clean
        if alias_val is not None:
            member.display_name_alias = alias_val
    else:
        member = TripMember(
            trip_slug=safe_slug,
            user_id=target_user.id,
            role=role_clean,
            display_name_alias=alias_val,
        )
        db.add(member)
        db.flush()

    return member, target_user


@router.post("", response_model=TripMemberDetailSchema)
def add_trip_member_by_email(
    trip_slug: str,
    payload: TripMemberInviteRequest,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_global_db),
) -> TripMemberDetailSchema:
    """Добавляет или пред-одобряет пользователя в поездке по email (доступно только `owner`)."""
    safe_slug = sanitize_trip_slug(trip_slug)
    actor = _require_authenticated_user(db, x_user_id, x_user_email, authorization, session_cookie)
    _require_trip_owner(db, safe_slug, actor)

    try:
        member, target_user = ensure_or_invite_trip_member_by_email(
            db=db,
            safe_slug=safe_slug,
            raw_email=payload.email,
            role=payload.role,
            display_name_alias=payload.display_name_alias,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    db.commit()
    db.refresh(member)
    return _serialize_member(member, target_user)


@router.post("/invite-token", response_model=TripInviteTokenResponse)
def create_trip_invite_token(
    trip_slug: str,
    payload: TripInviteTokenCreateRequest | None = None,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_global_db),
) -> TripInviteTokenResponse:
    """Генерирует подписанный пригласительный токен `invite_token` для вступления в поездку (только `owner`)."""
    safe_slug = sanitize_trip_slug(trip_slug)
    actor = _require_authenticated_user(db, x_user_id, x_user_email, authorization, session_cookie)
    owner_member = _require_trip_owner(db, safe_slug, actor)

    role = payload.role if payload else "editor"
    token = generate_signed_invite_token(safe_slug, role)
    owner_member.invite_token = token
    db.commit()
    return TripInviteTokenResponse(
        trip_slug=safe_slug,
        role=role,
        invite_token=token,
    )


@router.post("/accept-invite", response_model=TripMemberDetailSchema)
def accept_trip_invite(
    trip_slug: str,
    payload: TripInviteAcceptRequest,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_global_db),
) -> TripMemberDetailSchema:
    """Принимает `invite_token` и добавляет текущего авторизованного пользователя в состав участников поездки."""
    safe_slug = sanitize_trip_slug(trip_slug)
    actor = _require_authenticated_user(db, x_user_id, x_user_email, authorization, session_cookie)

    granted_role = verify_signed_invite_token(payload.invite_token, safe_slug)
    existing = (
        db.query(TripMember)
        .filter(
            TripMember.trip_slug == safe_slug,
            TripMember.user_id == actor.id,
        )
        .first()
    )
    alias_val = (
        payload.display_name_alias.strip()
        if payload.display_name_alias and payload.display_name_alias.strip()
        else None
    )
    if existing:
        if existing.role != "owner":
            existing.role = granted_role
        if alias_val:
            existing.display_name_alias = alias_val
        member = existing
    else:
        member = TripMember(
            trip_slug=safe_slug,
            user_id=actor.id,
            role=granted_role,
            display_name_alias=alias_val,
            invite_token=payload.invite_token,
        )
        db.add(member)

    db.commit()
    db.refresh(member)
    return _serialize_member(member, actor)


@router.patch("/{target_user_id}", response_model=TripMemberDetailSchema)
def update_trip_member_role(
    trip_slug: str,
    target_user_id: int,
    payload: TripMemberRoleUpdateRequest,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_global_db),
) -> TripMemberDetailSchema:
    """Изменяет роль (`owner` | `editor` | `viewer`) или псевдоним участника поездки (доступно владельцу `owner`)."""
    safe_slug = sanitize_trip_slug(trip_slug)
    actor = _require_authenticated_user(db, x_user_id, x_user_email, authorization, session_cookie)
    _require_trip_owner(db, safe_slug, actor)

    target_member = (
        db.query(TripMember)
        .filter(
            TripMember.trip_slug == safe_slug,
            TripMember.user_id == target_user_id,
        )
        .first()
    )
    if not target_member:
        raise HTTPException(status_code=404, detail="Участник поездки не найден")

    target_user = db.query(UserAccount).filter(UserAccount.id == target_user_id).first()
    if not target_user:
        raise HTTPException(status_code=404, detail="Профиль пользователя не найден")

    if payload.role and payload.role in ("owner", "editor", "viewer"):
        if target_member.role == "owner" and payload.role != "owner":
            owners_count = (
                db.query(TripMember)
                .filter(TripMember.trip_slug == safe_slug, TripMember.role == "owner")
                .count()
            )
            if owners_count <= 1:
                raise HTTPException(
                    status_code=400,
                    detail="Нельзя понизить роль единственного владельца (owner) поездки",
                )
        target_member.role = payload.role

    if payload.display_name_alias is not None:
        alias_clean = payload.display_name_alias.strip()
        target_member.display_name_alias = alias_clean or None

    db.commit()
    db.refresh(target_member)
    return _serialize_member(target_member, target_user)


@router.delete("/{target_user_id}")
def remove_trip_member(
    trip_slug: str,
    target_user_id: int,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_global_db),
) -> dict[str, str | int]:
    """Удаляет участника из поездки (доступно владельцу `owner` или самому выходящему участнику, кроме единственного `owner`)."""
    safe_slug = sanitize_trip_slug(trip_slug)
    actor = _require_authenticated_user(db, x_user_id, x_user_email, authorization, session_cookie)

    target_member = (
        db.query(TripMember)
        .filter(
            TripMember.trip_slug == safe_slug,
            TripMember.user_id == target_user_id,
        )
        .first()
    )
    if not target_member:
        raise HTTPException(status_code=404, detail="Участник поездки не найден")

    if actor.id != target_user_id:
        _require_trip_owner(db, safe_slug, actor)

    if target_member.role == "owner":
        owners_count = (
            db.query(TripMember)
            .filter(
                TripMember.trip_slug == safe_slug,
                TripMember.role == "owner",
            )
            .count()
        )
        if owners_count <= 1:
            raise HTTPException(
                status_code=400,
                detail="Нельзя удалить единственного владельца (owner) поездки",
            )

    db.delete(target_member)
    db.commit()
    return {"status": "removed", "trip_slug": safe_slug, "user_id": target_user_id}
