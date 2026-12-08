"""ORM models representing the application database schema."""

from datetime import datetime
from enum import Enum

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship

from share_doc.db.base import Base


class RoleName(str, Enum):
    """Predefined document access roles."""

    OWNER = "owner"
    EDITOR = "editor"
    VIEWER = "viewer"


class NotificationEventType(str, Enum):
    """Types of access-related notification events."""

    ACCESS_GRANTED = "access_granted"
    ROLE_CHANGED = "role_changed"
    ACCESS_REVOKED = "access_revoked"


class User(Base):
    """Application user entity.

    Attributes:
        id: Primary key identifier.
        username: Unique login name.
        email: Unique email address.
        full_name: User's full display name.
        hashed_password: Password hash.
        created_at: Timestamp of account creation.
    """

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    hashed_password: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    access_entries: Mapped[list["DocumentAccess"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    received_notifications: Mapped[list["Notification"]] = relationship(
        foreign_keys="Notification.recipient_id",
        back_populates="recipient",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        """Return a developer-friendly string representation."""
        return f"<User(id={self.id}, username={self.username!r})>"


class Document(Base):
    """Collaborative document (file) entity.

    Attributes:
        id: Primary key identifier.
        file_path: Storage path to the underlying document file.
        title: Human-readable document name.
        created_at: Timestamp when the document was created in the app.
        updated_at: Timestamp of the last modification.
    """

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    file_path: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    collaboration_state: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    access_entries: Mapped[list["DocumentAccess"]] = relationship(
        back_populates="document",
        cascade="all, delete-orphan",
    )

    def __repr__(self) -> str:
        """Return a developer-friendly string representation."""
        return f"<Document(id={self.id}, title={self.title!r})>"


class Role(Base):
    """Lookup table for access roles (owner, editor, viewer).

    Attributes:
        id: Primary key identifier.
        name: Unique role identifier name.
    """

    __tablename__ = "roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)

    def __repr__(self) -> str:
        """Return a developer-friendly string representation."""
        return f"<Role(id={self.id}, name={self.name!r})>"


class DocumentAccess(Base):
    """Access matrix linking users, documents, roles, and active editing state.

    Attributes:
        id: Primary key identifier.
        user_id: Foreign key referencing the user.
        document_id: Foreign key referencing the document.
        role_id: Foreign key referencing the assigned role.
        is_editing_now: Indicates whether the user is currently working on the document.
    """

    __tablename__ = "document_access"
    __table_args__ = (
        UniqueConstraint("user_id", "document_id", name="uq_document_access_user_document"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    role_id: Mapped[int] = mapped_column(
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
    )
    is_editing_now: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
    )
    last_active_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    user: Mapped["User"] = relationship(back_populates="access_entries")
    document: Mapped["Document"] = relationship(back_populates="access_entries")
    role: Mapped["Role"] = relationship()

    def __repr__(self) -> str:
        """Return a developer-friendly string representation."""
        return (
            f"<DocumentAccess(user_id={self.user_id}, "
            f"document_id={self.document_id}, role_id={self.role_id})>"
        )


class Notification(Base):
    """Audit notification sent to a user when their document access changes.

    Attributes:
        id: Primary key identifier.
        recipient_id: User receiving the notification.
        actor_id: User who performed the action (nullable if actor is deleted).
        document_id: Affected document (nullable if document is deleted).
        role_id: Role assigned during the event (nullable on revocation).
        event_type: Kind of access change event.
        is_read: Whether the recipient has read the notification.
        created_at: Timestamp when the event occurred.
    """

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    recipient_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    actor_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    document_id: Mapped[int | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    role_id: Mapped[int | None] = mapped_column(
        ForeignKey("roles.id", ondelete="SET NULL"),
        nullable=True,
    )
    event_type: Mapped[NotificationEventType] = mapped_column(
        SQLEnum(NotificationEventType, native_enum=False, length=50),
        nullable=False,
    )
    is_read: Mapped[bool] = mapped_column(
        Boolean,
        default=False,
        server_default="false",
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    recipient: Mapped["User"] = relationship(
        foreign_keys=[recipient_id],
        back_populates="received_notifications",
    )
    actor: Mapped["User | None"] = relationship(foreign_keys=[actor_id])
    document: Mapped["Document | None"] = relationship()
    role: Mapped["Role | None"] = relationship()

    def __repr__(self) -> str:
        """Return a developer-friendly string representation."""
        return (
            f"<Notification(id={self.id}, recipient_id={self.recipient_id}, "
            f"event_type={self.event_type.value!r})>"
        )
