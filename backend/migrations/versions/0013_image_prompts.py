"""Editable prompts for application checks and image packaging."""

import sqlalchemy as sa
from alembic import op

revision = "0013_image_prompts"
down_revision = "0012_failure_message"
branch_labels = None
depends_on = None


def upgrade() -> None:
    prompts = op.create_table(
        "image_prompts",
        sa.Column("name", sa.Text(), primary_key=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
    )
    op.bulk_insert(prompts, [{"name": name, "version": 0} for name in ("preflight", "pack")])


def downgrade() -> None:
    op.drop_table("image_prompts")
