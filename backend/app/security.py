from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerifyMismatchError

PASSWORD_HASHER = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=2,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)
SESSION_TTL = timedelta(hours=8)
RESET_TTL = timedelta(minutes=30)
DUMMY_PASSWORD_HASH = PASSWORD_HASHER.hash(secrets.token_urlsafe(32))


class AuthenticationProvider(Protocol):
    def authenticate(
        self,
        identity: str,
        credential: str,
        account: dict[str, Any] | None,
    ) -> bool: ...


class LocalAccountProvider:
    """Local-password implementation behind the replaceable auth-provider contract."""

    def authenticate(
        self,
        identity: str,
        credential: str,
        account: dict[str, Any] | None,
    ) -> bool:
        del identity
        password_hash = account["password_hash"] if account else DUMMY_PASSWORD_HASH
        return verify_password(password_hash, credential)


def normalize_email(email: str) -> str:
    return email.strip().casefold()


def user_key(email: str) -> str:
    return hashlib.sha256(normalize_email(email).encode()).hexdigest()


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def hash_password(password: str) -> str:
    if not 12 <= len(password) <= 128:
        raise ValueError("Password must contain between 12 and 128 characters")
    return PASSWORD_HASHER.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return PASSWORD_HASHER.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def utc_now() -> datetime:
    return datetime.now(UTC)


def isoformat(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def parse_datetime(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def new_user(
    email: str,
    display_name: str,
    password: str,
    role: str,
    cluster_permissions: list[str] | None = None,
) -> dict[str, Any]:
    normalized = normalize_email(email)
    if "@" not in normalized or len(normalized) > 254:
        raise ValueError("A valid email address is required")
    if not display_name.strip() or len(display_name) > 120:
        raise ValueError("Display name must contain 1 to 120 characters")
    return {
        "id": user_key(normalized),
        "email": normalized,
        "display_name": display_name.strip(),
        "password_hash": hash_password(password),
        "role": role,
        "cluster_permissions": sorted(set(cluster_permissions or [])),
        "enabled": True,
        "failed_attempts": 0,
        "locked_until": None,
        "created_at": isoformat(utc_now()),
        "force_password_reset": False,
    }


def create_session(user_id: str) -> tuple[str, str, dict[str, Any]]:
    token = secrets.token_urlsafe(32)
    csrf_token = secrets.token_urlsafe(32)
    now = utc_now()
    session = {
        "user_id": user_id,
        "csrf_hash": digest(csrf_token),
        "created_at": isoformat(now),
        "expires_at": isoformat(now + SESSION_TTL),
    }
    return token, csrf_token, session


def new_reset_token(user_id: str) -> tuple[str, dict[str, Any]]:
    token = secrets.token_urlsafe(32)
    return token, {
        "user_id": user_id,
        "expires_at": isoformat(utc_now() + RESET_TTL),
        "created_at": isoformat(utc_now()),
    }


def check_csrf(cookie_value: str | None, header_value: str | None) -> bool:
    return bool(cookie_value and header_value and hmac.compare_digest(cookie_value, header_value))
