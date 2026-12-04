"""REST API endpoints for document upload, listing, preview, presence, and deletion."""

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession
from fastapi.responses import FileResponse

from share_doc.api.deps import get_current_user, get_optional_current_user
from share_doc.core.exceptions import (
    DocumentNotFoundError,
    DocumentPermissionError,
    FileTooLargeError,
    InvalidDocumentError,
)
from share_doc.db.models import User
from share_doc.db.session import get_db_session
from share_doc.schemas.document import DocumentItemSchema, DocumentListResponse
from share_doc.services.document import (
    delete_owned_document,
    get_accessible_document,
    list_owned_documents,
    mark_document_active,
    mark_document_closed,
    resolve_disk_path,
    upload_docx_document,
)
from share_doc.services.docx_parser import render_first_page_svg

router = APIRouter(prefix="/api/documents", tags=["Documents"])


@router.get("", response_model=DocumentListResponse)
async def get_documents(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> DocumentListResponse:
    """Return the list of documents owned by the authenticated user."""
    my_files = await list_owned_documents(session, current_user)
    return DocumentListResponse(my_files=my_files)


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


@router.post("/{document_id}/heartbeat", status_code=status.HTTP_204_NO_CONTENT)
async def document_heartbeat(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Refresh active editing status while the user has the document open."""
    try:
        await mark_document_active(session, current_user, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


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

DOCX_MEDIA_TYPE = (
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
)


@router.get("/{document_id}/content")
async def get_document_content(
    document_id: int,
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> FileResponse:
    """Stream the raw .docx file for authorized users (reader view or download).

    Args:
        document_id: Target document primary key.
        current_user: Authenticated user.
        session: Active database session.

    Returns:
        FileResponse containing the binary .docx document.
    """
    try:
        document, _ = await get_accessible_document(session, current_user, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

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