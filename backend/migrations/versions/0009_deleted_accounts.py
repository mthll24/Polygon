"""Keep the identity of deleted local accounts for audit references."""

import sqlalchemy as sa
from alembic import op

revision = "0009_deleted_accounts"
down_revision = "0008_local_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("deleted_at", sa.DateTime(timezone=True)))
    op.create_check_constraint(
        "users_deleted_inactive", "users",
        "deleted_at IS NULL OR (ad_object_guid IS NULL AND local_password_hash IS NULL "
        "AND NOT is_admin AND NOT is_user)",
    )
    op.drop_index("users_break_glass_key", table_name="users")
    op.execute(
        "CREATE UNIQUE INDEX users_break_glass_key ON users ((true)) "
        "WHERE ad_object_guid IS NULL AND local_password_hash IS NULL AND deleted_at IS NULL"
    )


def downgrade() -> None:
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM users WHERE deleted_at IS NOT NULL)")):
        raise RuntimeError("Cannot downgrade while deleted identities are referenced by the audit log")
    op.drop_index("users_break_glass_key", table_name="users")
    op.execute(
        "CREATE UNIQUE INDEX users_break_glass_key ON users ((true)) "
        "WHERE ad_object_guid IS NULL AND local_password_hash IS NULL"
    )
    op.drop_constraint("users_deleted_inactive", "users", type_="check")
    op.drop_column("users", "deleted_at")
