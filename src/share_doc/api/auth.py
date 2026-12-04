"""Authentication REST API endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from share_doc.api.deps import get_current_user, get_optional_current_user
from share_doc.core.config import settings
from share_doc.core.exceptions import InvalidCredentialsError, UserAlreadyExistsError
from share_doc.core.security import ACCESS_TOKEN_COOKIE_NAME, create_access_token
from share_doc.db.models import User
from share_doc.db.session import get_db_session
from share_doc.schemas.auth import (
    AuthMessageResponse,
    LoginRequest,
    RegisterRequest,
    UserResponse,
)
from share_doc.services.auth import authenticate_user, build_user_response, register_user
from share_doc.services.document import close_all_user_documents

router = APIRouter(prefix="/api/auth", tags=["Authentication"])


def _set_auth_cookie(response: Response, user_id: int) -> None:
    """Attach an HttpOnly JWT cookie to the HTTP response.

    Args:
        response: FastAPI HTTP response object.
        user_id: Authenticated user ID.
    """
    token = create_access_token(user_id)
    response.set_cookie(
        key=ACCESS_TOKEN_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=settings.access_token_expire_minutes * 60,
        path="/",
    )


@router.post(
    "/register",
    response_model=AuthMessageResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    payload: RegisterRequest,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
) -> AuthMessageResponse:
    """Register a new user and immediately start an authenticated session.

    Args:
        payload: Registration form data.
        response: FastAPI response for setting the auth cookie.
        session: Active database session.

    Returns:
        Confirmation message and public user profile.
    """
    try:
        user = await register_user(session, payload)
    except UserAlreadyExistsError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc

    _set_auth_cookie(response, user.id)
    return AuthMessageResponse(
        message="Регистрация прошла успешно.",
        user=build_user_response(user),
    )


@router.post("/login", response_model=AuthMessageResponse)
async def login(
    payload: LoginRequest,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
) -> AuthMessageResponse:
    """Authenticate a user by username or email and set session cookie.

    Args:
        payload: Login credentials.
        response: FastAPI response for setting the auth cookie.
        session: Active database session.

    Returns:
        Confirmation message and public user profile.
    """
    try:
        user = await authenticate_user(session, payload)
    except InvalidCredentialsError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc

    _set_auth_cookie(response, user.id)
    return AuthMessageResponse(
        message="Вход выполнен успешно.",
        user=build_user_response(user),
    )


@router.post("/logout", response_model=AuthMessageResponse)
async def logout(
    response: Response,
    current_user: User | None = Depends(get_optional_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> AuthMessageResponse:
    """Clear auth cookie and mark all user's active document sessions as closed."""
    if current_user is not None:
        await close_all_user_documents(session, current_user.id)

    response.delete_cookie(key=ACCESS_TOKEN_COOKIE_NAME, path="/")
    return AuthMessageResponse(message="Вы вышли из аккаунта.")


@router.get("/me", response_model=UserResponse)
async def get_me(current_user: User = Depends(get_current_user)) -> UserResponse:
    """Return profile details for the currently authenticated user.

    Args:
        current_user: Authenticated user resolved via dependency.

    Returns:
        Public user profile schema.
    """
    return build_user_response(current_user)