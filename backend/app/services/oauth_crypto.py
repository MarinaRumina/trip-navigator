"""Утилиты симметричного шифрования OAuth Refresh-токенов и сборки ссылок Google OAuth 2.0.

Обеспечивает:
- Безопасное обратимое шифрование `refresh_token` перед записью в столбец
  `user_accounts.google_refresh_token_enc` без тяжелых внешних бинарных зависимостей:
  используется потоковый ключ на базе `PBKDF2-HMAC-SHA256` со случайным 16-байтовым `nonce`
  и аутентификационной подписью `HMAC-SHA256` (схема `Encrypt-then-MAC`).
- Формирование URL для OAuth 2.0 Authorization Code Flow (`access_type="offline"`, `prompt="consent"`)
  со скоупами `calendar.readonly` и `gmail.readonly`, а также обмен `code` на `refresh_token`.
"""

import base64
import hashlib
import hmac
import json
import os
from typing import Any
from urllib.parse import urlencode
import httpx

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_ENDPOINT = "https://www.googleapis.com/oauth2/v3/userinfo"

GOOGLE_BOOKING_SYNC_SCOPES: tuple[str, ...] = (
    "openid",
    "email",
    "profile",
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
)


def _derive_keys(secret: str, salt: bytes) -> tuple[bytes, bytes]:
    """Выводит 32-байтовый ключ шифрования и 32-байтовый ключ MAC из секрета и соли через PBKDF2-SHA256."""
    material = hashlib.pbkdf2_hmac(
        "sha256",
        secret.encode("utf-8"),
        salt,
        iterations=100_000,
        dklen=64,
    )
    return material[:32], material[32:]


