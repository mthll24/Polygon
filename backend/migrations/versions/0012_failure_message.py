"""Owner-visible reason when an app fails to launch or exits."""

import sqlalchemy as sa
from alembic import op

revision = "0012_failure_message"
down_revision = "0011_image_description"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("apps", sa.Column("failure_message", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("apps", "failure_message")
