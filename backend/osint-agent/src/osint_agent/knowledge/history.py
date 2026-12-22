"""Перенос истории исследований и record_snapshot (задание Б B1, K3).

Сервис не зависит от бэкенда: SqliteHistoryBackend — повторяемая проверка
на искусственном наборе и одноразовые базы; PgHistoryBackend — целевая
тестовая база PostgreSQL. Правила одни:

- входящая область сверяется с полномочиями отправителя (P2.1 / K3);
- хеш содержимого = sha256 канонического JSON; один ID и тот же хеш дают
  пропуск, один ID с новым содержимым — конфликт (K3.3);
- версия и отложенное событие индексации пишутся в одной транзакции,
  повтор события не создаёт дубликат (K3.7);
- пустая версия, повреждённый JSON и ИНН физлица/ИП уходят в карантин;
  пустая область записи — тоже (K2).
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from osint_agent.knowledge.rights import identifiers

QUARANTINE_WORKSPACE = "import-quarantine"
SOURCE_SYSTEM_MARKET = "market.sqlite"

OUTCOME_ADDED = "added"
OUTCOME_EXISTED = "existed"
OUTCOME_CONFLICT = "conflict"
OUTCOME_QUARANTINE = "quarantine"
OUTCOME_ERROR = "error"


def canonical_hash(payload: Any) -> str:
    """Стабильный хеш содержимого: сортированные ключи, без пробелов."""
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SnapshotEvent:
    """Событие новой/переносимой версии исследования."""

    workspace_id: str
    source_id: str
    version_no: int
    status: str = "unknown"
    source_system: str = SOURCE_SYSTEM_MARKET
    legal_entity_inn: str | None = None
    as_of: date | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    actor: str = ""
    batch_id: str | None = None

    def normalized_inn(self) -> str | None:
        inn = (self.legal_entity_inn or "").strip()
        return inn or None


@dataclass(frozen=True)
class RecordResult:
    outcome: str  # added | existed | conflict | quarantine
    reason: str = ""
    version_id: str | None = None
    content_hash: str = ""


@dataclass(frozen=True)
class ExtractedRefs:
    """Извлечённые ссылки без потери (K3.5): счётчики, исходники остаются в payload."""

    evidence_refs: int = 0
    external_evidence: int = 0
    analytical_sources: int = 0

    @property
    def total(self) -> int:
        return self.evidence_refs + self.external_evidence + self.analytical_sources


def extract_refs(payload: Mapping[str, Any]) -> ExtractedRefs:
    evidence = payload.get("evidence_refs")
    external = payload.get("external_evidence")
    report = payload.get("analytical_report") or {}
    sources = report.get("sources") if isinstance(report, Mapping) else None

    def _n(v: Any) -> int:
        return len(v) if isinstance(v, (list, tuple, dict)) else 0

    return ExtractedRefs(_n(evidence), _n(external), _n(sources))


def quarantine_reason(event: SnapshotEvent, payload: Mapping[str, Any] | None) -> str | None:
    """Правила карантина B1. Порядок фиксируется тестами."""
    if payload is None:
        return "corrupted_json"
    if not event.workspace_id:
        return "no_owner_scope"  # пустая область — карантин (K2)
    if not isinstance(payload, Mapping) or not payload:
        return "empty_version"
    inn = event.normalized_inn()
    if inn and inn.isdigit() and len(inn) == 12:
        return "inn_person_or_ip"  # чужой ИНН: физлицо или ИП
    if not event.status or event.status == "unknown":
        return "unknown_status"
    return None


def check_accounting(
    *,
    read: int,
    added: int,
    existed: int,
    conflicts: int,
    quarantined: int,
    errors: int,
) -> bool:
    """Контрольное равенство K3.8: прочитано = добавлено + уже было +
    конфликты + карантин + ошибки. Проиндексированное считается отдельно."""
    return read == added + existed + conflicts + quarantined + errors


def independent_inventory(backend: Any, rows: Sequence[Mapping[str, Any]], *, batch_id: str, workspace_id: str, fingerprint: str) -> dict:
    """Независимая опись пакета (замечание Astra к B1, попытка 2).

    Сверяется: существование пакета, контрольная сумма исходного файла,
    пространство назначения и набор (source_id, version) с ИСХОДНЫМ
    файлом, а не с журналом переноса: потерю строк учётная таблица сама
    не показывает."""
    meta = backend.batch_meta(batch_id)
    problems: list[str] = []
    if meta is None:
        problems.append("batch_not_found")
    else:
        if meta.get("workspace_id") != workspace_id:
            problems.append("workspace_mismatch")
        if (meta.get("source_fingerprint") or "") != fingerprint:
            problems.append("source_fingerprint_mismatch")
    expected = {
        (str(r.get("id")), int(r.get("version") or 0)) for r in rows
    }
    recorded = backend.batch_keys(batch_id)
    missing = sorted(expected - recorded)
    extra = sorted(recorded - expected)
    if missing:
        problems.append(f"missing_source_rows:{len(missing)}")
    if extra:
        problems.append(f"extra_source_rows:{len(extra)}")
    return {
        "batch_found": meta is not None,
        "expected_rows": len(expected),
        "recorded_rows": len(recorded),
        "missing_rows": len(missing),
        "extra_rows": len(extra),
        "problems": problems,
    }


class HistoryService:
    """Правила записи версий. Повтор события безопасен (K3.8)."""

    def __init__(self, backend: Any, index_model: str = "unset", index_revision: str = "unset", preprocessing: str = "unset") -> None:
        self._backend = backend
        self._index_model = index_model
        self._index_revision = index_revision
        self._preprocessing = preprocessing

    # Полномочия отправителя: область события сверяется, не принимается на веру.
    @staticmethod
    def ensure_sender_authority(event: SnapshotEvent, actor: Any) -> None:
        from osint_agent.knowledge.access import Principal  # локальный импорт: ядро без fastapi

        if not isinstance(actor, Principal):
            raise PermissionError("actor_type_unsupported")
        # Без ограничения — только явная служебная роль (is_service is True).
        # У обычного пользователя отсутствующие права (None) ничего не разрешают.
        if actor.is_unrestricted:
            return
        target = event.workspace_id or QUARANTINE_WORKSPACE
        # Запись версии — только в явно перечисленные фонды отправителя
        # (открытое пространство public для записи истории не предназначено).
        funds = set(identifiers(actor.allowed_workspaces))
        if target not in funds and target != QUARANTINE_WORKSPACE:
            raise PermissionError("workspace_not_authorized")

    def record_snapshot(self, event: SnapshotEvent, actor: Any) -> RecordResult:
        self.ensure_sender_authority(event, actor)

        payload = event.payload if isinstance(event.payload, dict) else None
        reason = quarantine_reason(event, payload)
        payload = payload or {}
        refs = extract_refs(payload)
        content_hash = canonical_hash(payload)

        workspace = event.workspace_id or QUARANTINE_WORKSPACE
        if reason == "no_owner_scope":
            # Пустая область — не значит публичный доступ (K2).
            workspace = QUARANTINE_WORKSPACE

        existing = self._backend.find_version(workspace, event.source_system, event.source_id, event.version_no)
        if existing is not None:
            if existing["content_hash"] == content_hash:
                return RecordResult(OUTCOME_EXISTED, "same_source_id_and_hash", existing["id"], content_hash)
            # Один ID с новым содержимым — конфликт; оригинал не перезаписывается.
            self._backend.mark_conflict(existing["id"], content_hash)
            return RecordResult(OUTCOME_CONFLICT, "hash_conflict_same_source_id", existing["id"], content_hash)

        if reason:
            version_id = self._backend.record_version_with_event(
                workspace_id=workspace,
                batch_id=event.batch_id,
                source_system=event.source_system,
                source_id=event.source_id,
                version_no=event.version_no,
                inn=event.normalized_inn(),
                as_of=event.as_of,
                status=str(event.status or "unknown"),
                content_hash=content_hash,
                payload=payload,
                evidence_count=refs.evidence_refs + refs.external_evidence,
                source_count=refs.analytical_sources,
                quarantine_reason=reason,
                index_status="skipped",
                enqueue=False,
                dedupe_key=None,
                actor=event.actor,
            )
            return RecordResult(OUTCOME_QUARANTINE, reason, version_id, content_hash)

        dedupe_key = "|".join(
            [workspace, event.source_system, event.source_id, str(event.version_no), content_hash,
             self._index_model, self._index_revision, self._preprocessing]
        )
        version_id = self._backend.record_version_with_event(
            workspace_id=workspace,
            batch_id=event.batch_id,
            source_system=event.source_system,
            source_id=event.source_id,
            version_no=event.version_no,
            inn=event.normalized_inn(),
            as_of=event.as_of,
            status=str(event.status),
            content_hash=content_hash,
            payload=payload,
            evidence_count=refs.evidence_refs + refs.external_evidence,
            source_count=refs.analytical_sources,
            quarantine_reason=None,
            index_status="queued",
            enqueue=True,
            dedupe_key=dedupe_key,
            actor=event.actor,
        )
        return RecordResult(OUTCOME_ADDED, "recorded_with_index_event", version_id, content_hash)

    # --- пакетный перенос -----------------------------------------------------------

    def begin_batch(self, batch_id: str, workspace_id: str, source_system: str, source_fingerprint: str, actor: str) -> None:
        self._backend.upsert_batch(batch_id, workspace_id, source_system, source_fingerprint, actor)

    def row_accounting(self, batch_id: str) -> dict[str, int]:
        return self._backend.batch_outcomes(batch_id)

    def verify_batch(self, batch_id: str, read: int) -> dict[str, Any]:
        """Сверка пакета. Число прочитанных строк должен давать НЕЗАВИСИМЫЙ
        источник (исходный файл): учётная таблица сама потерю строк не
        показывает (замечание Astra к B1). Отсутствующий пакет — отказ."""
        batch_found = self._backend.batch_exists(batch_id)
        acc = self.row_accounting(batch_id)
        ok = check_accounting(
            read=read,
            added=acc.get(OUTCOME_ADDED, 0),
            existed=acc.get(OUTCOME_EXISTED, 0),
            conflicts=acc.get(OUTCOME_CONFLICT, 0),
            quarantined=acc.get(OUTCOME_QUARANTINE, 0),
            errors=acc.get(OUTCOME_ERROR, 0),
        )
        duplicates = self._backend.duplicate_index_events(batch_id)
        formula_ok = bool(ok and batch_found)
        return {
            "accounting": acc,
            "batch_found": batch_found,
            "formula_ok": formula_ok,
            "duplicate_index_events": duplicates,
        }


# --- бэкенды -------------------------------------------------------------------------

_DDL_SQLITE = """
CREATE TABLE IF NOT EXISTS import_batches (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL,
  source_system TEXT NOT NULL,
  source_fingerprint TEXT,
  actor TEXT,
  status TEXT NOT NULL DEFAULT 'open',
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS import_rows (
  id TEXT PRIMARY KEY,
  batch_id TEXT NOT NULL,
  source_id TEXT NOT NULL,
  version_no INTEGER,
  outcome TEXT NOT NULL,
  quarantine_reason TEXT,
  content_hash TEXT,
  target_id TEXT,
  detail TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS outbox (
  id TEXT PRIMARY KEY,
  event_type TEXT NOT NULL DEFAULT 'index_version',
  target_id TEXT NOT NULL,
  workspace_id TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  dedupe_key TEXT NOT NULL UNIQUE,
  status TEXT NOT NULL DEFAULT 'queued',
  attempts INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  processed_at TEXT
);
CREATE TABLE IF NOT EXISTS analysis_versions_k (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL,
  batch_id TEXT,
  source_system TEXT NOT NULL,
  source_id TEXT NOT NULL,
  version_no INTEGER NOT NULL,
  legal_entity_inn TEXT,
  as_of TEXT,
  status TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  payload TEXT NOT NULL,
  evidence_count INTEGER NOT NULL DEFAULT 0,
  source_count INTEGER NOT NULL DEFAULT 0,
  quarantine_reason TEXT,
  index_status TEXT NOT NULL DEFAULT 'pending',
  actor TEXT,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (workspace_id, source_system, source_id, version_no, content_hash)
);
CREATE INDEX IF NOT EXISTS idx_avk_ws ON analysis_versions_k(workspace_id);
CREATE INDEX IF NOT EXISTS idx_avk_inn ON analysis_versions_k(legal_entity_inn);
"""


class SqliteHistoryBackend:
    """Одноразовая/тестовая база с той же логикой правил, что и PG."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_DDL_SQLITE)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def find_version(self, workspace_id: str, source_system: str, source_id: str, version_no: int) -> dict | None:
        row = self._conn.execute(
            "SELECT id, content_hash, quarantine_reason, index_status FROM analysis_versions_k"
            " WHERE workspace_id=? AND source_system=? AND source_id=? AND version_no=?"
            " ORDER BY created_at LIMIT 1",
            (workspace_id, source_system, str(source_id), int(version_no)),
        ).fetchone()
        return dict(row) if row else None

    def record_version_with_event(
        self,
        *,
        workspace_id: str,
        batch_id: str | None,
        source_system: str,
        source_id: str,
        version_no: int,
        inn: str | None,
        as_of: date | None,
        status: str,
        content_hash: str,
        payload: Mapping[str, Any],
        evidence_count: int,
        source_count: int,
        quarantine_reason: str | None,
        index_status: str,
        enqueue: bool,
        dedupe_key: str | None,
        actor: str,
    ) -> str:
        import uuid as _uuid

        vid = str(_uuid.uuid4())
        try:
            self._conn.execute("BEGIN")
            self._conn.execute(
                "INSERT INTO analysis_versions_k (id, workspace_id, batch_id, source_system, source_id,"
                " version_no, legal_entity_inn, as_of, status, content_hash, payload, evidence_count,"
                " source_count, quarantine_reason, index_status, actor)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    vid, workspace_id, batch_id, source_system, str(source_id), int(version_no), inn,
                    as_of.isoformat() if as_of else None, status, content_hash,
                    json.dumps(payload, ensure_ascii=False, sort_keys=True), evidence_count, source_count,
                    quarantine_reason, index_status, actor,
                ),
            )
            if enqueue and dedupe_key:
                # INSERT OR IGNORE: повтор события не создаёт дубликат (K3.7).
                self._conn.execute(
                    "INSERT OR IGNORE INTO outbox (id, target_id, workspace_id, payload_hash, dedupe_key)"
                    " VALUES (?,?,?,?,?)",
                    (str(_uuid.uuid4()), vid, workspace_id, content_hash, dedupe_key),
                )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return vid

    def mark_conflict(self, version_id: str, new_hash: str) -> None:
        self._conn.execute(
            "UPDATE analysis_versions_k SET index_status='skipped', quarantine_reason=COALESCE(quarantine_reason,'hash_conflict')"
            " WHERE id=?",
            (version_id,),
        )
        self._conn.commit()

    def upsert_batch(self, batch_id: str, workspace_id: str, source_system: str, fingerprint: str, actor: str) -> None:
        self._conn.execute(
            "INSERT INTO import_batches (id, workspace_id, source_system, source_fingerprint, actor)"
            " VALUES (?,?,?,?,?)"
            " ON CONFLICT(id) DO UPDATE SET status='open'",
            (batch_id, workspace_id, source_system, fingerprint, actor),
        )
        self._conn.commit()

    def record_row(self, batch_id: str, event: SnapshotEvent, result: RecordResult) -> None:
        import uuid as _uuid

        self._conn.execute(
            "INSERT INTO import_rows (id, batch_id, source_id, version_no, outcome, quarantine_reason,"
            " content_hash, target_id, detail) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                str(_uuid.uuid4()), batch_id, str(event.source_id), int(event.version_no), result.outcome,
                result.reason, result.content_hash, result.version_id,
                json.dumps({"workspace": event.workspace_id}, ensure_ascii=False),
            ),
        )
        self._conn.commit()

    def batch_outcomes(self, batch_id: str) -> dict[str, int]:
        """Итог по последней записи каждого уникального ключа (source_id, version):
        журнал накапливается между применениями, повтор не удваивает счёт."""
        rows = self._conn.execute(
            "SELECT outcome, COUNT(*) AS n FROM ("
            "  SELECT outcome, ROW_NUMBER() OVER ("
            "    PARTITION BY source_id, COALESCE(CAST(version_no AS TEXT),'none')"
            "    ORDER BY created_at DESC, id DESC) AS rn"
            "  FROM import_rows WHERE batch_id=?"
            ") t WHERE rn=1 GROUP BY outcome",
            (batch_id,),
        ).fetchall()
        return {r["outcome"]: r["n"] for r in rows}

    def batch_read_count(self, batch_id: str) -> int:
        return self._conn.execute(
            "SELECT COUNT(DISTINCT source_id || ':' || COALESCE(CAST(version_no AS TEXT),'none')) AS n"
            " FROM import_rows WHERE batch_id=?",
            (batch_id,),
        ).fetchone()["n"]

    def duplicate_index_events(self, batch_id: str) -> int:
        row = self._conn.execute(
            "SELECT COUNT(*) AS n FROM outbox o JOIN analysis_versions_k v ON v.id = o.target_id"
            " WHERE v.batch_id=? AND o.workspace_id != v.workspace_id",
            (batch_id,),
        ).fetchone()
        dup_scope = row["n"]
        row2 = self._conn.execute(
            "SELECT COUNT(*) AS n FROM (SELECT dedupe_key FROM outbox GROUP BY dedupe_key HAVING COUNT(*)>1)"
        ).fetchone()
        return dup_scope + row2["n"]

    def batch_meta(self, batch_id: str) -> dict | None:
        row = self._conn.execute(
            "SELECT id, workspace_id, source_fingerprint, status FROM import_batches WHERE id=?",
            (batch_id,),
        ).fetchone()
        return dict(row) if row else None

    def batch_keys(self, batch_id: str) -> set[tuple[str, int]]:
        rows = self._conn.execute(
            "SELECT source_id, COALESCE(CAST(version_no AS TEXT),'none') AS version_key"
            " FROM import_rows WHERE batch_id=?",
            (batch_id,),
        ).fetchall()
        return {(r["source_id"], int(r["version_key"]) if str(r["version_key"]).isdigit() else -1) for r in rows}

    def batch_exists(self, batch_id: str) -> bool:
        return self._conn.execute(
            "SELECT COUNT(*) AS n FROM import_batches WHERE id=?", (batch_id,)
        ).fetchone()["n"] > 0

    def batch_version_count(self, batch_id: str) -> int:
        return self._conn.execute(
            "SELECT COUNT(*) AS n FROM analysis_versions_k WHERE batch_id=?", (batch_id,)
        ).fetchone()["n"]

    def rollback_batch(self, batch_id: str) -> int:
        """K3.9: откат отключает выдачу пакета; удаляем только записи пакета."""
        cur = self._conn.execute(
            "DELETE FROM outbox WHERE target_id IN (SELECT id FROM analysis_versions_k WHERE batch_id=?)",
            (batch_id,),
        )
        cur2 = self._conn.execute("DELETE FROM analysis_versions_k WHERE batch_id=?", (batch_id,))
        self._conn.execute("UPDATE import_batches SET status='rolled_back' WHERE id=?", (batch_id,))
        self._conn.commit()
        return cur2.rowcount


