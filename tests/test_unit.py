"""Unit tests with parameterization and mocking for core utilities and DOCX services."""

from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import jwt
import pytest
from pydantic import ValidationError

from share_doc.core.exceptions import InvalidDocumentError, InvalidTokenError
from share_doc.core.security import (
    create_access_token,
    decode_access_token,
    get_avatar_color,
    hash_password,
    verify_password,
)
from share_doc.db.models import (
    Document,
    DocumentAccess,
    Notification,
    NotificationEventType,
    Role,
    User,
)
from share_doc.schemas.auth import RegisterRequest
from share_doc.services.document import _resolve_unique_path, _sanitize_docx_filename
from share_doc.services.docx_parser import (
    apply_text_changes_to_docx,
    parse_docx_blocks,
    render_first_page_svg,
    validate_docx_bytes,
)


def test_password_hashing_and_verification() -> None:
    """Verify bcrypt password hashing and checking."""
    raw = "MySuperPassword99"
    hashed = hash_password(raw)
    assert hashed != raw
    assert verify_password(raw, hashed) is True
    assert verify_password("WrongPassword", hashed) is False


def test_jwt_create_and_decode_roundtrip() -> None:
    """Verify creating and decoding a valid JWT access token."""
    token = create_access_token(42)
    assert decode_access_token(token) == 42


def test_jwt_decode_invalid_or_missing_sub() -> None:
    """Verify InvalidTokenError is raised on corrupted token or missing subject."""
    with pytest.raises(InvalidTokenError):
        decode_access_token("not.a.valid.jwt")

    with patch("share_doc.core.security.jwt.decode", return_value={"iat": 123}):
        with pytest.raises(InvalidTokenError):
            decode_access_token("mocked.token")

    with patch("share_doc.core.security.jwt.decode", side_effect=jwt.ExpiredSignatureError):
        with pytest.raises(InvalidTokenError):
            decode_access_token("expired.token")


@pytest.mark.parametrize(
    ("username", "expected_color"),
    [
        ("alex", "#E53935"),
        ("Boris", "#D81B60"),
        ("zorro", "#283593"),
        ("", "#546E7A"),
        ("123invalid", "#546E7A"),
    ],
)
def test_get_avatar_color_parametrized(username: str, expected_color: str) -> None:
    """Test deterministic avatar color mapping across various usernames."""
    assert get_avatar_color(username) == expected_color


@pytest.mark.parametrize(
    "valid_username",
    ["alex", "User_123", "Z_dev_99"],
)
def test_register_schema_valid_usernames(valid_username: str) -> None:
    """Ensure valid Latin usernames pass Pydantic validation."""
    req = RegisterRequest(
        username=valid_username,
        email="test@example.com",
        full_name="Иван Иванов",
        password="password123",
    )
    assert req.username == valid_username


@pytest.mark.parametrize(
    "invalid_username",
    [
        "иван",          # кириллица
        "1alex",         # начинается с цифры
        "_alex",         # начинается с подчёркивания
        "ab",            # слишком короткий
        "alex-dev!",     # запрещённые спецсимволы
    ],
)
def test_register_schema_invalid_usernames(invalid_username: str) -> None:
    """Ensure non-Latin or malformed usernames are rejected."""
    with pytest.raises(ValidationError):
        RegisterRequest(
            username=invalid_username,
            email="test@example.com",
            full_name="Иван Иванов",
            password="password123",
        )


def test_register_schema_short_fullname() -> None:
    """Ensure whitespace-only full_name fails validation."""
    with pytest.raises(ValidationError):
        RegisterRequest(
            username="alex_dev",
            email="test@example.com",
            full_name="   А   ",
            password="password123",
        )


