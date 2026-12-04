"""Pydantic schemas for document management and reader responses."""

from datetime import datetime

from pydantic import BaseModel


class ActiveCollaboratorSchema(BaseModel):
    """User currently working on a document.

    Attributes:
        id: User primary key.
        username: User's login name.
        full_name: User's display name.
        avatar_letter: Uppercase first letter of the username.
        avatar_color: Hex color assigned to the user's avatar.
    """

    id: int
    username: str
    full_name: str
    avatar_letter: str
    avatar_color: str


class DocumentItemSchema(BaseModel):
    """Document summary card shown in the user's file list.

    Attributes:
        id: Document primary key.
        title: Document display title.
        created_at: Timestamp when the document was uploaded.
        updated_at: Timestamp of the last modification.
        role: Current user's role for this document.
        thumbnail_url: URL of the first-page SVG preview image.
        active_users: Users currently working on this document.
    """

    id: int
    title: str
    created_at: datetime
    updated_at: datetime
    role: str
    thumbnail_url: str
    active_users: list[ActiveCollaboratorSchema]


class DocumentListResponse(BaseModel):
    """Response containing the user's owned documents."""

    my_files: list[DocumentItemSchema]


class DocumentBlockSchema(BaseModel):
    """A single visual block inside the document reader (paragraph or table).

    Attributes:
        kind: Block type ('heading1', 'heading2', 'heading3', 'paragraph', 'table').
        text: Text content for heading/paragraph blocks.
        rows: 2D list of cell strings for table blocks.
    """

    kind: str
    text: str = ""
    rows: list[list[str]] = []