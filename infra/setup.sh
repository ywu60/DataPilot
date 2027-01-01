#!/bin/sh
# Start the PostgreSQL container and create the read-only user. Needs Docker with Compose.
# The first run writes random passwords to infra/.env. Running it again is safe.
set -eu
cd "$(dirname "$0")"
umask 077
[ -f .env ] || cp .env.example .env
for name in POSTGRES_PASSWORD POSTGRES_READER_PASSWORD; do
    if ! grep -q "^$name=." .env; then
        sed "/^$name=/d" .env > .env.new
        echo "$name=$(openssl rand -hex 24)" >> .env.new
        mv .env.new .env
    fi
done
docker compose up -d --wait
# The password goes through standard input, so it does not show up in the list of processes.
. ./.env
docker compose exec -T warehouse psql -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" "$POSTGRES_DB" <<SQL
DO \$\$ BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'datapilot_reader') THEN
        CREATE ROLE datapilot_reader LOGIN;
    END IF;
END \$\$;
ALTER ROLE datapilot_reader PASSWORD '$POSTGRES_READER_PASSWORD';
ALTER ROLE datapilot_reader SET default_transaction_read_only = on;
ALTER ROLE datapilot_reader SET statement_timeout = '60s';
REVOKE TEMPORARY ON DATABASE "$POSTGRES_DB" FROM PUBLIC;
SQL
echo "PostgreSQL is ready on 127.0.0.1:$POSTGRES_PORT."