@pytest.mark.parametrize(
    ("raw_name", "expected_safe"),
    [
        ("Отчёт 2026.docx", "Отчёт 2026.docx"),
        ("my<bad>:name?.docx", "my_bad__name_.docx"),
        (".../etc/passwd/..docx", "document.docx"),
    ],
)
def test_sanitize_docx_filename_valid(raw_name: str, expected_safe: str) -> None:
    """Test filename sanitization for valid .docx inputs."""
    assert _sanitize_docx_filename(raw_name) == expected_safe


@pytest.mark.parametrize(
    "bad_name",
    [None, "", "archive.zip", "table.xlsx", "script.py"],
)
def test_sanitize_docx_filename_invalid(bad_name: str | None) -> None:
    """Test that non-.docx filenames raise InvalidDocumentError."""
    with pytest.raises(InvalidDocumentError):
        _sanitize_docx_filename(bad_name)


def test_resolve_unique_path_numbering(tmp_path: Path) -> None:
    """Verify automatic '(1)', '(2)' numbering when a filename already exists."""
    first = _resolve_unique_path(tmp_path, "report.docx")
    first.write_bytes(b"123")

    second = _resolve_unique_path(tmp_path, "report.docx")
    assert second.name == "report (1).docx"
    second.write_bytes(b"456")

    third = _resolve_unique_path(tmp_path, "report.docx")
    assert third.name == "report (2).docx"


def test_docx_validation_and_parsing(
    tmp_path: Path,
    docx_bytes_factory: Callable[..., bytes],
) -> None:
    """Test validating, parsing blocks, rendering SVG, and editing a DOCX file."""
    with pytest.raises(InvalidDocumentError):
        validate_docx_bytes(b"not a zip archive")

    with pytest.raises(InvalidDocumentError):
        validate_docx_bytes(b"PK\x03\x04corrupted_zip_payload")

    raw_bytes = docx_bytes_factory(
        heading="Глава 1 <Тест>",
        paragraphs=["Абзац один.", "Абзац два."],
        table_rows=[["Ячейка А1", "Ячейка Б1"], ["Ячейка А2", "Ячейка Б2"]],
    )
    validate_docx_bytes(raw_bytes)

    doc_path = tmp_path / "sample.docx"
    doc_path.write_bytes(raw_bytes)

    blocks = parse_docx_blocks(doc_path)
    kinds = [b.kind for b in blocks]
    assert "heading1" in kinds
    assert "paragraph" in kinds
    assert "table" in kinds

    svg = render_first_page_svg(doc_path)
    assert "<svg" in svg
    assert "DOCX" in svg

    # Проверка сохранения изменений текста (замена, вставка, удаление и таблица)
    apply_text_changes_to_docx(
        source_path=doc_path,
        target_path=doc_path,
        paragraphs=["Глава 1 Обновлена", "Абзац один изменён.", "Новый третий абзац."],
        tables=[[[" Новая А1 ", "Ячейка Б1"], ["Ячейка А2", "Новая Б2"]]],
    )

    updated_blocks = parse_docx_blocks(doc_path)
    texts = [b.text for b in updated_blocks if b.text]
    assert "Глава 1 Обновлена" in texts
    assert "Абзац один изменён." in texts
    assert "Новый третий абзац." in texts

    table_block = next(b for b in updated_blocks if b.kind == "table")
    assert table_block.rows[0][0] == "Новая А1"
    assert table_block.rows[1][1] == "Новая Б2"


def test_orm_models_repr() -> None:
    """Verify __repr__ methods of ORM models."""
    u = User(id=1, username="alex", email="a@b.c", full_name="Alex", hashed_password="h")
    d = Document(id=2, file_path="documents/user1/a.docx", title="a.docx")
    r = Role(id=1, name="owner")
    acc = DocumentAccess(id=1, user_id=1, document_id=2, role_id=1)
    notif = Notification(
        id=1,
        recipient_id=1,
        event_type=NotificationEventType.ACCESS_GRANTED,
    )
    assert "alex" in repr(u)
    assert "a.docx" in repr(d)
    assert "owner" in repr(r)
    assert "document_id=2" in repr(acc)
    assert "access_granted" in repr(notif)