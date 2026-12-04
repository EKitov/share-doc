"""Business logic for uploading, listing, deleting, and tracking active users on documents."""

import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from share_doc.core.config import settings
from share_doc.core.exceptions import (
    DocumentNotFoundError,
    DocumentPermissionError,
    FileTooLargeError,
    InvalidDocumentError,
)
from share_doc.core.security import get_avatar_color
from share_doc.db.models import Document, DocumentAccess, Role, RoleName, User
from share_doc.schemas.document import ActiveCollaboratorSchema, DocumentItemSchema
from share_doc.services.docx_parser import validate_docx_bytes

logger = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024  # 1 МБ
UNSAFE_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _sanitize_docx_filename(raw_name: str | None) -> str:
    """Sanitize an uploaded filename while preserving Cyrillic and Latin characters.

    Args:
        raw_name: Original filename provided by the client.

    Returns:
        Safe filename ending with '.docx'.

    Raises:
        InvalidDocumentError: If the filename is missing or does not end with '.docx'.
    """
    if not raw_name:
        raise InvalidDocumentError("Имя файла не указано.")

    base_name = Path(raw_name).name.strip()
    if not base_name.lower().endswith(".docx"):
        raise InvalidDocumentError("Поддерживаются только файлы формата .docx.")

    stem = UNSAFE_FILENAME_CHARS.sub("_", Path(base_name).stem).strip(" .")
    if not stem:
        stem = "document"

    return f"{stem}.docx"


def _resolve_unique_path(user_dir: Path, filename: str) -> Path:
    """Resolve a non-colliding file path inside the user's storage directory.

    Args:
        user_dir: Directory path for the user (e.g., documents/user1).
        filename: Desired sanitized filename.

    Returns:
        Unique Path where the file can be written without overwriting existing files.
    """
    candidate = user_dir / filename
    if not candidate.exists():
        return candidate

    stem = candidate.stem
    suffix = candidate.suffix
    counter = 1
    while True:
        numbered = user_dir / f"{stem} ({counter}){suffix}"
        if not numbered.exists():
            return numbered
        counter += 1


def resolve_disk_path(stored_path: str) -> Path:
    """Convert a POSIX relative path stored in DB into a local filesystem Path.

    Args:
        stored_path: POSIX relative path (e.g., 'documents/user1/file.docx').

    Returns:
        OS-native Path object pointing to the file.
    """
    return Path(stored_path)


async def cleanup_stale_presence(session: AsyncSession) -> None:
    """Reset is_editing_now for sessions whose heartbeat has expired.

    Handles abrupt disconnects such as device shutdown or browser crashes.

    Args:
        session: Active asynchronous database session.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.presence_timeout_seconds)
    stmt = (
        update(DocumentAccess)
        .where(
            and_(
                DocumentAccess.is_editing_now.is_(True),
                or_(
                    DocumentAccess.last_active_at.is_(None),
                    DocumentAccess.last_active_at < cutoff,
                ),
            )
        )
        .values(is_editing_now=False)
    )
    await session.execute(stmt)
    await session.commit()


def _serialize_document(doc: Document, current_user_role: str) -> DocumentItemSchema:
    """Serialize a Document ORM object with its currently active collaborators.

    Args:
        doc: Document ORM instance with loaded access_entries and users.
        current_user_role: Role name of the requesting user.

    Returns:
        DocumentItemSchema ready for API response.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.presence_timeout_seconds)
    active_users: list[ActiveCollaboratorSchema] = []

    for entry in doc.access_entries:
        is_fresh = entry.last_active_at is not None and entry.last_active_at >= cutoff
        if entry.is_editing_now and is_fresh and entry.user is not None:
            active_users.append(
                ActiveCollaboratorSchema(
                    id=entry.user.id,
                    username=entry.user.username,
                    full_name=entry.user.full_name,
                    avatar_letter=entry.user.username[0].upper(),
                    avatar_color=get_avatar_color(entry.user.username),
                )
            )

    return DocumentItemSchema(
        id=doc.id,
        title=doc.title,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        role=current_user_role,
        thumbnail_url=f"/api/documents/{doc.id}/thumbnail",
        active_users=active_users,
    )


async def upload_docx_document(
    session: AsyncSession,
    user: User,
    upload_file: UploadFile,
) -> DocumentItemSchema:
    """Validate, store on disk, and register a newly uploaded DOCX document.

    Saves the file into '<STORAGE_DIR>/user<id>/<filename>' and assigns the uploader
    as the document owner.

    Args:
        session: Active asynchronous database session.
        user: Authenticated user uploading the document.
        upload_file: Uploaded file stream from FastAPI.

    Returns:
        Serialized DocumentItemSchema of the created document.

    Raises:
        InvalidDocumentError: If extension or DOCX structure is invalid.
        FileTooLargeError: If file exceeds the configured 10 MB limit.
    """
    safe_filename = _sanitize_docx_filename(upload_file.filename)

    chunks: list[bytes] = []
    total_bytes = 0
    while True:
        chunk = await upload_file.read(CHUNK_SIZE)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > settings.max_upload_size_bytes:
            raise FileTooLargeError("Размер файла превышает максимально допустимые 10 МБ.")
        chunks.append(chunk)

    if total_bytes == 0:
        raise InvalidDocumentError("Загруженный файл пуст.")

    raw_bytes = b"".join(chunks)
    validate_docx_bytes(raw_bytes)

    owner_role_res = await session.execute(
        select(Role).where(Role.name == RoleName.OWNER.value)
    )
    owner_role = owner_role_res.scalar_one_or_none()
    if owner_role is None:
        raise RuntimeError("В таблице roles отсутствует базовая роль 'owner'.")

    user_dir = Path(settings.storage_dir) / f"user{user.id}"
    user_dir.mkdir(parents=True, exist_ok=True)
    target_path = _resolve_unique_path(user_dir, safe_filename)
    stored_posix_path = target_path.as_posix()

    target_path.write_bytes(raw_bytes)

    try:
        document = Document(
            file_path=stored_posix_path,
            title=target_path.name,
        )
        session.add(document)
        await session.flush()

        access = DocumentAccess(
            user_id=user.id,
            document_id=document.id,
            role_id=owner_role.id,
            is_editing_now=False,
        )
        session.add(access)
        await session.commit()
    except Exception:
        target_path.unlink(missing_ok=True)
        await session.rollback()
        raise

    stmt = (
        select(Document)
        .where(Document.id == document.id)
        .options(selectinload(Document.access_entries).selectinload(DocumentAccess.user))
    )
    loaded_doc = (await session.execute(stmt)).scalar_one()

    logger.info(
        "User id=%s uploaded document id=%s path=%s size=%s bytes",
        user.id,
        loaded_doc.id,
        stored_posix_path,
        total_bytes,
    )
    return _serialize_document(loaded_doc, RoleName.OWNER.value)


