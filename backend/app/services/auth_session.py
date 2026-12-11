"""Модуль долгоживущих подписанных сессий (30 дней в `httpOnly` cookie) и очистки фейковых legacy-аккаунтов v1."""

import base64
import hashlib
import hmac
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Optional
from fastapi import Request, Response
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_data_root
from app.models import TripMember, UserAccount

SESSION_COOKIE_NAME = "trippilot_session"
SESSION_MAX_AGE_SECONDS = 30 * 24 * 60 * 60  # 30 дней


def _get_session_secret() -> bytes:
    """Возвращает байтовый ключ подписи сессионного токена из `TOKEN_ENCRYPTION_SECRET`."""
    raw = (
        os.getenv("TOKEN_ENCRYPTION_SECRET", "").strip()
        or "trippilot-local-dev-secret-change-in-prod"
    )
    return raw.encode("utf-8")


def create_signed_session_token(
    user_id: int,
    email: str,
    max_age_sec: int = SESSION_MAX_AGE_SECONDS,
) -> str:
    """Создает подписанный HMAC-SHA256 сессионный токен сроком действия 30 дней (`sess1.<payload_b64>.<sig_b64>`)."""
    now = int(time.time())
    payload = {
        "uid": int(user_id),
        "email": (email or "").strip().lower(),
        "iat": now,
        "exp": now + int(max_age_sec),
    }
    payload_b64 = (
        base64.urlsafe_b64encode(
            json.dumps(payload, separators=(",", ":")).encode("utf-8")
        )
        .decode("ascii")
        .rstrip("=")
    )
    sig = hmac.new(
        _get_session_secret(), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    sig_b64 = base64.urlsafe_b64encode(sig[:20]).decode("ascii").rstrip("=")
    return f"sess1.{payload_b64}.{sig_b64}"


def verify_signed_session_token(token: Optional[str]) -> Optional[dict[str, Any]]:
    """Проверяет подпись и срок годности `exp` сессионного токена; возвращает `{"uid": ..., "email": ...}` или `None`."""
    raw = (token or "").strip()
    if not raw.startswith("sess1."):
        return None
    parts = raw.split(".")
    if len(parts) != 3:
        return None
    payload_b64, sig_b64 = parts[1], parts[2]
    expected = hmac.new(
        _get_session_secret(), payload_b64.encode("ascii"), hashlib.sha256
    ).digest()
    expected_b64 = base64.urlsafe_b64encode(expected[:20]).decode("ascii").rstrip("=")
    if not hmac.compare_digest(sig_b64, expected_b64):
        return None
    padding = "=" * ((4 - len(payload_b64) % 4) % 4)
    try:
        data = json.loads(
            base64.urlsafe_b64decode(payload_b64 + padding).decode("utf-8")
        )
        if not isinstance(data, dict):
            return None
        if int(data.get("exp") or 0) < int(time.time()):
            return None
        return {
            "uid": int(data["uid"]),
            "email": str(data.get("email") or "").strip().lower(),
        }
    except Exception:
        return None


def is_https_request(request: Optional[Request] = None) -> bool:
    """Определяет, поступил ли HTTP-запрос по защищенному протоколу HTTPS (напрямую или за Nginx/Cloudflare).

    Учитывает как `request.url.scheme == "https"` (выставляемый `uvicorn --proxy-headers`),
    так и заголовки обратного прокси `X-Forwarded-Proto` и `CF-Visitor`.

    Args:
        request (Optional[Request]): Входящий запрос FastAPI.

    Returns:
        bool: `True`, если соединение внешне защищено TLS/HTTPS.
    """
    if request is None:
        return False
    if (request.url.scheme or "").lower() == "https":
        return True
    forwarded_proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if forwarded_proto == "https":
        return True
    cf_visitor = (request.headers.get("cf-visitor") or "").lower()
    if '"scheme":"https"' in cf_visitor.replace(" ", ""):
        return True
    return False


def resolve_public_origin(request: Optional[Request] = None) -> Optional[str]:
    """Вычисляет внешний публичный Origin (`scheme://host`) запроса с учетом заголовков Nginx/Cloudflare.

    Args:
        request (Optional[Request]): Входящий запрос FastAPI.

    Returns:
        Optional[str]: Публичный Origin (например, `https://trip.hevratit.co.il`) или `None`, если `request` не передан.
    """
    if request is None:
        return None
    scheme = "https" if is_https_request(request) else (request.url.scheme or "http")
    forwarded_host = (request.headers.get("x-forwarded-host") or "").split(",")[0].strip()
    host = forwarded_host or (request.headers.get("host") or "").strip() or (request.url.netloc or "").strip()
    if not host:
        return None
    return f"{scheme}://{host}"


def set_session_cookie(
    response: Response,
    user: UserAccount,
    request: Optional[Request] = None,
) -> str:
    """Устанавливает `httpOnly` cookie `trippilot_session` на 30 дней (с флагом `Secure` при HTTPS)."""
    token = create_signed_session_token(user.id, user.email)
    secure_flag = is_https_request(request)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        secure=secure_flag,
        samesite="lax",
        path="/",
    )
    return token


