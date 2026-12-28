"""Owner inbox, preferences and transactional mail outbox. No historical mail."""

from alembic import op

revision = "0020_notifications"
down_revision = "0019_app_tls"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE notification_service (
        id integer PRIMARY KEY CHECK (id=1),
        installed_at timestamptz NOT NULL DEFAULT now(),
        enabled boolean NOT NULL DEFAULT false,
        changed_at timestamptz NOT NULL DEFAULT now(),
        heartbeat timestamptz, configured boolean NOT NULL DEFAULT false,
        endpoint text, last_error text
    );
    INSERT INTO notification_service (id) VALUES (1);

    CREATE TABLE notification_contacts (
        user_id uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        address text, directory boolean NOT NULL DEFAULT false,
        pending text, challenge uuid, issued_at timestamptz, attempts int NOT NULL DEFAULT 0,
        version int NOT NULL DEFAULT 0, preferences jsonb NOT NULL DEFAULT '{}'
    );
    CREATE TABLE notification_overrides (
        app_id uuid PRIMARY KEY REFERENCES apps(id) ON DELETE CASCADE,
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        preferences jsonb NOT NULL DEFAULT '{}'
    );
    CREATE TABLE notifications (
        id uuid PRIMARY KEY,
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        subject uuid NOT NULL, app_id uuid, app_name text,
        category text NOT NULL, code text NOT NULL, severity text NOT NULL,
        title text NOT NULL, message text NOT NULL,
        active boolean NOT NULL, alerted boolean NOT NULL DEFAULT false,
        history jsonb NOT NULL, version int NOT NULL, read_version int NOT NULL DEFAULT 0,
        created_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now()
    );
    CREATE UNIQUE INDEX notification_open ON notifications(user_id, subject, code) WHERE active;
    CREATE INDEX notification_inbox ON notifications(user_id, updated_at DESC, id);
    CREATE INDEX notification_unread ON notifications(user_id) WHERE read_version < version;
    CREATE TABLE notification_folder_stops (
        app_id uuid PRIMARY KEY REFERENCES apps(id) ON DELETE CASCADE,
        notice_id uuid NOT NULL REFERENCES notifications(id) ON DELETE CASCADE
    );
    CREATE TABLE notification_delivery (
        id uuid PRIMARY KEY,
        user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        notice_id uuid REFERENCES notifications(id) ON DELETE CASCADE,
        kind text NOT NULL, state text NOT NULL, attempts int NOT NULL DEFAULT 0,
        address_version int NOT NULL, challenge uuid,
        retry_used boolean NOT NULL DEFAULT false,
        next_at timestamptz NOT NULL DEFAULT now(), updated_at timestamptz NOT NULL DEFAULT now(),
        created_at timestamptz NOT NULL DEFAULT now(), error text,
        UNIQUE(notice_id, kind)
    );
    CREATE INDEX notification_due ON notification_delivery(next_at) WHERE state IN ('queued','uncertain');
    CREATE INDEX notification_attempts ON notification_delivery(updated_at DESC);
    CREATE INDEX notification_recipient ON notification_delivery(user_id);
    CREATE FUNCTION polygon_forget_notifications() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        DELETE FROM notification_delivery WHERE user_id=NEW.id;
        DELETE FROM notification_overrides WHERE user_id=NEW.id;
        DELETE FROM notification_contacts WHERE user_id=NEW.id;
        DELETE FROM notifications WHERE user_id=NEW.id;
        RETURN NEW;
    END $$;
    CREATE TRIGGER notification_erasure AFTER UPDATE OF deleted_at ON users
      FOR EACH ROW WHEN(NEW.deleted_at IS NOT NULL AND OLD.deleted_at IS NULL)
      EXECUTE FUNCTION polygon_forget_notifications();
    """)


def downgrade():
    op.execute("""
    DROP TRIGGER notification_erasure ON users;
    DROP FUNCTION polygon_forget_notifications();
    DROP TABLE notification_folder_stops, notification_delivery, notifications,
               notification_overrides, notification_contacts, notification_service;
    """)
