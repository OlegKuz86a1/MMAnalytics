CREATE VIEW audit_report_runs AS
WITH states AS (
    SELECT service, session_id, run_id, operation, project_id, occurred_at, recorded_at,
           status, duration_ms, error_code,
           min(occurred_at) OVER w AS first_event,
           row_number() OVER (
               PARTITION BY service, session_id, run_id, operation
               ORDER BY CASE status WHEN 'queued' THEN 0 WHEN 'started' THEN 1 ELSE 2 END DESC,
                        recorded_at DESC, event_id DESC
           ) AS position
    FROM audit_events
    WHERE event_type = 'report.generate' AND run_id IS NOT NULL
    WINDOW w AS (PARTITION BY service, session_id, run_id, operation)
)
SELECT service, session_id, run_id, operation, project_id, first_event, status,
       CASE WHEN status IN ('success','failure','cancelled','denied') THEN duration_ms END AS duration_ms,
       error_code
FROM states
WHERE position = 1;
