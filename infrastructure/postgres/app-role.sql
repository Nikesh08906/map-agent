-- The database role MAP's API and workers connect as, in production.
--
-- Row-level security does not apply to superusers or to roles with BYPASSRLS (Supabase's
-- `postgres` role has it), so MAP must not connect as those. This role owns MAP's tables
-- (migrations run as it) and the policies are FORCEd, so they apply to it as well.
--
-- Run once as an admin role, with a strong password:
--   psql "$ADMIN_DATABASE_URL" -v app_password="$(openssl rand -hex 24)" -f app-role.sql
-- then put that password in MAP_DATABASE_URL (user map_app).
\set ON_ERROR_STOP on

SELECT format(
  'CREATE ROLE map_app LOGIN PASSWORD %L NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE',
  :'app_password'
)
WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'map_app') \gexec

-- Needed by the first migration; created here so map_app needs no extra privilege.
CREATE EXTENSION IF NOT EXISTS citext;

SELECT format('GRANT CONNECT ON DATABASE %I TO map_app', current_database()) \gexec
GRANT USAGE, CREATE ON SCHEMA public TO map_app;

-- Fail loudly if the role can bypass row-level security.
DO $$
BEGIN
  IF EXISTS (
    SELECT 1 FROM pg_roles WHERE rolname = 'map_app' AND (rolsuper OR rolbypassrls)
  ) THEN
    RAISE EXCEPTION 'map_app must not be a superuser or have BYPASSRLS';
  END IF;
END
$$;
