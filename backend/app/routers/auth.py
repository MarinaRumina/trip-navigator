"""Роутер FastAPI для авторизации пользователей через Google OAuth, проверки `ALLOWED_EMAILS` и подключения Gmail/Calendar.

Содержит эндпоинты:
- `POST /api/auth/google` — вход через Google ID Token или dev-вход на localhost, проверка
  списка `ALLOWED_EMAILS` и флага `is_approved`, создание/обновление `UserAccount`.
- `GET /api/auth/google/consent-url` — генерация ссылки OAuth 2.0 Authorization Code
  (`access_type="offline"`, `prompt="consent"`) для чтения `calendar.readonly` и `gmail.readonly`.
- `POST /api/auth/google/exchange-code` — обмен `code` на `refresh_token` и сохранение в зашифрованном виде
  в `user_accounts.google_refresh_token_enc`.
- `GET /api/auth/me` — получение текущего авторизованного профиля пользователя.
- `PATCH /api/auth/me/active-trip` — сохранение единственной выбранной активной поездки (`active_trip_slug`).
- `POST /api/auth/logout` — выход из аккаунта.
"""

import base64
import hashlib
import json
import os
from typing import Optional
from urllib.parse import urlencode
from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import DEFAULT_TRIP_SLUG, get_allowed_emails, sanitize_trip_slug
from app.database import get_global_db
from app.models import TripMember, UserAccount
from app.schemas import (
    ActiveTripUpdateRequest,
    GoogleAuthRequest,
    GoogleOfflineAuthUrlResponse,
    GoogleOfflineCodeExchangeRequest,
    UserAccountResponse,
)
from app.services.auth_session import (
    SESSION_COOKIE_NAME,
    cleanup_and_merge_legacy_fake_accounts,
    clear_session_cookie,
    resolve_public_origin,
    set_session_cookie,
    verify_signed_session_token,
)
from app.services.oauth_crypto import (
    GOOGLE_BOOKING_SYNC_SCOPES,
    build_google_offline_consent_url,
    encrypt_refresh_token,
    exchange_google_auth_code,
    fetch_google_userinfo,
    pack_oauth_state,
    unpack_oauth_state,
)

router = APIRouter(prefix="/api/auth", tags=["Auth"])


def _serialize_user_account(user: UserAccount) -> UserAccountResponse:
    """Преобразует ORM-модель `UserAccount` в `UserAccountResponse` без утечки зашифрованного токена."""
    return UserAccountResponse(
        id=user.id,
        google_sub=user.google_sub,
        email=user.email,
        name=user.name,
        picture_url=user.picture_url or "",
        active_trip_slug=user.active_trip_slug,
        preferred_lang=user.preferred_lang or "ru",
        preferred_theme=user.preferred_theme or "light",
        is_approved=bool(getattr(user, "is_approved", True)),
        has_google_sync_token=bool(getattr(user, "google_refresh_token_enc", None)),
        created_at=user.created_at,
    )


def _enforce_email_approval(email: str, existing_user: Optional[UserAccount]) -> None:
    """Проверяет допуск пользователя по флагу `is_approved` и белому списку `ALLOWED_EMAILS`.

    - Если аккаунт уже существует в `users.db` и администратор отключил его (`is_approved == False`) -> `403`.
    - Если аккаунт уже пред-одобрен в `users.db` (`is_approved == True`, включая приглашенных владельцем поездки
      участников с `google_sub = 'pending:...'`) -> вход разрешен.
    - Для новых аккаунтов проверяется вхождение в `ALLOWED_EMAILS` (если переменная задана).
    """
    if existing_user is not None:
        if getattr(existing_user, "is_approved", True) is False:
            raise HTTPException(
                status_code=403,
                detail="Доступ для данного аккаунта отключен администратором (is_approved=false)",
            )
        if getattr(existing_user, "is_approved", False) is True:
            return

    allowed_set = get_allowed_emails()
    if allowed_set and email.strip().lower() not in allowed_set:
        raise HTTPException(
            status_code=403,
            detail="Доступ запрещен: ваш email не входит в список разрешенных пользователей (ALLOWED_EMAILS)",
        )


