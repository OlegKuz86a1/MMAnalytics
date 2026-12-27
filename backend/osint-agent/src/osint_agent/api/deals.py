"""Fund-scoped deal register for the private workspace. Independent from analysis runs."""

import asyncio
import hashlib
import json
import os
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote
from uuid import UUID, uuid4

from fastapi import APIRouter, File, HTTPException, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from osint_agent import event_log, fund_scope

from ..pitchdeck import documents
from . import pitchdeck

router = APIRouter(prefix="/api/v1/pitchdeck/projects/deals", tags=["deals"])
Stage = Literal["screening", "ic1", "review", "ic2", "closing", "monitoring", "exit"]
Amount = Annotated[str, Field(pattern=r"^-?\d{1,15}(\.\d{1,6})?$")]
Label = Annotated[str, Field(min_length=1, max_length=180)]
ROOM_BYTES = 250 * 1024**2
_SCHEMA = """
CREATE TABLE IF NOT EXISTS deals (
    id TEXT PRIMARY KEY, project_id TEXT UNIQUE, name TEXT NOT NULL, stage TEXT NOT NULL,
    owner TEXT NOT NULL, next_action TEXT NOT NULL, revision INTEGER NOT NULL, updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS changes (
    deal_id TEXT REFERENCES deals(id), revision INTEGER, stamp TEXT, description TEXT,
    PRIMARY KEY (deal_id,revision)
);
CREATE TABLE IF NOT EXISTS metrics (
    deal_id TEXT REFERENCES deals(id), period TEXT, indicator_key TEXT,
    payload TEXT NOT NULL, PRIMARY KEY(deal_id,period,indicator_key)
);
CREATE TABLE IF NOT EXISTS blobs (
    deal_id TEXT REFERENCES deals(id), sha TEXT NOT NULL, data BLOB NOT NULL,
    PRIMARY KEY(deal_id,sha)
);
CREATE TABLE IF NOT EXISTS filings (
    id TEXT PRIMARY KEY, deal_id TEXT NOT NULL, stage TEXT NOT NULL, name TEXT NOT NULL,
    name_key TEXT NOT NULL, version INTEGER NOT NULL, sha TEXT,
    size INTEGER NOT NULL, added TEXT NOT NULL, removed INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(deal_id,sha) REFERENCES blobs(deal_id,sha),
    UNIQUE (deal_id,stage,name_key,version)
);
"""


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Deal(Fields):
    name: Label
    project_id: UUID | None = None
    stage: Stage = "screening"
    owner: str = Field("", max_length=120)
    next_action: str = Field("", max_length=600)


class Metric(Fields):
    period: str = Field(pattern=r"^20[0-9]{2}-Q[1-4]$")
    indicator: Label
    plan: Amount | None = None
    actual: Amount
    unit: str = Field(min_length=1, max_length=30)
    source: str = Field(min_length=1, max_length=400)
    note: str = Field("", max_length=600)


