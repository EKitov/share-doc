"""Pydantic schemas for authentication requests and responses."""

import re

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

USERNAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{2,31}$")


class RegisterRequest(BaseModel):
    """Payload for registering a new user account.

    Attributes:
        username: Unique Latin-only username starting with a letter.
        email: Unique email address.
        full_name: User's full name.
        password: Raw password (6 to 72 characters).
    """

    username: str = Field(..., min_length=3, max_length=32)
    email: EmailStr
    full_name: str = Field(..., min_length=2, max_length=255)
    password: str = Field(..., min_length=6, max_length=72)

    @field_validator("username")
    @classmethod
    def validate_latin_username(cls, value: str) -> str:
        """Ensure the username consists only of Latin letters, digits, or underscores.

        Args:
            value: Candidate username string.

        Returns:
            Trimmed valid username.

        Raises:
            ValueError: If the username contains non-Latin characters or invalid format.
        """
        cleaned = value.strip()
        if not USERNAME_PATTERN.match(cleaned):
            raise ValueError(
                "Никнейм должен начинаться с латинской буквы и содержать только "
                "латинские буквы, цифры или '_' (от 3 до 32 символов)."
            )
        return cleaned

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        """Strip extra whitespace from full_name."""
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Введите корректное ФИО (минимум 2 символа).")
        return cleaned


class LoginRequest(BaseModel):
    """Payload for user authentication via username or email.

    Attributes:
        identifier: Username or email address.
        password: User password.
    """

    identifier: str = Field(..., min_length=1, max_length=255)
    password: str = Field(..., min_length=1, max_length=72)


class UserResponse(BaseModel):
    """Public representation of a user returned by the API.

    Attributes:
        id: User primary key.
        username: User's login name.
        email: User's email address.
        full_name: User's display name.
        avatar_letter: Uppercase first letter of the username.
        avatar_color: Hex color assigned to the user's avatar letter.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    full_name: str
    avatar_letter: str
    avatar_color: str


class AuthMessageResponse(BaseModel):
    """Generic response with status message and user info.

    Attributes:
        message: Human-readable status text.
        user: Authenticated user details, if applicable.
    """

    message: str
    user: UserResponse | None = None