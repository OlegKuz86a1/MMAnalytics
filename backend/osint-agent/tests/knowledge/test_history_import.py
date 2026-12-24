"""B1. Перенос истории: 7 обязательных случаев + record_snapshot (K3).

Целевой сценарий выполняется на SQLite-бэкенде с той же логикой правил,
что и PG. PG-случай — tests/knowledge/test_history_pg.py.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from osint_agent.knowledge.access import Principal
from osint_agent.knowledge.history import (
    OUTCOME_ADDED,
    OUTCOME_CONFLICT,
    OUTCOME_EXISTED,
    OUTCOME_QUARANTINE,
    HistoryService,
    SqliteHistoryBackend,
    SnapshotEvent,
    _service_actor,
    apply_import,
    canonical_hash,
    check_accounting,
    extract_refs,
    quarantine_reason,
    row_to_event,
)

WS = "fund-test"
BATCH = "batch-synthetic-1"


@pytest.fixture()
def backend():
    b = SqliteHistoryBackend(":memory:")
    yield b
    b.close()


@pytest.fixture()
def service(backend):
    return HistoryService(backend)


@pytest.fixture()
def fund_actor() -> Principal:
    return Principal(name="analyst-1", allowed_workspaces=frozenset({WS}))


def _event(**over):
    base = dict(
        workspace_id=WS,
        source_id="av-1",
        version_no=3,
        status="completed",
        payload={"analytical_report": {"sections": {"market": "текст"}}},
        as_of=date(2026, 10, 21),
    )
    base.update(over)
    return SnapshotEvent(**base)


# --- 1. успешный отчёт --------------------------------------------------------------

def test_successful_report_recorded_with_index_event(service, backend, fund_actor):
    result = service.record_snapshot(_event(), fund_actor)
    assert result.outcome == OUTCOME_ADDED
    assert result.version_id
    # Версия и отложенное событие индексации — в одной транзакции (K3.7).
    row = backend._conn.execute("SELECT COUNT(*) AS n FROM outbox WHERE target_id=?", (result.version_id,)).fetchone()
    assert row["n"] == 1


# --- 2. пустая версия ----------------------------------------------------------------

def test_empty_version_quarantined(service, fund_actor):
    result = service.record_snapshot(_event(payload={}, status="completed"), fund_actor)
    assert result.outcome == OUTCOME_QUARANTINE
    assert result.reason == "empty_version"


# --- 3. повреждённый JSON ------------------------------------------------------------

def test_corrupted_json_quarantined_not_lost(fund_actor):
    row = {"id": "av-broken", "version": 1, "status": "partial", "summary_json": "{не json", "created_at": "2026-10-21 10:00:00"}
    event, parse_error = row_to_event(row, WS, "importer")
    assert parse_error == "corrupted_json"
    assert event.payload == {}
    assert quarantine_reason(event, event.payload) == "empty_version"
    # При реальном переносе parse_error фиксируется как причина (см. apply_import).
    from osint_agent.knowledge.history import SqliteHistoryBackend

    svc = HistoryService(SqliteHistoryBackend(":memory:"))
    result = svc.record_snapshot(event, fund_actor)
    assert result.outcome == OUTCOME_QUARANTINE


# --- 4. чужой ИНН (физлицо/ИП) --------------------------------------------------------

def test_person_inn_quarantined(service, fund_actor):
    result = service.record_snapshot(_event(legal_entity_inn="771234567890"), fund_actor)
    assert result.outcome == OUTCOME_QUARANTINE
    assert result.reason == "inn_person_or_ip"


# --- 5. идентичный повтор --------------------------------------------------------------

def test_identical_repeat_is_existed_no_duplicate(service, backend, fund_actor):
    first = service.record_snapshot(_event(), fund_actor)
    second = service.record_snapshot(_event(), fund_actor)
    assert first.outcome == OUTCOME_ADDED
    assert second.outcome == OUTCOME_EXISTED
    assert second.version_id == first.version_id
    # Повтор не создал ни версию, ни событие индексации (K3.8).
    n_versions = backend._conn.execute("SELECT COUNT(*) AS n FROM analysis_versions_k").fetchone()["n"]
    n_outbox = backend._conn.execute("SELECT COUNT(*) AS n FROM outbox").fetchone()["n"]
    assert n_versions == 1 and n_outbox == 1


# --- 6. изменённый хеш при том же ID ---------------------------------------------------

def test_changed_hash_same_id_conflict(service, backend, fund_actor):
    first = service.record_snapshot(_event(), fund_actor)
    changed = service.record_snapshot(_event(payload={"analytical_report": {"sections": {"market": "ДРУГОЙ текст"}}}), fund_actor)
    assert first.outcome == OUTCOME_ADDED
    assert changed.outcome == OUTCOME_CONFLICT
    assert changed.reason == "hash_conflict_same_source_id"
    # Оригинал не перезаписан, выдача пакета отключена.
    row = backend._conn.execute(
        "SELECT payload, quarantine_reason, index_status FROM analysis_versions_k WHERE id=?", (first.version_id,)
    ).fetchone()
    assert json.loads(row["payload"]) == _event().payload
    assert row["quarantine_reason"] == "hash_conflict"
    assert row["index_status"] == "skipped"


# --- 7. два отчёта за одну дату ---------------------------------------------------------

def test_two_reports_same_date_both_kept(service, backend, fund_actor):
    r1 = service.record_snapshot(_event(source_id="av-a", version_no=1, as_of=date(2026, 10, 21)), fund_actor)
    r2 = service.record_snapshot(_event(source_id="av-b", version_no=1, as_of=date(2026, 10, 21)), fund_actor)
    assert r1.outcome == OUTCOME_ADDED and r2.outcome == OUTCOME_ADDED
    assert r1.version_id != r2.version_id
    n = backend._conn.execute("SELECT COUNT(*) AS n FROM analysis_versions_k WHERE as_of='2026-10-21'").fetchone()["n"]
    assert n == 2


# --- record_snapshot: полномочия отправителя ----------------------------------------------

def test_incoming_scope_checked_against_sender(fund_actor):
    """Входящая область сверяется с полномочиями отправителя (задание B1)."""
    foreign = _event(workspace_id="fund-other")
    with pytest.raises(PermissionError) as e:
        HistoryService(SqliteHistoryBackend(":memory:")).record_snapshot(foreign, fund_actor)
    assert "workspace_not_authorized" in str(e.value)
    # Карантин разрешён всем участникам: отправка в карантин не отказ.
    quarantine_target = _event(workspace_id="", payload={"x": 1})
    result = HistoryService(SqliteHistoryBackend(":memory:")).record_snapshot(quarantine_target, fund_actor)
    assert result.outcome == OUTCOME_QUARANTINE


def test_sender_without_rights_records_only_to_quarantine(service, fund_actor):
    """Единое правило прав и при записи версии (замечание Astra, раунд 4):
    у обычного пользователя None («без ограничения») и «почти служебная» роль
    ничего не разрешают, кроме карантина. Явная служебная роль — без ограничения."""
    for i, actor in enumerate((
        Principal(name="no-funds", allowed_workspaces=None, is_service=False),
        Principal(name="empty", allowed_workspaces=frozenset()),
        Principal(name="fake-service", allowed_workspaces=None, is_service="yes"),
        Principal(name="fake-service-1", allowed_workspaces=None, is_service=1),
    )):
        for target in (WS, "fund-other", "public"):
            with pytest.raises(PermissionError) as e:
                service.record_snapshot(_event(workspace_id=target), actor)
            assert "workspace_not_authorized" in str(e.value)
        # Карантин доступен и без прав: событие не теряется, а ждёт решения.
        quarantined = service.record_snapshot(_event(workspace_id="", source_id=f"quarantine-{i}"), actor)
        assert quarantined.outcome == OUTCOME_QUARANTINE
    # Участник фонда пишет только в свой фонд: открытое пространство public
    # для записи истории закрыто (оно — для согласованных открытых материалов).
    with pytest.raises(PermissionError) as e:
        service.record_snapshot(_event(workspace_id="public"), fund_actor)
    assert "workspace_not_authorized" in str(e.value)
    assert service.record_snapshot(_event(workspace_id="public"), _service_actor()).outcome == OUTCOME_ADDED
    assert service.record_snapshot(_event(workspace_id="fund-other"), _service_actor()).outcome == OUTCOME_ADDED


def test_repeat_event_does_not_duplicate_outbox(backend, service, fund_actor):
    for _ in range(3):
        service.record_snapshot(_event(), fund_actor)
    n = backend._conn.execute("SELECT COUNT(*) AS n FROM outbox").fetchone()["n"]
    assert n == 1


# --- пакетный перенос и формула K3.8 ---------------------------------------------------------

def _rows_synthetic() -> list[dict]:
    """Искусственный набор: покрывает все случаи, включая два отчёта за одну дату."""
    ok_payload = json.dumps({"analytical_report": {"sections": {"market": "сводка"}}, "evidence_refs": ["e1", "e2"]}, ensure_ascii=False)
    ok_payload2 = json.dumps({"analytical_report": {"sections": {"demand": "спрос"}, "sources": ["s1"]}, "external_evidence": [{"u": 1}]}, ensure_ascii=False)
    empty_payload = json.dumps({}, ensure_ascii=False)
    return [
        {"id": "src-1", "study_id": "st1", "legal_entity_inn": "7707083893", "version": 4, "status": "completed", "summary_json": ok_payload, "created_at": "2026-10-21 12:00:00"},
        {"id": "src-2", "study_id": "st1", "legal_entity_inn": "7707083893", "version": 5, "status": "partial", "summary_json": ok_payload2, "created_at": "2026-10-21 18:00:00"},  # та же дата
        {"id": "src-3", "study_id": "st2", "legal_entity_inn": "7707083893", "version": 1, "status": "insufficient_data", "summary_json": empty_payload, "created_at": "2026-10-22 09:00:00"},
        {"id": "src-4", "study_id": "st2", "legal_entity_inn": "771234567890", "version": 1, "status": "completed", "summary_json": ok_payload, "created_at": "2026-10-22 09:00:00"},  # ИНН физлица
        {"id": "src-5", "study_id": "st3", "legal_entity_inn": "7707083893", "version": 1, "status": "completed", "summary_json": "{broken", "created_at": "2026-10-23 09:00:00"},
        {"id": "src-1", "study_id": "st1", "legal_entity_inn": "7707083893", "version": 4, "status": "completed", "summary_json": ok_payload, "created_at": "2026-10-21 12:00:00"},  # идентичный повтор в пакете
    ]


def test_apply_import_formula_and_repeat(backend):
    service = HistoryService(backend)
    rows = _rows_synthetic()
    first = apply_import(service, backend, rows, batch_id=BATCH, workspace_id=WS, actor="op-1", source_fingerprint="f1")
    # 6 прочитано = 2 добавлено + 1 уже было (повтор в пакете) + 3 карантин (пустая, ИНН, JSON).
    assert first["read"] == 6
    assert first["accounting"] == {"added": 2, "existed": 1, "quarantine": 3}
    assert first["formula_ok"] is True

    verify = service.verify_batch(BATCH, read=backend.batch_read_count(BATCH))
    assert verify["formula_ok"] is True
    assert verify["duplicate_index_events"] == 0

    # Повтор применения пакета: новых версий нет; все шесть строк — «уже было»
    # (карантинные решения детерминированы и тоже не дублируются).
    second = apply_import(service, backend, rows, batch_id=BATCH, workspace_id=WS, actor="op-1", source_fingerprint="f1")
    assert second["accounting"] == {"existed": 6}
    n_versions = backend._conn.execute("SELECT COUNT(*) AS n FROM analysis_versions_k").fetchone()["n"]
    assert n_versions == 5  # 2 надёжные + 3 карантинные
    assert backend._conn.execute("SELECT COUNT(*) AS n FROM outbox").fetchone()["n"] == 2

    # Откат пакета отключает выдачу и удаляет только записи пакета (K3.9).
    removed = backend.rollback_batch(BATCH)
    assert removed == 5
    assert backend._conn.execute("SELECT COUNT(*) AS n FROM outbox").fetchone()["n"] == 0


def test_accounting_formula_rejects_wrong_counts():
    assert check_accounting(read=6, added=2, existed=1, conflicts=0, quarantined=3, errors=0)
    assert not check_accounting(read=6, added=3, existed=1, conflicts=0, quarantined=3, errors=0)


def test_extract_refs_counts_without_loss():
    payload = {
        "evidence_refs": ["a", "b"],
        "external_evidence": [{"url": "u"}],
        "analytical_report": {"sources": [{"id": "s1"}, {"id": "s2"}, {"id": "s3"}]},
    }
    refs = extract_refs(payload)
    assert (refs.evidence_refs, refs.external_evidence, refs.analytical_sources) == (2, 1, 3)
    # Исходники остаются в payload: ссылки без текста сохраняются в каталоге (K3.5).
    assert canonical_hash(payload) == canonical_hash(dict(payload))


# --- попытка 2: замечания Astra ---------------------------------------------------

def test_verify_missing_batch_fails():
    """Отсутствующий пакет: formula_ok=False (repro Astra)."""
    backend = SqliteHistoryBackend(":memory:")
    result = HistoryService(backend).verify_batch("missing", backend.batch_read_count("missing"))
    assert result["batch_found"] is False
    assert result["formula_ok"] is False


def test_verify_detects_lost_rows_via_inventory():
    """Независимая опись: строка журнала удалена — сверка с исходным файлом это находит."""
    from osint_agent.knowledge.history import independent_inventory

    backend = SqliteHistoryBackend(":memory:")
    service = HistoryService(backend)
    rows = _rows_synthetic()[:3]
    apply_import(service, backend, rows, batch_id=BATCH, workspace_id=WS, actor="op", source_fingerprint="f")
    # Имитация потери строки журнала переноса.
    backend._conn.execute("DELETE FROM import_rows WHERE id IN (SELECT id FROM import_rows WHERE batch_id=? LIMIT 1)", (BATCH,))
    backend._conn.commit()
    inv = independent_inventory(backend, rows, batch_id=BATCH, workspace_id=WS, fingerprint="f")
    assert inv["missing_rows"] == 1 and "missing_source_rows:1" in inv["problems"]


def test_verify_inventory_source_fingerprint_mismatch():
    from osint_agent.knowledge.history import independent_inventory

    backend = SqliteHistoryBackend(":memory:")
    apply_import(HistoryService(backend), backend, _rows_synthetic()[:2], batch_id=BATCH, workspace_id=WS, actor="op", source_fingerprint="old")
    inv = independent_inventory(backend, _rows_synthetic()[:2], batch_id=BATCH, workspace_id=WS, fingerprint="NEW")
    assert "source_fingerprint_mismatch" in inv["problems"]


def test_apply_dsn_guard():
    """--apply отказывается от рабочей базы (замечание Astra к B1)."""
    from importlib import util
    spec = util.spec_from_file_location(
        "import_market_history", "scripts/import_market_history.py"
    )
    mod = util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    # Признак рабочего сервера.
    r1 = mod.guard_apply_dsn("postgresql://u:p@db.example.invalid/knowledge", confirmed=False)
    assert r1 and r1.startswith("production_host_marker")
    assert mod.guard_apply_dsn("postgresql://localhost/test?host=db.example.invalid", confirmed=False)
    # Имя рабочей базы.
    r2 = mod.guard_apply_dsn("postgresql://u:p@127.0.0.1:5433/osint", confirmed=False)
    assert r2 == "production_db_name:osint"
    # Явное подтверждение — пропускает.
    assert mod.guard_apply_dsn("postgresql://u:p@db.example.invalid/knowledge", confirmed=True) is None
    # Обычная тестовая строка — проходит.
    assert mod.guard_apply_dsn("postgresql://mma_test:pw@127.0.0.1:54321/mma_test", confirmed=False) is None
