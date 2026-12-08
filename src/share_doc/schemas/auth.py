"""Pydantic schemas for authentication requests and responses."""

import re

from pydantic import BaseModel, ConfigDict, EmailStr, TypeAdapter, ValidationError, field_validator

USERNAME_PATTERN = re.compile(r"^[A-Za-z][A-Za-z0-9_]{2,31}$")
_email_adapter: TypeAdapter[EmailStr] = TypeAdapter(EmailStr)


class RegisterRequest(BaseModel):
    """Payload for registering a new user account.

    Attributes:
        username: Unique Latin-only username starting with a letter.
        email: Unique email address.
        full_name: User's full name.
        password: Raw password (6 to 72 characters).
    """

    username: str
    email: str
    full_name: str
    password: str

    @field_validator("username")
    @classmethod
    def validate_latin_username(cls, value: str) -> str:
        """Ensure the username is 3-32 chars and uses only Latin letters, digits, or '_'."""
        cleaned = value.strip()
        if len(cleaned) < 3 or len(cleaned) > 32:
            raise ValueError("Никнейм должен содержать от 3 до 32 символов.")
        if not USERNAME_PATTERN.match(cleaned):
            raise ValueError(
                "Никнейм должен начинаться с латинской буквы и содержать только "
                "латинские буквы, цифры или '_'."
            )
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email_format(cls, value: str) -> str:
        """Validate email address and return a Russian error message if invalid."""
        cleaned = value.strip()
        try:
            valid_email = _email_adapter.validate_python(cleaned)
            return str(valid_email)
        except ValidationError as exc:
            raise ValueError(
                "Введите корректный адрес электронной почты (например, user@example.com)."
            ) from exc

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, value: str) -> str:
        """Ensure full_name is between 2 and 255 characters."""
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Поле «ФИО» должно содержать минимум 2 символа.")
        if len(cleaned) > 255:
            raise ValueError("Поле «ФИО» не должно превышать 255 символов.")
        return cleaned

    @field_validator("password")
    @classmethod
    def validate_password_length(cls, value: str) -> str:
        """Ensure password is between 6 and 72 characters."""
        if len(value) < 6:
            raise ValueError("Пароль должен содержать минимум 6 символов.")
        if len(value) > 72:
            raise ValueError("Пароль не должен превышать 72 символа.")
        return value


class LoginRequest(BaseModel):
    """Payload for user authentication via username or email.

    Attributes:
        identifier: Username or email address.
        password: User password.
    """

    identifier: str
    password: str

    @field_validator("identifier")
    @classmethod
    def validate_identifier(cls, value: str) -> str:
        """Ensure login identifier is not empty."""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Введите логин или электронную почту.")
        return cleaned

    @field_validator("password")
    @classmethod
    def validate_login_password(cls, value: str) -> str:
        """Ensure login password is not empty."""
        if not value:
            raise ValueError("Введите пароль.")
        return value


class UserResponse(BaseModel):
    """Public representation of a user returned by the API."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    email: str
    full_name: str
    avatar_letter: str
    avatar_color: str


class AuthMessageResponse(BaseModel):
    """Generic response with status message and user info."""

    message: str
    user: UserResponse | None = None