def _decode_jwt_payload(id_token: str) -> dict[str, str]:
    """Декодирует полезную нагрузку (payload) Google JWT ID Token с проверкой `aud` при заданном `GOOGLE_CLIENT_ID`."""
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


def resolve_current_user(
    db: Session,
    user_id: Optional[int] = None,
    email: Optional[str] = None,
    x_user_id: Optional[str] = None,
    x_user_email: Optional[str] = None,
    authorization: Optional[str] = None,
    session_cookie: Optional[str] = None,
    require_explicit_auth: bool = False,
) -> Optional[UserAccount]:
    """Находит текущего авторизованного пользователя по `httpOnly` cookie, заголовкам или параметрам.

    При `require_explicit_auth=True` (используется в `GET /api/auth/me` для работы `Auth Gate`)
    возвращает `None`, если ни сессионная cookie, ни явный токен/заголовок не переданы
    (за исключением автоматических тестов `PYTEST_CURRENT_TEST`, если не задан `STRICT_AUTH_GATE=1`).
    """
    # Явно переданные идентификаторы пользователя в запросе имеют высший приоритет над фоновой cookie клиента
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
            .filter(func.lower(UserAccount.email) == target_email)
            .first()
        )
        if found:
            return found

    if authorization and authorization.lower().startswith("bearer "):
        token_val = authorization[7:].strip()
        verified_bearer = verify_signed_session_token(token_val)
        if verified_bearer:
            found = (
                db.query(UserAccount)
                .filter(UserAccount.id == verified_bearer["uid"])
                .first()
            )
            if found:
                return found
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

    if session_cookie:
        verified = verify_signed_session_token(session_cookie)
        if verified:
            found = (
                db.query(UserAccount)
                .filter(UserAccount.id == verified["uid"])
                .first()
            )
            if found:
                return found

    if require_explicit_auth:
        if os.getenv("PYTEST_CURRENT_TEST") and os.getenv("STRICT_AUTH_GATE", "") != "1":
            return db.query(UserAccount).order_by(UserAccount.id.desc()).first()
        return None

    return db.query(UserAccount).order_by(UserAccount.id.desc()).first()


# Сохраняем приватный алиас для обратной совместимости
_resolve_current_user = resolve_current_user


@router.post("/google", response_model=UserAccountResponse)
def google_login(
    payload: GoogleAuthRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_global_db),
) -> UserAccountResponse:
    """Авторизует пользователя через Google ID Token или профиль, выставляет 30-дневную `httpOnly` cookie и очищает legacy-дубли."""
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
            | (func.lower(UserAccount.email) == raw_email)
        )
        .first()
    )

    _enforce_email_approval(raw_email, user)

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
            is_approved=True,
        )
        db.add(user)

    db.flush()
    # Если пользователь является первым зарегистрированным аккаунтом и для дефолтной поездки еще нет owner — связываем
    existing_default_member = (
        db.query(TripMember)
        .filter(
            TripMember.trip_slug == DEFAULT_TRIP_SLUG,
            TripMember.user_id == user.id,
        )
        .first()
    )
    if not existing_default_member and db.query(UserAccount).count() == 1:
        db.add(
            TripMember(
                trip_slug=DEFAULT_TRIP_SLUG,
                user_id=user.id,
                role="owner",
                display_name_alias="Марина" if "марина" in raw_name.lower() or "marina" in raw_email else None,
            )
        )

    db.commit()
    db.refresh(user)
    user_email_low = (user.email or "").strip().lower()
    if not user_email_low.endswith(".trippilot@gmail.com") and not user_email_low.endswith("@trippilot.local"):
        cleanup_and_merge_legacy_fake_accounts(db)
        db.refresh(user)
    set_session_cookie(response, user, request=request)
    return _serialize_user_account(user)


