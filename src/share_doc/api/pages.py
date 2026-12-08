"""HTML page routes rendered with Jinja2 templates."""

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession

from share_doc.api.deps import get_optional_current_user
from share_doc.core.exceptions import DocumentNotFoundError
from share_doc.db.models import User
from share_doc.db.session import get_db_session
from share_doc.services.auth import build_user_response
from share_doc.services.document import (
    get_accessible_document,
    mark_document_active,
    prepare_shared_document,
    resolve_disk_path,
)

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(include_in_schema=False)


@router.get("/login")
async def login_page(
    request: Request,
    current_user: User | None = Depends(get_optional_current_user),
) -> Response:
    """Render the login and registration page, or redirect if already signed in."""
    if current_user is not None:
        return RedirectResponse(url="/", status_code=status.HTTP_302_FOUND)

    return templates.TemplateResponse(request=request, name="auth.html", context={})


@router.get("/")
async def main_page(
    request: Request,
    current_user: User | None = Depends(get_optional_current_user),
) -> Response:
    """Render the main workspace page for authenticated users."""
    if current_user is None:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    user_data = build_user_response(current_user)
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"user": user_data},
    )


@router.get("/documents/{document_id}")
async def reader_page(
    document_id: int,
    request: Request,
    current_user: User | None = Depends(get_optional_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Open a DOCX document in styled page reader mode and mark the user as active.

    Args:
        document_id: Target document primary key.
        request: Incoming FastAPI request.
        current_user: Optional authenticated user.
        session: Active database session.

    Returns:
        Rendered reader HTML page or redirect to /login.
    """
    if current_user is None:
        return RedirectResponse(url="/login", status_code=status.HTTP_302_FOUND)

    try:
        document, access = await get_accessible_document(session, current_user, document_id)
        if not resolve_disk_path(document.file_path).is_file():
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Файл документа не найден на диске.",
            )
        collaborative = await prepare_shared_document(session, document)
        await mark_document_active(session, current_user, document_id)
    except DocumentNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    role_name = access.role.name
    user_data = build_user_response(current_user)
    return templates.TemplateResponse(
        request=request,
        name="reader.html",
        headers={"Cache-Control": "no-store"},
        context={
            "user": user_data,
            "document": document,
            "user_role": role_name,
            "is_owner": role_name == "owner",
            "can_edit": role_name in ("owner", "editor"),
            "collaborative": collaborative,
        },
    )
