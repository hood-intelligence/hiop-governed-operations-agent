"""Cognito JWT verification and tenant identity extraction."""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Any

import jwt
from jwt import PyJWKClient
from fastapi import Header, HTTPException


@lru_cache(maxsize=4)
def _jwks_client(issuer: str) -> PyJWKClient:
    return PyJWKClient(f"{issuer.rstrip('/')}/.well-known/jwks.json", cache_keys=True)


def require_customer_identity(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    issuer = os.getenv("HIOP_COGNITO_ISSUER", "").rstrip("/")
    audience = os.getenv("HIOP_COGNITO_APP_CLIENT_ID", "")
    tenant_claim = os.getenv("HIOP_COGNITO_TENANT_CLAIM", "custom:tenant_id")
    if not issuer or not audience:
        raise HTTPException(status_code=503, detail="Customer identity provider is not configured")
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer token required")
    token = authorization[7:].strip()
    try:
        signing_key = _jwks_client(issuer).get_signing_key_from_jwt(token).key
        claims = jwt.decode(
            token, signing_key, algorithms=["RS256"], issuer=issuer,
            options={"require": ["exp", "iat", "iss", "sub"]},
            leeway=30,
        )
        token_use = claims.get("token_use")
        if token_use != "access":
            raise ValueError("access token required")
        client_id = claims.get("client_id")
        if client_id != audience:
            raise ValueError("wrong app client")
        tenant_id = claims.get(tenant_claim)
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise ValueError("tenant claim missing")
        return {"subject": claims["sub"], "tenant_id": tenant_id, "claims": claims}
    except Exception as exc:
        raise HTTPException(status_code=401, detail="Invalid customer access token") from exc
