"""Pydantic schemas for documents, access control, workspace sections, and notifications."""

from datetime import datetime

from pydantic import BaseModel, Field


class ActiveCollaboratorSchema(BaseModel):
    """User currently working on a document."""

    id: int
    username: str
    full_name: str
    avatar_letter: str
    avatar_color: str


class DocumentItemSchema(BaseModel):
    """Document summary card shown in the workspace."""

    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    role: str
    is_owner: bool
    owner_username: str
    thumbnail_url: str
    active_users: list[ActiveCollaboratorSchema]


class SharedOwnerSectionSchema(BaseModel):
    """Collapsible section grouping foreign documents by their owner.

    Attributes:
        owner_id: Primary key of the files' owner.
        owner_username: Username of the owner.
        owner_full_name: Full name of the owner.
        section_title: Display title (e.g., 'Файлы alex_dev').
        files: List of documents owned by this user that the current user can access.
    """

    owner_id: int
    owner_username: str
    owner_full_name: str
    section_title: str
    files: list[DocumentItemSchema]


class DocumentListResponse(BaseModel):
    """Workspace response containing owned files and shared sections grouped by owner."""

    my_files: list[DocumentItemSchema]
    shared_sections: list[SharedOwnerSectionSchema]


class DocumentBlockSchema(BaseModel):
    """A single visual block inside the document reader."""

    kind: str
    text: str = ""
    rows: list[list[str]] = []


class UserSearchItemSchema(BaseModel):
    """User summary returned when searching users by login or email."""

    id: int
    username: str
    email: str
    full_name: str
    avatar_letter: str
    avatar_color: str


class AccessEntrySchema(BaseModel):
    """Single row in the document's access control list."""

    user_id: int
    username: str
    email: str
    full_name: str
    avatar_letter: str
    avatar_color: str
    role: str
    is_editing_now: bool


class DocumentAccessListResponse(BaseModel):
    """Full access list for a specific document."""

    document_id: int
    document_title: str
    entries: list[AccessEntrySchema]


class GrantAccessRequest(BaseModel):
    """Payload to grant document access to a user by login/email and role."""

    identifier: str = Field(..., min_length=1, max_length=255)
    role: str = Field(..., pattern="^(editor|viewer)$")


class UpdateAccessRoleRequest(BaseModel):
    """Payload to change an existing collaborator's role."""

    role: str = Field(..., pattern="^(editor|viewer)$")


class TransferOwnershipRequest(BaseModel):
    """Payload to transfer document ownership to another user."""

    target_user_id: int


class NotificationItemSchema(BaseModel):
    """Single notification entry shown in the notification bell."""

    id: int
    event_type: str
    actor_username: str | None
    actor_full_name: str | None
    document_id: int | None
    document_title: str | None
    role_name: str | None
    message: str
    is_read: bool
    created_at: datetime


class NotificationListResponse(BaseModel):
    """Response with unread count and recent notifications."""

    unread_count: int
    items: list[NotificationItemSchema]


class FormattedRunSchema(BaseModel):
    """Inline text fragment and its Word-compatible formatting."""

    text: str = ""
    bold: bool = False
    italic: bool = False
    underline: bool = False
    strike: bool = False
    color: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    highlight: str | None = Field(default=None, pattern=r"^#[0-9a-fA-F]{6}$")
    font: str | None = Field(default=None, max_length=80)
    size: float | None = Field(default=None, ge=6, le=96)
    href: str | None = Field(default=None, max_length=2048)


class SaveDocumentRequest(BaseModel):
    """Payload for saving edited text content back into an existing DOCX document.

    Attributes:
        paragraphs: Ordered list of paragraph strings from the document body.
        tables: Ordered 3D list representing tables -> rows -> cell strings.
    """

    paragraphs: list[str] = Field(default_factory=list)
    tables: list[list[list[str]]] = Field(default_factory=list)
    formatted_paragraphs: list[list[FormattedRunSchema]] = Field(default_factory=list)
    formatted_tables: list[list[list[list[FormattedRunSchema]]]] = Field(default_factory=list)
    paragraph_alignments: list[str] = Field(default_factory=list)
    paragraph_styles: list[str] = Field(default_factory=list)


class SaveAsDocumentRequest(SaveDocumentRequest):
    """Payload for saving a document with current changes as a new file (owner only).

    Attributes:
        new_title: Desired filename for the new document.
        inherit_access: Whether to copy current collaborator roles to the new document.
    """

    new_title: str = Field(..., min_length=1, max_length=255)
    inherit_access: bool = True