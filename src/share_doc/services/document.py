"""Business logic for documents, workspace sections, search, and access control."""

import asyncio
import logging
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from share_doc.core.config import settings
from share_doc.core.exceptions import (
    AccessAlreadyExistsError,
    DocumentConflictError,
    DocumentNotFoundError,
    DocumentPermissionError,
    FileTooLargeError,
    InvalidDocumentError,
    UserNotFoundError,
)
from share_doc.core.security import get_avatar_color
from share_doc.db.models import (
    Document,
    DocumentAccess,
    NotificationEventType,
    Role,
    RoleName,
    User,
)
from share_doc.schemas.document import (
    AccessEntrySchema,
    ActiveCollaboratorSchema,
    DocumentAccessListResponse,
    DocumentItemSchema,
    DocumentListResponse,
    SaveAsDocumentRequest,
    SaveDocumentRequest,
    SharedOwnerSectionSchema,
    UserSearchItemSchema,
)
from share_doc.services.collaborative_docx import export_docx, import_docx
from share_doc.services.docx_parser import apply_text_changes_to_docx, validate_docx_bytes
from share_doc.services.notification import create_access_notification

logger = logging.getLogger(__name__)

CHUNK_SIZE = 1024 * 1024  # 1 МБ
UNSAFE_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _sanitize_docx_filename(raw_name: str | None) -> str:
    """Sanitize an uploaded filename while preserving Cyrillic and Latin characters."""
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
    """Resolve a non-colliding file path inside a user's storage directory."""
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
    """Convert a POSIX relative path stored in DB into a local filesystem Path."""
    return Path(stored_path)


async def _get_role_by_name(session: AsyncSession, role_name: str) -> Role:
    """Fetch a Role entity by name."""
    res = await session.execute(select(Role).where(Role.name == role_name))
    role = res.scalar_one_or_none()
    if role is None:
        raise RuntimeError(f"В таблице roles отсутствует роль {role_name!r}.")
    return role


async def cleanup_stale_presence(session: AsyncSession) -> None:
    """Reset is_editing_now for sessions whose heartbeat has expired."""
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


def _find_owner_user(doc: Document) -> User | None:
    """Find the User who holds the 'owner' role on a loaded Document."""
    for entry in doc.access_entries:
        if entry.role is not None and entry.role.name == RoleName.OWNER.value:
            return entry.user
    return None


def _serialize_document(doc: Document, current_user_role: str) -> DocumentItemSchema:
    """Serialize a Document ORM object with its active collaborators and owner info."""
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

    owner_user = _find_owner_user(doc)
    owner_username = owner_user.username if owner_user is not None else "unknown"

    return DocumentItemSchema(
        id=doc.id,
        title=doc.title,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
        role=current_user_role,
        is_owner=(current_user_role == RoleName.OWNER.value),
        owner_username=owner_username,
        thumbnail_url=f"/api/documents/{doc.id}/thumbnail",
        active_users=active_users,
    )


async def upload_docx_document(
    session: AsyncSession,
    user: User,
    upload_file: UploadFile,
) -> DocumentItemSchema:
    """Validate, store on disk, and register a newly uploaded DOCX document."""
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

    owner_role = await _get_role_by_name(session, RoleName.OWNER.value)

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
        .options(
            selectinload(Document.access_entries).selectinload(DocumentAccess.user),
            selectinload(Document.access_entries).selectinload(DocumentAccess.role),
        )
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


