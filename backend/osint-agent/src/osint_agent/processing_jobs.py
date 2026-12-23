from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import logging
from contextlib import closing, suppress
from pathlib import Path
from uuid import uuid4

from osint_agent import event_log
from osint_agent.api import documents, pitchdeck, research
from osint_agent.pitchdeck import workflow
from osint_agent.pitchdeck.documents import load, store
from osint_agent.pitchdeck.llm import LocalLLMError
from osint_agent.pitchdeck.repository import PitchDeckRepository

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3

SCHEMA = """
CREATE TABLE IF NOT EXISTS processing_jobs (
    job_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    analysis_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('analysis','check','report')),
    edition INTEGER NOT NULL,
    snapshot TEXT NOT NULL,
    identity_json TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('queued','running','done','failed','cancelled')),
    attempts INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    error_code TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS processing_one_active
ON processing_jobs(analysis_id,kind) WHERE state IN ('queued','running');
CREATE INDEX IF NOT EXISTS processing_by_project ON processing_jobs(analysis_id);
"""


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def snapshot(repo, aid, kind):
    folder = repo.folder(aid)
    primary = repo.deck_path(aid)
    if not primary:
        raise FileNotFoundError()
    inputs = [primary.suffix, _digest(primary)]
    extras = folder / "extra.json"
    if extras.exists():
        inputs.append(_digest(extras))
        for doc in load(extras, []):
            path = folder / (doc["sha"] + Path(doc["name"]).suffix.lower())
            if path.parent != folder or _digest(path) != doc["sha"]:
                raise ValueError("Document changed")
    if kind == "report":
        evidence = folder / "verification.json"
        inputs.append(_digest(evidence) if evidence.exists() else "")
    return hashlib.sha256(json.dumps(inputs).encode()).hexdigest()


