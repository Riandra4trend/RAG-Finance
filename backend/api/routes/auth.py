import logging

from fastapi import APIRouter, Depends, Request, Response

from backend.api.dependencies import get_container
from backend.auth import service as auth_service
from backend.auth.dependencies import CurrentUser, get_current_user
from backend.auth.tokens import sign_token
from backend.core.container import Container
from backend.core.errors import AuthenticationError
from backend.logging.redaction import mask_email
from backend.schemas.api import LoginRequest, UserInfo
from backend.security.rate_limit import rate_limiter

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=UserInfo)
async def login(
    body: LoginRequest, request: Request, response: Response, container: Container = Depends(get_container)
) -> UserInfo:
    settings = container.settings
    client = request.client.host if request.client else "unknown"
    rate_limiter.check(f"login:{client}", limit=settings.rate_limit_login_per_minute)
    async with container.database.session() as session:
        try:
            user = await auth_service.authenticate(session, email=body.email, password=body.password)
        except AuthenticationError as exc:
            logger.warning(
                "login_failed", extra={"reason": exc.code, "email": mask_email(body.email), "client_ip": client}
            )
            raise
        await session.commit()
    token = sign_token(
        user_id=str(user.id),
        role=user.role,
        secret=auth_service.signing_secret(settings),
        ttl_seconds=settings.session_ttl_hours * 3600,
    )
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=settings.session_ttl_hours * 3600,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    return UserInfo(id=user.id, email=user.email, name=user.name, role=user.role)


@router.post("/logout", status_code=204)
async def logout(response: Response, container: Container = Depends(get_container)) -> Response:
    response.delete_cookie(container.settings.session_cookie_name, path="/")
    response.status_code = 204
    return response


@router.get("/me", response_model=UserInfo)
async def me(user: CurrentUser = Depends(get_current_user)) -> UserInfo:
    return UserInfo(id=user.id, email=user.email, name=user.name, role=user.role)