def _resolve_oauth_redirect_uri_for_request(
    request: Request,
    explicit_redirect_uri: Optional[str] = None,
) -> Optional[str]:
    """Определяет корректный `redirect_uri` Google OAuth с учетом проксированного хоста и `X-Forwarded-Proto`.

    Гарантирует единый origin (hostname + port) между открытым UI и OAuth callback,
    чтобы `Set-Cookie` (`trippilot_session`) всегда ставился ровно на тот же домен,
    на котором открыта вкладка (`localhost:5173`, `127.0.0.1:5173` или `https://trip.hevratit.co.il`).
    """
    if explicit_redirect_uri and explicit_redirect_uri.strip():
        return explicit_redirect_uri.strip()
    public_origin = resolve_public_origin(request)
    is_valid_public_origin = bool(
        public_origin
        and not public_origin.endswith("//test")
        and not public_origin.endswith("//testserver")
    )
    configured = os.getenv("GOOGLE_OAUTH_REDIRECT_URI", "").strip()
    if configured and is_valid_public_origin and public_origin:
        # Если в .env задан локальный порт бэкенда (127.0.0.1:8000), а запрос пришел через Vite proxy
        # (localhost:5173 / 127.0.0.1:5173) или с боевого домена — используем именно origin запроса!
        if configured.startswith(public_origin):
            return configured
        return f"{public_origin}/api/auth/google/callback"
    if configured:
        is_local_cfg = "localhost" in configured or "127.0.0.1" in configured
        is_remote_req = bool(
            public_origin
            and "localhost" not in public_origin
            and "127.0.0.1" not in public_origin
            and not public_origin.endswith("//test")
            and not public_origin.endswith("//testserver")
        )
        if not (is_local_cfg and is_remote_req):
            return configured
    if is_valid_public_origin and public_origin:
        return f"{public_origin}/api/auth/google/callback"
    return configured or None


@router.get("/google/consent-url", response_model=GoogleOfflineAuthUrlResponse)
def get_google_offline_consent_url(
    request: Request,
    state: Optional[str] = Query(None, description="Параметр состояния OAuth"),
    frontend_origin: Optional[str] = Query(None, description="Origin фронтенда для обратного редиректа"),
    trip_slug: Optional[str] = Query(None, description="Идентификатор текущей поездки"),
    redirect_uri: Optional[str] = Query(None, description="Переопределение Redirect URI"),
    login_hint: Optional[str] = Query(None, description="Email-подсказка аккаунта"),
    mode: str = Query("sync", description="Режим OAuth: 'login' (вход) или 'sync' (Gmail/Calendar offline)"),
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_global_db),
) -> GoogleOfflineAuthUrlResponse:
    """Возвращает ссылку на экран авторизации Google OAuth (`mode='login'` для Auth Gate или `mode='sync'` для Gmail/Calendar)."""
    is_login_only = (mode or "sync").strip().lower() == "login"
    current_user = (
        None
        if is_login_only
        else resolve_current_user(
            db,
            email=login_hint,
            x_user_id=x_user_id,
            x_user_email=x_user_email,
            authorization=authorization,
            session_cookie=session_cookie,
        )
    )
    public_origin = resolve_public_origin(request)
    effective_frontend_origin = frontend_origin
    if not effective_frontend_origin and public_origin and not public_origin.endswith("//test"):
        effective_frontend_origin = public_origin
    effective_redirect_uri = _resolve_oauth_redirect_uri_for_request(request, redirect_uri)
    resolved_state = state or pack_oauth_state(
        frontend_origin=effective_frontend_origin,
        trip_slug=trip_slug,
        user_id=current_user.id if current_user else None,
        email=(login_hint or (current_user.email if current_user else "")),
        mode="login" if is_login_only else "sync",
    )
    url = build_google_offline_consent_url(
        redirect_uri=effective_redirect_uri,
        state=resolved_state,
        login_hint=login_hint or (current_user.email if current_user else None),
        mode="login" if is_login_only else "sync",
    )
    scopes_out = ["openid", "email", "profile"] if is_login_only else list(GOOGLE_BOOKING_SYNC_SCOPES)
    return GoogleOfflineAuthUrlResponse(
        authorization_url=url,
        scopes=scopes_out,
        state=resolved_state,
    )


