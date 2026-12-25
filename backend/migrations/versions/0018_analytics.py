"""Administrative telemetry and incident state. Independent of application lifetime."""

from alembic import op

revision = "0018_analytics"
down_revision = "0017_app_databases"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE analytics_objects (
        id uuid PRIMARY KEY, owner_id uuid NOT NULL, kind text NOT NULL,
        name text NOT NULL, created_at timestamptz NOT NULL, deleted_at timestamptz
    );
    CREATE INDEX analytics_objects_owner ON analytics_objects(owner_id,kind);
    INSERT INTO analytics_objects SELECT id,user_id,'app',slug,created_at,NULL FROM apps;
    INSERT INTO analytics_objects SELECT id,owner_id,'image','',created_at,NULL FROM images;
    CREATE FUNCTION polygon_object() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN
        UPDATE analytics_objects SET deleted_at=now() WHERE id=OLD.id;
        UPDATE analytics_incidents SET closed_at=now(), resolution='deleted'
          WHERE subject=OLD.id AND closed_at IS NULL;
        RETURN OLD;
      END IF;
      IF TG_TABLE_NAME='apps' THEN
        INSERT INTO analytics_objects VALUES(NEW.id,NEW.user_id,'app',NEW.slug,NEW.created_at,NULL);
      ELSE
        INSERT INTO analytics_objects VALUES(NEW.id,NEW.owner_id,'image','',NEW.created_at,NULL);
      END IF;
      RETURN NEW;
    END $$;

    CREATE TABLE analytics_points (
      subject uuid NOT NULL, owner_id uuid, stride integer NOT NULL,
      at timestamptz NOT NULL, data jsonb NOT NULL,
      PRIMARY KEY(subject,stride,at)
    );
    CREATE INDEX analytics_points_time ON analytics_points(stride,at);
    CREATE INDEX analytics_points_owner ON analytics_points(owner_id) WHERE owner_id IS NOT NULL;
    CREATE FUNCTION polygon_point_owner() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF NEW.owner_id IS NOT NULL AND NOT EXISTS(
        SELECT 1 FROM users WHERE id=NEW.owner_id AND deleted_at IS NULL
      ) THEN RETURN NULL; END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER analytics_existing_owner BEFORE INSERT ON analytics_points
      FOR EACH ROW EXECUTE FUNCTION polygon_point_owner();
    CREATE TABLE analytics_state (
      key text PRIMARY KEY, at timestamptz NOT NULL DEFAULT now(), data jsonb NOT NULL
    );
    CREATE TABLE analytics_rules (
      code text PRIMARY KEY, version int NOT NULL DEFAULT 1, enabled boolean NOT NULL DEFAULT true,
      threshold double precision NOT NULL, duration int NOT NULL,
      priority text NOT NULL, updated_at timestamptz NOT NULL DEFAULT now()
    );
    INSERT INTO analytics_rules(code,threshold,duration,priority) VALUES
        ('cpu',90,900,'high'),('memory',90,300,'critical'),
        ('disk',85,2,'high'),('disk_high',95,2,'critical'),
        ('health',3,40,'critical'),('restart',3,600,'high'),
        ('http',5,300,'high'),('idle',0,2592000,'info'),
        ('reserve',20,1209600,'info'),('inactive',0,5184000,'info'),
        ('source',30,10,'critical');
    CREATE TABLE analytics_incidents (
      id uuid PRIMARY KEY, subject uuid NOT NULL, owner_id uuid, code text NOT NULL,
      priority text NOT NULL, opened_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now(), closed_at timestamptz,
      resolution text, version int NOT NULL DEFAULT 1, facts jsonb NOT NULL,
      assignee uuid, snoozed_until timestamptz
    );
    CREATE UNIQUE INDEX analytics_active ON analytics_incidents(subject,code) WHERE closed_at IS NULL;
    CREATE INDEX analytics_opened ON analytics_incidents(opened_at);
    CREATE TABLE analytics_reads (
      actor uuid NOT NULL, incident uuid NOT NULL REFERENCES analytics_incidents(id) ON DELETE CASCADE,
      version int NOT NULL, PRIMARY KEY(actor,incident)
    );
    CREATE TABLE analytics_operations (
      id uuid PRIMARY KEY, incident uuid NOT NULL, actor uuid NOT NULL, owner_id uuid NOT NULL,
      subject uuid NOT NULL, kind text NOT NULL, created_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now(), state text NOT NULL DEFAULT 'preview',
      job_id uuid, payload jsonb NOT NULL, message text
    );
    CREATE INDEX analytics_pending ON analytics_operations(state,updated_at);
    CREATE TRIGGER analytics_app AFTER INSERT OR DELETE ON apps FOR EACH ROW EXECUTE FUNCTION polygon_object();
    CREATE TRIGGER analytics_image AFTER INSERT OR DELETE ON images FOR EACH ROW EXECUTE FUNCTION polygon_object();
    CREATE FUNCTION polygon_last_sample() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      INSERT INTO analytics_points(subject,owner_id,stride,at,data)
        SELECT OLD.id, OLD.user_id,10,date_bin(interval '10 seconds',s.at,timestamptz 'epoch'),
          jsonb_build_object('scope','app','cpu',s.cpu,'memory',s.memory,'disk',s.disk,
               'rx',s.rx,'tx',s.tx,'health',s.health,'latency',s.latency_ms,'edge_ok',false)
          FROM app_samples s WHERE app_id=OLD.id AND s.at>=now()-interval '30 seconds'
         ORDER BY s.at DESC ON CONFLICT DO NOTHING;
      RETURN OLD;
    END $$;
    CREATE TRIGGER analytics_last_sample BEFORE DELETE ON apps FOR EACH ROW EXECUTE FUNCTION polygon_last_sample();

    ALTER TABLE audit_events ADD COLUMN source text, ADD COLUMN owner_id uuid;
    CREATE FUNCTION polygon_source(a text, d jsonb, actor uuid) RETURNS text
      LANGUAGE sql IMMUTABLE AS $$
        SELECT CASE
        WHEN d->>'automatic'='true' OR a IN ('app.failed','app.started','app.stopped','app.exited',
           'image.ready','image.rejected','app.resources_applied','attention.applied','attention.failed')
          THEN 'system'
        WHEN actor IS NULL THEN 'unknown'
        WHEN split_part(a,'.',1) IN ('admin','quota','account','attention') THEN 'admin'
        ELSE 'owner' END
      $$;
    UPDATE audit_events e SET source=polygon_source(action,details,actor_id),
       owner_id=CASE WHEN object_type='user' THEN object_id ELSE
         (SELECT owner_id FROM analytics_objects WHERE id=e.object_id) END;
    CREATE FUNCTION polygon_audit() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      NEW.source := polygon_source(NEW.action,NEW.details,NEW.actor_id);
      IF NEW.object_type='user' THEN NEW.owner_id := NEW.object_id;
      ELSE SELECT owner_id INTO NEW.owner_id FROM analytics_objects WHERE id=NEW.object_id;
      END IF;
      IF NEW.owner_id IS NULL AND NEW.source='owner' THEN NEW.owner_id := NEW.actor_id; END IF;
      IF NEW.actor_id IS NOT NULL AND NEW.source<>'admin'
         AND EXISTS(SELECT 1 FROM users WHERE id=NEW.actor_id AND deleted_at IS NOT NULL)
      THEN
        NEW.actor_id:=NULL; NEW.object_id:=NULL; NEW.owner_id:=NULL;
        NEW.details:=jsonb_build_object('deleted',true);
      END IF;
      IF NEW.owner_id IS NOT NULL AND EXISTS(SELECT 1 FROM users WHERE id=NEW.owner_id AND deleted_at IS NOT NULL)
      THEN
        NEW.owner_id:=NULL; NEW.object_id:=NULL;
        NEW.details:=jsonb_build_object('deleted',true);
      END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER analytics_audit BEFORE INSERT ON audit_events FOR EACH ROW EXECUTE FUNCTION polygon_audit();
    CREATE INDEX analytics_audit_actor ON audit_events(actor_id,created_at);
    CREATE INDEX analytics_audit_owner ON audit_events(owner_id,created_at);
    CREATE INDEX analytics_audit_object ON audit_events(object_id,created_at);

    CREATE FUNCTION polygon_forget() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      PERFORM pg_advisory_xact_lock(864201819);
      UPDATE audit_events SET
        actor_id=CASE WHEN actor_id=NEW.id AND source IS DISTINCT FROM 'admin' THEN NULL ELSE actor_id END,
        details=jsonb_build_object('deleted', true) ||
          CASE WHEN action='quota.assigned' THEN jsonb_build_object('previous',details->'previous','limits',details->'limits')
               ELSE '{}'::jsonb END,
        object_id=NULL,owner_id=NULL
        WHERE owner_id=NEW.id OR object_id=NEW.id OR
              (actor_id=NEW.id AND source IS DISTINCT FROM 'admin');
      DELETE FROM analytics_points WHERE owner_id=NEW.id;
      DELETE FROM analytics_operations WHERE owner_id=NEW.id;
      DELETE FROM analytics_incidents WHERE owner_id=NEW.id;
      DELETE FROM analytics_reads WHERE actor=NEW.id;
      UPDATE analytics_incidents SET assignee=NULL WHERE assignee=NEW.id;
      DELETE FROM analytics_state WHERE key LIKE '%/'||NEW.id OR
             split_part(key,'/',3) IN (SELECT id::text FROM analytics_objects WHERE owner_id=NEW.id);
      DELETE FROM analytics_objects WHERE owner_id=NEW.id;
      RETURN NEW;
    END $$;
    CREATE TRIGGER analytics_deleted AFTER UPDATE OF deleted_at ON users
      FOR EACH ROW WHEN(NEW.deleted_at IS NOT NULL AND OLD.deleted_at IS NULL)
      EXECUTE FUNCTION polygon_forget();
    UPDATE audit_events e SET
      actor_id=CASE WHEN source='admin' THEN actor_id ELSE NULL END,
      object_id=NULL, owner_id=NULL, details=jsonb_build_object('deleted',true)
      WHERE EXISTS (SELECT 1 FROM users u WHERE u.deleted_at IS NOT NULL
        AND (u.id=e.owner_id OR u.id=e.object_id OR (u.id=e.actor_id AND e.source<>'admin')));
    """)


def downgrade():
    op.execute("""
    DROP TRIGGER analytics_deleted ON users;
    DROP FUNCTION polygon_forget();
    DROP TRIGGER analytics_audit ON audit_events;
    DROP FUNCTION polygon_audit();
    DROP FUNCTION polygon_source(text,jsonb,uuid);
    DROP INDEX analytics_audit_actor;
    DROP INDEX analytics_audit_object;
    ALTER TABLE audit_events DROP COLUMN source, DROP COLUMN owner_id;
    DROP TRIGGER analytics_app ON apps;
    DROP TRIGGER analytics_last_sample ON apps;
    DROP FUNCTION polygon_last_sample();
    DROP TRIGGER analytics_existing_owner ON analytics_points;
    DROP FUNCTION polygon_point_owner();
    DROP TRIGGER analytics_image ON images;
    DROP FUNCTION polygon_object();
    DROP TABLE analytics_reads, analytics_operations, analytics_incidents, analytics_rules,
               analytics_points, analytics_state, analytics_objects;
    """)
