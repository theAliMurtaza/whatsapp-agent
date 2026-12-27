-- Creates non-owner runtime database role so PostgreSQL Row Level Security (RLS)
-- is strictly enforced on every API and worker query.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = 'commercepilot_app') THEN
        CREATE ROLE commercepilot_app LOGIN PASSWORD 'commercepilot_app_dev' NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS;
    END IF;
END
$$;

GRANT CONNECT ON DATABASE commercepilot TO commercepilot_app;
GRANT USAGE ON SCHEMA public TO commercepilot_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO commercepilot_app;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO commercepilot_app;