def _keystream_xor(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    """Выполняет XOR-гаммирование байтового потока криптографическим потоком блоков SHA-256(key || nonce || counter)."""
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        block = hashlib.sha256(
            enc_key + nonce + counter.to_bytes(4, "big")
        ).digest()
        chunk = data[offset : offset + 32]
        for idx, byte_val in enumerate(chunk):
            out[offset + idx] = byte_val ^ block[idx]
        offset += len(chunk)
        counter += 1
    return bytes(out)


def _get_encryption_secret() -> str:
    """Читает секрет шифрования токенов из окружения `TOKEN_ENCRYPTION_SECRET`."""
    return (
        os.getenv("TOKEN_ENCRYPTION_SECRET", "").strip()
        or "trippilot-local-dev-secret-change-in-prod"
    )


def encrypt_refresh_token(plain_token: str, secret: str | None = None) -> str:
    """Шифрует `refresh_token` со случайной 16-байтовой солью и подписью `HMAC-SHA256` (формат `v1.<b64>`).

    Args:
        plain_token (str): Открытая строка OAuth `refresh_token`.
        secret (str | None): Опциональный секретный ключ (по умолчанию из `TOKEN_ENCRYPTION_SECRET`).

    Returns:
        str: Зашифрованная URL-safe Base64 строка для столбца `google_refresh_token_enc`.
    """
    if not plain_token or not plain_token.strip():
        raise ValueError("Пустой refresh_token не может быть зашифрован")

    key_secret = secret or _get_encryption_secret()
    nonce = os.urandom(16)
    enc_key, mac_key = _derive_keys(key_secret, nonce)
    ciphertext = _keystream_xor(plain_token.strip().encode("utf-8"), enc_key, nonce)
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    packed = base64.urlsafe_b64encode(nonce + tag + ciphertext).decode("ascii")
    return f"v1.{packed}"


def decrypt_refresh_token(encrypted_token: str, secret: str | None = None) -> str:
    """Проверяет целостность `HMAC-SHA256` и расшифровывает `google_refresh_token_enc`.

    Args:
        encrypted_token (str): Строка вида `v1.<b64>`, полученная из `encrypt_refresh_token`.
        secret (str | None): Опциональный секретный ключ.

    Returns:
        str: Расшифрованный исходный `refresh_token`.

    Raises:
        ValueError: Если формат поврежден или подпись HMAC не совпадает.
    """
    if not encrypted_token or not encrypted_token.startswith("v1."):
        raise ValueError("Некорректный формат зашифрованного токена")

    raw_bytes = base64.urlsafe_b64decode(encrypted_token[3:].encode("ascii"))
    if len(raw_bytes) <= 48:
        raise ValueError("Поврежденная полезная нагрузка зашифрованного токена")

    nonce = raw_bytes[:16]
    tag = raw_bytes[16:48]
    ciphertext = raw_bytes[48:]

    key_secret = secret or _get_encryption_secret()
    enc_key, mac_key = _derive_keys(key_secret, nonce)
    expected_tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Неверная подпись токена или ключ шифрования")

    plain_bytes = _keystream_xor(ciphertext, enc_key, nonce)
    return plain_bytes.decode("utf-8")


def build_google_offline_consent_url(
    client_id: str | None = None,
    redirect_uri: str | None = None,
    state: str = "booking_sync",
    login_hint: str | None = None,
    mode: str = "sync",
) -> str:
    """Формирует URL авторизации Google OAuth 2.0 (`mode='login'` для быстрого входа или `mode='sync'` для Gmail/Calendar)."""
    resolved_client_id = (
        client_id
        or os.getenv("GOOGLE_CLIENT_ID", "").strip()
        or "dev-google-client-id"
    )
    resolved_redirect = (
        redirect_uri
        or os.getenv(
            "GOOGLE_OAUTH_REDIRECT_URI",
            "http://localhost:8000/api/auth/google/callback",
        ).strip()
    )
    is_login_only = (mode or "sync").strip().lower() == "login"
    scopes = ("openid", "email", "profile") if is_login_only else GOOGLE_BOOKING_SYNC_SCOPES
    params: dict[str, str] = {
        "client_id": resolved_client_id,
        "redirect_uri": resolved_redirect,
        "response_type": "code",
        "scope": " ".join(scopes),
        "access_type": "online" if is_login_only else "offline",
        "include_granted_scopes": "true",
        "prompt": "select_account" if is_login_only else "consent",
        "state": state,
    }
    if login_hint:
        params["login_hint"] = login_hint.strip()
    return f"{GOOGLE_AUTH_ENDPOINT}?{urlencode(params)}"


def pack_oauth_state(
    frontend_origin: str | None = None,
    trip_slug: str | None = None,
    user_id: int | None = None,
    email: str | None = None,
    mode: str = "sync",
) -> str:
    """Упаковывает параметры возврата фронтенда (`frontend_origin`, `trip_slug`, `user_id`, `email`, `mode`) в подписанный `state`."""
    payload = {
        "frontend_origin": (frontend_origin or "http://localhost:5173").strip().rstrip("/"),
        "trip_slug": (trip_slug or "").strip(),
        "user_id": user_id,
        "email": (email or "").strip().lower(),
        "mode": "login" if (mode or "").strip().lower() == "login" else "sync",
    }
    raw_b64 = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":")).encode("utf-8")
    ).decode("ascii").rstrip("=")
    secret = _get_encryption_secret().encode("utf-8")
    sig = hmac.new(secret, raw_b64.encode("ascii"), hashlib.sha256).digest()
    sig_b64 = base64.urlsafe_b64encode(sig[:16]).decode("ascii").rstrip("=")
    return f"st1.{raw_b64}.{sig_b64}"


