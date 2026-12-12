"""Local credentials and platform role assignments."""

import sqlalchemy as sa
from alembic import op

revision = "0008_local_accounts"
down_revision = "0007_app_resources"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("local_password_hash", sa.Text()))
    op.add_column("users", sa.Column("ad_admin_override", sa.Boolean()))
    op.alter_column("users", "last_login_at", nullable=True)
    op.create_check_constraint("users_identity_source", "users",
        "(ad_object_guid IS NULL OR local_password_hash IS NULL) AND "
        "(ad_object_guid IS NOT NULL OR ad_admin_override IS NULL)")
    op.drop_index("users_break_glass_key", table_name="users")
    op.execute("CREATE UNIQUE INDEX users_break_glass_key ON users ((true)) "
               "WHERE ad_object_guid IS NULL AND local_password_hash IS NULL")
    op.execute("CREATE UNIQUE INDEX users_local_login_key ON users (lower(username)) "
               "WHERE local_password_hash IS NOT NULL")


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT 1 FROM users WHERE "
                                    "local_password_hash IS NOT NULL OR ad_admin_override IS NOT NULL)")):
        raise RuntimeError("Downgrade would discard local accounts or assigned AD roles")
    op.drop_index("users_local_login_key", table_name="users")
    op.drop_index("users_break_glass_key", table_name="users")
    op.execute("CREATE UNIQUE INDEX users_break_glass_key ON users ((true)) WHERE ad_object_guid IS NULL")
    op.drop_constraint("users_identity_source", "users", type_="check")
    op.alter_column("users", "last_login_at", nullable=False)
    op.drop_column("users", "ad_admin_override")
    op.drop_column("users", "local_password_hash")