async def list_workspace_documents(
    session: AsyncSession,
    user: User,
    search: str | None = None,
) -> DocumentListResponse:
    """List owned documents and shared documents grouped by owner, with optional search.

    Args:
        session: Active asynchronous database session.
        user: Authenticated user.
        search: Optional case-insensitive search substring for document title or owner.

    Returns:
        DocumentListResponse containing 'my_files' and 'shared_sections'.
    """
    await cleanup_stale_presence(session)

    stmt = (
        select(Document, Role.name)
        .join(DocumentAccess, DocumentAccess.document_id == Document.id)
        .join(Role, Role.id == DocumentAccess.role_id)
        .where(DocumentAccess.user_id == user.id)
        .options(
            selectinload(Document.access_entries).selectinload(DocumentAccess.user),
            selectinload(Document.access_entries).selectinload(DocumentAccess.role),
        )
        .order_by(Document.updated_at.desc())
    )
    rows = (await session.execute(stmt)).all()

    query = search.strip().lower() if search else ""
    my_files: list[DocumentItemSchema] = []
    shared_by_owner: dict[int, SharedOwnerSectionSchema] = {}

    for doc, current_role_name in rows:
        owner_user = _find_owner_user(doc)
        owner_username = owner_user.username if owner_user else "unknown"
        owner_full_name = owner_user.full_name if owner_user else ""

        if query:
            matches_title = query in doc.title.lower()
            matches_owner = (
                query in owner_username.lower() or query in owner_full_name.lower()
            )
            if not (matches_title or matches_owner):
                continue

        item = _serialize_document(doc, current_role_name)

        if current_role_name == RoleName.OWNER.value:
            my_files.append(item)
        elif owner_user is not None:
            section = shared_by_owner.get(owner_user.id)
            if section is None:
                section = SharedOwnerSectionSchema(
                    owner_id=owner_user.id,
                    owner_username=owner_user.username,
                    owner_full_name=owner_user.full_name,
                    section_title=f"Файлы {owner_user.username}",
                    files=[],
                )
                shared_by_owner[owner_user.id] = section
            section.files.append(item)

    shared_sections = sorted(
        shared_by_owner.values(),
        key=lambda s: s.owner_username.lower(),
    )
    return DocumentListResponse(my_files=my_files, shared_sections=shared_sections)


async def get_accessible_document(
    session: AsyncSession,
    user: User,
    document_id: int,
) -> tuple[Document, DocumentAccess]:
    """Fetch a document and the user's access entry if the user has access."""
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
            selectinload(Document.access_entries).selectinload(DocumentAccess.role),
            selectinload(DocumentAccess.role),
        )
    )
    row = (await session.execute(stmt)).first()
    if row is None:
        raise DocumentNotFoundError("Документ не найден или у вас нет к нему доступа.")

    return row[0], row[1]


async def _require_document_owner(
    session: AsyncSession,
    user: User,
    document_id: int,
) -> tuple[Document, DocumentAccess]:
    """Ensure the requesting user is the owner of the document."""
    document, access = await get_accessible_document(session, user, document_id)
    if access.role.name != RoleName.OWNER.value:
        raise DocumentPermissionError("Управлять доступом может только владелец файла.")
    return document, access


async def search_users_for_access(
    session: AsyncSession,
    current_user: User,
    query: str,
) -> list[UserSearchItemSchema]:
    """Search users by username or email prefix/substring (excluding the current user)."""
    cleaned = query.strip().lower()
    if not cleaned:
        return []

    pattern = f"%{cleaned}%"
    stmt = (
        select(User)
        .where(
            and_(
                User.id != current_user.id,
                or_(
                    func.lower(User.username).like(pattern),
                    func.lower(User.email).like(pattern),
                ),
            )
        )
        .order_by(User.username.asc())
        .limit(10)
    )
    users = (await session.execute(stmt)).scalars().all()
    return [
        UserSearchItemSchema(
            id=u.id,
            username=u.username,
            email=u.email,
            full_name=u.full_name,
            avatar_letter=u.username[0].upper(),
            avatar_color=get_avatar_color(u.username),
        )
        for u in users
    ]


