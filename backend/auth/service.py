"""User accounts, login and the secret used to sign sessions."""

import logging
import secrets
from functools import lru_cache

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.auth.passwords import hash_password, verify_password
from backend.config.settings import Settings
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.errors import AuthenticationError, ConflictError
from backend.db.models import User, utcnow
from backend.logging.redaction import mask_email

logger = logging.getLogger(__name__)
ROLES = ("admin", "user")


@lru_cache(maxsize=1)
def _ephemeral_secret() -> bytes:
    logger.warning(
        "secret_key_missing",
        extra={"detail": "SECRET_KEY is not set; using an ephemeral key (sessions end on restart)."},
    )
    return secrets.token_bytes(32)


def signing_secret(settings: Settings) -> bytes:
    if settings.secret_key is not None:
        return settings.secret_key.get_secret_value().encode()
    return _ephemeral_secret()


async def create_user(
    session: AsyncSession, *, email: str, password: str, role: str = "user", name: str | None = None
) -> User:
    email = email.strip().lower()
    if role not in ROLES:
        raise ValueError(f"Role must be one of {ROLES}")
    existing = await session.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise ConflictError(messages.USER_EXISTS)
    user = User(email=email, name=name, password_hash=hash_password(password), role=role)
    session.add(user)
    await session.flush()
    return user


async def authenticate(session: AsyncSession, *, email: str, password: str) -> User:
    user = await session.scalar(select(User).where(User.email == email.strip().lower()))
    # Verify even when the user is missing so response time does not reveal accounts.
    stored = user.password_hash if user else "scrypt$16384$8$1$AAAAAAAAAAAAAAAAAAAAAA==$" + "A" * 88
    valid = verify_password(password, stored)
    if user is None or not valid or not user.is_active:
        raise AuthenticationError(messages.INVALID_CREDENTIALS, code=codes.INVALID_CREDENTIALS)
    user.last_login_at = utcnow()
    return user


async def bootstrap_admin(session: AsyncSession, settings: Settings) -> None:
    """Create the first admin from BOOTSTRAP_ADMIN_* when the user table is empty."""
    if not settings.bootstrap_admin_email or settings.bootstrap_admin_password is None:
        return
    count = await session.scalar(select(func.count(User.id)))
    if count:
        return
    await create_user(
        session,
        email=settings.bootstrap_admin_email,
        password=settings.bootstrap_admin_password.get_secret_value(),
        role="admin",
        name="Administrator",
    )
    await session.commit()
    logger.info("bootstrap_admin_created", extra={"email": mask_email(settings.bootstrap_admin_email)})
