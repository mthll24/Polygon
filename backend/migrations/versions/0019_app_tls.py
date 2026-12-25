"""Owner-managed trust for outbound HTTPS."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0019_app_tls"
down_revision = "0018_analytics"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "app_tls",
        sa.Column(
            "app_id", sa.Uuid(), sa.ForeignKey("apps.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("config", JSONB()),
        sa.Column("pending", JSONB()),
        sa.Column("candidate_image_id", sa.Uuid(), sa.ForeignKey("images.id", ondelete="RESTRICT")),
        sa.Column("mounted", sa.Text()),
        sa.Column("error", sa.Text()),
    )


def downgrade():
    if (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM app_tls WHERE config IS NOT NULL OR pending IS NOT NULL OR mounted IS NOT NULL LIMIT 1"
            )
        )
        .first()
    ):
        raise RuntimeError("Сначала отключите TLS-профили и дождитесь применения настроек.")
    op.drop_table("app_tls")
