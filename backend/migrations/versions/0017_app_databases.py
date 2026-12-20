"""Store database descriptions imported from polygon.json per application."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0017_app_databases"
down_revision = "0016_image_deletion"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("apps", sa.Column("databases", JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("apps", "databases")