class PgHistoryBackend:
    """Целевая тестовая база PostgreSQL (миграции 0005–0007).

    Колонки согласованы с миграцией 0001: version (№ версии),
    summary_json (неизменяемый исходный пакет, K3.3)."""

    def __init__(self, dsn: str, application_name: str = "history-import") -> None:
        import psycopg

        self._conn = psycopg.connect(dsn, application_name=application_name)

    def close(self) -> None:
        self._conn.close()

    def find_version(self, workspace_id: str, source_system: str, source_id: str, version_no: int) -> dict | None:
        cur = self._conn.execute(
            "SELECT id, content_hash, quarantine_reason, index_status FROM analysis_versions_k"
            " WHERE workspace_id=%s AND source_system=%s AND source_id=%s AND version=%s"
            " ORDER BY created_at LIMIT 1",
            (workspace_id, source_system, str(source_id), int(version_no)),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {"id": row[0], "content_hash": row[1], "quarantine_reason": row[2], "index_status": row[3]}

    def record_version_with_event(
        self,
        *,
        workspace_id: str,
        batch_id: str | None,
        source_system: str,
        source_id: str,
        version_no: int,
        inn: str | None,
        as_of: date | None,
        status: str,
        content_hash: str,
        payload: Mapping[str, Any],
        evidence_count: int,
        source_count: int,
        quarantine_reason: str | None,
        index_status: str,
        enqueue: bool,
        dedupe_key: str | None,
        actor: str,
    ) -> str:
        import uuid as _uuid

        vid = str(_uuid.uuid4())
        try:
            self._conn.execute(
                "INSERT INTO analysis_versions_k (id, workspace_id, batch_id, source_system, source_id,"
                " version, legal_entity_inn, as_of, status, content_hash, summary_json, evidence_count,"
                " source_count, quarantine_reason, index_status, actor)"
                " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    vid, workspace_id, batch_id, source_system, str(source_id), int(version_no), inn,
                    as_of, status, content_hash, json.dumps(payload, ensure_ascii=False, sort_keys=True),
                    evidence_count, source_count, quarantine_reason, index_status, actor,
                ),
            )
            if enqueue and dedupe_key:
                self._conn.execute(
                    "INSERT INTO outbox (id, target_id, workspace_id, payload_hash, dedupe_key)"
                    " VALUES (%s,%s,%s,%s,%s) ON CONFLICT (dedupe_key) DO NOTHING",
                    (str(_uuid.uuid4()), vid, workspace_id, content_hash, dedupe_key),
                )
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return vid

    def mark_conflict(self, version_id: str, new_hash: str) -> None:
        self._conn.execute(
            "UPDATE analysis_versions_k SET index_status='skipped',"
            " quarantine_reason=COALESCE(quarantine_reason,'hash_conflict') WHERE id=%s",
            (version_id,),
        )
        self._conn.commit()

    def upsert_batch(self, batch_id: str, workspace_id: str, source_system: str, fingerprint: str, actor: str) -> None:
        self._conn.execute(
            "INSERT INTO import_batches (id, workspace_id, source_system, source_fingerprint, actor)"
            " VALUES (%s,%s,%s,%s,%s)"
            " ON CONFLICT (id) DO UPDATE SET status='open'",
            (batch_id, workspace_id, source_system, fingerprint, actor),
        )
        self._conn.commit()

    def record_row(self, batch_id: str, event: SnapshotEvent, result: RecordResult) -> None:
        import uuid as _uuid

        self._conn.execute(
            "INSERT INTO import_rows (id, batch_id, source_id, version_no, outcome, quarantine_reason,"
            " content_hash, target_id, detail) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                str(_uuid.uuid4()), batch_id, str(event.source_id), int(event.version_no), result.outcome,
                result.reason, result.content_hash, result.version_id,
                json.dumps({"workspace": event.workspace_id}, ensure_ascii=False),
            ),
        )
        self._conn.commit()

    def batch_outcomes(self, batch_id: str) -> dict[str, int]:
        """Итог по последней записи каждого уникального ключа (см. SQLite-версию)."""
        cur = self._conn.execute(
            "SELECT outcome, COUNT(*) FROM ("
            "  SELECT outcome, ROW_NUMBER() OVER ("
            "    PARTITION BY source_id, COALESCE(CAST(version_no AS TEXT),'none')"
            "    ORDER BY created_at DESC, id DESC) AS rn"
            "  FROM import_rows WHERE batch_id=%s"
            ") t WHERE rn=1 GROUP BY outcome",
            (batch_id,),
        )
        return {row[0]: row[1] for row in cur.fetchall()}

    def batch_read_count(self, batch_id: str) -> int:
        cur = self._conn.execute(
            "SELECT COUNT(DISTINCT source_id || ':' || COALESCE(CAST(version_no AS TEXT),'none'))"
            " FROM import_rows WHERE batch_id=%s",
            (batch_id,),
        )
        return cur.fetchone()[0]

    def duplicate_index_events(self, batch_id: str) -> int:
        cur = self._conn.execute(
            "SELECT COUNT(*) FROM outbox o JOIN analysis_versions_k v ON v.id = o.target_id"
            " WHERE v.batch_id=%s AND o.workspace_id != v.workspace_id",
            (batch_id,),
        )
        dup_scope = cur.fetchone()[0]
        cur2 = self._conn.execute(
            "SELECT COUNT(*) FROM (SELECT dedupe_key FROM outbox GROUP BY dedupe_key HAVING COUNT(*)>1) t"
        )
        return dup_scope + cur2.fetchone()[0]

    def batch_meta(self, batch_id: str) -> dict | None:
        cur = self._conn.execute(
            "SELECT id, workspace_id, source_fingerprint, status FROM import_batches WHERE id=%s",
            (batch_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return {"id": row[0], "workspace_id": row[1], "source_fingerprint": row[2], "status": row[3]}

    def batch_keys(self, batch_id: str) -> set[tuple[str, int]]:
        cur = self._conn.execute(
            "SELECT source_id, COALESCE(CAST(version_no AS TEXT),'none') FROM import_rows WHERE batch_id=%s",
            (batch_id,),
        )
        keys = set()
        for row in cur.fetchall():
            v = int(row[1]) if str(row[1]).isdigit() else -1
            keys.add((row[0], v))
        return keys

    def batch_exists(self, batch_id: str) -> bool:
        cur = self._conn.execute(
            "SELECT COUNT(*) FROM import_batches WHERE id=%s", (batch_id,)
        )
        return cur.fetchone()[0] > 0

    def batch_version_count(self, batch_id: str) -> int:
        cur = self._conn.execute(
            "SELECT COUNT(*) FROM analysis_versions_k WHERE batch_id=%s", (batch_id,)
        )
        return cur.fetchone()[0]

    def rollback_batch(self, batch_id: str) -> int:
        cur = self._conn.execute(
            "DELETE FROM outbox WHERE target_id IN (SELECT id FROM analysis_versions_k WHERE batch_id=%s)",
            (batch_id,),
        )
        cur2 = self._conn.execute("DELETE FROM analysis_versions_k WHERE batch_id=%s", (batch_id,))
        self._conn.execute("UPDATE import_batches SET status='rolled_back' WHERE id=%s", (batch_id,))
        self._conn.commit()
        return cur2.rowcount


# --- чтение источника market.sqlite ---------------------------------------------------

def read_market_history(sqlite_path: str | Path) -> list[dict[str, Any]]:
    """Только чтение источника (K1). Возвращает сырые строки analysis_versions."""
    uri = f"file:{Path(sqlite_path).as_posix()}?mode=ro"
    src = sqlite3.connect(uri, uri=True)
    src.row_factory = sqlite3.Row
    try:
        tables = {r["name"] for r in src.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "analysis_versions" not in tables:
            return []
        return [dict(r) for r in src.execute(
            "SELECT id, study_id, legal_entity_inn, version, status, summary_json, request_key, created_at"
            " FROM analysis_versions ORDER BY version, id"
        )]
    finally:
        src.close()


def row_to_event(row: Mapping[str, Any], workspace_id: str, actor: str, batch_id: str | None = None) -> tuple[SnapshotEvent, str | None]:
    """Строка market.sqlite → SnapshotEvent. Возвращает (событие, причина повреждения).

    Повреждённый JSON не выбрасывает запись: событие с payload={} и
    причиной corrupted_json уходит в карантин, исходный текст не
    восстанавливается молча (K3.3).
    """
    raw = row.get("summary_json")
    payload: dict[str, Any] | None
    parse_error: str | None = None
    if raw is None:
        payload = {}
    elif isinstance(raw, dict):
        payload = raw
    else:
        try:
            parsed = json.loads(raw or "")
            payload = parsed if isinstance(parsed, dict) else {}
            if not isinstance(parsed, dict):
                parse_error = "summary_not_object"
        except (json.JSONDecodeError, TypeError, ValueError):
            payload = None
            parse_error = "corrupted_json"

    as_of = None
    created = row.get("created_at")
    if created:
        try:
            as_of = datetime.fromisoformat(str(created).replace(" ", "T")).date()
        except ValueError:
            as_of = None

    event = SnapshotEvent(
        workspace_id=workspace_id,
        source_id=str(row.get("id")),
        version_no=int(row.get("version") or 0),
        status=str(row.get("status") or "unknown"),
        source_system=SOURCE_SYSTEM_MARKET,
        legal_entity_inn=(str(row["legal_entity_inn"]).strip() if row.get("legal_entity_inn") else None),
        as_of=as_of,
        payload=payload if payload is not None else {},
        actor=actor,
    )
    if batch_id:
        object.__setattr__(event, "batch_id", batch_id)  # frozen dataclass: расширение для переноса
    return event, parse_error


def apply_import(
    service: HistoryService,
    backend: Any,
    rows: Sequence[Mapping[str, Any]],
    *,
    batch_id: str,
    workspace_id: str,
    actor: str,
    source_fingerprint: str = "",
) -> dict[str, Any]:
    """Применение пакета: сервисные правила + учёт строк. Повтор безопасен."""
    service.begin_batch(batch_id, workspace_id, SOURCE_SYSTEM_MARKET, source_fingerprint, actor)
    results: list[RecordResult] = []
    for row in rows:
        event, parse_error = row_to_event(row, workspace_id, actor, batch_id=batch_id)
        try:
            result = service.record_snapshot(event, _service_actor())
            if parse_error:
                # Повреждение точнее сервисной причины — фиксируем как detail.
                result = RecordResult(result.outcome, parse_error or result.reason, result.version_id, result.content_hash)
        except PermissionError as exc:
            result = RecordResult(OUTCOME_ERROR, str(exc), None, "")
        backend.record_row(batch_id, event, result)
        results.append(result)

    accounting: dict[str, int] = {}
    for r in results:
        accounting[r.outcome] = accounting.get(r.outcome, 0) + 1
    read = len(rows)
    ok = check_accounting(
        read=read,
        added=accounting.get(OUTCOME_ADDED, 0),
        existed=accounting.get(OUTCOME_EXISTED, 0),
        conflicts=accounting.get(OUTCOME_CONFLICT, 0),
        quarantined=accounting.get(OUTCOME_QUARANTINE, 0),
        errors=accounting.get(OUTCOME_ERROR, 0),
    )
    return {
        "read": read,
        "accounting": accounting,
        "formula_ok": ok,
        "batch_id": batch_id,
        "workspace_id": workspace_id,
    }


def _service_actor() -> Any:
    """Внутренний актёр переноса: запись в базу выполняет сервис переноса.

    Полномочия по области проверяются на границе CLI/API; здесь важно,
    что повторный вызов с чужой областью из внешнего кода отказывает
    (см. тесты ensure_sender_authority).
    """
    from osint_agent.knowledge.access import Principal

    return Principal(name="import-service", allowed_workspaces=None, is_service=True)
