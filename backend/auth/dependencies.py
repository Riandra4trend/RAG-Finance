"""FastAPI dependencies for authentication and authorisation."""

import uuid
from dataclasses import dataclass

from fastapi import Depends, Request

from backend.auth.service import signing_secret
from backend.auth.tokens import verify_token
from backend.config.settings import Settings, get_settings
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.errors import AuthenticationError, PermissionDeniedError
from backend.db.models import User
from backend.db.session import get_database


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID | None
    email: str
    role: str
    name: str | None = None

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"


LOCAL_USER = CurrentUser(id=None, email="local@localhost", role="admin", name="Local developer")


async def get_current_user(request: Request, settings: Settings = Depends(get_settings)) -> CurrentUser:
    if not settings.auth_enabled:
        return LOCAL_USER  # development only; refused at startup when APP_ENV=production
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        header = request.headers.get("authorization", "")
        token = header[7:] if header.lower().startswith("bearer ") else None
    if not token:
        raise AuthenticationError(messages.SIGN_IN_REQUIRED)
    payload = verify_token(token, secret=signing_secret(settings))
    if payload is None:
        raise AuthenticationError(messages.SESSION_EXPIRED, code=codes.SESSION_EXPIRED)
    async with get_database().session() as session:
        user = await session.get(User, uuid.UUID(payload.user_id))
    if user is None or not user.is_active:
        raise AuthenticationError(messages.ACCOUNT_INACTIVE)
    return CurrentUser(id=user.id, email=user.email, role=user.role, name=user.name)


async def require_admin(user: CurrentUser = Depends(get_current_user)) -> CurrentUser:
    if not user.is_admin:
        raise PermissionDeniedError(messages.ADMIN_REQUIRED)
    return user
