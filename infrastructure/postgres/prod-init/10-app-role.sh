#!/bin/sh
# Docker entrypoint hook for the optional `db` profile of docker-compose.prod.yml: creates the
# map_app role (see ../app-role.sql) with MAP_APP_DB_PASSWORD on first start of the volume.
set -eu
: "${MAP_APP_DB_PASSWORD:?MAP_APP_DB_PASSWORD must be set for the db profile}"
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_password="$MAP_APP_DB_PASSWORD" -f /map/app-role.sql
