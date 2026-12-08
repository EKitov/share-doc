"""FastAPI dependencies for resolving authenticated users."""

from fastapi import Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import HTTPConnection

from share_doc.core.exceptions import InvalidTokenError
from share_doc.core.security import ACCESS_TOKEN_COOKIE_NAME, decode_access_token
from share_doc.db.models import User
from share_doc.db.session import get_db_session
from share_doc.services.auth import get_user_by_id


def _extract_token(request: HTTPConnection) -> str | None:
    """Extract JWT token from HttpOnly cookie or Authorization Bearer header.

    Args:
        request: Incoming FastAPI request.

    Returns:
        Raw JWT string if present, otherwise None.
    """
    cookie_token = request.cookies.get(ACCESS_TOKEN_COOKIE_NAME)
    if cookie_token:
        return cookie_token

    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()

    return None


async def get_optional_current_user(
    request: HTTPConnection,
    session: AsyncSession = Depends(get_db_session),
) -> User | None:
    """Resolve the currently authenticated user, or return None if unauthenticated.

    Args:
        request: Incoming FastAPI request.
        session: Active database session.

    Returns:
        Authenticated User instance or None.
    """
    token = _extract_token(request)
    if not token:
        return None

    try:
        user_id = decode_access_token(token)
    except InvalidTokenError:
        return None

    return await get_user_by_id(session, user_id)


async def get_current_user(
    user: User | None = Depends(get_optional_current_user),
) -> User:
    """Require an authenticated user for protected API endpoints.

    Args:
        user: Optional user resolved from request credentials.

    Returns:
        Authenticated User instance.

    Raises:
        HTTPException: 401 Unauthorized if no valid user session exists.
    """
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Требуется авторизация.",
        )
    return user