def clear_session_cookie(
    response: Response,
    request: Optional[Request] = None,
) -> None:
    """Удаляет сессионную `httpOnly` cookie при выходе из аккаунта."""
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        secure=is_https_request(request),
        httponly=True,
        samesite="lax",
    )


def is_legacy_fake_account(user: UserAccount) -> bool:
    """Определяет, является ли запись технической legacy-заглушкой от миграции v1 или старого dev-входа."""
    email = (user.email or "").strip().lower()
    sub = (user.google_sub or "").strip()
    if sub.startswith("pending:"):
        return False
    if getattr(user, "google_refresh_token_enc", None):
        return False
    if email.endswith("@trippilot.local") or email.endswith(".local"):
        return True
    if email.endswith(".trippilot@gmail.com"):
        return True
    if not sub:
        return True
    return False


def _pick_target_real_owner(
    fake_user: UserAccount,
    real_users: list[UserAccount],
) -> Optional[UserAccount]:
    """Выбирает целевой реальный аккаунт владельца для переноса прав и расходов с фейковой записи."""
    if not real_users:
        return None
    if len(real_users) == 1:
        return real_users[0]

    fake_name_low = (fake_user.name or "").strip().lower()
    # Совпадение по имени или корню имени (например, «Марина» <-> «Marina Rumyantsev»)
    name_tokens = [tok for tok in fake_name_low.split() if len(tok) >= 3]
    if "марина" in fake_name_low:
        name_tokens.append("marina")
    if "дима" in fake_name_low or "дмитрий" in fake_name_low:
        name_tokens.extend(["dima", "dmitry"])

    for ru in real_users:
        target_blob = f"{ru.name or ''} {ru.email or ''}".lower()
        if any(tok in target_blob for tok in name_tokens):
            return ru

    with_sync = [ru for ru in real_users if getattr(ru, "google_refresh_token_enc", None)]
    if with_sync:
        return with_sync[0]
    return real_users[0]