async def get_document_access_list(
    session: AsyncSession,
    user: User,
    document_id: int,
) -> DocumentAccessListResponse:
    """Return all users who have access to the document along with their roles (owner only)."""
    document, _ = await _require_document_owner(session, user, document_id)
    cutoff = datetime.now(timezone.utc) - timedelta(seconds=settings.presence_timeout_seconds)

    role_priority = {
        RoleName.OWNER.value: 0,
        RoleName.EDITOR.value: 1,
        RoleName.VIEWER.value: 2,
    }
    sorted_entries = sorted(
        document.access_entries,
        key=lambda e: (
            role_priority.get(e.role.name if e.role else "", 99),
            e.user.username.lower() if e.user else "",
        ),
    )

    entries: list[AccessEntrySchema] = []
    for entry in sorted_entries:
        if entry.user is None or entry.role is None:
            continue
        is_fresh = entry.last_active_at is not None and entry.last_active_at >= cutoff
        entries.append(
            AccessEntrySchema(
                user_id=entry.user.id,
                username=entry.user.username,
                email=entry.user.email,
                full_name=entry.user.full_name,
                avatar_letter=entry.user.username[0].upper(),
                avatar_color=get_avatar_color(entry.user.username),
                role=entry.role.name,
                is_editing_now=bool(entry.is_editing_now and is_fresh),
            )
        )

    return DocumentAccessListResponse(
        document_id=document.id,
        document_title=document.title,
        entries=entries,
    )


async def grant_document_access(
    session: AsyncSession,
    owner: User,
    document_id: int,
    identifier: str,
    role_name: str,
) -> DocumentAccessListResponse:
    """Grant a role ('editor' or 'viewer') to a user found by username or email."""
    document, _ = await _require_document_owner(session, owner, document_id)
    cleaned_id = identifier.strip().lower()

    user_stmt = select(User).where(
        or_(
            func.lower(User.username) == cleaned_id,
            func.lower(User.email) == cleaned_id,
        )
    )
    target_user = (await session.execute(user_stmt)).scalar_one_or_none()
    if target_user is None:
        raise UserNotFoundError("Пользователь с таким логином или почтой не найден.")

    if target_user.id == owner.id:
        raise DocumentPermissionError("Вы уже являетесь владельцем этого файла.")

    for existing in document.access_entries:
        if existing.user_id == target_user.id:
            raise AccessAlreadyExistsError(
                f"У пользователя @{target_user.username} уже есть доступ к файлу."
            )

    target_role = await _get_role_by_name(session, role_name)
    new_access = DocumentAccess(
        user_id=target_user.id,
        document_id=document.id,
        role_id=target_role.id,
        is_editing_now=False,
    )
    session.add(new_access)

    await create_access_notification(
        session,
        recipient_id=target_user.id,
        actor_id=owner.id,
        document_id=document.id,
        event_type=NotificationEventType.ACCESS_GRANTED,
        role_id=target_role.id,
    )
    await session.commit()
    await session.refresh(document)

    logger.info(
        "Owner id=%s granted role=%s on doc id=%s to user id=%s",
        owner.id,
        role_name,
        document.id,
        target_user.id,
    )
    return await get_document_access_list(session, owner, document_id)


async def update_collaborator_role(
    session: AsyncSession,
    owner: User,
    document_id: int,
    target_user_id: int,
    new_role_name: str,
) -> DocumentAccessListResponse:
    """Change an existing collaborator's role ('editor' <-> 'viewer')."""
    document, _ = await _require_document_owner(session, owner, document_id)

    if target_user_id == owner.id:
        raise DocumentPermissionError("Нельзя изменить собственную роль владельца.")

    target_entry: DocumentAccess | None = None
    for entry in document.access_entries:
        if entry.user_id == target_user_id:
            target_entry = entry
            break

    if target_entry is None:
        raise UserNotFoundError("У выбранного пользователя нет доступа к этому файлу.")

    new_role = await _get_role_by_name(session, new_role_name)
    if target_entry.role_id != new_role.id:
        target_entry.role_id = new_role.id
        await create_access_notification(
            session,
            recipient_id=target_user_id,
            actor_id=owner.id,
            document_id=document.id,
            event_type=NotificationEventType.ROLE_CHANGED,
            role_id=new_role.id,
        )
        await session.commit()

    return await get_document_access_list(session, owner, document_id)


