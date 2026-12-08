"""REST API endpoints for documents, search, access control, and ownership transfer."""

import asyncio
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncSession

from share_doc.api.deps import get_current_user, get_optional_current_user
from share_doc.core.exceptions import (
    AccessAlreadyExistsError,
    DocumentConflictError,
    DocumentNotFoundError,
    DocumentPermissionError,
    FileTooLargeError,
    InvalidDocumentError,
    UserNotFoundError,
)
from share_doc.db.models import User
from share_doc.db.session import get_db_session
from share_doc.schemas.document import (
    DocumentAccessListResponse,
    DocumentItemSchema,
    DocumentListResponse,
    GrantAccessRequest,
    SaveAsDocumentRequest,
    SaveDocumentRequest,
    TransferOwnershipRequest,
    UpdateAccessRoleRequest,
    UserSearchItemSchema,
)
from share_doc.services.collaborative_docx import export_docx
from share_doc.services.document import (
    collaboration_enabled,
    delete_owned_document,
    get_accessible_document,
    get_document_access_list,
    grant_document_access,
    list_workspace_documents,
    mark_document_active,
    mark_document_closed,
    read_collaboration_snapshot,
    require_document_owner,
    resolve_disk_path,
    revoke_collaborator_access,
    save_document_as,
    save_document_changes,
    search_users_for_access,
    start_document_collaboration,
    transfer_document_ownership,
    update_collaborator_role,
    upload_docx_document,
)
from share_doc.services.docx_parser import render_first_page_svg

router = APIRouter(prefix="/api/documents", tags=["Documents"])

DOCX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)


