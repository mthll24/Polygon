"""Persist cleanup state independently of job history retention."""

from alembic import op

revision = "0016_image_deletion"
down_revision = "0015_image_exposed_ports"
branch_labels = None
depends_on = None

_OLD = ("uploading", "validating", "publishing", "ready", "rejected")


def upgrade() -> None:
    op.drop_constraint("images_status_check", "images", type_="check")
    statuses = (*_OLD, "deleting", "delete_failed")
    op.create_check_constraint("images_status_check", "images", f"status IN {statuses}")
    # A failed deletion may already have removed the registry tag.
    op.execute("""
        UPDATE images i SET
            status = CASE WHEN j.active THEN 'deleting' ELSE 'delete_failed' END,
            error_code = NULL,
            error_message = CASE WHEN NOT j.active THEN 'Не удалось завершить удаление образа.' END
        FROM (
            SELECT object_id, bool_or(status IN ('pending', 'running')) AS active
            FROM jobs WHERE kind = 'image.delete' AND status IN ('pending', 'running', 'failed')
            GROUP BY object_id
        ) j
        WHERE i.id = j.object_id AND NOT EXISTS (SELECT 1 FROM apps a WHERE a.image_id = i.id)
    """)


def downgrade() -> None:
    op.execute("""
        UPDATE images SET status = 'rejected', error_message = 'Удаление не завершено.'
        WHERE status IN ('deleting', 'delete_failed')
    """)
    op.drop_constraint("images_status_check", "images", type_="check")
    op.create_check_constraint("images_status_check", "images", f"status IN {_OLD}")
