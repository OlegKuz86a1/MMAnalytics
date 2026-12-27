"""Private, restartable checkpoints. One SQLite journal per project, deleted with its files."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from contextvars import ContextVar
from uuid import uuid4

from osint_agent import event_log

DB = "research.sqlite3"
POLICY = "research-1"
_active = ContextVar("mma_research", default=None)


def digest(value):
    # Search/slide maps can contain both JSON string keys and numeric page identifiers.
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, default=str)
    except TypeError:
        clean = json.loads(json.dumps(value, allow_nan=False, default=str))
        raw = json.dumps(clean, ensure_ascii=False, sort_keys=True, allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


class Superseded(RuntimeError):  # noqa: N818 - public worker cancellation signal
    """A later worker owns this edition."""


class Journal:
    def __init__(self, folder, version, revision, model):
        self.path = folder / DB
        from ..research import search_routes

        binding = [folder.name, revision, model, POLICY, os.getenv("MMA_QWEN_REVISION", "")]
        provider = search_routes.selected(folder) or search_routes.mode()
        if provider != "auto":
            binding.append(provider)
        self.scope = digest(binding)
        self.key = digest([folder.name, version, self.scope])
        self.reused = 0
        self.token = uuid4().hex
        now = time.time()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS active (
                    id INTEGER PRIMARY KEY CHECK(id=1), run TEXT, token TEXT,
                    edition INTEGER, started REAL, updated REAL, label TEXT, state TEXT
                );
                CREATE TABLE IF NOT EXISTS steps (
                    run TEXT, name TEXT, attempt INTEGER, inputs TEXT, state TEXT,
                    started REAL, ended REAL, checksum TEXT, payload TEXT, reason TEXT,
                    PRIMARY KEY(run,name,attempt)
                );
                CREATE TABLE IF NOT EXISTS durations (
                    run TEXT, token TEXT, phase TEXT, started REAL, ended REAL,
                    outcome TEXT, PRIMARY KEY(run,token,phase,started)
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT run,started,edition FROM active").fetchone()
            if row and row[2] > version:
                raise Superseded()
            start = row[1] if row and row[0] == self.key else now
            db.execute("UPDATE steps SET state='interrupted',ended=? WHERE state='working'", (now,))
            db.execute(
                "REPLACE INTO active VALUES (1,?,?,?,?,?,?,?)",
                (self.key, self.token, version, start, now, "Начинаем проверку", "working"),
            )
        self.path.chmod(0o600)

    @contextmanager
    def owned(self):
        if not self.path.exists():
            raise Superseded()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM active WHERE token=?", (self.token,)).fetchone():
                raise Superseded()
            yield db

    @contextmanager
    def activate(self):
        token = _active.set(self)
        try:
            yield self
        finally:
            _active.reset(token)

    def update(self, label, state="working"):
        with self.owned() as db:
            db.execute("UPDATE active SET label=?,updated=?,state=?", (label, time.time(), state))

    async def pulse(self):
        while True:
            await asyncio.sleep(10)
            with self.owned() as db:
                db.execute("UPDATE active SET updated=?", (time.time(),))

    async def step(self, name, inputs, fn, *, ttl=86400, usable=None, reusable=False):
        # Only opt-in, source-bound operations may look in the last edition.
        # Preserve request order (including the order of evidence and schema fields).
        if reusable:
            ordered = json.dumps(inputs, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            key = digest(["exact-v1", self.scope, ordered])
        else:
            key = digest(inputs)
        now = time.time()
        with self.owned() as db:
            row = db.execute(
                """SELECT attempt,inputs,state,ended,checksum,payload FROM steps
                              WHERE run=? AND name=? ORDER BY attempt DESC LIMIT 1""",
                (self.key, name),
            ).fetchone()
            if row and row[1] == key and row[2] == "done" and 0 <= now - row[3] < ttl:
                if row[5] is not None and digest(row[5]) == row[4]:
                    value = json.loads(row[5])
                    if not reusable or usable is None or usable(value):
                        return value
            attempt = row[0] + 1 if row else 1
            if reusable and not row and usable and os.getenv("MMA_REPORT_CACHE", "1") == "1":
                prior = db.execute(
                    """SELECT checksum,payload,ended FROM steps WHERE name=? AND inputs=?
                       AND state='done' AND payload IS NOT NULL AND ended > ? AND ended <= ?
                       AND run<>? ORDER BY ended DESC LIMIT 1""",
                    (name, key, now - ttl, now, self.key),
                ).fetchone()
                if prior and digest(prior[1]) == prior[0]:
                    value = json.loads(prior[1])
                    if usable(value):
                        # A cache hit must not extend the lifetime of the original decision.
                        db.execute(
                            "INSERT INTO steps VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (
                                self.key,
                                name,
                                attempt,
                                key,
                                "done",
                                prior[2],
                                prior[2],
                                prior[0],
                                prior[1],
                                "reused",
                            ),
                        )
                        self.reused += 1
                        return value
            db.execute(
                "INSERT INTO steps VALUES (?,?,?,?,?,?,NULL,NULL,NULL,NULL)",
                (self.key, name, attempt, key, "working", now),
            )
        state, reason, payload = "failed", "", None
        try:
            with event_log.stage(name) as span:
                result = await fn()
                payload = json.dumps(result, ensure_ascii=False, allow_nan=False)
                state = "done" if usable is None or usable(result) else "partial"
                if state == "partial":
                    span.fail("partial_result")
                return result
        except BaseException as exc:
            reason = type(exc).__name__
            raise
        finally:
            with self.owned() as db:
                db.execute(
                    """UPDATE steps SET state=?,ended=?,checksum=?,payload=?,reason=?
                            WHERE run=? AND name=? AND attempt=?""",
                    (state, time.time(), digest(payload), payload, reason, self.key, name, attempt),
                )

    def publish(self, fn):
        with self.owned() as db:
            fn()
            db.execute(
                "UPDATE active SET updated=?,state='done',label='Отчёт сохранён'", (time.time(),)
            )
            # Keep audit metadata, not obsolete private working copies.
            db.execute("UPDATE steps SET payload=NULL WHERE run<>?", (self.key,))


@contextmanager
def measure(phase):
    """Time side effects without recording their results as replayable work."""
    job = _active.get()
    if job is None:
        yield
        return
    started = time.time()
    outcome = "interrupted"
    try:
        yield
        outcome = "done"
    finally:
        ended = time.time()
        with job.owned() as db:
            db.execute(
                "INSERT INTO durations VALUES (?,?,?,?,?,?)",
                (job.key, job.token, phase, started, ended, outcome),
            )


async def checkpoint(name, inputs, fn, **kwargs):
    journal = _active.get()
    if journal is None:
        return await fn()
    return await journal.step(name, inputs, fn, **kwargs)


def status(folder):
    try:
        return _status(folder)
    except sqlite3.Error:
        # A concurrent initialization must not suppress the project list or progress polling.
        return None


def _status(folder):
    path = folder / DB
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        head = db.execute("SELECT run,edition,started,updated,label,state FROM active").fetchone()
        if not head:
            return None
        run, edition, started, updated, label, state = head
        rows = db.execute(
            """SELECT name,state FROM steps WHERE run=?
                             ORDER BY started,attempt""",
            (run,),
        )
        stages = dict(rows)
    now = time.time()
    return dict(
        version=edition,
        seconds=int(max(0, (now if state == "working" else updated) - started)),
        heartbeat=int(max(0, now - updated)),
        label=label,
        state=state,
        completed=sum(s == "done" for s in stages.values()),
        partial=sum(s in ("partial", "failed") for s in stages.values()),
    )
