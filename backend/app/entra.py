from __future__ import annotations

import hmac
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

import jwt

from app.security import digest

ENTRA_KEY = "entra:configuration"
ENTRA_HOST = "https://login.microsoftonline.com"
ENTRA_ROLES = {
    "PlatformAdmin": "Platform Admin",
    "OperationsAdmin": "Operations Admin",
    "Operator": "Operator",
    "Viewer": "Viewer",
}


def https_origin(value: str) -> str:
    parts = urlsplit(value)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
        or parts.port == 0
        or parts.path not in ("", "/")
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Entra requires a configured HTTPS dashboard origin")
    return f"https://{parts.netloc}"


def configured_https_origin(value: str | None) -> str | None:
    try:
        return https_origin(value or "")
    except ValueError:
        return None


@lru_cache(maxsize=8)
def signing_keys(tenant_id: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{ENTRA_HOST}/{tenant_id}/discovery/v2.0/keys", timeout=10)


def validate_identity(
    token: str, tenant_id: str, client_id: str, nonce: str,
) -> tuple[dict[str, Any], int]:
    # Normalize before using the tenant in either an issuer or a JWKS URL.
    tenant_id = str(UUID(tenant_id))
    client_id = str(UUID(client_id))
    key = signing_keys(tenant_id).get_signing_key_from_jwt(token)
    claims = jwt.decode(
        token, key.key, algorithms=["RS256"], audience=client_id,
        issuer=f"{ENTRA_HOST}/{tenant_id}/v2.0",
        options={
            "require": ["iss", "aud", "exp", "iat", "nbf", "tid", "oid", "nonce"],
            "strict_aud": True,
        },
    )
    if (
        claims["tid"] != tenant_id
        or claims.get("ver") != "2.0"
        or not isinstance(claims["nonce"], str)
        or not hmac.compare_digest(claims["nonce"].encode(), nonce.encode())
    ):
        raise ValueError("Entra token is not bound to this login")
    object_id = str(UUID(str(claims["oid"])))
    roles = claims.get("roles", [])
    if not isinstance(roles, list):
        raise ValueError("Invalid Entra roles claim")
    role = next(
        (label for value, label in ENTRA_ROLES.items() if value in roles), None,
    )
    if role is None:
        raise PermissionError("No dashboard role assigned in Entra")
    name = claims.get("name")
    return {
        "id": digest(f"entra:{tenant_id}:{object_id}"),
        "display_name": name[:120] if isinstance(name, str) and name else "Microsoft Entra user",
        "role": role,
        "enabled": True,
        "identity_provider": "entra",
    }, int(claims["exp"])
