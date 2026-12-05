"""Business logic for creating, listing, and marking user notifications as read."""

from sqlalchemy import and_, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from share_doc.db.models import Notification, NotificationEventType, RoleName
from share_doc.schemas.document import NotificationItemSchema, NotificationListResponse

ROLE_LABELS_RU: dict[str, str] = {
    RoleName.OWNER.value: "Владелец",
    RoleName.EDITOR.value: "Редактор",
    RoleName.VIEWER.value: "Зритель",
}


async def create_access_notification(
    session: AsyncSession,
    *,
    recipient_id: int,
    actor_id: int,
    document_id: int,
    event_type: NotificationEventType,
    role_id: int | None = None,
) -> None:
    """Add an access change notification to the current database transaction.

    Args:
        session: Active asynchronous database session.
        recipient_id: User receiving the notification.
        actor_id: User who performed the action.
        document_id: Affected document ID.
        event_type: Type of access event.
        role_id: Optional role ID associated with the event.
    """
    notification = Notification(
        recipient_id=recipient_id,
        actor_id=actor_id,
        document_id=document_id,
        role_id=role_id,
        event_type=event_type,
        is_read=False,
    )
    session.add(notification)


def _format_notification_message(notification: Notification) -> str:
    """Build a human-readable Russian description of the notification event.

    Args:
        notification: Notification ORM instance with loaded relationships.

    Returns:
        Formatted Russian message string.
    """
    actor_label = (
        f"@{notification.actor.username} ({notification.actor.full_name})"
        if notification.actor is not None
        else "Пользователь"
    )
    doc_label = (
        f"«{notification.document.title}»"
        if notification.document is not None
        else "удалённому файлу"
    )
    role_code = notification.role.name if notification.role is not None else ""
    role_ru = ROLE_LABELS_RU.get(role_code, role_code)

    if notification.event_type == NotificationEventType.ACCESS_GRANTED:
        return f"{actor_label} выдал вам доступ к файлу {doc_label} с ролью «{role_ru}»."

    if notification.event_type == NotificationEventType.ROLE_CHANGED:
        if role_code == RoleName.OWNER.value:
            return f"{actor_label} передал вам права владельца на файл {doc_label}."
        return f"{actor_label} изменил вашу роль в файле {doc_label} на «{role_ru}»."

    if notification.event_type == NotificationEventType.ACCESS_REVOKED:
        return f"{actor_label} отозвал у вас доступ к файлу {doc_label}."

    return f"{actor_label} обновил права доступа к файлу {doc_label}."


async def list_user_notifications(
    session: AsyncSession,
    user_id: int,
) -> NotificationListResponse:
    """Fetch recent notifications and unread count for a user.

    Args:
        session: Active asynchronous database session.
        user_id: Recipient user ID.

    Returns:
        NotificationListResponse with unread count and serialized notification items.
    """
    unread_stmt = select(func.count(Notification.id)).where(
        and_(
            Notification.recipient_id == user_id,
            Notification.is_read.is_(False),
        )
    )
    unread_count = int((await session.execute(unread_stmt)).scalar_one() or 0)

    stmt = (
        select(Notification)
        .where(Notification.recipient_id == user_id)
        .options(
            selectinload(Notification.actor),
            selectinload(Notification.document),
            selectinload(Notification.role),
        )
        .order_by(Notification.created_at.desc())
        .limit(50)
    )
    notifications = (await session.execute(stmt)).scalars().all()

    items = [
        NotificationItemSchema(
            id=n.id,
            event_type=n.event_type.value,
            actor_username=n.actor.username if n.actor else None,
            actor_full_name=n.actor.full_name if n.actor else None,
            document_id=n.document_id,
            document_title=n.document.title if n.document else None,
            role_name=n.role.name if n.role else None,
            message=_format_notification_message(n),
            is_read=n.is_read,
            created_at=n.created_at,
        )
        for n in notifications
    ]

    return NotificationListResponse(unread_count=unread_count, items=items)


async def mark_all_notifications_read(session: AsyncSession, user_id: int) -> None:
    """Mark all unread notifications for the given user as read.

    Args:
        session: Active asynchronous database session.
        user_id: Recipient user ID.
    """
    stmt = (
        update(Notification)
        .where(
            and_(
                Notification.recipient_id == user_id,
                Notification.is_read.is_(False),
            )
        )
        .values(is_read=True)
    )
    await session.execute(stmt)
    await session.commit()