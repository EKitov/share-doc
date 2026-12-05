"""REST API endpoints for user notifications."""

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from share_doc.api.deps import get_current_user
from share_doc.db.models import User
from share_doc.db.session import get_db_session
from share_doc.schemas.document import NotificationListResponse
from share_doc.services.notification import (
    list_user_notifications,
    mark_all_notifications_read,
)

router = APIRouter(prefix="/api/notifications", tags=["Notifications"])


@router.get("", response_model=NotificationListResponse)
async def get_notifications(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> NotificationListResponse:
    """Return recent access notifications and unread count for the current user."""
    return await list_user_notifications(session, current_user.id)


@router.post("/read-all", status_code=status.HTTP_204_NO_CONTENT)
async def read_all_notifications(
    current_user: User = Depends(get_current_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Mark all unread notifications of the current user as read."""
    await mark_all_notifications_read(session, current_user.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)