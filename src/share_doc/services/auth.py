"""Business logic for user registration and authentication."""

import logging

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from share_doc.core.exceptions import InvalidCredentialsError, UserAlreadyExistsError
from share_doc.core.security import get_avatar_color, hash_password, verify_password
from share_doc.db.models import User
from share_doc.schemas.auth import LoginRequest, RegisterRequest, UserResponse

logger = logging.getLogger(__name__)


def build_user_response(user: User) -> UserResponse:
    """Convert a User ORM instance into a public UserResponse schema.

    Args:
        user: Database User entity.

    Returns:
        Serialized UserResponse including avatar letter and color.
    """
    return UserResponse(
        id=user.id,
        username=user.username,
        email=user.email,
        full_name=user.full_name,
        avatar_letter=user.username[0].upper(),
        avatar_color=get_avatar_color(user.username),
    )


async def register_user(session: AsyncSession, payload: RegisterRequest) -> User:
    """Create a new user after checking username and email uniqueness.

    Args:
        session: Active asynchronous database session.
        payload: Validated registration request data.

    Returns:
        The newly created User ORM instance.

    Raises:
        UserAlreadyExistsError: If username or email is already registered.
    """
    normalized_email = str(payload.email).lower().strip()

    existing_stmt = select(User).where(
        or_(
            func.lower(User.username) == payload.username.lower(),
            func.lower(User.email) == normalized_email,
        )
    )
    result = await session.execute(existing_stmt)
    existing_user = result.scalar_one_or_none()

    if existing_user is not None:
        if existing_user.username.lower() == payload.username.lower():
            raise UserAlreadyExistsError("Пользователь с таким никнеймом уже существует.")
        raise UserAlreadyExistsError("Пользователь с такой почтой уже существует.")

    user = User(
        username=payload.username,
        email=normalized_email,
        full_name=payload.full_name,
        hashed_password=hash_password(payload.password),
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)

    logger.info("Registered new user id=%s username=%s", user.id, user.username)
    return user


async def authenticate_user(session: AsyncSession, payload: LoginRequest) -> User:
    """Authenticate a user by username or email and verify password.

    Args:
        session: Active asynchronous database session.
        payload: Login credentials containing identifier and password.

    Returns:
        The authenticated User ORM instance.

    Raises:
        InvalidCredentialsError: If user is not found or password does not match.
    """
    identifier = payload.identifier.strip().lower()

    stmt = select(User).where(
        or_(
            func.lower(User.username) == identifier,
            func.lower(User.email) == identifier,
        )
    )
    result = await session.execute(stmt)
    user = result.scalar_one_or_none()

    if user is None or not verify_password(payload.password, user.hashed_password):
        logger.warning("Failed login attempt for identifier=%r", identifier)
        raise InvalidCredentialsError("Неверный логин/почта или пароль.")

    logger.info("User logged in id=%s username=%s", user.id, user.username)
    return user


async def get_user_by_id(session: AsyncSession, user_id: int) -> User | None:
    """Fetch a user by primary key.

    Args:
        session: Active asynchronous database session.
        user_id: User primary key.

    Returns:
        User instance if found, otherwise None.
    """
    result = await session.execute(select(User).where(User.id == user_id))
    return result.scalar_one_or_none()