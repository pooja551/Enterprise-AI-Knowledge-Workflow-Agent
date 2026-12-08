import secrets
from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt

from app.config import Settings

TOKEN_ISSUER = "enterprise-ai-knowledge-workflow-agent"
TOKEN_AUDIENCE = "enterprise-ai-api"
_DEVELOPMENT_SECRET = secrets.token_urlsafe(48)


def _signing_key(settings: Settings) -> str:
    if settings.auth_secret_key:
        return settings.auth_secret_key
    if settings.environment.lower() == "development":
        return _DEVELOPMENT_SECRET
    raise RuntimeError("AUTH_SECRET_KEY is required")


def create_access_token(user_id: UUID, settings: Settings) -> str:
    now = datetime.now(UTC)
    claims = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.auth_access_token_minutes),
        "iss": TOKEN_ISSUER,
        "aud": TOKEN_AUDIENCE,
    }
    return jwt.encode(claims, _signing_key(settings), algorithm="HS256")


def decode_access_token(token: str, settings: Settings) -> UUID:
    claims = jwt.decode(
        token,
        _signing_key(settings),
        algorithms=["HS256"],
        audience=TOKEN_AUDIENCE,
        issuer=TOKEN_ISSUER,
        options={"require": ["exp", "sub", "iat", "aud", "iss"]},
    )
    return UUID(claims["sub"])