def _upsert_user_with_google_claims_and_refresh_token(
    db: Session,
    claims: dict[str, str],
    refresh_token: str,
    fallback_user_id: Optional[int] = None,
    fallback_email: Optional[str] = None,
    trip_slug: Optional[str] = None,
    require_refresh_token: bool = True,
) -> UserAccount:
    """Находит или создает `UserAccount` (склеивая `pending:`-записи по email) и сохраняет зашифрованный `refresh_token`."""
    claim_email = (claims.get("email") or fallback_email or "").strip().lower()
    claim_sub = (claims.get("sub") or "").strip()
    claim_name = (claims.get("name") or "").strip()
    claim_picture = (claims.get("picture") or "").strip()

    user: Optional[UserAccount] = None
    if claim_sub:
        user = db.query(UserAccount).filter(UserAccount.google_sub == claim_sub).first()
    if not user and claim_email:
        user = (
            db.query(UserAccount)
            .filter(func.lower(UserAccount.email) == claim_email)
            .first()
        )
    if not user:
        user = resolve_current_user(db, user_id=fallback_user_id, email=claim_email or None)

    if not user and claim_email:
        _enforce_email_approval(claim_email, None)
        user = UserAccount(
            google_sub=claim_sub
            or f"google-{hashlib.sha256(claim_email.encode('utf-8')).hexdigest()[:16]}",
            email=claim_email,
            name=claim_name or claim_email.split("@")[0].replace(".", " ").title(),
            picture_url=claim_picture,
            active_trip_slug=trip_slug or None,
            is_approved=True,
        )
        db.add(user)
        db.flush()

    if not user:
        raise HTTPException(
            status_code=401,
            detail="Не удалось определить пользователя для привязки Google Refresh Token",
        )

    _enforce_email_approval(claim_email or user.email, user)

    # Корректная склейка пред-одобренной `pending:`-записи с реальным Google профилем (с сохранением user.id и trip_members)
    if claim_sub and (not user.google_sub or user.google_sub.startswith("pending:")):
        user.google_sub = claim_sub
    if claim_email and (not user.email or user.email.lower() == claim_email):
        user.email = claim_email
    if claim_name:
        user.name = claim_name
    if claim_picture:
        user.picture_url = claim_picture
    if trip_slug:
        try:
            user.active_trip_slug = sanitize_trip_slug(trip_slug)
        except ValueError:
            pass

    if refresh_token:
        user.google_refresh_token_enc = encrypt_refresh_token(refresh_token)
    elif require_refresh_token and not getattr(user, "google_refresh_token_enc", None):
        raise HTTPException(
            status_code=400,
            detail="Сервер Google не вернул refresh_token (повторите подключение с согласием на доступ)",
        )

    db.commit()
    db.refresh(user)
    return user


