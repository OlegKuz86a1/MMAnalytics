BEGIN;
CREATE ROLE mma_audit_reader NOLOGIN;
GRANT CONNECT ON DATABASE mma_audit TO mma_audit_reader;
GRANT USAGE ON SCHEMA public TO mma_audit_reader;
GRANT SELECT ON public.audit_events, public.audit_session_summary, public.audit_model_summary,
                public.audit_report_runs, public.demo_findings, public.demo_documents
    TO mma_audit_reader;
GRANT SELECT (run_id, session_id, created_at, model) ON public.demo_reports TO mma_audit_reader;
COMMIT;
