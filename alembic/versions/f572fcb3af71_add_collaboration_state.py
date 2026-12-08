"""Store the Yjs state of collaborative documents."""

import sqlalchemy as sa
from alembic import op

revision = "f572fcb3af71"
down_revision = "99688576200e"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the nullable state column without rewriting existing DOCX files."""
    op.add_column("documents", sa.Column("collaboration_state", sa.LargeBinary(), nullable=True))


def downgrade() -> None:
    """Drop the collaborative state column."""
    op.drop_column("documents", "collaboration_state")
