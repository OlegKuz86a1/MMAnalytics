CREATE TABLE audit_events (
    event_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    service varchar(40) NOT NULL,
    session_id uuid,
    request_id uuid,
    run_id uuid,
    authenticated boolean NOT NULL DEFAULT false,
    actor_id varchar(128),
    source_ip inet,
    event_type varchar(48) NOT NULL,
    operation varchar(256),
    status varchar(16) NOT NULL CHECK (status IN ('started','success','failure','cancelled','denied','queued')),
    http_status integer CHECK (http_status BETWEEN 100 AND 599),
    error_code varchar(96),
    duration_ms bigint CHECK (duration_ms >= 0),
    model varchar(128),
    project_id varchar(128),
    document_id varchar(128),
    document_type varchar(32),
    document_size bigint CHECK (document_size >= 0),
    document_sha256 varchar(64),
    CHECK (authenticated OR actor_id IS NULL)
);
CREATE INDEX audit_session_time ON audit_events(session_id, occurred_at);
CREATE INDEX audit_run_time ON audit_events(run_id, occurred_at) WHERE run_id IS NOT NULL;
CREATE INDEX audit_request ON audit_events(request_id) WHERE request_id IS NOT NULL;
CREATE INDEX audit_project_time ON audit_events(project_id, occurred_at);
CREATE INDEX audit_type_time ON audit_events(event_type, occurred_at DESC);
CREATE INDEX audit_failures ON audit_events(occurred_at DESC) WHERE status IN ('failure','denied','cancelled');

CREATE TABLE worker_instances (
    instance_id uuid PRIMARY KEY,
    observed_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE demo_documents (
    document_id varchar(128) PRIMARY KEY,
    object_key text NOT NULL,
    sha256 varchar(64) NOT NULL,
    byte_count bigint NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE demo_reports (
    run_id uuid PRIMARY KEY,
    session_id uuid NOT NULL,
    request_id uuid NOT NULL,
    created_at timestamptz NOT NULL,
    model varchar(128) NOT NULL,
    object_key text NOT NULL,
    sha256 varchar(64) NOT NULL,
    duration_ms bigint NOT NULL
);
CREATE INDEX demo_report_session ON demo_reports(session_id, created_at);
CREATE TABLE demo_findings (
    run_id uuid REFERENCES demo_reports(run_id) ON DELETE CASCADE,
    edition integer NOT NULL,
    topic text NOT NULL,
    verdict text NOT NULL,
    source_ids text[] NOT NULL,
    PRIMARY KEY (run_id, edition, topic)
);
CREATE VIEW audit_session_summary AS
SELECT service, session_id, min(occurred_at) first_seen,
       max(occurred_at + coalesce(duration_ms,0) * interval '1 millisecond') last_seen,
       bool_or(authenticated) authenticated, max(actor_id) actor_id,
       count(*) FILTER (WHERE event_type='document.upload' AND status='success') uploads,
       count(*) FILTER (WHERE event_type='report.generate' AND status='success') reports_ok,
       count(*) FILTER (WHERE event_type='report.generate' AND status='failure') reports_failed,
       count(*) FILTER (WHERE status='failure') failed_events
FROM audit_events WHERE session_id IS NOT NULL GROUP BY service, session_id;
CREATE VIEW audit_model_summary AS
SELECT service, session_id, run_id, model, operation, count(*) calls,
       count(*) FILTER (WHERE status='failure') failed_calls,
       sum(duration_ms) total_ms, round(avg(duration_ms),1) average_ms,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY duration_ms) p95_ms
FROM audit_events WHERE event_type='model.call' AND status IN ('success','failure','cancelled')
GROUP BY service, session_id, run_id, model, operation;
DO $$
BEGIN
    IF to_regrole('mma_event_writer') IS NOT NULL THEN
        GRANT USAGE ON SCHEMA public TO mma_event_writer;
        GRANT INSERT ON audit_events TO mma_event_writer;
    ELSIF to_regrole('mma_writer') IS NOT NULL THEN
        GRANT USAGE ON SCHEMA public TO mma_writer;
        GRANT INSERT ON audit_events TO mma_writer;
    END IF;
END $$;