async def revoke_collaborator_access(
    session: AsyncSession,
    owner: User,
    document_id: int,
    target_user_id: int,
) -> DocumentAccessListResponse:
    """Remove a user from the document's access list and send a revocation notification."""
    document, _ = await _require_document_owner(session, owner, document_id)

    if target_user_id == owner.id:
        raise DocumentPermissionError("Владелец не может исключить самого себя.")

    target_entry: DocumentAccess | None = None
    for entry in document.access_entries:
        if entry.user_id == target_user_id:
            target_entry = entry
            break

    if target_entry is None:
        raise UserNotFoundError("У выбранного пользователя нет доступа к этому файлу.")

    await session.delete(target_entry)
    if target_entry in document.access_entries:
        document.access_entries.remove(target_entry)
    await create_access_notification(
        session,
        recipient_id=target_user_id,
        actor_id=owner.id,
        document_id=document.id,
        event_type=NotificationEventType.ACCESS_REVOKED,
        role_id=None,
    )
    await session.commit()

    logger.info(
        "Owner id=%s revoked access on doc id=%s from user id=%s",
        owner.id,
        document.id,
        target_user_id,
    )
    return await get_document_access_list(session, owner, document_id)


async def transfer_document_ownership(
    session: AsyncSession,
    current_owner: User,
    document_id: int,
    target_user_id: int,
) -> None:
    """Transfer document ownership to another user and move the file on disk.

    Moves the physical .docx file into 'documents/user<target_user_id>/', downgrades
    the previous owner to 'editor', promotes the target user to 'owner', preserves
    all other access entries, and sends a notification.
    """
    document, owner_access = await _require_document_owner(session, current_owner, document_id)

    if target_user_id == current_owner.id:
        raise DocumentPermissionError("Вы уже являетесь владельцем этого файла.")

    target_user = (
        await session.execute(select(User).where(User.id == target_user_id))
    ).scalar_one_or_none()
    if target_user is None:
        raise UserNotFoundError("Выбранный пользователь не найден.")

    owner_role = await _get_role_by_name(session, RoleName.OWNER.value)
    editor_role = await _get_role_by_name(session, RoleName.EDITOR.value)

    target_access: DocumentAccess | None = None
    for entry in document.access_entries:
        if entry.user_id == target_user_id:
            target_access = entry
            break

    old_disk_path = resolve_disk_path(document.file_path)
    if not old_disk_path.is_file():
        raise InvalidDocumentError("Исходный файл документа не найден на сервере.")

    new_user_dir = Path(settings.storage_dir) / f"user{target_user.id}"
    new_user_dir.mkdir(parents=True, exist_ok=True)
    new_disk_path = _resolve_unique_path(new_user_dir, Path(document.title).name)

    shutil.move(str(old_disk_path), str(new_disk_path))

    try:
        document.file_path = new_disk_path.as_posix()
        document.title = new_disk_path.name

        owner_access.role_id = editor_role.id

        if target_access is not None:
            target_access.role_id = owner_role.id
        else:
            session.add(
                DocumentAccess(
                    user_id=target_user.id,
                    document_id=document.id,
                    role_id=owner_role.id,
                    is_editing_now=False,
                )
            )

        await create_access_notification(
            session,
            recipient_id=target_user.id,
            actor_id=current_owner.id,
            document_id=document.id,
            event_type=NotificationEventType.ROLE_CHANGED,
            role_id=owner_role.id,
        )
        await session.commit()
    except Exception:
        if new_disk_path.is_file() and not old_disk_path.exists():
            shutil.move(str(new_disk_path), str(old_disk_path))
        await session.rollback()
        raise

    logger.info(
        "Transferred ownership of doc id=%s from user id=%s to user id=%s (new path=%s)",
        document.id,
        current_owner.id,
        target_user.id,
        document.file_path,
    )