class JobQueue:
    def __init__(self, root, writer):
        self.root = root
        self.writer = writer
        self.worker = None
        self.repo = None
        self.lock = None
        self.wakeup = asyncio.Event()
        self.current = None
        self.log_levels = {}

    @property
    def running(self):
        return self.worker is not None and not self.worker.done()

    def start(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = (self.root / ".processing.lock").open("a")
        fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        for name in ("httpx", "httpcore"):
            client_logger = logging.getLogger(name)
            self.log_levels[name] = client_logger.level
            client_logger.setLevel(logging.WARNING)
        self.repo = PitchDeckRepository(self.root)
        with closing(self.repo._connect()) as db, db:
            db.executescript(SCHEMA)
            interrupted = {row[0] for row in db.execute(
                "SELECT job_id FROM processing_jobs WHERE state='running'"
            )}
            db.execute("UPDATE processing_jobs SET state='queued' WHERE state='running'")
        self.repo.jobs = self
        pitchdeck._repository = self.repo
        self._recover(interrupted)
        self.worker = asyncio.create_task(self._run(), name="workspace-processing")

    async def close(self):
        if self.worker:
            self.worker.cancel()
            with suppress(asyncio.CancelledError):
                await self.worker
        if self.repo is not None:
            for job in self._open():
                self._release(job)
            self.repo.jobs = None
            if pitchdeck._repository is self.repo:
                pitchdeck._repository = None
        if self.lock:
            self.lock.close()
        for name, level in self.log_levels.items():
            logging.getLogger(name).setLevel(level)

    def _open(self):
        with closing(self.repo._connect()) as db:
            return db.execute(
                "SELECT * FROM processing_jobs WHERE state IN ('queued','running') ORDER BY rowid"
            ).fetchall()

    def active(self):
        ids = {job["analysis_id"] for job in self._open()} if self.repo else set()
        return len(ids | set(documents.busy) | pitchdeck._verifying) + len(research.tasks)

    def history(self, aid):
        with closing(self.repo._connect()) as db:
            rows = db.execute(
                "SELECT job_id,run_id,kind,edition,state,attempts,created_at,updated_at,error_code "
                "FROM processing_jobs WHERE analysis_id=? ORDER BY rowid DESC LIMIT 20",
                (aid,),
            )
            return [dict(row) for row in rows]

    def _recover(self, interrupted):
        for job in self._open():
            aid = job["analysis_id"]
            state = self._outcome(job)
            if state:
                self._update(job, state)
                continue
            if job["job_id"] in interrupted:
                self._update(job, "queued", "worker_interrupted")
            if job["kind"] == "report":
                documents.busy[aid] = "Отчёт в очереди"
            elif job["kind"] == "check":
                pitchdeck._verifying.add(aid)
        with closing(self.repo._connect()) as db:
            db.execute(
                "UPDATE analyses SET status='failed', error_code='interrupted', "
                "error_message='Загрузка прервана. Загрузите документы ещё раз.' "
                "WHERE status IN ('queued','running') AND NOT EXISTS "
                "(SELECT 1 FROM processing_jobs j WHERE j.analysis_id=analyses.id "
                "AND j.kind='analysis' AND j.state='queued')"
            )
            db.commit()
        pitchdeck.resume_checks()
        pitchdeck.resume_reports()
        self.wakeup.set()

    def submit(self, aid, kind, edition=0):
        identity = event_log.job_identity()
        if asyncio.current_task() is self.worker and self.current:
            identity = json.loads(self.current["identity_json"])
        digest = snapshot(self.repo, aid, kind)
        with closing(self.repo._connect()) as db, db:
            db.execute(
                "INSERT INTO processing_jobs "
                "(job_id,run_id,analysis_id,kind,edition,snapshot,identity_json,state) "
                "VALUES (?,?,?,?,?,?,?,'queued')",
                (
                    str(uuid4()),
                    identity["run_id"],
                    aid,
                    kind,
                    edition,
                    digest,
                    json.dumps(identity),
                ),
            )
        with event_log.job_trace(self.writer, aid, identity):
            event_log.emit("processing.job", kind, "queued")
        self.wakeup.set()

    def _update(self, job, state, code=None):
        if state == "failed" and code is None:
            if job["kind"] == "analysis":
                code = (self.repo.get(job["analysis_id"]) or {}).get("error_code")
            code = code or job["kind"] + "_failed"
        with closing(self.repo._connect()) as db, db:
            db.execute(
                "UPDATE processing_jobs SET state=?,updated_at=CURRENT_TIMESTAMP,error_code=?,"
                "attempts=attempts+? WHERE job_id=?",
                (state, code, int(state == "running"), job["job_id"]),
            )

        status = {"running": "started", "done": "success", "failed": "failure"}.get(state, state)
        with event_log.job_trace(self.writer, job["analysis_id"], json.loads(job["identity_json"])):
            event_log.emit("processing.job", job["kind"], status, error_code=code)

    def _outcome(self, job):
        aid = job["analysis_id"]
        rec = self.repo.get(aid)
        if not rec:
            return "cancelled"
        if job["kind"] == "analysis":
            return rec["status"] if rec["status"] in ("done", "failed") else None
        if job["kind"] == "check":
            state = rec.get("verification_state")
            if state not in ("pending", "checking"):
                return "done" if state in ("complete", "partial") else "failed"
            return None
        folder = self.repo.folder(aid)
        if load(folder / "summary.json", {}).get("version", 0) >= job["edition"]:
            return "done"
        intent = workflow.pending(folder)
        if not intent or intent["version"] != job["edition"]:
            return "failed" if load(folder / "project-error.json", "") else "cancelled"
        return None

    def _release(self, job):
        aid = job["analysis_id"]
        if job["kind"] == "check":
            pitchdeck._verifying.discard(aid)
        if job["kind"] == "report":
            documents.busy.pop(aid, None)

    def _fail(self, job, code):
        aid = job["analysis_id"]
        message = "Проверка прервана. Проверьте документы и повторите запуск."
        folder = self.repo.folder(aid)
        if job["kind"] == "analysis":
            self.repo.set_failed(aid, code, message)
        elif job["kind"] == "check":
            self.repo.job(aid, "failed", message)
        elif folder.exists():
            store(folder / "project-error.json", message)
        workflow.finish(folder)
        self._update(job, "failed", code)
        event_log.emit("stage.check", "queue." + job["kind"], "failure", error_code=code)

    def unchanged(self, aid):
        job = self.current
        return bool(
            job
            and job["analysis_id"] == aid
            and snapshot(self.repo, aid, job["kind"]) == job["snapshot"]
        )

    async def _process(self, job):
        aid = job["analysis_id"]
        if state := self._outcome(job):
            self._update(job, state)
            return
        if not await asyncio.to_thread(self.unchanged, aid):
            self._fail(job, "inputs_changed")
            return
        self._update(job, "running")
        if job["kind"] == "analysis":
            await pitchdeck.run_analysis(aid, self.repo, pitchdeck.build_client())
        elif job["kind"] == "check":
            if not pitchdeck.auto_enabled():
                self._fail(job, "verification_disabled")
                return
            await pitchdeck.run_check(self.repo, aid)
        else:
            await documents.generate(aid, None, self.repo.folder(aid), None)
        state = self._outcome(job)
        if state:
            self._update(job, state)
        elif job["kind"] == "report" and pitchdeck.checking(aid):
            self._update(job, "cancelled", "verification_pending")
        else:
            self._fail(job, "inputs_changed")

    async def _run(self):
        while True:
            pending = self._open()
            if not pending:
                self.wakeup.clear()
                await self.wakeup.wait()
                continue
            if not (await pitchdeck.model_status()).get("model_installed"):
                await asyncio.sleep(5)
                continue
            job = self.current = pending[0]
            aid = job["analysis_id"]
            retrying = False
            with event_log.job_trace(self.writer, aid, json.loads(job["identity_json"])):
                try:
                    await self._process(job)
                except LocalLLMError as exc:
                    if exc.code == "llm_unavailable" and job["attempts"] + 1 < MAX_ATTEMPTS:
                        retrying = True
                        self._update(job, "queued", exc.code)
                        if job["kind"] == "report":
                            documents.busy[aid] = "Ждём ответа локальной модели"
                        await asyncio.sleep(2 ** job["attempts"])
                        continue
                    self._fail(job, exc.code)
                except Exception as exc:
                    logger.error("processing_failed reason=%s", type(exc).__name__)
                    self._fail(job, "processing_error")
                finally:
                    if not retrying:
                        self._release(job)
                    self.current = None