def unpack_oauth_state(state: str | None) -> dict[str, Any]:
    """Проверяет подпись `state` и возвращает словарь параметров возврата (или безопасные значения по умолчанию)."""
    default_state: dict[str, Any] = {
        "frontend_origin": os.getenv("FRONTEND_ORIGIN", "http://localhost:5173").strip().rstrip("/"),
        "trip_slug": "",
        "user_id": None,
        "email": "",
        "mode": "sync",
    }
    raw = (state or "").strip()
    if not raw.startswith("st1."):
        return default_state
    parts = raw.split(".")
    if len(parts) != 3:
        return default_state
    raw_b64, sig_b64 = parts[1], parts[2]
    secret = _get_encryption_secret().encode("utf-8")
    expected = hmac.new(secret, raw_b64.encode("ascii"), hashlib.sha256).digest()
    expected_b64 = base64.urlsafe_b64encode(expected[:16]).decode("ascii").rstrip("=")
    if not hmac.compare_digest(sig_b64, expected_b64):
        return default_state
    padding = "=" * ((4 - len(raw_b64) % 4) % 4)
    try:
        parsed = json.loads(base64.urlsafe_b64decode(raw_b64 + padding).decode("utf-8"))
        if isinstance(parsed, dict):
            origin = str(parsed.get("frontend_origin") or default_state["frontend_origin"]).strip().rstrip("/")
            if not origin.startswith(("http://", "https://")):
                origin = default_state["frontend_origin"]
            return {
                "frontend_origin": origin,
                "trip_slug": str(parsed.get("trip_slug") or "").strip(),
                "user_id": int(parsed["user_id"]) if parsed.get("user_id") is not None else None,
                "email": str(parsed.get("email") or "").strip().lower(),
                "mode": "login" if str(parsed.get("mode") or "").strip().lower() == "login" else "sync",
            }
    except Exception:
        pass
    return default_state


async def fetch_google_userinfo(access_token: str) -> dict[str, str]:
    """Запрашивает профиль пользователя (`sub`, `email`, `name`, `picture`) по `access_token`, если `id_token` не содержит email."""
    if not access_token or not access_token.strip():
        return {}
    try:
        async with httpx.AsyncClient(timeout=8.0) as http_client:
            resp = await http_client.get(
                GOOGLE_USERINFO_ENDPOINT,
                headers={"Authorization": f"Bearer {access_token.strip()}"},
            )
            if resp.status_code >= 400:
                return {}
            data = resp.json()
            if isinstance(data, dict):
                return {
                    "sub": str(data.get("sub") or ""),
                    "email": str(data.get("email") or ""),
                    "name": str(data.get("name") or ""),
                    "picture": str(data.get("picture") or ""),
                }
    except Exception:
        pass
    return {}


async def exchange_google_auth_code(
    code: str,
    redirect_uri: str | None = None,
    client_id: str | None = None,
    client_secret: str | None = None,
) -> dict[str, Any]:
    """Обменивает одноразовый OAuth `authorization_code` на `access_token`, `refresh_token` и `id_token`.

    Args:
        code (str): Код авторизации от Google OAuth Consent Screen.
        redirect_uri (str | None): Redirect URI, совпадающий с исходным запросом.
        client_id (str | None): Google OAuth Client ID.
        client_secret (str | None): Google OAuth Client Secret.

    Returns:
        dict[str, Any]: JSON-ответ токенового эндпоинта Google (`access_token`, `refresh_token`, `scope`, `id_token`).

    Raises:
        RuntimeError: Если не настроены учетные данные OAuth или сервер Google вернул ошибку обмена.
    """
    cid = (client_id or os.getenv("GOOGLE_CLIENT_ID", "")).strip()
    csecret = (client_secret or os.getenv("GOOGLE_CLIENT_SECRET", "")).strip()
    redir = (
        redirect_uri
        or os.getenv(
            "GOOGLE_OAUTH_REDIRECT_URI",
            "http://localhost:8000/api/auth/google/callback",
        )
    ).strip()

    if not cid or not csecret:
        raise RuntimeError(
            "GOOGLE_CLIENT_ID и GOOGLE_CLIENT_SECRET должны быть заданы для обмена OAuth code"
        )

    form_data = {
        "code": code.strip(),
        "client_id": cid,
        "client_secret": csecret,
        "redirect_uri": redir,
        "grant_type": "authorization_code",
    }
    async with httpx.AsyncClient(timeout=10.0) as http_client:
        resp = await http_client.post(GOOGLE_TOKEN_ENDPOINT, data=form_data)
        if resp.status_code >= 400:
            raise RuntimeError(
                f"Ошибка обмена Google OAuth code (HTTP {resp.status_code}): {resp.text[:250]}"
            )
        data = resp.json()
        if not isinstance(data, dict):
            raise RuntimeError("Некорректный формат ответа Google OAuth Token API")
        return data
