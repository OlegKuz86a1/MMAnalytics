"""Private D1 workspace. One immutable source snapshot and one decision for both files."""

import hashlib
import json
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Form, HTTPException, Response, UploadFile
from pydantic import Field

from ..fund_docs import office_templates as office
from ..fund_docs import quarter
from ..pitchdeck import documents
from . import deals


def workspace(response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    if not deals.documents_enabled():
        raise HTTPException(404, "Раздел недоступен.")
    with deals.connection(write=True) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS quarter_reports(
          id TEXT PRIMARY KEY, deal_id TEXT REFERENCES deals(id), token TEXT NOT NULL,
          state TEXT NOT NULL, docx BLOB, xlsx BLOB, UNIQUE(deal_id, token));
        CREATE TABLE IF NOT EXISTS quarter_dependencies(
          source TEXT REFERENCES filings(id), output TEXT REFERENCES filings(id),
          PRIMARY KEY(source,output));
        CREATE TRIGGER IF NOT EXISTS quarter_revoke AFTER UPDATE OF removed ON filings
        WHEN NEW.removed=1 AND OLD.removed=0
        BEGIN
          UPDATE filings SET removed=1,sha=NULL WHERE id IN
            (SELECT output FROM quarter_dependencies WHERE source=NEW.id);
          DELETE FROM blobs WHERE deal_id=NEW.deal_id AND NOT EXISTS
            (SELECT 1 FROM filings WHERE deal_id=NEW.deal_id AND sha=blobs.sha AND removed=0);
        END;
        """)


router = APIRouter(
    prefix=deals.router.prefix + "/{deal_id}/reports", dependencies=[Depends(workspace)]
)
Format = Literal["docx", "xlsx"]
RETRY = "Данные изменились. Сохраните свой текст и откройте последнюю версию."
MISSING = "Один из документов недоступен. Проверьте состав материалов."


def source(db, key, uid):
    row = db.execute(
        """SELECT id,name,stage,version,sha,size FROM filings WHERE deal_id=? AND id=? AND removed=0
                   AND NOT EXISTS (SELECT 1 FROM quarter_dependencies WHERE output=filings.id)""",
        (key, uid),
    ).fetchone()
    if not row:
        raise HTTPException(404, MISSING)
    # A release based solely on a project analysis has no filing dependencies.
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='form_runs'").fetchone():
        if db.execute("SELECT 1 FROM form_runs WHERE output=?", (uid,)).fetchone():
            raise HTTPException(404, MISSING)
    return dict(row)


def validate(db, key, state):
    deals.current(db, key)
    for item in state["files"]:
        if source(db, key, item["id"]) != item:
            raise HTTPException(409, RETRY)


def read(db, key, rid, version=None):
    row = db.execute(
        "SELECT * FROM quarter_reports WHERE deal_id=? AND id=?", (key, str(rid))
    ).fetchone()
    if not row:
        raise HTTPException(404, "Документ не найден.")
    state = json.loads(row["state"])
    validate(db, key, state)
    if version is not None and (state["version"] != version or state["outputs"]):
        raise HTTPException(409, RETRY)
    return state, row


def persist(db, state):
    state["version"] += 1
    state["updated"] = deals.now()
    db.execute(
        "UPDATE quarter_reports SET state=? WHERE id=?",
        (json.dumps(state, ensure_ascii=False), state["id"]),
    )
    return state


@router.get("")
def index(deal_id: UUID):
    key = str(deal_id)
    with deals.connection() as db:
        deals.current(db, key)
        result = []
        for row in db.execute(
            "SELECT state FROM quarter_reports WHERE deal_id=? ORDER BY rowid DESC", (key,)
        ):
            state = json.loads(row[0])
            try:
                validate(db, key, state)
            except HTTPException:
                continue
            result.append(
                {k: state[k] for k in ("id", "title", "period", "formats", "updated", "outputs")}
            )
        return result


@router.get("/blank/{fmt}")
def template(deal_id: UUID, fmt: Format):
    with deals.connection() as db:
        deals.current(db, str(deal_id))
    return Response(
        office.blank(fmt),
        media_type=office.TYPES[fmt],
        headers={"Content-Disposition": "attachment; filename=quarter." + fmt},
    )


def load_template(fmt, file, prior):
    if file:
        if Path(file.filename or "").suffix.lower() != "." + fmt:
            raise HTTPException(422, "Проверьте расширение бланка.")
        return file.file.read(office.MAX_TEMPLATE + 1)
    if prior and prior[fmt] is not None:
        return prior[fmt]
    return office.blank(fmt)


def render(data, fmt, state):
    try:
        return office.fill(data, fmt, state["values"])
    except (ValueError, documents.DeckReadError) as error:
        raise HTTPException(422, f"Бланк {fmt.upper()} — {error}") from error
    except Exception as error:
        raise HTTPException(422, "Проверьте формат и целостность бланка.") from error


def existing(db, key, token):
    row = db.execute(
        "SELECT id FROM quarter_reports WHERE deal_id=? AND token=?", (key, str(token))
    ).fetchone()
    return read(db, key, row[0])[0] if row else None


@router.post("")
def create(
    deal_id: UUID,
    revision: int = Form(),
    token: UUID = Form(),
    title: str = Form(max_length=140),
    period: str = Form(pattern=r"^20[0-9]{2}-Q[1-4]$"),
    formats: Literal["docx", "xlsx", "both"] = Form(),
    files: list[UUID] = Form(),
    docx: UploadFile | None = None,
    xlsx: UploadFile | None = None,
    parent: UUID | None = Form(None),
    parent_version: int | None = Form(None),
):
    key = str(deal_id)
    if not (1 <= len(files) <= 6) or len(set(files)) != len(files):
        raise HTTPException(422, "Выберите от одного до шести разных файлов.")
    if not title.strip() or any(ord(c) < 32 for c in title):
        raise HTTPException(422, "Укажите название документа.")
    prior = prior_row = None
    with deals.connection() as db:
        if found := existing(db, key, token):
            return found
        deal = deals.current(db, key, revision)
        if parent:
            prior, prior_row = read(db, key, parent)
            if (
                prior["period"] != period
                or prior["version"] != parent_version
                or prior["project"] != deal["name"]
            ):
                raise HTTPException(409, RETRY)
        refs = [source(db, key, str(uid)) for uid in files]
        if sum(f["size"] for f in refs) > documents.MAX_BYTES:
            raise HTTPException(413, "Выберите файлы общим размером до 60 МБ.")
        if len({f["sha"] for f in refs}) != len(refs) or len(
            {f["name"].casefold() for f in refs}
        ) != len(refs):
            raise HTTPException(422, "Выберите по одной версии каждого файла без повторов.")
        cache = prior["cache"] if prior else {}
        material = {
            f["id"]: db.execute(
                "SELECT data FROM blobs WHERE deal_id=? AND sha=?", (key, f["sha"])
            ).fetchone()[0]
            for f in refs
            if f["id"] not in cache
        }
    records = {}
    for f in refs:
        try:
            records[f["id"]] = cache.get(f["id"]) or quarter.extract(
                dict(f, data=material[f["id"]]), deal["name"], period
            )
        except (ValueError, documents.DeckReadError) as exc:
            raise HTTPException(422, f"{f['name']} — {exc}") from exc
        except Exception as exc:
            raise HTTPException(422, f"Не удалось прочитать {f['name']}. Проверьте файл.") from exc
    if (
        sum(r["chars"] for r in records.values()) > documents.MAX_CHARS
        or sum(r["parts"] for r in records.values()) > documents.MAX_PARTS
    ):
        raise HTTPException(422, "Оставьте до 100 страниц или блоков и до 180 000 знаков.")
    kinds = list(office.TYPES) if formats == "both" else [formats]
    state = dict(
        id=str(uuid4()),
        version=1,
        project=deal["name"],
        stage=deal["stage"],
        deal_id=key,
        period=period,
        title=title.strip(),
        updated=deals.now(),
        files=refs,
        formats=kinds,
        outputs={},
        templates={},
        parent=str(parent) if parent else None,
        author="Локальный аналитик",
        cache=records,
        entries=[e for r in records.values() for e in r["entries"]],
        warnings=[f["name"] + " — " + w for f in refs for w in records[f["id"]]["warnings"]],
        formulas={"delta": "actual - plan", "percent": "delta / abs(plan)"},
    )
    quarter.initialize(state, prior)
    blanks = {}
    for fmt in kinds:
        blanks[fmt] = load_template(fmt, docx if fmt == "docx" else xlsx, prior_row)
        render(blanks[fmt], fmt, state)
        state["templates"][fmt] = hashlib.sha256(blanks[fmt]).hexdigest()
    with deals.connection(write=True) as db:
        if found := existing(db, key, token):
            return found
        deals.current(db, key, revision)
        validate(db, key, state)
        if parent and read(db, key, parent)[0]["version"] != parent_version:
            raise HTTPException(409, RETRY)
        db.execute(
            "INSERT INTO quarter_reports VALUES(?,?,?,?,?,?)",
            (
                state["id"],
                key,
                str(token),
                json.dumps(state, ensure_ascii=False),
                blanks.get("docx"),
                blanks.get("xlsx"),
            ),
        )
    return state


@router.get("/{rid}")
def report(deal_id: UUID, rid: UUID):
    with deals.connection() as db:
        return read(db, str(deal_id), rid)[0]


@router.get("/{rid}/draft/{fmt}")
def draft(deal_id: UUID, rid: UUID, fmt: Format, version: int):
    key = str(deal_id)
    with deals.connection() as db:
        state, row = read(db, key, rid, version)
        if fmt not in state["formats"]:
            raise HTTPException(404, "Формат не выбран.")
    state["values"]["title"] = "Черновик. " + state["title"]
    data = render(row[fmt], fmt, state)
    with deals.connection() as db:
        read(db, key, rid, version)
    return Response(
        data,
        media_type=office.TYPES[fmt],
        headers={
            "Content-Disposition": "attachment; filename=draft." + fmt,
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


class Version(deals.Fields):
    version: int = Field(ge=1)


class Edit(Version):
    selection: dict[Literal["plan", "actual"], str]
    manual: dict[Literal["plan", "actual"], str]
    reason: str = Field(max_length=500)
    note: str = Field(max_length=600)


@router.put("/{rid}")
def edit(deal_id: UUID, rid: UUID, body: Edit):
    with deals.connection(write=True) as db:
        state, _ = read(db, str(deal_id), rid, body.version)
        patch = body.model_dump(exclude={"version"})
        if any(ord(c) < 32 and c not in "\n\t\r" for c in body.note + body.reason):
            raise HTTPException(422, "Удалите служебные символы.")
        patch["manual"] = {
            k: v for k, v in body.manual.items() if body.selection.get(k) == "manual"
        }
        old = {k: state[k] for k in patch}
        if old == patch:
            return state
        state.update(patch)
        try:
            quarter.evaluate(state)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        state["changes"].append(
            dict(stamp=deals.now(), author=state["author"], before=old, after=patch)
        )
        return persist(db, state)


@router.post("/{rid}/release")
def release(deal_id: UUID, rid: UUID, body: Version):
    key = str(deal_id)
    with deals.connection() as db:
        state, row = read(db, key, rid)
        if state["outputs"]:
            return state
        if state["version"] != body.version:
            raise HTTPException(409, RETRY)
        quarter.evaluate(state)
        if state["issues"]:
            raise HTTPException(409, " ".join(state["issues"]))
    results = {fmt: render(row[fmt], fmt, state) for fmt in state["formats"]}
    with deals.connection(write=True) as db:
        state, _ = read(db, key, rid)
        if state["outputs"]:
            return state
        deal = deals.current(db, key)
        if (
            state["version"] != body.version
            or deal["name"] != state["project"]
            or deal["stage"] != state.get("stage", deal["stage"])
        ):
            raise HTTPException(409, RETRY)
        for fmt, data in results.items():
            name = (
                documents.clean(state["title"].replace("/", "-").replace("\\", "-"))
                + " "
                + state["period"]
                + "."
                + fmt
            )
            sha = hashlib.sha256(data).hexdigest()
            uid = deals.store_file(db, key, deal["stage"], name, data, sha)
            db.executemany(
                "INSERT INTO quarter_dependencies VALUES(?,?)",
                [(item["id"], uid) for item in state["files"]],
            )
            state["outputs"][fmt] = uid
        return persist(db, state)
