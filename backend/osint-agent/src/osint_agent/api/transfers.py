"""Whole project/deal transfers on the private, single-host stand."""

import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing, contextmanager
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field, model_validator
from starlette.responses import JSONResponse

from .. import fund_scope
from ..research import service
from . import committee, deals, documents, organization, pitchdeck, quarter_reports, sample_forms

router = APIRouter(prefix="/api/v1/organization/transfers", tags=["funds"])
BUSY = "Идёт обработка данных. Завершите её и повторите перенос."
STALE = "Состав материалов изменился. Проверьте перенос ещё раз."
COLLISION = "В выбранном фонде уже есть такие записи. Данные не перезаписаны."
BAD = "Не удалось подтвердить целостность материалов. Перенос отменён."
UNASSIGNED = "Без привязки"


class Selection(deals.Fields):
    kind: Literal["deal", "project"]
    key: UUID
    source: UUID | None
    destination: UUID | None

    @model_validator(mode="after")
    def different(self):
        if self.source == self.destination:
            raise ValueError("same fund")
        return self


class Confirm(Selection):
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")


def conflict(message):
    raise HTTPException(409, message)


@contextmanager
def lock(root, exclusive):
    # The database write lock alone cannot protect a parallel file upload.
    import fcntl

    with (root / ".transfer.lock").open("a") as handle:
        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        try:
            fcntl.flock(handle, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            conflict(BUSY)
        yield


class WriteGate:
    def __init__(self, app, directory):
        self.app, self.directory = app, directory

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "")
        if scope["type"] != "http" or scope["method"] in {"GET", "HEAD", "OPTIONS"}:
            return await self.app(scope, receive, send)
        # Hold through ASGI background work. The commit endpoint takes an exclusive lock.
        if path.rstrip("/") == router.prefix:
            return await self.app(scope, receive, send)
        try:
            with lock(self.directory.root, False):
                if marker(self.directory).exists():
                    conflict(BUSY)
                return await self.app(scope, receive, send)
        except HTTPException as error:
            return await JSONResponse({"detail": error.detail}, status_code=error.status_code)(
                scope, receive, send
            )


def marker(directory):
    return directory.root / ".pending-move.json"


