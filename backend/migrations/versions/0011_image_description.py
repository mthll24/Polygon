"""Optional owner description for existing and new images."""

import sqlalchemy as sa
from alembic import op

revision = "0011_image_description"
down_revision = "0010_monitoring"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "images", sa.Column("description", sa.String(500), nullable=False, server_default="")
    )


def downgrade() -> None:
    op.drop_column("images", "description")
