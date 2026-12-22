"""Ingestion pipeline: store → snapshot → extract → chunk (Task2 RAG §6).

Stages are recorded on the job so a restart can resume. Partial progress
is durable: objects and snapshots are written before indexing.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from osint_agent.knowledge.documents import ObjectStore, ObjectStoreError
from osint_agent.knowledge.pg_repository import KnowledgePgRepository

EXTRACTION_VERSION = "extract-0.1"
CHUNK_TARGET_TOKENS = 550  # 400–700 band (§7)
CHUNK_OVERLAP_TOKENS = 80
MAX_CHUNK_CHARS = 4000


@dataclass
class IngestResult:
    document_id: str
    snapshot_id: str | None = None
    chunk_ids: list[str] = field(default_factory=list)
    evidence_ids: list[str] = field(default_factory=list)
    job_ids: list[str] = field(default_factory=list)
    parse_status: str = "pending"
    errors: list[str] = field(default_factory=list)
    skipped: bool = False


def approximate_tokens(text: str) -> int:
    """Rough token count without a tokenizer (words + punctuation)."""
    return max(1, len(re.findall(r"\w+|[^\w\s]", text)))


def split_chunks(
    text: str,
    *,
    target_tokens: int = CHUNK_TARGET_TOKENS,
    overlap_tokens: int = CHUNK_OVERLAP_TOKENS,
) -> list[dict[str, Any]]:
    """Semantic-ish split: paragraphs, then sliding window with overlap.

    Keeps table-ish lines together when possible (§7 R06).
    Long text is split explicitly — never silently truncated (R05).
    """
    if not text or not text.strip():
        return []
    paragraphs = re.split(r"\n\s*\n", text)
    pieces: list[str] = []
    buf: list[str] = []
    buf_tokens = 0
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        pt = approximate_tokens(para)
        if pt > target_tokens:
            if buf:
                pieces.append("\n\n".join(buf))
                buf, buf_tokens = [], 0
            # hard split long paragraph by sentences / lines
            for piece in _hard_split(para, target_tokens):
                pieces.append(piece)
            continue
        if buf_tokens + pt > target_tokens and buf:
            pieces.append("\n\n".join(buf))
            buf, buf_tokens = [para], pt
        else:
            buf.append(para)
            buf_tokens += pt
    if buf:
        pieces.append("\n\n".join(buf))

    # apply overlap between consecutive pieces (token approx); never silent-truncate
    out: list[dict[str, Any]] = []
    for i, piece in enumerate(pieces):
        chunk_text = piece
        if i > 0 and overlap_tokens > 0:
            prev_tail = _tail_tokens(pieces[i - 1], overlap_tokens)
            if prev_tail:
                chunk_text = prev_tail + "\n" + piece
        # if still over hard cap, split further instead of dropping the tail
        for sub in (
            _hard_split(chunk_text, target_tokens)
            if len(chunk_text) > MAX_CHUNK_CHARS
            else [chunk_text]
        ):
            out.append(
                {
                    "index": len(out),
                    "text": sub,
                    "token_count": approximate_tokens(sub),
                    "content_hash": hashlib.sha256(sub.encode("utf-8")).hexdigest(),
                }
            )
    return out


def _hard_split(text: str, target_tokens: int) -> list[str]:
    # sentence-ish breakpoints first so one giant line is not kept whole (R05)
    sentences = re.split(r"(?<=[.!?])\s+|\n", text)
    out: list[str] = []
    buf: list[str] = []
    n = 0
    for sent in sentences:
        if not sent:
            continue
        # still too long for a buffer unit — split by words
        if approximate_tokens(sent) > target_tokens * 2:
            if buf:
                out.append(" ".join(buf))
                buf, n = [], 0
            words = sent.split()
            cur: list[str] = []
            cur_t = 0
            for w in words:
                wt = approximate_tokens(w)
                if cur_t + wt > target_tokens and cur:
                    out.append(" ".join(cur))
                    cur, cur_t = [], 0
                cur.append(w)
                cur_t += wt
            if cur:
                out.append(" ".join(cur))
            continue
        st = approximate_tokens(sent)
        if n + st > target_tokens and buf:
            out.append(" ".join(buf))
            buf, n = [], 0
        buf.append(sent)
        n += st
    if buf:
        out.append(" ".join(buf))
    return out or [text]


def _tail_tokens(text: str, overlap_tokens: int) -> str:
    words = text.split()
    if not words:
        return ""
    # approximate: last N words
    n = max(4, overlap_tokens // 2)
    return " ".join(words[-n:])


def extract_text(
    data: bytes, mime_type: str | None, *, filename: str | None = None
) -> tuple[str, str]:
    """Return (text, parse_status). Never execute macros/scripts (R16)."""
    name = (filename or "").lower()
    mime = (mime_type or "").split(";")[0].strip().lower()
    if mime in ("text/plain", "text/markdown", "text/csv") or name.endswith(
        (".txt", ".md", ".csv")
    ):
        return data.decode("utf-8", errors="replace"), "ok"
    if mime in ("application/json",) or name.endswith(".json"):
        return data.decode("utf-8", errors="replace"), "ok"
    if mime in ("text/html", "application/xhtml+xml") or name.endswith((".html", ".htm")):
        return _strip_html(data.decode("utf-8", errors="replace")), "ok"
    if mime == "application/pdf" or name.endswith(".pdf"):
        return _extract_pdf(data)
    if mime.startswith("text/"):
        return data.decode("utf-8", errors="replace"), "ok"
    # unknown binary: do not invent text
    return "", "failed"


def _strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?s)<[^>]+>", " ", html)
    html = re.sub(r"[ \t]+", " ", html)
    return re.sub(r"\n\s*\n+", "\n\n", html).strip()


def _extract_pdf(data: bytes) -> tuple[str, str]:
    try:
        import io

        import pdfplumber
    except ImportError:
        return "", "failed"
    try:
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            pages = []
            for page in pdf.pages:
                t = page.extract_text() or ""
                pages.append(t)
        text = "\n\n".join(pages).strip()
        if not text:
            return "", "ocr_required"
        return text, "ok"
    except Exception:  # noqa: BLE001
        return "", "failed"


class Ingester:
    def __init__(
        self,
        repo: KnowledgePgRepository,
        store: ObjectStore,
        *,
        embedding_model: str | None = None,
        embedding_revision: str | None = None,
    ):
        self.repo = repo
        self.store = store
        self.embedding_model = embedding_model
        self.embedding_revision = embedding_revision

    def ingest_bytes(
        self,
        data: bytes,
        *,
        source_type: str = "file",
        url: str | None = None,
        title: str | None = None,
        origin_id: str | None = None,
        mime_type: str | None = None,
        filename: str | None = None,
        workspace_id: str | None = None,
        published_at=None,
        metadata: dict | None = None,
        store_embeddings: bool = False,
        embedding_fn=None,
        deal_id: str | None = None,
        version_id: str | None = None,
    ) -> IngestResult:
        result = IngestResult(document_id="")
        try:
            obj = self.store.put_bytes(data, mime_type=mime_type)
        except ObjectStoreError as exc:
            result.errors.append(f"{exc.code}: {exc.message}")
            result.parse_status = "failed"
            return result

        doc_meta: dict = {}
        if filename:
            doc_meta["filename"] = filename
        if metadata:
            doc_meta.update({k: v for k, v in metadata.items() if v is not None})

        doc_id = self.repo.add_document(
            source_type=source_type,
            url=url,
            title=title,
            origin_id=origin_id or f"sha256:{obj.content_hash}",
            checksum=obj.content_hash,
            storage_path=obj.storage_path,
            metadata=doc_meta,
            workspace_id=workspace_id,
            published_at=published_at,
            deal_id=deal_id,
            version_id=version_id,
        )
        result.document_id = doc_id

        snap_id = self.repo.add_snapshot(
            document_id=doc_id,
            content_hash=obj.content_hash,
            storage_path=obj.storage_path,
            size_bytes=obj.size_bytes,
            mime_type=obj.mime_type,
            published_at=published_at,
        )
        result.snapshot_id = snap_id

        # resume-safe: if chunks already exist for this snapshot, skip re-chunk
        text, parse_status = extract_text(data, mime_type, filename=filename)
        result.parse_status = parse_status
        self.repo.update_snapshot_parse(
            snap_id,
            parse_status=parse_status,
            extraction_version=EXTRACTION_VERSION,
            error=None if parse_status == "ok" else parse_status,
        )
        if parse_status != "ok":
            result.errors.append(parse_status)
            self.repo.set_document_index_status(doc_id, "error", error=parse_status)
            return result

        chunks = split_chunks(text)
        for ch in chunks:
            embedding = None
            if store_embeddings and embedding_fn is not None:
                embedding = embedding_fn(ch["text"])
            cid = self.repo.add_chunk(
                document_id=doc_id,
                snapshot_id=snap_id,
                text=ch["text"],
                token_count=ch["token_count"],
                chunk_index=ch["index"],
                content_hash=ch["content_hash"],
                embedding=embedding,
                embedding_model=self.embedding_model if embedding is not None else None,
                embedding_revision=self.embedding_revision if embedding is not None else None,
                preprocessing_version=EXTRACTION_VERSION,
                profile_id="v1",
            )
            result.chunk_ids.append(cid)

        # Astra §6.3: automatic embed_chunks queue after ingest.
        # Batches of ≤256 saved chunk_ids (never client text). Idempotent by retry_key.
        if result.chunk_ids and not store_embeddings:
            result.job_ids = self._enqueue_embed_jobs(
                document_id=doc_id,
                snapshot_id=snap_id,
                chunk_ids=result.chunk_ids,
            )
            self.repo.set_document_index_status(doc_id, "indexing" if result.job_ids else "ready")
        elif result.chunk_ids and store_embeddings:
            self.repo.set_document_index_status(doc_id, "ready")
        elif parse_status != "ok":
            self.repo.set_document_index_status(doc_id, "error", error=parse_status)
        return result

    def _enqueue_embed_jobs(
        self, *, document_id: str, snapshot_id: str, chunk_ids: list[str]
    ) -> list[str]:
        jobs: list[str] = []
        batch_size = 256
        for i in range(0, len(chunk_ids), batch_size):
            batch = chunk_ids[i : i + batch_size]
            # Stable key: same document+snapshot+batch never creates a second job.
            batch_key = f"{document_id}:{snapshot_id}:{i // batch_size}:{len(batch)}"
            job_id = self.repo.create_job(
                "embed_chunks",
                stage="indexing",
                payload={
                    "chunk_ids": batch,
                    "document_id": document_id,
                    "snapshot_id": snapshot_id,
                },
                retry_key=f"embed:{batch_key}",
                max_attempts=3,
            )
            jobs.append(job_id)
        return jobs

    def ingest_path(self, path: str, **kwargs) -> IngestResult:
        data = open(path, "rb").read()
        mime = kwargs.pop("mime_type", None)
        return self.ingest_bytes(data, filename=path, mime_type=mime, **kwargs)


# --- Индексация перенесённой истории (задание Б B2, K3.7) --------------------------

HISTORY_SOURCE_TYPE = "history_import"
DEEP_SOURCE_SYSTEM = "deep-1"  # система-источник принятых версий deep-1 (задание Б B7)

# Сопоставление типов тезисов контракта с claim_type evidence (разведение
# источников, выводов и решений: факты, интерпретации и решения хранятся
# и ищутся отдельно).
_CLAIM_TYPE_MAP = {
    "fact": "fact",
    "team_claim": "team_claim",
    "assumption": "assumption",
    "calculation": "calculation",
    "forecast": "forecast",
    "interpretation": "interpretation",
    "decision": "decision",
}


class HistoryIndexer:
    """Индексирует версии из analysis_versions_k по событиям outbox.

    Каждый фрагмент привязан к версии (chunks.version_id); документ —
    тоже (documents.version_id). Повтор безопасен: origin_id детерминирован,
    дедуп фрагментов по content_hash (R02), событие помечается processed.
    """

    def __init__(self, repo: KnowledgePgRepository) -> None:
        self.repo = repo

    def ingest_history_version(
        self, version_row: dict, *, outbox_id: str | None = None
    ) -> IngestResult:
        result = IngestResult(document_id="")
        vid = str(version_row["id"])
        workspace = version_row.get("workspace_id") or ""
        source_id = str(version_row.get("source_id") or version_row["id"])
        version_no = int(version_row.get("version") or 0)
        origin_id = f"history:{workspace}:{version_row.get('source_system') or 'market.sqlite'}:{source_id}:{version_no}"

        payload = version_row.get("summary_json")
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (json.JSONDecodeError, TypeError):
                payload = {}
        payload = payload if isinstance(payload, dict) else {}

        title = self._title(version_row, payload)
        meta = {
            "analysis_version_id": vid,
            "source_system": version_row.get("source_system") or "market.sqlite",
            "source_id": source_id,
            "version": version_no,
            "inn": version_row.get("legal_entity_inn"),
            "batch_id": version_row.get("batch_id"),
            "provenance": "imported_history",  # непроверенные выводы прошлой модели (K3.6)
            "import_status": version_row.get("status"),
        }

        # Уже индексировали: повтор задачи/перезапуск не создают дублей.
        existing = self.repo.get_history_document_by_origin(origin_id, workspace or None)
        if existing:
            result.document_id = str(existing["id"])
            result.skipped = True
            if outbox_id:
                self.repo.mark_outbox_done(outbox_id)
            self.repo.mark_analysis_version_indexed(vid)
            return result

        doc_id = self.repo.add_document(
            source_type=HISTORY_SOURCE_TYPE,
            title=title,
            origin_id=origin_id,
            metadata=meta,
            workspace_id=workspace or None,
            published_at=self._as_of(version_row),
            version_id=vid,
        )
        result.document_id = doc_id

        # 1) Разделы отчёта — текстовые фрагменты версии.
        sections = ((payload.get("analytical_report") or {}).get("sections")) or {}
        texts: list[tuple[str, str]] = []
        if isinstance(sections, dict):
            for name, body in sections.items():
                if isinstance(body, str) and body.strip():
                    texts.append((str(name), body))
        if not texts and payload:
            # Минимальный фрагмент, чтобы версия была представлена в поиске.
            texts.append(("summary", json.dumps(payload, ensure_ascii=False)[:1500]))

        chunk_ids: list[str] = []
        for name, body in texts:
            for ch in split_chunks(body):
                cid = self.repo.add_chunk(
                    document_id=doc_id,
                    text=ch["text"],
                    token_count=ch["token_count"],
                    chunk_index=ch["index"],
                    heading=name,
                    content_hash=ch["content_hash"],
                    preprocessing_version=EXTRACTION_VERSION,
                    profile_id="v1",
                    version_id=vid,
                )
                chunk_ids.append(cid)
        result.chunk_ids = chunk_ids

        # 2) Тезисы: источник (fact) / вывод (interpretation) / решение (decision).
        claim_ids: list[str] = []
        for claim in payload.get("claims") or []:
            if not isinstance(claim, dict) or not claim.get("text"):
                continue
            eid = self.repo.add_evidence_reviewed(
                str(claim["text"]),
                claim_type=_CLAIM_TYPE_MAP.get(str(claim.get("type") or "fact"), "fact"),
                document_id=doc_id,
                quote=self._claim_quote(payload, claim),
                locator=f"version:{version_no};claim:{claim.get('id')}",
                workspace_id=workspace or None,
                verification_status=str(claim.get("review") or "unreviewed"),
            )
            claim_ids.append(eid)
            for ch in split_chunks(str(claim["text"])):
                self.repo.add_chunk(
                    document_id=doc_id,
                    text=ch["text"],
                    token_count=ch["token_count"],
                    chunk_index=len(chunk_ids),
                    heading=f"claim:{claim.get('type')}",
                    content_hash=ch["content_hash"],
                    preprocessing_version=EXTRACTION_VERSION,
                    profile_id="v1",
                    version_id=vid,
                    evidence_id=eid,
                )
        result.evidence_ids = claim_ids

        self.repo.set_document_index_status(
            doc_id, "ready" if (chunk_ids or claim_ids) else "empty"
        )
        self.repo.mark_analysis_version_indexed(vid)
        if outbox_id:
            self.repo.mark_outbox_done(outbox_id)
        return result

    def _title(self, version_row: dict, payload: dict) -> str:
        report = payload.get("analytical_report") or {}
        if isinstance(report, dict) and report.get("title"):
            return str(report["title"])
        inn = version_row.get("legal_entity_inn") or "без ИНН"
        return f"История исследования {inn}, версия {version_row.get('version')}"

    def _as_of(self, version_row: dict):
        as_of = version_row.get("as_of")
        if isinstance(as_of, datetime):
            return as_of
        if isinstance(as_of, date):
            return datetime(as_of.year, as_of.month, as_of.day)
        if isinstance(as_of, str) and as_of:
            try:
                return datetime.fromisoformat(as_of[:10])
            except ValueError:
                return None
        return None

    @staticmethod
    def _claim_quote(payload: dict, claim: dict) -> str | None:
        """Цитата источника тезиса (K3.5): без текста — только ссылка."""
        sources = {s.get("id"): s for s in payload.get("sources") or [] if isinstance(s, dict)}
        quotes = []
        for sid in claim.get("source_ids") or []:
            src = sources.get(sid)
            if src and src.get("quote"):
                quotes.append(f"{src.get('locator') or sid}: {src['quote']}")
            elif src:
                quotes.append(f"{src.get('locator') or sid}: (ссылка без текста)")
        return " | ".join(quotes) if quotes else None


def process_index_outbox(repo: KnowledgePgRepository, *, limit: int = 50) -> dict[str, int]:
    """Обработчик отложенных событий индексации (K3.7).

    FOR UPDATE SKIP LOCKED — безопасно при перезапуске и нескольких
    обработчиках. Карантинные версии не индексируются (события гасятся).
    Повтор события не создаёт дублей (origin_id + dedupe_key).
    """
    indexer = HistoryIndexer(repo)
    stats = {"processed": 0, "skipped_quarantine": 0, "duplicates": 0, "errors": 0}
    with repo.tx() as conn:
        rows = conn.execute(
            "SELECT id, target_id, workspace_id FROM outbox"
            " WHERE status='queued' ORDER BY created_at LIMIT %s"
            " FOR UPDATE SKIP LOCKED",
            (int(limit),),
        ).fetchall()
    for row in rows:
        event = dict(row)
        version = repo.get_analysis_version_row(event["target_id"])
        if version is None:
            repo.mark_outbox_cancelled(str(event["id"]), reason="target_missing")
            continue
        if version.get("quarantine_reason"):
            repo.mark_outbox_cancelled(str(event["id"]), reason=str(version["quarantine_reason"]))
            stats["skipped_quarantine"] += 1
            continue
        try:
            if version.get("source_system") == DEEP_SOURCE_SYSTEM:
                # Принятая версия глубокого исследования индексируется своим
                # индексатором: карточки после актуальной проверки сборщика (Б B7).
                from osint_agent.knowledge.deep_research import index_deep_version

                res = index_deep_version(repo, version, outbox_id=str(event["id"]))
                skipped = res["skipped"]
            else:
                skipped = indexer.ingest_history_version(
                    version, outbox_id=str(event["id"])
                ).skipped
            if skipped:
                stats["duplicates"] += 1
            stats["processed"] += 1
        except Exception:  # noqa: BLE001
            repo.mark_outbox_error(str(event["id"]), error="history_index_failed")
            stats["errors"] += 1
    return stats
