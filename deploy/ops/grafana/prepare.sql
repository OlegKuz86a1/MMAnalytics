BEGIN;
DO $setup$
DECLARE
    secret text := btrim(pg_read_file('/run/secrets/db_grafana'));
BEGIN
    IF current_database() <> 'mma_audit' OR secret !~ '^[a-f0-9]{64}$' THEN
        RAISE EXCEPTION 'Invalid monitoring configuration';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='mma_grafana') THEN
        CREATE ROLE mma_grafana LOGIN;
    END IF;
    IF EXISTS (
        SELECT FROM pg_roles r WHERE rolname='mma_grafana' AND (
            r.rolsuper OR r.rolbypassrls OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication
            OR EXISTS (SELECT FROM pg_auth_members m WHERE m.member=r.oid)
        )
    ) THEN
        RAISE EXCEPTION 'Unexpected privileges for Grafana';
    END IF;
    EXECUTE format('ALTER ROLE mma_grafana LOGIN NOINHERIT CONNECTION LIMIT 8 PASSWORD %L', secret);
END $setup$;
ALTER ROLE mma_grafana SET default_transaction_read_only = on;
ALTER ROLE mma_grafana SET statement_timeout = '10s';
ALTER ROLE mma_grafana SET idle_in_transaction_session_timeout = '15s';
GRANT CONNECT ON DATABASE mma_audit TO mma_grafana;
CREATE SCHEMA IF NOT EXISTS observability;
REVOKE ALL ON SCHEMA observability FROM PUBLIC;
CREATE OR REPLACE VIEW observability.events WITH (security_barrier=true) AS
SELECT event_id, occurred_at, recorded_at, service, session_id, request_id, run_id, authenticated,
       event_type, operation, status, http_status, error_code, duration_ms, model,
       document_type, document_size
FROM public.audit_events;
CREATE OR REPLACE VIEW observability.runs WITH (security_barrier=true) AS
SELECT service, session_id, run_id, operation, first_event, status, duration_ms, error_code
FROM public.audit_report_runs;
CREATE OR REPLACE VIEW observability.findings WITH (security_barrier=true) AS
SELECT run_id, edition, topic, verdict FROM public.demo_findings;
GRANT USAGE ON SCHEMA observability TO mma_grafana;
GRANT SELECT ON observability.events, observability.runs, observability.findings TO mma_grafana;
DO $check$
BEGIN
    IF EXISTS (
        SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','v','m','p')
          AND has_any_column_privilege('mma_grafana',c.oid,'SELECT,INSERT,UPDATE,REFERENCES')
    ) THEN
        RAISE EXCEPTION 'Grafana must not have direct access to public tables';
    END IF;
END $check$;
COMMIT;