@router.get("", response_model=DocumentListResponse)
async def get_documents(
    search: str | None = Query(default=None, max_length=128),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentListResponse:
    """Return owned files and shared sections grouped by owner, filtered by search."""
    return await list_workspace_documents(session, current_user, search=search)


@router.get("/users/search", response_model=list[UserSearchItemSchema])
async def search_users(
    q: str = Query(..., min_length=1, max_length=128),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> list[UserSearchItemSchema]:
    """Search users by login or email when granting document access."""
    return await search_users_for_access(session, current_user, q)


@router.post(
    "/upload",
    response_model=DocumentItemSchema,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentItemSchema:
    """Upload a .docx file (up to 10 MB) into the user's storage folder."""
    try:
        return await upload_docx_document(session, current_user, file)
    except FileTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except InvalidDocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


@router.get("/{document_id}/thumbnail")
async def get_document_thumbnail(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Return an SVG preview icon of the document's first page."""
    try:
        document, _ = await get_accessible_document(session, current_user, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    svg_markup = render_first_page_svg(resolve_disk_path(document.file_path))
    return Response(
        content=svg_markup,
        media_type="image/svg+xml",
        headers={"Cache-Control": "private, max-age=60"},
    )


@router.get("/{document_id}/content")
async def get_document_content(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> FileResponse:
    """Stream the raw .docx file for authorized users (reader view or download)."""
    try:
        document, _ = await get_accessible_document(session, current_user, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    if await collaboration_enabled(session, document_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Документ открыт в совместном режиме. Обновите страницу.",
        )

    disk_path = resolve_disk_path(document.file_path)
    if not disk_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Файл документа отсутствует на диске.",
        )

    return FileResponse(
        path=disk_path,
        media_type=DOCX_MEDIA_TYPE,
        filename=document.title,
    )


@router.get("/{document_id}/access", response_model=DocumentAccessListResponse)
async def list_document_access(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentAccessListResponse:
    """Get the list of users and roles with access to the document (owner only)."""
    try:
        return await get_document_access_list(session, current_user, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.post("/{document_id}/access", response_model=DocumentAccessListResponse)
async def grant_access(
    document_id: int,
    payload: GrantAccessRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentAccessListResponse:
    """Grant 'editor' or 'viewer' access to a user by login or email (owner only)."""
    try:
        return await grant_document_access(
            session,
            current_user,
            document_id,
            payload.identifier,
            payload.role,
        )
    except (DocumentNotFoundError, UserNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except AccessAlreadyExistsError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.patch(
    "/{document_id}/access/{target_user_id}",
    response_model=DocumentAccessListResponse,
)
async def change_user_role(
    document_id: int,
    target_user_id: int,
    payload: UpdateAccessRoleRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentAccessListResponse:
    """Update a collaborator's role on the document (owner only)."""
    try:
        return await update_collaborator_role(
            session,
            current_user,
            document_id,
            target_user_id,
            payload.role,
        )
    except (DocumentNotFoundError, UserNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.delete(
    "/{document_id}/access/{target_user_id}",
    response_model=DocumentAccessListResponse,
)
async def revoke_access(
    document_id: int,
    target_user_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentAccessListResponse:
    """Remove a collaborator's access to the document (owner only)."""
    try:
        return await revoke_collaborator_access(
            session,
            current_user,
            document_id,
            target_user_id,
        )
    except (DocumentNotFoundError, UserNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc


@router.post("/{document_id}/transfer-ownership", status_code=status.HTTP_204_NO_CONTENT)
async def transfer_ownership(
    document_id: int,
    payload: TransferOwnershipRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Transfer ownership of the document to another user and move the file on disk."""
    try:
        await transfer_document_ownership(
            session,
            current_user,
            document_id,
            payload.target_user_id,
        )
    except (DocumentNotFoundError, UserNotFoundError) as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except InvalidDocumentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{document_id}/heartbeat", status_code=status.HTTP_204_NO_CONTENT)
async def document_heartbeat(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Refresh presence and tell a previously opened reader about collaborative mode."""
    try:
        await mark_document_active(session, current_user, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    collaborative = await collaboration_enabled(session, document_id)
    headers = {"X-ShareDoc-Collaborative": "true"} if collaborative else None
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=headers)


@router.post("/{document_id}/close", status_code=status.HTTP_204_NO_CONTENT)
async def close_document(
    document_id: int,
    current_user: User | None = Depends(get_optional_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Mark that the user stopped working on the document (supports sendBeacon)."""
    if current_user is not None:
        await mark_document_closed(session, current_user, document_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Delete an owned document from database and storage."""
    try:
        await delete_owned_document(session, current_user, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.get("/{document_id}/download")
async def download_document(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Download the .docx file as an attachment (strictly owner only)."""
    try:
        document, _ = await require_document_owner(session, current_user, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc

    disk_path = resolve_disk_path(document.file_path)
    if not disk_path.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Файл документа отсутствует на диске.",
        )

    state = await read_collaboration_snapshot(session, document_id)
    if state is not None:
        try:
            contents = await asyncio.to_thread(export_docx, disk_path, state)
        except InvalidDocumentError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return Response(
            content=contents,
            media_type=DOCX_MEDIA_TYPE,
            headers={
                "Content-Disposition": f"attachment; filename*=UTF-8''{quote(document.title)}"
            },
        )

    return FileResponse(
        path=disk_path,
        media_type=DOCX_MEDIA_TYPE,
        filename=document.title,
    )


@router.post("/{document_id}/collaboration", status_code=status.HTTP_204_NO_CONTENT)
async def enable_collaboration(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Let the owner activate the collaborative editor for a supported Word file."""
    try:
        await start_document_collaboration(session, current_user, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except InvalidDocumentError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.put("/{document_id}/save", response_model=DocumentItemSchema)
async def save_document(
    document_id: int,
    payload: SaveDocumentRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentItemSchema:
    """Save text edits into the current .docx file (owner and editor only)."""
    try:
        return await save_document_changes(session, current_user, document_id, payload)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except DocumentConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except InvalidDocumentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post(
    "/{document_id}/save-as",
    response_model=DocumentItemSchema,
    status_code=status.HTTP_201_CREATED,
)
async def save_document_as_copy(
    document_id: int,
    payload: SaveAsDocumentRequest,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentItemSchema:
    """Save current document with edits as a new file in owner's workspace (owner only)."""
    try:
        return await save_document_as(session, current_user, document_id, payload)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except InvalidDocumentError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