async def list_owned_documents(session: AsyncSession, user: User) -> list[DocumentItemSchema]:
    """List all documents owned by the current user with active collaborator status.

    Args:
        session: Active asynchronous database session.
        user: Authenticated user.

    Returns:
        List of DocumentItemSchema ordered by latest update descending.
    """
    await cleanup_stale_presence(session)

    stmt = (
        select(Document)
        .join(DocumentAccess, DocumentAccess.document_id == Document.id)
        .join(Role, Role.id == DocumentAccess.role_id)
        .where(
            and_(
                DocumentAccess.user_id == user.id,
                Role.name == RoleName.OWNER.value,
            )
        )
        .options(selectinload(Document.access_entries).selectinload(DocumentAccess.user))
        .order_by(Document.updated_at.desc())
    )
    result = await session.execute(stmt)
    documents = result.scalars().unique().all()

    return [_serialize_document(doc, RoleName.OWNER.value) for doc in documents]


async def get_accessible_document(
    session: AsyncSession,
    user: User,
    document_id: int,
) -> tuple[Document, DocumentAccess]:
    """Fetch a document and the user's access entry if the user has access.

    Args:
        session: Active asynchronous database session.
        user: Authenticated user.
        document_id: Target document ID.

    Returns:
        Tuple of (Document, DocumentAccess).

    Raises:
        DocumentNotFoundError: If document does not exist or user has no access.
    """
    stmt = (
        select(Document, DocumentAccess)
        .join(DocumentAccess, DocumentAccess.document_id == Document.id)
        .where(
            and_(
                Document.id == document_id,
                DocumentAccess.user_id == user.id,
            )
        )
        .options(
            selectinload(Document.access_entries).selectinload(DocumentAccess.user),
            selectinload(DocumentAccess.role),
        )
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        raise DocumentNotFoundError("Документ не найден или у вас нет к нему доступа.")

    return row[0], row[1]


async def delete_owned_document(session: AsyncSession, user: User, document_id: int) -> None:
    """Delete a document from both database and filesystem (owner only).

    Args:
        session: Active asynchronous database session.
        user: Authenticated user requesting deletion.
        document_id: Target document ID.

    Raises:
        DocumentNotFoundError: If document is not found.
        DocumentPermissionError: If the user is not the owner of the document.
    """
    document, access = await get_accessible_document(session, user, document_id)
    if access.role.name != RoleName.OWNER.value:
        raise DocumentPermissionError("Удалять файл может только его владелец.")

    disk_path = resolve_disk_path(document.file_path)

    await session.delete(document)
    await session.commit()

    try:
        disk_path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not delete file on disk %s: %s", disk_path, exc)

    logger.info("User id=%s deleted document id=%s", user.id, document_id)


async def mark_document_active(session: AsyncSession, user: User, document_id: int) -> None:
    """Mark the user as actively working on the specified document and refresh heartbeat.

    Args:
        session: Active asynchronous database session.
        user: Authenticated user.
        document_id: Target document ID.
    """
    _, access = await get_accessible_document(session, user, document_id)
    access.is_editing_now = True
    access.last_active_at = datetime.now(timezone.utc)
    await session.commit()


async def mark_document_closed(session: AsyncSession, user: User, document_id: int) -> None:
    """Mark the user as no longer working on the specified document.

    Args:
        session: Active asynchronous database session.
        user: Authenticated user.
        document_id: Target document ID.
    """
    stmt = (
        update(DocumentAccess)
        .where(
            and_(
                DocumentAccess.user_id == user.id,
                DocumentAccess.document_id == document_id,
            )
        )
        .values(is_editing_now=False)
    )
    await session.execute(stmt)
    await session.commit()


async def close_all_user_documents(session: AsyncSession, user_id: int) -> None:
    """Reset active editing status across all documents for a user (e.g., on logout).

    Args:
        session: Active asynchronous database session.
        user_id: Primary key of the user logging out.
    """
    stmt = (
        update(DocumentAccess)
        .where(
            and_(
                DocumentAccess.user_id == user_id,
                DocumentAccess.is_editing_now.is_(True),
            )
        )
        .values(is_editing_now=False)
    )
    await session.execute(stmt)
    await session.commit()