async def delete_owned_document(session: AsyncSession, user: User, document_id: int) -> None:
    """Delete a document from both database and filesystem (owner only)."""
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
    """Mark the user as actively working on the specified document and refresh heartbeat."""
    _, access = await get_accessible_document(session, user, document_id)
    access.is_editing_now = True
    access.last_active_at = datetime.now(timezone.utc)
    await session.commit()


async def mark_document_closed(session: AsyncSession, user: User, document_id: int) -> None:
    """Mark the user as no longer working on the specified document."""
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
    """Reset active editing status across all documents for a user (e.g., on logout)."""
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

async def require_document_owner(
    session: AsyncSession,
    user: User,
    document_id: int,
) -> tuple[Document, DocumentAccess]:
    """Public helper ensuring the requesting user is the owner of the document."""
    return await _require_document_owner(session, user, document_id)


async def collaboration_enabled(session: AsyncSession, document_id: int) -> bool:
    """Check whether a shared snapshot exists without loading the snapshot."""
    return bool(await session.scalar(
        select(Document.collaboration_state.is_not(None)).where(Document.id == document_id)
    ))


async def prepare_shared_document(session: AsyncSession, document: Document) -> bool:
    """Initialize a shared document from its latest saved DOCX if the format is supported."""
    if await collaboration_enabled(session, document.id):
        return True
    if len(document.access_entries) < 2:
        return False
    row = (await session.execute(
        select(Document.file_path, Document.collaboration_state.is_not(None).label("initialized"))
        .where(Document.id == document.id)
        .with_for_update()
    )).one_or_none()
    if row is None:
        raise DocumentNotFoundError("Документ не найден.")
    if not row.initialized:
        try:
            document.collaboration_state = await asyncio.to_thread(
                import_docx, resolve_disk_path(row.file_path)
            )
        except InvalidDocumentError as exc:
            logger.warning("Реалтайм отключён для файла id=%s: %s", document.id, exc)
            return False
    return True


async def read_collaboration_snapshot(session: AsyncSession, document_id: int) -> bytes | None:
    """Read the most recent committed snapshot of a document."""
    return await session.scalar(
        select(Document.collaboration_state).where(Document.id == document_id)
    )


async def save_document_changes(
    session: AsyncSession,
    user: User,
    document_id: int,
    payload: SaveDocumentRequest,
) -> DocumentItemSchema:
    """Save text edits into the current document (allowed for owner and editor).

    Args:
        session: Active asynchronous database session.
        user: Authenticated user saving the document.
        document_id: Target document primary key.
        payload: Edited paragraphs and tables.

    Returns:
        Updated DocumentItemSchema.

    Raises:
        DocumentPermissionError: If the user is only a viewer.
    """
    document, access = await get_accessible_document(session, user, document_id)
    role_name = access.role.name
    if role_name not in (RoleName.OWNER.value, RoleName.EDITOR.value):
        raise DocumentPermissionError(
            "Редактировать и сохранять файл могут только владелец и редактор."
        )

    state = await session.scalar(
        select(Document.collaboration_state).where(Document.id == document_id).with_for_update()
    )
    if state is not None:
        raise DocumentConflictError("Документ открыт в совместном режиме. Обновите страницу.")

    disk_path = resolve_disk_path(document.file_path)
    apply_text_changes_to_docx(
        source_path=disk_path,
        target_path=disk_path,
        paragraphs=payload.paragraphs,
        tables=payload.tables,
        formatted_paragraphs=payload.formatted_paragraphs,
        formatted_tables=payload.formatted_tables,
        paragraph_alignments=payload.paragraph_alignments,
        paragraph_styles=payload.paragraph_styles,
    )

    now = datetime.now(timezone.utc)
    document.updated_at = now
    access.is_editing_now = True
    access.last_active_at = now
    await session.commit()

    logger.info("User id=%s saved changes to document id=%s", user.id, document.id)
    return _serialize_document(document, role_name)