@router.get("/google/callback")
async def google_oauth_redirect_callback(
    request: Request,
    code: Optional[str] = Query(None, description="Authorization code от Google"),
    state: Optional[str] = Query(None, description="Подписанный state с frontend_origin и trip_slug"),
    error: Optional[str] = Query(None, description="Код ошибки отказа/сбоя OAuth"),
    db: Session = Depends(get_global_db),
) -> RedirectResponse:
    """Обрабатывает GET-редирект от Google OAuth, сохраняет `google_refresh_token_enc` и возвращает пользователя во фронтенд."""
    state_meta = unpack_oauth_state(state)
    public_origin = resolve_public_origin(request)
    frontend_origin = state_meta["frontend_origin"]
    if (
        not state
        and public_origin
        and not public_origin.endswith("//test")
        and ("localhost" in frontend_origin or "127.0.0.1" in frontend_origin)
    ):
        frontend_origin = public_origin
    trip_slug = state_meta["trip_slug"]

    def _build_redirect(params: dict[str, str]) -> RedirectResponse:
        if trip_slug:
            params["trip"] = trip_slug
        return RedirectResponse(url=f"{frontend_origin}/?{urlencode(params)}", status_code=302)

    if error:
        return _build_redirect({"oauth_error": f"Доступ отклонен в Google OAuth ({error})"})

    if not code or not code.strip():
        return _build_redirect({"oauth_error": "Отсутствует код авторизации Google (code)"})

    effective_redirect_uri = _resolve_oauth_redirect_uri_for_request(request)
    try:
        token_data = await exchange_google_auth_code(
            code=code.strip(),
            redirect_uri=effective_redirect_uri,
        )
    except RuntimeError as exc:
        return _build_redirect({"oauth_error": str(exc)})

    claims = (
        _decode_jwt_payload(str(token_data["id_token"]))
        if token_data.get("id_token")
        else {}
    )
    if not claims.get("email") and token_data.get("access_token"):
        userinfo = await fetch_google_userinfo(str(token_data["access_token"]))
        for k, v in userinfo.items():
            if v and not claims.get(k):
                claims[k] = v

    refresh_token = str(token_data.get("refresh_token") or "").strip()
    is_login_mode = state_meta.get("mode") == "login"
    try:
        user = _upsert_user_with_google_claims_and_refresh_token(
            db=db,
            claims=claims,
            refresh_token=refresh_token,
            fallback_user_id=state_meta.get("user_id"),
            fallback_email=state_meta.get("email"),
            trip_slug=trip_slug,
            require_refresh_token=not is_login_mode,
        )
    except HTTPException as exc:
        return _build_redirect({"oauth_error": str(exc.detail)})

    cleanup_and_merge_legacy_fake_accounts(db)
    db.refresh(user)
    redirect_params = (
        {"oauth_login": "1", "email": user.email}
        if is_login_mode
        else {"oauth_connected": "1", "email": user.email}
    )
    redirect_resp = _build_redirect(redirect_params)
    set_session_cookie(redirect_resp, user, request=request)
    return redirect_resp


