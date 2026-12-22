"""B1 на целевой тестовой базе PostgreSQL (миграции 0005–0007).

Запускается при доступной KNOWLEDGE_DATABASE_URL (одноразовая база из
checks/test_pg.sh или локальный контейнер). Без базы — пропуск.
"""

from __future__ import annotations

import json
import os
from datetime import date

import pytest

from osint_agent.knowledge.access import Principal
from osint_agent.knowledge.history import (
    OUTCOME_ADDED,
    OUTCOME_EXISTED,
    OUTCOME_QUARANTINE,
    HistoryService,
    PgHistoryBackend,
    SnapshotEvent,
    apply_import,
)



DSN = os.environ.get("KNOWLEDGE_DATABASE_URL", "")
WS = "fund-test"
BATCH = "batch-pg-1"


def _backend() -> PgHistoryBackend:
    if not DSN:
        pytest.skip("KNOWLEDGE_DATABASE_URL is not set")
    try:
        backend = PgHistoryBackend(DSN, application_name="history-pg-test")
        backend._conn.execute("SELECT 1 FROM analysis_versions_k LIMIT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"knowledge PG unavailable or migrations missing: {exc}")
    return backend


def test_pg_end_to_end_batch_and_repeat():
    backend = _backend()
    service = HistoryService(backend)
    payload1 = json.dumps({"analytical_report": {"sections": {"market": "pg сводка"}}, "evidence_refs": ["e1"]}, ensure_ascii=False)
    payload2 = json.dumps({"analytical_report": {"sections": {"demand": "pg спрос"}}}, ensure_ascii=False)
    rows = [
        {"id": "pg-src-1", "study_id": "st", "legal_entity_inn": "7707083893", "version": 7, "status": "completed", "summary_json": payload1, "created_at": "2026-10-21 12:00:00"},
        {"id": "pg-src-2", "study_id": "st", "legal_entity_inn": "7707083893", "version": 8, "status": "partial", "summary_json": payload2, "created_at": "2026-10-21 13:00:00"},
        {"id": "pg-src-3", "study_id": "st", "legal_entity_inn": "771234567890", "version": 1, "status": "completed", "summary_json": payload2, "created_at": "2026-10-22 09:00:00"},
        {"id": "pg-src-1", "study_id": "st", "legal_entity_inn": "7707083893", "version": 7, "status": "completed", "summary_json": payload1, "created_at": "2026-10-21 12:00:00"},
    ]
    try:
        first = apply_import(service, backend, rows, batch_id=BATCH, workspace_id=WS, actor="op-pg", source_fingerprint="fpg")
        assert first["accounting"] == {"added": 2, "quarantine": 1, "existed": 1}
        assert first["formula_ok"] is True

        verify = service.verify_batch(BATCH, read=backend.batch_read_count(BATCH))
        assert verify["formula_ok"] is True
        assert verify["duplicate_index_events"] == 0

        second = apply_import(service, backend, rows, batch_id=BATCH, workspace_id=WS, actor="op-pg", source_fingerprint="fpg")
        assert second["accounting"] == {"existed": 4}

        n_outbox = backend._conn.execute("SELECT COUNT(*) FROM outbox WHERE workspace_id=%s AND target_id IN (SELECT id FROM analysis_versions_k WHERE batch_id=%s)", (WS, BATCH)).fetchone()[0]
        assert n_outbox == 2  # повтор пакета не добавил событий

        removed = backend.rollback_batch(BATCH)
        assert removed == 3
    finally:
        backend.close()


def test_pg_record_snapshot_authority():
    backend = _backend()
    service = HistoryService(backend)
    actor_allowed = Principal(name="pg-analyst", allowed_workspaces=frozenset({WS}))
    actor_foreign = Principal(name="pg-analyst-2", allowed_workspaces=frozenset({"fund-other"}))
    event = SnapshotEvent(
        workspace_id=WS, source_id="pg-direct-1", version_no=1, status="completed",
        payload={"analytical_report": {"sections": {"technology": "120 часов"}}}, as_of=date(2026, 9, 11),
    )
    try:
        result = service.record_snapshot(event, actor_allowed)
        assert result.outcome == OUTCOME_ADDED
        # Актёр без права на целевое пространство: область сверяется, а не
        # принимается на веру (задание B1).
        with pytest.raises(PermissionError):
            service.record_snapshot(
                SnapshotEvent(workspace_id=WS, source_id="x", version_no=1, payload={"a": 1}),
                actor_foreign,
            )
    finally:
        backend.close()