def sync_folder(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def journal(directory, record):
    path = marker(directory)
    with path.with_suffix(".tmp").open("w") as file:
        json.dump(record, file)
        file.flush()
        os.fsync(file.fileno())
    os.replace(path.with_suffix(".tmp"), path)
    sync_folder(directory.root)


def relocate(src, dst):
    if dst.exists() or dst.is_symlink() or src.is_symlink() or not src.is_dir():
        conflict(COLLISION)
    src.rename(dst)
    sync_folder(dst.parent)
    sync_folder(src.parent)


def recover(directory):
    """The durable ledger row decides which folder owns the original after a crash."""
    path = marker(directory)
    if not path.exists():
        return
    record = json.loads(path.read_text())

    def folder(k):
        uid = record[k]
        base = directory.folder(uid) if uid else directory.original
        return base / str(UUID(record["project"]))

    src, dst = folder("src"), folder("dst")
    with directory.db() as db:
        committed = db.execute("SELECT 1 FROM transfers WHERE id=?", (record["id"],)).fetchone()
    keep, other = (dst, src) if committed else (src, dst)
    if other.exists():
        relocate(other, keep)
    if keep.is_symlink() or not keep.is_dir():
        conflict(BAD)
    path.unlink()
    sync_folder(directory.root)


def initialize(directory):
    with directory.db(True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS transfers(
          id TEXT PRIMARY KEY, actor TEXT NOT NULL, stamp TEXT NOT NULL, src TEXT, dst TEXT,
          project TEXT, deal TEXT, details TEXT NOT NULL)""")
    if marker(directory).exists():
        with lock(directory.root, True):
            recover(directory)


def workspace(directory, uid):
    if uid:
        scope = directory.select(str(uid))
        root = scope.repository.root
    else:
        scope = None
        root = directory.original
        if pitchdeck.get_repository().root.resolve() != root:
            conflict(BAD)
    # Bootstrap the same optional tables as the dedicated document endpoints.
    with fund_scope.activate(scope):
        quarter_reports.workspace(Response())
        sample_forms.tables()
        committee.scope(Response())
        library = service.root()
    return root, library


def attach(db, name, path):
    if path.is_symlink() or not path.is_file():
        conflict(BAD)
    db.execute(f"ATTACH DATABASE ? AS {name}", (str(path),))
    if db.execute(f"PRAGMA {name}.journal_mode").fetchone()[0] not in {
        "delete",
        "truncate",
        "persist",
    }:
        conflict("Эта база не поддерживает общий журнал переноса.")
    db.execute(f"PRAGMA {name}.synchronous=FULL")


def digest_files(folder):
    if not folder.is_dir() or folder.is_symlink():
        conflict("Каталог анализа недоступен. Проверьте исходные файлы.")
    fingerprint = hashlib.sha256()
    count = 0
    for p in sorted(folder.rglob("*")):
        if p.is_symlink() or not (p.is_dir() or p.is_file()):
            conflict(BAD)
        if p.is_dir():
            continue
        count += 1
        fingerprint.update(str(p.relative_to(folder)).encode() + b"\0")
        content = hashlib.sha256()
        with p.open("rb") as f:
            for part in iter(lambda: f.read(1024 * 1024), b""):
                content.update(part)
        fingerprint.update(content.digest())
    return fingerprint.hexdigest(), count


def check_state(db, deal):
    for table in ("financial_checks", "form_runs"):
        for (raw,) in db.execute(f"SELECT payload FROM src.{table} WHERE deal_id=?", (deal,)):
            row = json.loads(raw)
            for step in (row, row.get("audit"), row.get("ai"), row.get("vision")):
                if not isinstance(step, dict):
                    continue
                if step.get("status") in {"writing", "reading", "running", "checking", "pending"}:
                    until = step.get("until")
                    if until is None and isinstance(step.get("started"), (int, float)):
                        until = step["started"] + 900
                    if not isinstance(until, (int, float)) or until > time.time():
                        conflict(BUSY)


def bundle(db, request):
    did = pid = None
    key = str(request.key)
    if request.kind == "deal":
        did = key
    else:
        pid = key
    column = "id" if did else "project_id"
    row = db.execute(f"SELECT * FROM src.deals WHERE {column}=?", (key,)).fetchone()
    if row:
        did, pid = row["id"], row["project_id"]
        check_state(db, did)
    elif did:
        raise HTTPException(404, "Сделка недоступна в исходном фонде.")
    analysis = None
    if pid:
        pid = str(UUID(pid))
        analysis = db.execute("SELECT * FROM sp.analyses WHERE id=?", (pid,)).fetchone()
        if not analysis:
            raise HTTPException(404, "Связанный проект недоступен. Перенос остановлен.")
        job = db.execute(
            "SELECT state FROM sp.verification_jobs WHERE analysis_id=?", (pid,)
        ).fetchone()
        if (
            analysis["status"] in {"running", "queued"}
            or pid in documents.busy
            or pitchdeck.checking(pid)
            or job
            and job[0] in {"pending", "checking"}
        ):
            conflict(BUSY)
    if (
        db.execute("SELECT 1 FROM dst.deals WHERE id=? OR project_id=?", (did, pid)).fetchone()
        or db.execute("SELECT 1 FROM dp.analyses WHERE id=?", (pid,)).fetchone()
    ):
        conflict(COLLISION)
    return row, analysis


def tables(did, pid):
    if pid:
        yield "sp", "dp", "analyses", "id=?", (pid,)
        yield "sp", "dp", "verification_jobs", "analysis_id=?", (pid,)
    if did:
        yield "src", "dst", "deals", "id=?", (did,)
        for table in (
            "changes",
            "metrics",
            "blobs",
            "filings",
            "financial_checks",
            "form_runs",
            "quarter_reports",
        ):
            yield "src", "dst", table, "deal_id=?", (did,)
        yield (
            "src",
            "dst",
            "quarter_dependencies",
            "output IN (SELECT id FROM src.filings WHERE deal_id=?)",
            (did,),
        )


def signatures(db, entries):
    result = {}
    for source, _, table, where, params in entries:
        h = hashlib.sha256()
        count = 0
        for row in db.execute(
            f"SELECT * FROM {source}.{table} WHERE {where} ORDER BY rowid", params
        ):
            count += 1
            for value in row:
                h.update(
                    hashlib.sha256(
                        value if isinstance(value, bytes) else repr(value).encode()
                    ).digest()
                )
        result[table] = (count, h.hexdigest())
    return result


def copy_templates(db, did, write):
    """Only templates used by this deal and its private drafts travel with it."""
    templates = db.execute(
        """SELECT * FROM src.form_library WHERE origin=? OR
        id IN (SELECT template FROM src.form_runs WHERE deal_id=?) ORDER BY id""",
        (did, did),
    ).fetchall()
    digests = []
    for row in templates:
        uid = row["id"]
        match = db.execute("SELECT * FROM dst.form_library WHERE id=?", (uid,)).fetchone()
        content = ("family", "edition", "name", "fmt", "sha", "reference_sha", "meta", "blank")
        if match and (
            any(row[k] != match[k] for k in content)
            or match["status"] == "draft"
            and match["origin"] != did
        ):
            conflict(COLLISION)
        if row["status"] == "draft" and row["origin"] != did:
            conflict(BAD)
        digests.append(
            (uid, row["status"], row["sha"], hashlib.sha256(row["meta"].encode()).hexdigest())
        )
        if not write:
            continue
        draft = row["status"] == "draft"
        if not match:
            # Do not publish another fund's templates to all of the receiving fund's deals.
            values = dict(row)
            values["origin"] = did if draft else None
            if not draft:
                values["status"] = "transferred"
            db.execute(
                "INSERT INTO dst.form_library VALUES(?,?,?,?,?,?,?,?,?,?,?)", tuple(values.values())
            )
        if draft:
            db.execute("DELETE FROM src.form_library WHERE id=?", (uid,))
        elif row["status"] == "transferred":
            db.execute(
                "DELETE FROM src.form_library WHERE id=? AND NOT EXISTS "
                "(SELECT 1 FROM src.form_runs WHERE template=? AND deal_id<>?)",
                (uid, uid, did),
            )
        elif row["origin"] == did:
            db.execute("UPDATE src.form_library SET origin=NULL WHERE id=?", (uid,))
    return digests


def copy_meetings(db, did, write):
    # Historical profiles use negative internal keys; active versions always start at 1.
    drafts = db.execute(
        "SELECT * FROM src.committee_drafts WHERE deal_id=? ORDER BY rowid", (did,)
    ).fetchall()
    for row in drafts if write else ():
        profile = db.execute(
            "SELECT * FROM src.committee_profiles WHERE version=?", (row["profile"],)
        ).fetchone()
        match = db.execute(
            "SELECT version FROM dst.committee_profiles WHERE payload=?", (profile["payload"],)
        ).fetchone()
        if match:
            version = match[0]
        else:
            version = db.execute(
                "SELECT min(0,coalesce(min(version),0))-1 FROM dst.committee_profiles"
            ).fetchone()[0]
            db.execute(
                "INSERT INTO dst.committee_profiles VALUES (?,?,?)",
                (version, profile["created"], profile["payload"]),
            )
        db.execute(
            "INSERT INTO dst.committee_drafts VALUES(?,?,?,?,?,?,?)",
            (
                row["id"],
                did,
                row["series"],
                row["edition"],
                version,
                row["created"],
                row["payload"],
            ),
        )
    if write:
        db.execute("DELETE FROM src.committee_drafts WHERE deal_id=?", (did,))
        db.execute(
            "DELETE FROM src.committee_profiles WHERE version<0 AND version NOT IN "
            "(SELECT profile FROM src.committee_drafts)"
        )
    return [r["id"] for r in drafts]


def linked(db, folder, library, pid, write):
    """Attach only the exact public snapshots explicitly selected by this project."""
    refs = folder / "selected-research.json"
    values = []
    cached_table = db.execute(
        "SELECT 1 FROM sp.sqlite_master WHERE name='project_research'"
    ).fetchone()
    if refs.is_file():
        if write:
            db.execute(
                "CREATE TABLE IF NOT EXISTS dp.project_research("
                "project TEXT,version TEXT,payload BLOB,PRIMARY KEY(project,version))"
            )
        for item in json.loads(refs.read_text()):
            rid = UUID(item["version"]).hex
            cached = (
                db.execute(
                    "SELECT payload FROM sp.project_research WHERE project=? AND version=?",
                    (pid, rid),
                ).fetchone()
                if cached_table
                else None
            )
            if cached:
                data = cached[0]
            else:
                files = [
                    f
                    for f in library.glob(f"*/{rid}.json")
                    if f.is_file() and not f.is_symlink() and not f.parent.is_symlink()
                ]
                if len(files) != 1:
                    conflict(
                        "Выбранная версия исследования недоступна. Проверьте источники проекта."
                    )
                data = files[0].read_bytes()
            values.append((rid, hashlib.sha256(data).hexdigest()))
            if write:
                db.execute("INSERT INTO dp.project_research VALUES(?,?,?)", (pid, rid, data))
    if write and cached_table:
        db.execute("DELETE FROM sp.project_research WHERE project=?", (pid,))
    return values


def snapshot(rid):
    repo = pitchdeck.get_repository()
    with closing(repo._connect()) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='project_research'").fetchone():
            return None
        for pid, data in db.execute(
            "SELECT project,payload FROM project_research JOIN analyses ON project=id "
            "WHERE version=?",
            (rid,),
        ):
            path = repo.folder(pid) / "selected-research.json"
            if path.is_file() and any(r["version"] == rid for r in json.loads(path.read_text())):
                return json.loads(data)
    return None


def copy_rows(db, entries):
    for source, dest, table, where, params in entries:

        def cols(schema):
            return [r[1] for r in db.execute(f"PRAGMA {schema}.table_info({table})")]

        if cols(source) != cols(dest):
            conflict(BAD)
        db.execute(
            f"INSERT INTO {dest}.{table} SELECT * FROM {source}.{table} "
            f"WHERE {where} ORDER BY rowid",
            params,
        )
        if db.execute(
            f"SELECT * FROM {source}.{table} WHERE {where} EXCEPT "
            f"SELECT * FROM {dest}.{table} WHERE {where} LIMIT 1",
            params + params,
        ).fetchone():
            conflict(BAD)


def describe(db, registry, body, src, dst, library, write):
    row, analysis = bundle(db, body)
    did = row["id"] if row else None
    pid = analysis["id"] if analysis else None
    src_id = str(body.source) if body.source else None
    dst_id = str(body.destination) if body.destination else None
    names = {f["id"]: (f["title"], f["version"]) for f in registry.rows(db)}
    names[None] = (UNASSIGNED, 0)
    entries = list(tables(did, pid))
    if pid and db.execute("SELECT 1 FROM sp.sqlite_master WHERE name='processing_jobs'").fetchone():
        if db.execute(
            "SELECT 1 FROM sp.processing_jobs WHERE analysis_id=? "
            "AND state IN ('queued','running')",
            (pid,),
        ).fetchone():
            conflict(BUSY)
        if db.execute("SELECT 1 FROM sp.processing_jobs WHERE analysis_id=?", (pid,)).fetchone():
            if not db.execute(
                "SELECT 1 FROM dp.sqlite_master WHERE name='processing_jobs'"
            ).fetchone():
                conflict("В выбранном фонде отсутствует журнал обработки проекта.")
            entries.append(("sp", "dp", "processing_jobs", "analysis_id=?", (pid,)))
    digest = signatures(db, entries)
    counts = {k: v[0] for k, v in digest.items()}
    templates = copy_templates(db, did, False) if did else []
    meetings = copy_meetings(db, did, False) if did else []
    counts.update(templates=len(templates), meetings=len(meetings))
    files = ()
    refs = []
    if pid:
        folder = src / pid
        if (dst / pid).exists() or (dst / pid).is_symlink():
            conflict(COLLISION)
        if (folder / "report-pending.json").exists():
            conflict(BUSY)
        if src.stat().st_dev != dst.stat().st_dev:
            conflict("Для переноса обе папки должны находиться на одном диске.")
        files = digest_files(folder)
        refs = linked(db, folder, library, pid, False)
        counts.update(
            project_files=files[1],
            reports=len(list(folder.glob("summary-v*.json"))),
            research=len(refs),
        )
    accounts = [
        r[0]
        for r in db.execute("SELECT account FROM members WHERE fund=? ORDER BY account", (dst_id,))
    ]
    counts["access"] = len(accounts)
    info = dict(
        source=src_id,
        destination=dst_id,
        source_name=names[src_id][0],
        destination_name=names[dst_id][0],
        project=pid,
        deal=did,
        project_name=analysis["filename"] if pid else "",
        deal_name=row["name"] if did else "",
        counts=counts,
    )
    signature = [
        info,
        accounts,
        digest,
        files,
        refs,
        templates,
        meetings,
        names[src_id],
        names[dst_id],
    ]
    checksum = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
    if not write:
        return dict(info, fingerprint=checksum)
    if body.fingerprint != checksum:
        conflict(STALE)
    stamp = deals.now()
    uid = str(uuid4())
    detail = dict(info, id=uid, stamp=stamp, actor=registry.actor)
    db.execute(
        "INSERT INTO transfers VALUES(?,?,?,?,?,?,?,?)",
        (uid, registry.actor, stamp, src_id, dst_id, pid, did, committee.dump(detail)),
    )
    copy_rows(db, entries)
    if did:
        copy_templates(db, did, True)
        copy_meetings(db, did, True)
        db.execute("UPDATE dst.deals SET revision=revision+1,updated=? WHERE id=?", (stamp, did))
        msg = f"Перенос из «{info['source_name']}» в «{info['destination_name']}»."
        db.execute(
            "INSERT INTO dst.changes SELECT id,revision,updated,? FROM dst.deals WHERE id=?",
            (msg, did),
        )
    if pid:
        linked(db, src / pid, library, pid, True)
    for source, _, table, where, params in reversed(entries):
        result = db.execute(f"DELETE FROM {source}.{table} WHERE {where}", params)
        if result.rowcount != counts[table]:
            conflict(BAD)
    for name in ("src", "dst", "sp", "dp"):
        if db.execute(f"PRAGMA {name}.foreign_key_check").fetchone():
            conflict(BAD)
    if pid:
        journal(registry, dict(id=uid, src=src_id, dst=dst_id, project=pid))
        relocate(src / pid, dst / pid)
        if digest_files(dst / pid) != files:
            conflict(BAD)
    return detail


def run(body, registry, write):
    registry.manage()

    with lock(registry.root, write):
        if write:
            recover(registry)
        elif marker(registry).exists():
            conflict(BUSY)
        try:
            src, library = workspace(registry, body.source)
            dst, _ = workspace(registry, body.destination)
            with closing(sqlite3.connect(registry.root / "organization.db", timeout=8)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA foreign_keys=ON")
                if db.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                    conflict(BAD)
                for key, root in (("src", src), ("dst", dst)):
                    attach(db, key, root / "deals.sqlite3")
                for key, root in (("sp", src), ("dp", dst)):
                    attach(db, key, root / "pitchdeck.db")
                with db:
                    db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                    db.execute("PRAGMA defer_foreign_keys=ON")
                    result = describe(db, registry, body, src, dst, library, write)
            return result
        except sqlite3.IntegrityError:
            conflict(COLLISION)
        except (sqlite3.Error, OSError, ValueError, KeyError):
            conflict(BAD)
        finally:
            if write:
                recover(registry)


@router.post("/preview")
def preview(body: Selection, registry: organization.Directory = Depends(organization.directory)):
    return run(body, registry, False)


@router.post("")
def transfer(body: Confirm, registry: organization.Directory = Depends(organization.directory)):
    return run(body, registry, True)


@router.get("")
def history(registry: organization.Directory = Depends(organization.directory)):
    registry.manage()
    with registry.db() as db:
        return [
            json.loads(row[0])
            for row in db.execute("SELECT details FROM transfers ORDER BY rowid DESC LIMIT 100")
        ]
