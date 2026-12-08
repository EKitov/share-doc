"""Custom domain exceptions for ShareDoc."""


class ShareDocError(Exception):
    """Base exception for all application-level errors."""


class UserAlreadyExistsError(ShareDocError):
    """Raised when registering with a username or email that is already taken."""


class InvalidCredentialsError(ShareDocError):
    """Raised when login credentials do not match any user."""


class InvalidTokenError(ShareDocError):
    """Raised when a JWT access token is missing, expired, or invalid."""


class DocumentNotFoundError(ShareDocError):
    """Raised when a requested document does not exist or is inaccessible."""


class DocumentPermissionError(ShareDocError):
    """Raised when a user lacks required permissions for a document operation."""


class DocumentConflictError(ShareDocError):
    """Raised when a stale editor tries to replace collaborative changes."""


class InvalidDocumentError(ShareDocError):
    """Raised when an uploaded file fails format, size, or integrity validation."""


class FileTooLargeError(InvalidDocumentError):
    """Raised when an uploaded file exceeds the maximum allowed size."""

class UserNotFoundError(ShareDocError):
    """Raised when a target user cannot be found by login, email, or ID."""


class AccessAlreadyExistsError(ShareDocError):
    """Raised when trying to grant access to a user who already has access."""
