BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;
SET LOCAL TIME ZONE 'Europe/Moscow';

SELECT session_id, min(first_seen) AS first_seen, max(last_seen) AS last_seen,
       bool_or(authenticated) AS was_authenticated, max(actor_id) AS actor_id,
       sum(uploads) AS uploads, sum(reports_ok) AS reports_ok, sum(reports_failed) AS reports_failed,
       sum(failed_events) AS failed_events
FROM public.audit_session_summary
WHERE last_seen >= now() - interval '7 days'
GROUP BY session_id ORDER BY last_seen DESC LIMIT 100;

SELECT first_event, service, session_id, run_id, project_id, operation, status, duration_ms, error_code
FROM public.audit_report_runs
WHERE first_event >= now() - interval '7 days'
ORDER BY first_event DESC LIMIT 100;

SELECT service, operation, count(*) AS completed,
       count(*) FILTER (WHERE status='success') AS successful,
       count(*) FILTER (WHERE status='failure') AS failed,
       count(*) FILTER (WHERE status='cancelled') AS cancelled,
       percentile_disc(0.5) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE status='success') AS median_ms,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY duration_ms) FILTER (WHERE status='success') AS p95_ms
FROM public.audit_report_runs
WHERE first_event >= now() - interval '7 days' AND status IN ('success','failure','cancelled')
GROUP BY service, operation ORDER BY service, operation;

SELECT occurred_at, service, session_id, project_id, document_id, document_sha256,
       document_type, document_size, operation, status, error_code
FROM public.audit_events
WHERE event_type='document.upload' AND occurred_at >= now() - interval '7 days'
ORDER BY occurred_at DESC LIMIT 100;

SELECT service, model, operation, session_id IS NULL AS without_session, count(*) AS calls,
       count(*) FILTER (WHERE status='failure') AS failed,
       sum(duration_ms) AS total_ms, round(avg(duration_ms),1) AS mean_ms,
       percentile_disc(0.95) WITHIN GROUP (ORDER BY duration_ms) AS p95_ms
FROM public.audit_events
WHERE event_type='model.call' AND status IN ('success','failure','cancelled')
  AND occurred_at >= now() - interval '7 days'
GROUP BY service, model, operation, session_id IS NULL ORDER BY total_ms DESC;

SELECT recorded_at, occurred_at, session_id, request_id, run_id, service, event_type, operation,
       status, error_code, http_status, duration_ms
FROM public.audit_events
WHERE status IN ('failure','cancelled','denied') AND recorded_at >= now() - interval '7 days'
ORDER BY recorded_at DESC LIMIT 100;

SELECT first_event, service, session_id, run_id, operation, status, now()-first_event AS elapsed
FROM public.audit_report_runs
WHERE status IN ('queued','started') AND first_event < now()-interval '10 minutes'
ORDER BY first_event DESC LIMIT 100;
SELECT session_id, project_id, run_id, operation,
       count(*) FILTER (WHERE status='started') AS attempts,
       count(*) FILTER (WHERE error_code='worker_interrupted') AS resumes,
       (array_agg(status ORDER BY recorded_at DESC, occurred_at DESC))[1] AS last_status,
       max(occurred_at) AS last_event
FROM public.audit_events
WHERE event_type='processing.job' AND occurred_at >= now() - interval '7 days'
GROUP BY session_id, project_id, run_id, operation
ORDER BY last_event DESC LIMIT 100;
COMMIT;
