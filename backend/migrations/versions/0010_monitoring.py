"""Owner configuration, failure diagnostics and seven days of measurements."""

import sqlalchemy as sa
from alembic import op

revision = "0010_monitoring"
down_revision = "0009_deleted_accounts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("apps", sa.Column("health_path", sa.Text()))
    op.add_column(
        "apps", sa.Column("auto_restart", sa.Boolean(), nullable=False, server_default=sa.true())
    )
    op.add_column(
        "apps", sa.Column("settings_version", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column("apps", sa.Column("last_exit_code", sa.Integer()))
    op.add_column("apps", sa.Column("failure_reason", sa.Text()))
    op.add_column("apps", sa.Column("failed_at", sa.DateTime(timezone=True)))
    op.create_table(
        "app_samples",
        sa.Column(
            "app_id", sa.Uuid(), sa.ForeignKey("apps.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("cpu", sa.Float()),
        sa.Column("memory", sa.BigInteger()),
        sa.Column("disk", sa.BigInteger()),
        sa.Column("rx", sa.Float()),
        sa.Column("tx", sa.Float()),
        sa.Column("health", sa.Text(), nullable=False),
        sa.Column("http_status", sa.Integer()),
        sa.Column("latency_ms", sa.Integer()),
        sa.Column("version", sa.Integer(), nullable=False),
    )
    op.create_index("ix_app_samples_at", "app_samples", ["at"])


def downgrade() -> None:
    op.drop_table("app_samples")
    for name in (
        "health_path",
        "auto_restart",
        "settings_version",
        "last_exit_code",
        "failure_reason",
        "failed_at",
    ):
        op.drop_column("apps", name)
