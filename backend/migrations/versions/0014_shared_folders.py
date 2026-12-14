"""Network folder registry, per-user grants and per-app bind targets."""

import sqlalchemy as sa
from alembic import op

revision = "0014_shared_folders"
down_revision = "0013_image_prompts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shared_folders",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False, unique=True),
        sa.Column("path", sa.Text(), nullable=False, unique=True),
    )
    op.create_table(
        "shared_folder_grants",
        sa.Column(
            "user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "folder_id",
            sa.Uuid(),
            sa.ForeignKey("shared_folders.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.CheckConstraint("mode IN ('ro','rw')"),
    )
    op.create_table(
        "app_shared_folders",
        sa.Column(
            "app_id", sa.Uuid(), sa.ForeignKey("apps.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "folder_id",
            sa.Uuid(),
            sa.ForeignKey("shared_folders.id", ondelete="RESTRICT"),
            primary_key=True,
        ),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False),
        sa.CheckConstraint("mode IN ('ro','rw')"),
        sa.UniqueConstraint("app_id", "target"),
    )
    op.create_index("ix_app_shared_folder", "app_shared_folders", ["folder_id"])
    op.create_index("ix_granted_folder", "shared_folder_grants", ["folder_id"])


def downgrade() -> None:
    op.drop_table("app_shared_folders")
    op.drop_table("shared_folder_grants")
    op.drop_table("shared_folders")
