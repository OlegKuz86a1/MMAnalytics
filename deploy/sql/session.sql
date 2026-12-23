BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'Europe/Moscow';

SELECT occurred_at, recorded_at, service, authenticated, actor_id, source_ip, request_id, run_id,
       project_id, document_id, document_sha256, document_type, document_size,
       event_type, operation, status, http_status, error_code, model, duration_ms
FROM public.audit_events
WHERE session_id = :'session_id'::uuid
ORDER BY occurred_at, recorded_at, event_id;

SELECT * FROM public.audit_model_summary
WHERE session_id = :'session_id'::uuid
ORDER BY run_id, service, model, operation;

SELECT r.created_at, r.run_id, r.model, f.edition, f.topic, f.verdict, f.source_ids
FROM public.demo_reports r JOIN public.demo_findings f USING (run_id)
WHERE r.session_id = :'session_id'::uuid
ORDER BY r.created_at, f.edition, f.topic;
COMMIT;