async def save_document_as(
    session: AsyncSession,
    owner: User,
    document_id: int,
    payload: SaveAsDocumentRequest,
) -> DocumentItemSchema:
    """Save current document with edits as a new file in the owner's storage (owner only).

    Args:
        session: Active asynchronous database session.
        owner: Authenticated owner of the source document.
        document_id: Source document primary key.
        payload: Desired new filename, access inheritance flag, and edited content.

    Returns:
        DocumentItemSchema for the newly created document.
    """
    source_doc, _ = await _require_document_owner(session, owner, document_id)
    source_disk_path = resolve_disk_path(source_doc.file_path)

    raw_title = payload.new_title.strip()
    if not raw_title.lower().endswith(".docx"):
        raw_title = f"{raw_title}.docx"
    safe_filename = _sanitize_docx_filename(raw_title)

    user_dir = Path(settings.storage_dir) / f"user{owner.id}"
    user_dir.mkdir(parents=True, exist_ok=True)
    new_disk_path = _resolve_unique_path(user_dir, safe_filename)

    state = await read_collaboration_snapshot(session, document_id)
    if state is None:
        apply_text_changes_to_docx(
            source_path=source_disk_path,
            target_path=new_disk_path,
            paragraphs=payload.paragraphs,
            tables=payload.tables,
            formatted_paragraphs=payload.formatted_paragraphs,
            formatted_tables=payload.formatted_tables,
            paragraph_alignments=payload.paragraph_alignments,
            paragraph_styles=payload.paragraph_styles,
        )
    else:
        contents = await asyncio.to_thread(export_docx, source_disk_path, state)
        while True:
            try:
                new_file = new_disk_path.open("xb")
                break
            except FileExistsError:
                new_disk_path = _resolve_unique_path(user_dir, safe_filename)
            except OSError as exc:
                raise InvalidDocumentError("Не удалось создать копию документа.") from exc
        try:
            with new_file:
                new_file.write(contents)
        except OSError as exc:
            new_disk_path.unlink(missing_ok=True)
            raise InvalidDocumentError("Не удалось записать копию документа.") from exc

    owner_role = await _get_role_by_name(session, RoleName.OWNER.value)

    try:
        new_doc = Document(
            file_path=new_disk_path.as_posix(),
            title=new_disk_path.name,
        )
        session.add(new_doc)
        await session.flush()

        session.add(
            DocumentAccess(
                user_id=owner.id,
                document_id=new_doc.id,
                role_id=owner_role.id,
                is_editing_now=False,
            )
        )

        if payload.inherit_access:
            for entry in source_doc.access_entries:
                if entry.user_id == owner.id:
                    continue
                session.add(
                    DocumentAccess(
                        user_id=entry.user_id,
                        document_id=new_doc.id,
                        role_id=entry.role_id,
                        is_editing_now=False,
                    )
                )
                await create_access_notification(
                    session,
                    recipient_id=entry.user_id,
                    actor_id=owner.id,
                    document_id=new_doc.id,
                    event_type=NotificationEventType.ACCESS_GRANTED,
                    role_id=entry.role_id,
                )

        await session.commit()
    except Exception:
        new_disk_path.unlink(missing_ok=True)
        await session.rollback()
        raise

    stmt = (
        select(Document)
        .where(Document.id == new_doc.id)
        .options(
            selectinload(Document.access_entries).selectinload(DocumentAccess.user),
            selectinload(Document.access_entries).selectinload(DocumentAccess.role),
        )
    )
    loaded_new_doc = (await session.execute(stmt)).scalar_one()

    logger.info(
        "Owner id=%s saved document id=%s as new document id=%s (inherit_access=%s)",
        owner.id,
        source_doc.id,
        loaded_new_doc.id,
        payload.inherit_access,
    )
    return _serialize_document(loaded_new_doc, RoleName.OWNER.value)