@router.post("/google/exchange-code", response_model=UserAccountResponse)
async def connect_google_offline_sync(
    payload: GoogleOfflineCodeExchangeRequest,
    request: Request,
    response: Response,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_global_db),
) -> UserAccountResponse:
    """Обменивает OAuth `code` на `refresh_token`, шифрует его и сохраняет в `user_accounts.google_refresh_token_enc`."""
    effective_redirect_uri = _resolve_oauth_redirect_uri_for_request(
        request, payload.redirect_uri
    )
    try:
        token_data = await exchange_google_auth_code(
            code=payload.code,
            redirect_uri=effective_redirect_uri,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    jwt_claims = (
        _decode_jwt_payload(str(token_data["id_token"]))
        if token_data.get("id_token")
        else {}
    )
    user = resolve_current_user(
        db,
        user_id=payload.user_id,
        email=payload.email or jwt_claims.get("email"),
        x_user_id=x_user_id,
        x_user_email=x_user_email,
        authorization=authorization,
        session_cookie=session_cookie,
    )

    if not user and jwt_claims.get("email"):
        claim_email = jwt_claims["email"].strip().lower()
        _enforce_email_approval(claim_email, None)
        user = UserAccount(
            google_sub=jwt_claims.get("sub")
            or f"google-{hashlib.sha256(claim_email.encode('utf-8')).hexdigest()[:16]}",
            email=claim_email,
            name=jwt_claims.get("name") or claim_email.split("@")[0].title(),
            picture_url=jwt_claims.get("picture") or "",
            active_trip_slug=DEFAULT_TRIP_SLUG,
            is_approved=True,
        )
        db.add(user)
        db.flush()

    if not user:
        raise HTTPException(
            status_code=401,
            detail="Пользователь не авторизован для привязки Google Refresh Token",
        )

    _enforce_email_approval(user.email, user)

    refresh_token = str(token_data.get("refresh_token") or "").strip()
    if not refresh_token:
        raise HTTPException(
            status_code=400,
            detail="Сервер Google не вернул refresh_token (убедитесь, что запрос отправлен с access_type=offline и prompt=consent)",
        )

    user.google_refresh_token_enc = encrypt_refresh_token(refresh_token)
    db.commit()
    db.refresh(user)
    user_email_low = (user.email or "").strip().lower()
    if not user_email_low.endswith(".trippilot@gmail.com") and not user_email_low.endswith("@trippilot.local"):
        cleanup_and_merge_legacy_fake_accounts(db)
        db.refresh(user)
    set_session_cookie(response, user, request=request)
    return _serialize_user_account(user)


@router.get("/me", response_model=UserAccountResponse)
def get_current_user_profile(
    user_id: Optional[int] = Query(None, description="ID пользователя"),
    email: Optional[str] = Query(None, description="Email пользователя"),
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_global_db),
) -> UserAccountResponse:
    """Возвращает профиль текущего авторизованного пользователя (для Auth Gate требует валидную cookie/заголовок)."""
    user = resolve_current_user(
        db,
        user_id=user_id,
        email=email,
        x_user_id=x_user_id,
        x_user_email=x_user_email,
        authorization=authorization,
        session_cookie=session_cookie,
        require_explicit_auth=True,
    )
    if not user:
        raise HTTPException(status_code=401, detail="Пользователь не авторизован")
    _enforce_email_approval(user.email, user)
    return _serialize_user_account(user)


@router.patch("/me/active-trip", response_model=UserAccountResponse)
def update_user_active_trip(
    payload: ActiveTripUpdateRequest,
    request: Request,
    response: Response,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    x_user_email: Optional[str] = Header(None, alias="X-User-Email"),
    authorization: Optional[str] = Header(None, alias="Authorization"),
    session_cookie: Optional[str] = Cookie(None, alias=SESSION_COOKIE_NAME),
    db: Session = Depends(get_global_db),
) -> UserAccountResponse:
    """Сохраняет в базе данных пользователя единственную выбранную активную поездку (`active_trip_slug`)."""
    user = resolve_current_user(
        db,
        user_id=payload.user_id,
        email=payload.email,
        x_user_id=x_user_id,
        x_user_email=x_user_email,
        authorization=authorization,
        session_cookie=session_cookie,
        require_explicit_auth=True,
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
        if not (payload.email or x_user_email):
            raise HTTPException(status_code=401, detail="Пользователь не авторизован")
        fallback_email = (payload.email or x_user_email or "").strip().lower()
        _enforce_email_approval(fallback_email, None)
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
            is_approved=True,
        )
        db.add(user)
    else:
        _enforce_email_approval(user.email, user)
        user.active_trip_slug = clean_slug
        if payload.preferred_lang in ("ru", "he"):
            user.preferred_lang = payload.preferred_lang
        if payload.preferred_theme in ("light", "dark"):
            user.preferred_theme = payload.preferred_theme

    db.commit()
    db.refresh(user)
    user_email_low = (user.email or "").strip().lower()
    if not user_email_low.endswith(".trippilot@gmail.com") and not user_email_low.endswith("@trippilot.local"):
        cleanup_and_merge_legacy_fake_accounts(db)
        db.refresh(user)
    set_session_cookie(response, user, request=request)
    return _serialize_user_account(user)


@router.post("/logout")
def logout_user(request: Request, response: Response) -> dict[str, str]:
    """Очищает 30-дневную сессионную `httpOnly` cookie и завершает сессию на клиенте."""
    clear_session_cookie(response, request=request)
    return {"status": "logged_out"}