@contextmanager
def connection(*, write=False):
    repo = pitchdeck.get_repository()
    with closing(sqlite3.connect(repo.root / "deals.sqlite3", timeout=8)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(_SCHEMA)
        with db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db


def now():
    return datetime.now(timezone.utc).isoformat()


def current(db, key, revision=None):
    deal = db.execute("SELECT * FROM deals WHERE id=?", (key,)).fetchone()
    if not deal:
        raise HTTPException(404, "Сделка не найдена.")
    if revision is not None and deal["revision"] != revision:
        raise HTTPException(409, "Данные изменились. Обновите страницу и проверьте новую версию.")
    return deal


def changed(db, key, description):
    stamp = now()
    db.execute("UPDATE deals SET revision=revision+1,updated=? WHERE id=?", (stamp, key))
    db.execute(
        "INSERT INTO changes SELECT id,revision,updated,? FROM deals WHERE id=?",
        (description, key),
    )


def documents_enabled():
    # A named repository can only be installed by the private directory after access checks.
    if fund_scope.current.get() is not None:
        return True
    private = os.getenv("MMA_DOCUMENTS_PRIVATE_ROOT")
    if private:
        path = Path(private)
        return bool(
            path.is_absolute()
            and path.is_dir()
            and path.resolve() == Path(pitchdeck.get_repository().root).resolve()
        )
    root = os.getenv("MMA_DOCUMENTS_D1_ROOT")
    return bool(root and Path(root).name == "documents-d1"
                and Path(root).resolve() == Path(pitchdeck.get_repository().root).resolve())


def detail(db, row):
    key = row["id"]
    metrics = [
        json.loads(m[0])
        for m in db.execute(
            "SELECT payload FROM metrics WHERE deal_id=? ORDER BY period DESC,indicator_key", (key,)
        )
    ]
    files = db.execute(
        "SELECT id,stage,name,version,size,added FROM filings "
        "WHERE deal_id=? AND removed=0 ORDER BY added DESC",
        (key,),
    )
    log = db.execute(
        "SELECT stamp,description FROM changes WHERE deal_id=? ORDER BY revision DESC LIMIT 50",
        (key,),
    )
    return dict(
        row,
        **({"document_preparation": True} if documents_enabled() else {}),
        metrics=metrics,
        files=[dict(f) for f in files],
        history=[dict(e) for e in log],
    )


@router.get("")
def catalogue():
    with connection() as db:
        return [detail(db, row) for row in db.execute("SELECT * FROM deals ORDER BY updated DESC")]


@router.get("/{deal_id}")
def read(deal_id: UUID):
    with connection() as db:
        return detail(db, current(db, str(deal_id)))


def save(body, key, revision=None):
    project = str(body.project_id) if body.project_id else None
    with connection(write=True) as db:
        old = current(db, key, revision) if revision is not None else None
        if old and old["project_id"] and project != old["project_id"]:
            raise HTTPException(409, "Сделку нельзя перенести в другой проект.")
        if project and (not old or not old["project_id"]):
            if not pitchdeck.get_repository().get(project):
                raise HTTPException(404, "Проект не найден.")
            if db.execute("SELECT 1 FROM deals WHERE project_id=?", (project,)).fetchone():
                raise HTTPException(409, "Для этого проекта уже есть дата-рум.")
        args = (project, body.name, body.stage, body.owner, body.next_action, key)
        if old:
            db.execute(
                "UPDATE deals SET project_id=?,name=?,stage=?,owner=?,next_action=? WHERE id=?",
                args,
            )
            event = "Аналитик обновил карточку сделки"
        else:
            db.execute(
                "INSERT INTO deals(project_id,name,stage,owner,next_action,id,revision,updated) "
                "VALUES(?,?,?,?,?,?,0,'')",
                args,
            )
            event = "Аналитик создал сделку"
        changed(db, key, event + ". Этап: " + STAGE_NAMES[body.stage])
        return detail(db, current(db, key))


STAGE_NAMES = dict(
    screening="Скрининг",
    ic1="ИК1",
    review="Комплексная проверка",
    ic2="ИК2",
    closing="Закрытие сделки",
    monitoring="Мониторинг",
    exit="Выход",
)


@router.post("", status_code=201)
def create(body: Deal):
    key = str(uuid4())
    result = save(body, key)
    event_log.bind_project(key)
    event_log.emit("deal.create", "deal.create", "success")
    return result


@router.put("/{deal_id}")
def update(deal_id: UUID, revision: int, body: Deal):
    return save(body, str(deal_id), revision)


@router.put("/{deal_id}/metrics")
def update_metric(deal_id: UUID, revision: int, body: Metric):
    key = str(deal_id)
    indicator = " ".join(body.indicator.casefold().split())
    with connection(write=True) as db:
        current(db, key, revision)
        values = body.model_dump()
        if body.plan is not None:
            planned, actual = Decimal(body.plan), Decimal(body.actual)
            diff = actual - planned
            values["change"] = str(diff)
            if planned:
                values["percent"] = f"{diff * 100 / abs(planned):.2f}"
        db.execute(
            "INSERT OR REPLACE INTO metrics VALUES(?,?,?,?)",
            (key, body.period, indicator, json.dumps(values, ensure_ascii=False)),
        )
        changed(
            db, key, f"{body.period}. {body.indicator} по данным аналитика, источник {body.source}"
        )
        return detail(db, current(db, key))


def validate(name, content):
    ext = Path(name).suffix.lower()
    if ext not in (".pdf", *documents.EXTS) or len(name) > 200:
        raise HTTPException(415, "Выберите PDF, DOCX, PPTX или XLSX с именем до 200 символов.")
    if len(content) > documents.MAX_FILE:
        raise HTTPException(413, "Один документ может занимать до 25 МБ.")
    try:
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / ("check" + ext)
            file.write_bytes(content)
            with documents.PDF_LOCK:
                documents.inspect_file(file)
    except Exception as exc:
        raise HTTPException(
            422, "Файл повреждён, защищён или содержит неподдерживаемые данные."
        ) from exc


def store_file(db, key, stage, name, content, sha):
    if db.execute(
        "SELECT 1 FROM filings WHERE deal_id=? AND stage=? AND sha=? AND removed=0",
        (key, stage, sha),
    ).fetchone():
        raise HTTPException(409, "Этот файл уже есть на выбранном этапе.")
    usage = db.execute(
        "SELECT coalesce(sum(length(data)),0) FROM blobs WHERE deal_id=? AND sha<>?", (key, sha)
    ).fetchone()[0]
    if usage + len(content) > ROOM_BYTES:
        raise HTTPException(413, "В дата-руме одной сделки можно сохранить до 250 МБ.")
    version = db.execute(
        "SELECT coalesce(max(version),0)+1 FROM filings "
        "WHERE deal_id=? AND stage=? AND name_key=?",
        (key, stage, name.casefold()),
    ).fetchone()[0]
    db.execute("INSERT OR IGNORE INTO blobs VALUES(?,?,?)", (key, sha, content))
    file_id = str(uuid4())
    db.execute(
        "INSERT INTO filings VALUES(?,?,?,?,?,?,?,?,?,0)",
        (file_id, key, stage, name, name.casefold(), version, sha, len(content), now()),
    )
    changed(db, key, f"{STAGE_NAMES[stage]}. Добавлен файл «{name}», версия {version}")
    return file_id


@router.post("/{deal_id}/files/{stage}", status_code=201)
def upload(deal_id: UUID, stage: Stage, revision: int, file: Annotated[UploadFile, File(...)]):
    key = str(deal_id)
    with connection() as db:
        current(db, key, revision)
    name = documents.clean(Path((file.filename or "").replace("\\", "/")).name)
    content = file.file.read(documents.MAX_FILE + 1)
    validate(name, content)
    sha = hashlib.sha256(content).hexdigest()
    with connection(write=True) as db:
        current(db, key, revision)
        file_id = store_file(db, key, stage, name, content, sha)
        result = detail(db, current(db, key))
    event_log.bind_project(key)
    event_log.document("document.upload", "deal." + stage, uid=file_id, sha=sha,
                       size=len(content), name=name)
    return result


@router.get("/{deal_id}/files/{file_id}")
def download(deal_id: UUID, file_id: UUID):
    with connection() as db:
        if documents_enabled():
            from .sample_forms import guard_download
            guard_download(db, str(deal_id), str(file_id))
        row = db.execute(
            "SELECT name,data,sha FROM filings JOIN blobs USING(deal_id,sha) "
            "WHERE deal_id=? AND id=? AND removed=0",
            (str(deal_id), str(file_id)),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Документ не найден в этой сделке.")
        event_log.bind_project(deal_id)
        event_log.document("document.read", "deal.download", uid=file_id, sha=row["sha"],
                           size=len(row["data"]), name=row["name"])
        return Response(
            row["data"],
            media_type="application/octet-stream",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''"
                + quote(row["name"], safe=""),
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )


@router.delete("/{deal_id}/files/{file_id}")
def remove(deal_id: UUID, file_id: UUID, revision: int):
    key = str(deal_id)
    with connection(write=True) as db:
        current(db, key, revision)
        row = db.execute(
            "SELECT * FROM filings WHERE deal_id=? AND id=? AND removed=0", (key, str(file_id))
        ).fetchone()
        if not row:
            raise HTTPException(404, "Документ не найден в этой сделке.")
        db.execute("UPDATE filings SET removed=1,sha=NULL WHERE id=?", (str(file_id),))
        db.execute(
            "DELETE FROM blobs WHERE deal_id=? AND sha=? AND NOT EXISTS "
            "(SELECT 1 FROM filings WHERE deal_id=? AND sha=? AND removed=0)",
            (key, row["sha"], key, row["sha"]),
        )
        changed(db, key, f"Удалён файл «{row['name']}», версия {row['version']}")
        return detail(db, current(db, key))


class DraftSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(max_length=32)
    files: list[UUID] = Field(default_factory=list, max_length=6)
    originals: list[Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]] = Field(
        default_factory=list, max_length=6
    )


def selected_files(key, revision, body):
    from ..pitchdeck.fund_documents import FORMS

    ids = [*body.files, *body.originals]
    if body.kind not in FORMS or not 1 <= len(ids) <= 6 or len(set(ids)) != len(ids):
        raise HTTPException(422, "Выберите шаблон и от одного до шести разных файлов.")
    with connection() as db:
        deal = current(db, key, revision)
        files = []
        size = 0
        for file in body.files:
            row = db.execute(
                "SELECT name,version,stage,data,sha FROM filings JOIN blobs USING(deal_id,sha) "
                "WHERE deal_id=? AND id=? AND removed=0",
                (key, str(file)),
            ).fetchone()
            if not row:
                raise HTTPException(404, "Документ недоступен в этой сделке.")
            size += len(row["data"])
            if size > documents.MAX_BYTES:
                raise HTTPException(413, "Общий размер файлов превышает 60 МБ.")
            event_log.document(
                "document.read", "deal.draft", uid=file, sha=row["sha"],
                size=len(row["data"]), name=row["name"],
            )
            files.append(
                (
                    f"{STAGE_NAMES[row['stage']]} · версия {row['version']} · {row['name']}",
                    row["data"],
                )
            )
        return deal["project_id"], files


@router.post("/{deal_id}/draft")
async def draft(deal_id: UUID, revision: int, body: DraftSelection):
    from ..pitchdeck import room_draft
    from . import documents as analysis

    key = str(deal_id)
    event_log.bind_project(key)
    project, files = await asyncio.to_thread(selected_files, key, revision, body)
    originals = []
    if body.originals:
        if not project:
            raise HTTPException(404, "К сделке не привязан анализ.")
        _, _, docs = await analysis.context(project)
        originals = [d for d in docs if d["sha"] in body.originals]
        if len(originals) != len(body.originals):
            raise HTTPException(409, "Состав документов изменился. Обновите страницу.")
        for doc in originals:
            event_log.document(
                "document.read", "deal.draft.original", sha=doc["sha"],
                size=doc["size"], name=doc["name"],
            )
    try:
        docs, _ = await asyncio.to_thread(documents.prepare, originals, files)
        documents.check_limits(docs)
    except documents.DeckReadError as error:
        raise HTTPException(422, str(error)) from error
    async with analysis._model:
        client = analysis.local()
        try:
            result = await room_draft.prepare(client, body.kind, docs)
        except (analysis.LocalLLMError, ValueError, KeyError, TypeError, TimeoutError) as error:
            raise HTTPException(503, "Не удалось отобрать выдержки. Повторите попытку.") from error
        finally:
            await client.aclose()
    with connection() as db:
        current(db, key, revision)
    return result
