"""Tenant-specific Entra v2 verification and app-role/scope authorization."""

import logging
from functools import lru_cache

import jwt
from fastapi import HTTPException
from jwt import PyJWKClient

from api.config import Settings, is_uuid

logger = logging.getLogger(__name__)
INVOKE_ROLE = "QuoteIntake.Invoke"


@lru_cache(maxsize=8)
def jwks_client(tenant_id: str) -> PyJWKClient:
    return PyJWKClient(
        f"https://login.microsoftonline.com/{tenant_id}/discovery/v2.0/keys",
        cache_keys=True, lifespan=3600, timeout=10,
    )


def authenticate(authorization: str | None, settings: Settings) -> dict:
    if not authorization:
        raise HTTPException(401, "Bearer token required", headers={"WWW-Authenticate": "Bearer"})
    scheme, separator, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not separator or not token or len(token) > 32768:
        raise HTTPException(401, "Invalid bearer token")
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str) or not header["kid"]:
            raise jwt.InvalidTokenError("Unsupported token header")
        # Shape checks only, never authorization. PyJWT's NumericDate conversion
        # can otherwise raise a TypeError on JSON lists/null instead of a JWT error.
        unverified = jwt.decode(token, options={"verify_signature": False})
        for field in ("exp", "nbf", "iat"):
            if field == "iat" and field not in unverified:
                continue
            value = unverified.get(field)
            if isinstance(value, bool) or not isinstance(value, int):
                raise jwt.InvalidTokenError("Invalid NumericDate")
        key = jwks_client(settings.tenant_id).get_signing_key_from_jwt(token)
        claims = jwt.decode(
            token, key.key, algorithms=["RS256"],
            audience=list(settings.audiences), issuer=settings.issuer,
            options={"require": ["exp", "nbf", "aud", "iss", "tid", "ver", "oid", "azp"]},
        )
        if (
            claims["tid"] != settings.tenant_id
            or claims["ver"] != "2.0"
            or not isinstance(claims["aud"], str)
            or claims["aud"] not in settings.audiences
            or not is_uuid(claims["oid"])
            or not is_uuid(claims["azp"])
        ):
            raise jwt.InvalidTokenError("Invalid tenant, version, audience, or identity")
    except jwt.PyJWKClientConnectionError as exc:
        logger.warning("Entra signing keys unavailable")
        raise HTTPException(503, "Identity verification temporarily unavailable") from exc
    except (jwt.InvalidTokenError, jwt.PyJWKClientError) as exc:
        # Exception messages may contain claims. Log only the safe exception class.
        logger.info("Bearer validation rejected (%s)", type(exc).__name__)
        raise HTTPException(401, "Invalid or expired bearer token", headers={"WWW-Authenticate": "Bearer"}) from exc

    roles = claims.get("roles")
    if not isinstance(roles, list) or INVOKE_ROLE not in roles:
        raise HTTPException(403, f"{INVOKE_ROLE} app role required")
    if "scp" in claims:
        scopes = claims["scp"]
        if (
            not isinstance(scopes, str)
            or "access_as_user" not in scopes.split()
            or claims.get("idtyp") == "app"
        ):
            raise HTTPException(403, "Delegated access_as_user scope required")
    elif claims.get("idtyp") != "app":
        # Configure idtyp as an optional access-token claim for app-only callers.
        raise HTTPException(403, "App-only token identity required")
    return claims
