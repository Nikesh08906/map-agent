#!/usr/bin/env bash
# Smoke test of the production stack (docker-compose.prod.yml) on this machine.
#
# Starts its own throw-away project, "map-smoke", with the local PostgreSQL profile, checks
# that the web container serves the app and proxies the API, that sign-up and sign-in work
# through it, that security headers are set, and that the API connects as the non-superuser
# map_app role. Then it removes that project and its volumes. It never touches another
# compose project, so it is safe to run next to a real deployment.
#
#   scripts/smoke-prod.sh            # builds the images first
#   SMOKE_NO_BUILD=1 MAP_VERSION=x scripts/smoke-prod.sh   # use prebuilt map-api:x, map-web:x
set -euo pipefail

cd "$(dirname "$0")/.."
PROJECT=map-smoke
PORT=${SMOKE_PORT:-18080}
ENV_FILE=.env.production
CREATED_ENV=0

if [[ -e $ENV_FILE ]]; then
  echo "Refusing to run: $ENV_FILE exists and this script would need to write it." >&2
  exit 1
fi

rand() { python3 -c 'import secrets; print(secrets.token_hex(24))'; }
APP_PW=$(rand)
cat >"$ENV_FILE" <<EOF
MAP_DATABASE_URL=postgresql+asyncpg://map_app:${APP_PW}@postgres:5432/map
MAP_JWT_SECRET=$(rand)
MAP_CORS_ALLOW_ORIGINS=http://localhost:${PORT}
MAP_STORAGE_BACKEND=local
MAP_STORAGE_LOCAL_ROOT=/data/storage
POSTGRES_PASSWORD=$(rand)
MAP_APP_DB_PASSWORD=${APP_PW}
MAP_WEB_BIND=127.0.0.1:${PORT}
EOF
CREATED_ENV=1

compose() {
  docker compose -p "$PROJECT" -f docker-compose.prod.yml --env-file "$ENV_FILE" --profile db "$@"
}

cleanup() {
  status=$?
  if [[ $status -ne 0 ]]; then
    echo "--- smoke test failed; recent logs ---" >&2
    compose logs --tail 40 >&2 || true
  fi
  compose down -v --remove-orphans >/dev/null 2>&1 || true
  [[ $CREATED_ENV == 1 ]] && rm -f -- "$ENV_FILE"
  exit $status
}
trap cleanup EXIT

if [[ -z ${SMOKE_NO_BUILD:-} ]]; then
  compose build
fi
compose up -d --no-build --wait postgres
compose up -d --no-build

BASE="http://127.0.0.1:${PORT}"
echo "Waiting for the API through the web container..."
for _ in $(seq 1 90); do
  if curl -fsS "$BASE/api/v1/health/ready" >/dev/null 2>&1; then break; fi
  sleep 2
done
curl -fsS "$BASE/api/v1/health/ready" | grep -q '"status":"ok"'
echo "ok   readiness through nginx"

curl -fsS "$BASE/healthz" | grep -q ok
echo "ok   web health"

headers=$(curl -fsS -D - -o /dev/null "$BASE/tasks")
grep -qi '^content-security-policy:.*frame-ancestors' <<<"$headers"
grep -qi '^x-content-type-options: nosniff' <<<"$headers"
curl -fsS "$BASE/tasks" | grep -q '<div id="root">'
echo "ok   SPA fallback and security headers"

EMAIL="smoke-$(rand | cut -c1-8)@example.com"
PASSWORD="smoke $(rand)"
code=$(curl -sS -o /dev/null -w '%{http_code}' -H 'Content-Type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\",\"display_name\":\"Smoke\"}" \
  "$BASE/api/v1/auth/register")
[[ $code == 201 ]] || { echo "register returned $code" >&2; exit 1; }
TOKEN=$(curl -fsS -H 'Content-Type: application/json' \
  -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}" "$BASE/api/v1/auth/login" |
  python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
curl -fsS -H "Authorization: Bearer $TOKEN" "$BASE/api/v1/users/me" | grep -q "$EMAIL"
echo "ok   register, sign in, authorised request"

role=$(compose exec -T postgres psql -U map -d map -tAc \
  "select string_agg(distinct usename, ',') from pg_stat_activity where datname = 'map' and usename <> 'map'")
[[ $role == map_app ]] || { echo "API connects as '$role', expected map_app" >&2; exit 1; }
bypass=$(compose exec -T postgres psql -U map -d map -tAc \
  "select rolsuper or rolbypassrls from pg_roles where rolname = 'map_app'")
[[ $bypass == f ]] || { echo "map_app can bypass row-level security" >&2; exit 1; }
echo "ok   API connects as map_app, which cannot bypass row-level security"

echo "Production smoke test passed."
