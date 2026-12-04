"""Security utilities for password hashing, JWT tokens, and avatar colors."""

from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from share_doc.core.config import settings
from share_doc.core.exceptions import InvalidTokenError

ACCESS_TOKEN_COOKIE_NAME = "access_token"

# Уникальный контрастный цвет для каждой из 26 латинских букв (белый текст отлично читается)
LETTER_AVATAR_COLORS: dict[str, str] = {
    "A": "#E53935",
    "B": "#D81B60",
    "C": "#8E24AA",
    "D": "#5E35B1",
    "E": "#3949AB",
    "F": "#1E88E5",
    "G": "#039BE5",
    "H": "#00897B",
    "I": "#43A047",
    "J": "#7CB342",
    "K": "#B8860B",
    "L": "#FB8C00",
    "M": "#F4511E",
    "N": "#6D4C41",
    "O": "#546E7A",
    "P": "#C2185B",
    "Q": "#7B1FA2",
    "R": "#303F9F",
    "S": "#0277BD",
    "T": "#00695C",
    "U": "#2E7D32",
    "V": "#558B2F",
    "W": "#EF6C00",
    "X": "#AD1457",
    "Y": "#455A64",
    "Z": "#283593",
}


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using bcrypt.

    Args:
        plain_password: Raw password string provided by the user.

    Returns:
        UTF-8 encoded bcrypt hash string.
    """
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(plain_password.encode("utf-8"), salt)
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash.

    Args:
        plain_password: Raw password input.
        hashed_password: Stored bcrypt hash.

    Returns:
        True if the password matches the hash, False otherwise.
    """
    return bcrypt.checkpw(
        plain_password.encode("utf-8"),
        hashed_password.encode("utf-8"),
    )


def create_access_token(user_id: int) -> str:
    """Create a signed JWT access token for the given user ID.

    Args:
        user_id: Primary key of the authenticated user.

    Returns:
        Encoded JWT string.
    """
    now = datetime.now(timezone.utc)
    expire = now + timedelta(minutes=settings.access_token_expire_minutes)
    payload: dict[str, object] = {
        "sub": str(user_id),
        "iat": now,
        "exp": expire,
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> int:
    """Decode and validate a JWT access token.

    Args:
        token: Encoded JWT string.

    Returns:
        Authenticated user ID extracted from the token subject.

    Raises:
        InvalidTokenError: If the token is expired, malformed, or lacks a valid subject.
    """
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
        subject = payload.get("sub")
        if subject is None:
            raise InvalidTokenError("Token payload is missing 'sub' claim.")
        return int(subject)
    except (jwt.PyJWTError, ValueError, TypeError) as exc:
        raise InvalidTokenError("Invalid or expired access token.") from exc


def get_avatar_color(username: str) -> str:
    """Return the deterministic background color for a username's first Latin letter.

    Args:
        username: User's Latin-only login name.

    Returns:
        Hex color string corresponding to the first letter of the username.
    """
    if not username:
        return "#546E7A"
    first_letter = username[0].upper()
    return LETTER_AVATAR_COLORS.get(first_letter, "#546E7A")