#!/bin/sh
# PostgreSQL и HTTP в одном контейнере. Пароль совпадает с server.py.
set -eu

PGDATA=/data/pg
PASSWORD=polygon-test-pg

mkdir -p "$PGDATA"
chown postgres:postgres "$PGDATA"
chmod 700 "$PGDATA"

if [ ! -s "$PGDATA/PG_VERSION" ]; then
  printf '%s\n' "$PASSWORD" > /tmp/pgpass
  chown postgres:postgres /tmp/pgpass
  chmod 600 /tmp/pgpass
  gosu postgres initdb -D "$PGDATA" --username=app --pwfile=/tmp/pgpass --auth-host=scram-sha-256 --auth-local=trust
  rm -f /tmp/pgpass
fi

mkdir -p "$PGDATA/conf.d"
printf "%s\n" "listen_addresses = '*'" > "$PGDATA/conf.d/listen.conf"
cat > "$PGDATA/pg_hba.conf" <<'EOF'
local all all trust
host all all 0.0.0.0/0 scram-sha-256
host all all ::/0 scram-sha-256
EOF
chown -R postgres:postgres "$PGDATA/conf.d" "$PGDATA/pg_hba.conf"
chmod 600 "$PGDATA/pg_hba.conf"

gosu postgres postgres -D "$PGDATA" &
pg_pid=$!

ready=0
i=0
while [ "$i" -lt 50 ]; do
  if gosu postgres pg_isready -h 127.0.0.1 -p 5432 >/dev/null 2>&1; then
    ready=1
    break
  fi
  i=$((i + 1))
  sleep 0.2
done
if [ "$ready" != 1 ]; then
  kill "$pg_pid" 2>/dev/null || true
  exit 1
fi

exists=$(gosu postgres psql -U app -d postgres -tAc "SELECT 1 FROM pg_database WHERE datname='app'")
if [ "$exists" != 1 ]; then
  gosu postgres createdb -U app -O app app
fi
gosu postgres psql -U app -d app -v ON_ERROR_STOP=1 -c "CREATE TABLE IF NOT EXISTS mind (id integer PRIMARY KEY, note text NOT NULL);"
gosu postgres psql -U app -d app -v ON_ERROR_STOP=1 -c "INSERT INTO mind (id, note) VALUES (1, 'row-from-app') ON CONFLICT (id) DO NOTHING;"

python3 -u /server.py &
http_pid=$!
trap 'kill "$http_pid" "$pg_pid" 2>/dev/null || true' TERM INT
wait "$http_pid"
status=$?
kill "$pg_pid" 2>/dev/null || true
wait "$pg_pid" 2>/dev/null || true
exit "$status"