def _migrate_trip_db_user_references(
    trip_db_path: Path,
    old_uid: int,
    new_uid: int,
) -> None:
    """Идемпотентно переносит ссылки `paid_by_user_id`, `split_members_json`, `user_id` и `created_by_user_id` в `trip.db`."""
    if not trip_db_path.exists() or old_uid == new_uid:
        return
    conn = sqlite3.connect(str(trip_db_path))
    try:
        cur = conn.cursor()
        tables = {
            str(r[0])
            for r in cur.execute(
                "SELECT name FROM sqlite_master WHERE type='table';"
            ).fetchall()
        }
        if "trip_settings" in tables:
            cur.execute(
                "UPDATE trip_settings SET created_by_user_id = ? WHERE created_by_user_id = ?;",
                (new_uid, old_uid),
            )
        if "expenses" in tables:
            cur.execute(
                "UPDATE expenses SET paid_by_user_id = ? WHERE paid_by_user_id = ?;",
                (new_uid, old_uid),
            )
            rows = cur.execute(
                "SELECT id, split_members_json FROM expenses WHERE split_members_json IS NOT NULL;"
            ).fetchall()
            for exp_id, split_raw in rows:
                try:
                    arr = json.loads(split_raw or "[]")
                    if isinstance(arr, list) and old_uid in arr:
                        replaced = sorted(
                            {new_uid if int(x) == old_uid else int(x) for x in arr}
                        )
                        cur.execute(
                            "UPDATE expenses SET split_members_json = ? WHERE id = ?;",
                            (json.dumps(replaced), exp_id),
                        )
                except Exception:
                    continue
        if "device_locations" in tables:
            cur.execute(
                "UPDATE device_locations SET user_id = ? WHERE user_id = ?;",
                (new_uid, old_uid),
            )
        if "gps_pings" in tables:
            cur.execute(
                "UPDATE gps_pings SET user_id = ? WHERE user_id = ?;",
                (new_uid, old_uid),
            )
        conn.commit()
    finally:
        conn.close()


def cleanup_and_merge_legacy_fake_accounts(
    db: Session,
    data_root: Optional[Path] = None,
) -> dict[str, Any]:
    """Находит фейковые legacy-заглушки в `users.db`, переносит их роль `owner`, расходы и поездки на реальный аккаунт и удаляет дубли.

    Безопасность: если в `users.db` пока нет ни одного реального авторизованного пользователя,
    ничего не удаляет до момента первого реального входа владельца через Google OAuth.
    """
    all_users = db.query(UserAccount).order_by(UserAccount.id.asc()).all()
    real_users = [
        u
        for u in all_users
        if not is_legacy_fake_account(u) and not (u.google_sub or "").startswith("pending:")
    ]
    fake_users = [u for u in all_users if is_legacy_fake_account(u)]

    if not real_users or not fake_users:
        return {"merged_count": 0, "removed_emails": []}

    root_dir = data_root or get_data_root()
    removed_emails: list[str] = []

    for fake in fake_users:
        target = _pick_target_real_owner(fake, real_users)
        if not target or target.id == fake.id:
            continue

        fake_memberships = (
            db.query(TripMember).filter(TripMember.user_id == fake.id).all()
        )
        for fm in fake_memberships:
            target_member = (
                db.query(TripMember)
                .filter(
                    TripMember.trip_slug == fm.trip_slug,
                    TripMember.user_id == target.id,
                )
                .first()
            )
            if target_member:
                if fm.role == "owner":
                    target_member.role = "owner"
                if fm.display_name_alias and not target_member.display_name_alias:
                    target_member.display_name_alias = fm.display_name_alias
            else:
                db.add(
                    TripMember(
                        trip_slug=fm.trip_slug,
                        user_id=target.id,
                        role=fm.role,
                        display_name_alias=fm.display_name_alias,
                        invite_token=fm.invite_token,
                    )
                )
            db.delete(fm)
        db.flush()

        if fake.active_trip_slug and not target.active_trip_slug:
            target.active_trip_slug = fake.active_trip_slug

        # Переносим внешние ссылки user_id во всех базах поездок trip.db на диске
        if root_dir.exists():
            for folder in root_dir.iterdir():
                if folder.is_dir() and (folder / "trip.db").exists():
                    _migrate_trip_db_user_references(
                        folder / "trip.db", old_uid=fake.id, new_uid=target.id
                    )

        removed_emails.append(fake.email)
        db.delete(fake)

    db.commit()
    return {"merged_count": len(removed_emails), "removed_emails": removed_emails}
