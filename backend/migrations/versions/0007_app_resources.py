"""Individual container limits and durable resize requests."""

import sqlalchemy as sa
from alembic import op

revision = "0007_app_resources"
down_revision = "0006_nginx_reload"
branch_labels = None
depends_on = None


def upgrade():
    for name, kind in (
        ("cpu_millicores", sa.BigInteger),
        ("memory_bytes", sa.BigInteger),
        ("pending_cpu", sa.BigInteger),
        ("pending_memory", sa.BigInteger),
        ("resource_error", sa.Text),
    ):
        op.add_column("apps", sa.Column(name, kind(), nullable=True))
    # Running containers are inspected by the worker before their first resize.
    op.execute("""
        UPDATE apps AS a SET
          cpu_millicores = COALESCE(o.cpu_millicores_per_app, p.cpu_millicores_per_app),
          memory_bytes = COALESCE(o.memory_bytes_per_app, p.memory_bytes_per_app)
        FROM users u JOIN quota_profiles p ON p.id = u.quota_profile_id
        LEFT JOIN user_quota_overrides o ON o.user_id = u.id
        WHERE a.user_id = u.id AND a.desired_state = 'stopped'
    """)


def downgrade():
    for name in (
        "resource_error",
        "pending_memory",
        "pending_cpu",
        "memory_bytes",
        "cpu_millicores",
    ):
        op.drop_column("apps", name)
