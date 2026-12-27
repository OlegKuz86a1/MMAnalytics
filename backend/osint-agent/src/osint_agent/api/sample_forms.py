"""Reviewed, versioned Office forms on the private documents stand."""

import asyncio
import hashlib
import json
import time
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Response, UploadFile
from pydantic import Field

from ..fund_docs import finance_audit, form_review, reconcile
from ..fund_docs import form_answers as answers
from ..fund_docs import form_fields as ff
from ..fund_docs import form_layout as layout
from ..fund_docs import form_vision as vision
from ..fund_docs import office_templates as office
from ..pitchdeck import documents
from . import deals, pitchdeck
from .quarter_reports import MISSING, RETRY, source, workspace


def tables():
    with deals.connection(write=True) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS form_library(
          id TEXT PRIMARY KEY, family TEXT NOT NULL, edition INTEGER NOT NULL,
          origin TEXT REFERENCES deals(id), name TEXT NOT NULL, fmt TEXT NOT NULL,
          status TEXT NOT NULL, sha TEXT NOT NULL, reference_sha TEXT,
          meta TEXT NOT NULL, blank BLOB NOT NULL, UNIQUE(family,edition));
        CREATE TABLE IF NOT EXISTS financial_checks(
          id TEXT PRIMARY KEY, deal_id TEXT REFERENCES deals(id), fingerprint TEXT NOT NULL,
          payload TEXT NOT NULL, UNIQUE(deal_id, fingerprint));
        CREATE TABLE IF NOT EXISTS form_runs(
          id TEXT PRIMARY KEY, deal_id TEXT REFERENCES deals(id),
          template TEXT REFERENCES form_library(id),
          token TEXT NOT NULL, payload TEXT NOT NULL, output TEXT REFERENCES filings(id),
          UNIQUE(deal_id,token));
        """)


router = APIRouter(
    prefix=deals.router.prefix + "/{deal_id}/forms",
    dependencies=[Depends(workspace), Depends(tables)],
)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dump(value):
    return json.dumps(value, ensure_ascii=False)


def missing():
    raise HTTPException(404, MISSING)


def template(db, key, uid):
    deals.current(db, key)
    row = db.execute(
        "SELECT * FROM form_library WHERE id=? AND (origin=? "
        "OR status NOT IN ('draft','transferred') OR (status='transferred' AND EXISTS "
        "(SELECT 1 FROM form_runs WHERE template=form_library.id AND deal_id=?)))",
        (str(uid), key, key),
    ).fetchone()
    if not row:
        missing()
    return row


def item(row):
    return {k: row[k] for k in ("id", "family", "edition", "name", "fmt", "status")}


def originals(deal):
    if not deal["project_id"]:
        return {}
    repo = pitchdeck.get_repository()
    rec = repo.get(deal["project_id"])
    if not rec or rec["status"] != "done" or not rec.get("result"):
        return {}
    try:
        docs = documents.documents(repo, rec)
        refs = {}
        for i, doc in enumerate(docs, 1):
            uid = "analysis-" + doc["sha"]
            refs[uid] = dict(
                id=uid,
                sha=doc["sha"],
                name=doc["name"],
                size=doc["size"],
                version=i,
                stage="analysis",
                analysis=doc,
            )
        return refs
    except (OSError, ValueError, TypeError):
        return {}


def brief(ref):
    return {k: v for k, v in ref.items() if k not in ("data", "analysis")}


def validate(db, key, state):
    deal = deals.current(db, key)
    pool = originals(deal) if any(f["stage"] == "analysis" for f in state["files"]) else {}
    for f in state["files"]:
        if f["stage"] == "analysis":
            ref = pool.get(f["id"])
            if not ref or brief(ref) != f:
                missing()
        elif source(db, key, f["id"]) != f:
            missing()
    return deal


def guard_download(db, key, file_id):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='form_runs'").fetchone():
        return
    row = db.execute(
        "SELECT payload FROM form_runs WHERE deal_id=? AND output=?", (key, file_id)
    ).fetchone()
    if row:
        validate(db, key, json.loads(row[0]))


def load(db, key, rid, version=None):
    row = db.execute(
        "SELECT payload FROM form_runs WHERE id=? AND deal_id=?", (str(rid), key)
    ).fetchone()
    if not row:
        missing()
    state = json.loads(row[0])
    validate(db, key, state)
    if version is not None and (state["version"] != version or state["output"]):
        raise HTTPException(409, RETRY)
    return state


def visible(state):
    result = {k: v for k, v in state.items() if k != "cache"}
    result["review_groups"] = form_review.groups(state)
    result["can_read"] = bool(
        not state["output"]
        and answers.pending(state)
        and (
            any(r.get("fragments") for r in state["cache"].values())
            or any(r["kind"] in {"table", "chart"} for r in state.get("vision", {}).get("rows", []))
        )
    )
    if running(state) and state["ai"]["until"] < time.time():
        result["ai"] = {"status": "interrupted"}
    return result


def running(state):
    return state.get("ai", {}).get("status") in {"reading", "checking"}


@router.get("")
def catalogue(deal_id: UUID):
    key = str(deal_id)
    with deals.connection() as db:
        deal = deals.current(db, key)
        lib = db.execute(
            "SELECT id,family,edition,name,fmt,status FROM form_library "
            "WHERE status='published' OR (origin=? AND status='draft') ORDER BY rowid DESC",
            (key,),
        )
        runs = []
        for row in db.execute(
            "SELECT payload FROM form_runs WHERE deal_id=? ORDER BY rowid DESC", (key,)
        ):
            state = json.loads(row[0])
            try:
                validate(db, key, state)
            except HTTPException:
                continue
            runs.append(
                {k: state[k] for k in ("id", "name", "output", "fmt", "version", "edition")}
            )
        return dict(
            forms=[item(r) for r in lib],
            runs=runs,
            originals=[brief(r) for r in originals(deal).values()],
            excluded=[
                r[0]
                for r in db.execute(
                    "SELECT id FROM filings WHERE deal_id=? AND id IN "
                    "(SELECT output FROM quarter_dependencies UNION SELECT output FROM form_runs)",
                    (key,),
                )
            ],
        )


def recognize_example(data, fmt):
    """Reuse an exact reviewed layout if possible. No example bytes enter the library."""
    with deals.connection() as db:
        rows = db.execute(
            "SELECT name,meta,blank FROM form_library "
            "WHERE fmt=? AND status='published' ORDER BY rowid DESC LIMIT 12",
            (fmt,),
        ).fetchall()
    for row in rows:
        meta = json.loads(row["meta"])
        try:
            layout.compare_example(row["blank"], data, fmt, meta)
        except (ValueError, KeyError):
            continue
        meta["warnings"].append("Использован проверенный бланк «" + row["name"] + "».")
        return row["blank"], meta
    return layout.compile_form(data, fmt, "filled")


@router.post("/inspect")
def inspect(
    deal_id: UUID,
    file: UploadFile,
    name: str = Form(max_length=100),
    mode: Literal["blank", "filled", "pair"] = Form(),
    example: UploadFile | None = None,
    previous: UUID | None = Form(None),
):
    key = str(deal_id)
    with deals.connection() as db:
        deals.current(db, key)
    fmt = Path(file.filename or "").suffix.lower()[1:]
    if not name.strip() or fmt not in office.TYPES:
        raise HTTPException(422, "Укажите название и выберите DOCX или XLSX.")
    data = file.file.read(office.MAX_TEMPLATE + 1)
    reference = None
    try:
        if mode == "filled":
            clean, meta = recognize_example(data, fmt)
        else:
            clean, meta = layout.compile_form(data, fmt, mode)
        if mode == "pair":
            if not example or Path(example.filename or "").suffix.lower() != "." + fmt:
                raise ValueError("Выберите заполненный образец того же формата.")
            reference = example.file.read(office.MAX_TEMPLATE + 1)
            layout.compare_example(clean, reference, fmt, meta)
    except (ValueError, documents.DeckReadError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(422, "Проверьте целостность и структуру файла.") from exc
    uid = str(uuid4())
    with deals.connection(write=True) as db:
        deals.current(db, key)
        family, edition = uid, 1
        if previous:
            prev = template(db, key, previous)
            if prev["status"] != "published" or prev["fmt"] != fmt:
                raise HTTPException(409, RETRY)
            family = prev["family"]
            edition = db.execute(
                "SELECT max(edition)+1 FROM form_library WHERE family=?", (family,)
            ).fetchone()[0]
        db.execute(
            "INSERT INTO form_library VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                uid,
                family,
                edition,
                key,
                name.strip(),
                fmt,
                "draft",
                sha(data),
                sha(reference) if reference else None,
                dump(meta),
                clean,
            ),
        )
        return item(template(db, key, uid)) | meta


class Rule(deals.Fields):
    id: str = Field(max_length=6)
    label: str = Field(min_length=1, max_length=175)
    action: Literal["fill", "skip", "repeat"]
    kind: Literal["text", "number", "rub", "percent"]
    required: bool
    source: Literal["any", "docx", "xlsx", "pdf", "pptx"]


class Approve(deals.Fields):
    reviewed: Literal[True]
    fields: list[Rule] = Field(max_length=180)


@router.get("/library/{uid}")
def view(deal_id: UUID, uid: UUID):
    with deals.connection() as db:
        row = template(db, str(deal_id), uid)
        return item(row) | json.loads(row["meta"])


@router.post("/library/{uid}/publish")
def publish(deal_id: UUID, uid: UUID, body: Approve):
    with deals.connection(write=True) as db:
        row = template(db, str(deal_id), uid)
        if row["status"] != "draft":
            raise HTTPException(409, RETRY)
        meta = json.loads(row["meta"])
        if [r.id for r in body.fields] != [f["id"] for f in meta["fields"]]:
            raise HTTPException(409, RETRY)
        active = set()
        for rule, f in zip(body.fields, meta["fields"], strict=True):
            if rule.action == "repeat" and (not f["repeat"] or rule.kind != "text"):
                raise HTTPException(422, "Повтор доступен для текстовой строки таблицы Word.")
            if f.get("year") and (rule.label != f["label"] or rule.kind != "rub"):
                raise HTTPException(
                    422, "В годовой таблице сохраните показатель, период и единицу."
                )
            if rule.label != f["label"]:
                f["key"] = ff.key(rule.label)
            if rule.action != "skip":
                identity = (f["key"], f.get("year"), f.get("scenario"))
                if not f["key"] or identity in active:
                    raise HTTPException(422, "Проверьте названия. Каждому полю нужна своя подпись.")
                if f["key"] == "project" and rule.kind != "text":
                    raise HTTPException(422, "Название проекта должно быть текстом.")
                active.add(identity)
            f.update(rule.model_dump())
        if not active:
            raise HTTPException(422, "Оставьте хотя бы одно поле для заполнения.")
        if db.execute(
            "SELECT 1 FROM form_library WHERE family=? AND edition>? AND status='published'",
            (row["family"], row["edition"]),
        ).fetchone():
            raise HTTPException(409, RETRY)
        db.execute(
            "UPDATE form_library SET status='archived' WHERE family=? AND status='published'",
            (row["family"],),
        )
        db.execute(
            "UPDATE form_library SET status='published',meta=? WHERE id=?", (dump(meta), str(uid))
        )
        return item(template(db, str(deal_id), uid))


@router.post("/library/{uid}/archive")
def archive(deal_id: UUID, uid: UUID):
    with deals.connection(write=True) as db:
        row = template(db, str(deal_id), uid)
        if row["status"] == "draft":
            db.execute("DELETE FROM form_library WHERE id=?", (str(uid),))
        elif row["status"] == "transferred":
            raise HTTPException(409, "Этот образец доступен только в материалах сделки.")
        else:
            db.execute("UPDATE form_library SET status='archived' WHERE id=?", (str(uid),))
        return {"ok": True}


class Start(deals.Fields):
    year: int | None = Field(None, ge=1900, le=2100)
    qwen: bool = False
    vision: bool = False
    token: UUID
    revision: int
    form: UUID
    name: str = Field(min_length=1, max_length=130)
    files: list[str] = Field(min_length=1, max_length=6)
    parent: UUID | None = None
    version: int | None = None


def validate_choices(state):
    issues = []
    for f in state["fields"]:
        if f["action"] == "skip":
            continue
        choice = f["choice"]
        options = {c["id"]: c for c in f["options"]}
        if choice == "manual":
            if not f["reason"] or not f["value"]:
                issues.append(f["id"])
        elif choice == "missing":
            f["value"] = ""
            if f["required"] or not f["reason"]:
                issues.append(f["id"])
        elif choice in options:
            f["value"] = options[choice]["value"]
            if (
                len({c["value"] for c in options.values()}) > 1 or options[choice].get("check")
            ) and not f["reason"]:
                issues.append(f["id"])
        else:
            f["value"] = ""
            if f["required"] or options or f.get("previous"):
                issues.append(f["id"])
    state["issues"] = issues


@router.post("/runs")
def make(deal_id: UUID, body: Start, background: BackgroundTasks):
    key = str(deal_id)
    with deals.connection() as db:
        deal = deals.current(db, key, body.revision)
        row = template(db, key, body.form)
        if row["status"] != "published":
            raise HTTPException(409, "Выберите действующую форму.")
        previous = load(db, key, body.parent) if body.parent else None
        if previous and (
            previous["version"] != body.version
            or previous["template"] != str(body.form)
            or previous["project"] != deal["name"]
        ):
            raise HTTPException(409, RETRY)
        cache = (
            {
                uid: record
                for uid, record in previous["cache"].items()
                if record.get("schema") == ff.CACHE_SCHEMA
            }
            if previous
            else {}
        )
        pool = originals(deal) if any(i.startswith("analysis-") for i in body.files) else {}
        refs = [pool.get(uid) or source(db, key, uid) for uid in body.files]
        if len({f["sha"] for f in refs}) != len(refs) or len(
            {f["name"].casefold() for f in refs}
        ) != len(refs):
            raise HTTPException(422, "Выберите по одной версии без повторов.")
        if any(f["sha"] in (row["sha"], row["reference_sha"]) for f in refs):
            raise HTTPException(422, "Образец нельзя использовать как источник.")
        if sum(f["size"] for f in refs) > documents.MAX_BYTES:
            raise HTTPException(413, "Допустимо до 60 МБ.")
        for f in refs:
            if "analysis" not in f and f["id"] not in cache:
                f["data"] = db.execute(
                    "SELECT data FROM blobs WHERE deal_id=? AND sha=?", (key, f["sha"])
                ).fetchone()[0]
    try:
        records = {
            f["id"]: cache.get(f["id"]) or ff.collect(f, deal["name"], vision=body.vision)
            for f in refs
        }
        if len({r["period"] for r in records.values() if r["period"]}) > 1:
            raise ValueError("Выберите материалы за один период.")
        if (
            sum(r["chars"] for r in records.values()) > documents.MAX_CHARS
            or sum(r["parts"] for r in records.values()) > documents.MAX_PARTS
        ):
            raise ValueError("Выберите до 100 страниц и до 180 000 знаков.")
    except (ValueError, documents.DeckReadError) as exc:
        raise HTTPException(422, str(exc)) from exc
    meta = json.loads(row["meta"])
    fields = meta["fields"]
    for i, f in enumerate(fields):
        f.update(value="", reason="", choice="", options=[])
        if f["action"] == "skip":
            continue
        f["options"] = ff.candidates(f, refs, records, deal["name"], year=body.year)
        if (
            f["options"]
            and len({c["value"] for c in f["options"]}) == 1
            and (
                not any(c.get("check") for c in f["options"])
                or (len(f["options"]) == 1 and f["options"][0].get("series"))
                or (
                    len(f["options"]) == 1
                    and (f.get("year") or body.year) is not None
                    and f["options"][0].get("year") == (f.get("year") or body.year)
                )
            )
        ):
            f["choice"] = f["options"][0]["id"]
        if previous and previous.get("year") == body.year:
            old = previous["fields"][i]
            if (
                not f["options"]
                and old["options"]
                and all(
                    (
                        (
                            o.get("model") == "qwen4"
                            and (
                                (o.get("policy") == answers.VERSION or body.vision)
                                and answers.supported(o["value"], o["quote"])
                            )
                        )
                        or (o.get("model") == "Qwen3-VL-4B" and o.get("policy") == vision.REV)
                    )
                    and (body.vision or not o.get("visual"))
                    for o in old["options"]
                )
                and {a["id"] for a in previous["files"]} == {a["id"] for a in refs}
            ):
                f["options"] = old["options"]
            if old["options"] == f["options"] or old["choice"] == "manual":
                f.update({k: old[k] for k in ("choice", "reason", "value")})
            if old["options"] != f["options"]:
                f["previous"] = old["value"]
                if old["choice"] == "manual":
                    f["reason"] = ""
    state = dict(
        id=str(uuid4()),
        name=body.name,
        project=deal["name"],
        stage=deal["stage"],
        template=row["id"],
        version=1,
        edition=row["edition"],
        fmt=row["fmt"],
        fields=fields,
        files=[brief(f) for f in refs],
        layout_warnings=meta["warnings"],
        cache=records,
        year=body.year,
        changes=[],
        output=None,
        warnings=[f["name"] + ". " + w for f in refs for w in records[f["id"]]["warnings"]],
        parent=str(body.parent) if body.parent else None,
    )
    validate_choices(state)
    if body.vision:
        state["vision"] = dict(
            rev=vision.REV, rows=[], pages=[], cached=0, done=0, total=0, failed=0, finished=False
        )
        if previous and {a["id"] for a in previous["files"]} == {a["id"] for a in refs}:
            state["vision"]["before"] = sum(
                bool(f["value"]) for f in previous["fields"] if f["action"] != "skip"
            )
        queue(state)
        state["ai"].update(stage="vision", write=body.qwen)
    elif body.qwen and answers.pending(state):
        queue(state)
    with deals.connection(write=True) as db:
        deals.current(db, key, body.revision)
        validate(db, key, state)
        if template(db, key, body.form)["status"] != "published":
            raise HTTPException(409, RETRY)
        if previous and load(db, key, body.parent)["version"] != body.version:
            raise HTTPException(409, RETRY)
        found = db.execute(
            "SELECT id FROM form_runs WHERE deal_id=? AND token=?", (key, str(body.token))
        ).fetchone()
        if found:
            return visible(load(db, key, found[0]))
        db.execute(
            "INSERT INTO form_runs VALUES(?,?,?,?,?,NULL)",
            (state["id"], key, row["id"], str(body.token), dump(state)),
        )
    if running(state):
        background.add_task(prepare_answers, key, state["id"], state["ai"]["token"])
    return visible(state)


@router.get("/runs/{rid}")
def run(deal_id: UUID, rid: UUID):
    with deals.connection() as db:
        state = load(db, str(deal_id), rid)
        if "layout_warnings" not in state:
            meta = json.loads(template(db, str(deal_id), state["template"])["meta"])
            state["layout_warnings"] = meta["warnings"]
        return visible(state)


class Choice(deals.Fields):
    choice: str = Field(max_length=30)
    value: str = Field("", max_length=4000)
    reason: str = Field("", max_length=600)


class Patch(deals.Fields):
    version: int
    changes: dict[str, Choice] = Field(max_length=180)
    reviewed_source: str | None = Field(None, max_length=100)
    reviewed_table: bool = Field(False, strict=True)


@router.put("/runs/{rid}")
def edit(deal_id: UUID, rid: UUID, body: Patch):
    with deals.connection(write=True) as db:
        state = load(db, str(deal_id), rid, body.version)
        if running(state):
            raise HTTPException(409, RETRY)
        fields = {f["id"]: f for f in state["fields"] if f["action"] != "skip"}
        if body.reviewed_table and not body.reviewed_source:
            raise HTTPException(409, RETRY)
        if body.reviewed_source is not None:
            allowed = next(
                (
                    set(g["fields"])
                    for g in form_review.groups(state)
                    if g["file_id"] == body.reviewed_source
                    and g.get("annual", False) == body.reviewed_table
                ),
                set(),
            )
            if (
                not body.changes
                or not set(body.changes) <= allowed
                or any(
                    c.choice != fields[idx]["choice"] or c.value or c.reason
                    for idx, c in body.changes.items()
                )
            ):
                raise HTTPException(409, RETRY)
        for idx, c in body.changes.items():
            if body.reviewed_source is not None:
                c = c.model_copy(
                    update={
                        "reason": "Аналитик сверил проект, годы и суммы с исходной таблицей."
                        if body.reviewed_table
                        else "Аналитик сверил подборку с источником."
                    }
                )
            f = fields.get(idx)
            if (
                not f
                or (c.reason and not c.reason.strip())
                or f["key"] == "project"
                or c.choice not in ("", "manual", "missing", *(o["id"] for o in f["options"]))
            ):
                raise HTTPException(422, "Проверьте поле и его источник.")
            before = {k: f[k] for k in ("choice", "value", "reason")}
            if c.choice == "manual" and c.value:
                try:
                    ff.numeric(c.value, f["kind"])
                except ValueError as exc:
                    raise HTTPException(422, str(exc)) from exc
            f.update(
                choice=c.choice, value=c.value if c.choice == "manual" else "", reason=c.reason
            )
            state["changes"].append(
                dict(
                    id=idx,
                    before=before,
                    stamp=deals.now(),
                    author="Локальный аналитик",
                    reviewed_source=body.reviewed_source,
                    selected=c.choice,
                )
            )
        validate_choices(state)
        state["version"] += 1
        db.execute("UPDATE form_runs SET payload=? WHERE id=?", (dump(state), str(rid)))
        return visible(state)


class Version(deals.Fields):
    version: int


def build(row, state):
    values = {}
    tables_seen = {}
    for field in state["fields"]:
        value = field["value"]
        option = next((o for o in field["options"] if o["id"] == field["choice"]), None)
        if (
            option
            and option.get("file_id")
            and field["kind"] == "text"
            and (field["key"] in answers.QUESTIONS or option.get("visual") or option.get("series"))
        ):
            file = next(r for r in state["files"] if r["id"] == option["file_id"])
            cite = f"{file['name']}, версия {file['version']}, {option['place']}"
            if state["fmt"] == "docx" and option.get("aligned"):
                # Keep the full reference once per table page, even after manual edits.
                if cite in tables_seen:
                    value += f" [{tables_seen[cite]}]"
                else:
                    tables_seen[cite] = f"Т{len(tables_seen) + 1}"
                    value += f" [{tables_seen[cite]} · {cite}]"
            else:
                value += f" [{cite}]"
        values[field["id"]] = value
    try:
        return layout.render(row["blank"], row["fmt"], state["fields"], values)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/runs/{rid}/draft")
def preview(deal_id: UUID, rid: UUID, version: int):
    with deals.connection() as db:
        state = load(db, str(deal_id), rid, version)
        row = template(db, str(deal_id), state["template"])
    data = build(row, state)
    with deals.connection() as db:
        load(db, str(deal_id), rid, version)
    return Response(
        data,
        media_type=office.TYPES[row["fmt"]],
        headers={
            "Content-Disposition": "attachment; filename=draft." + row["fmt"],
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/runs/{rid}/release")
def release(deal_id: UUID, rid: UUID, body: Version):
    key = str(deal_id)
    with deals.connection() as db:
        state = load(db, key, rid)
        if state["output"]:
            return visible(state)
        if running(state) or state["version"] != body.version:
            raise HTTPException(409, RETRY)
        row = template(db, key, state["template"])
        validate_choices(state)
        if state["issues"]:
            raise HTTPException(409, "Проверьте спорные и обязательные поля.")
    result = build(row, state)
    with deals.connection(write=True) as db:
        state = load(db, key, rid)
        if state["output"]:
            return visible(state)
        deal = deals.current(db, key)
        if (
            state["version"] != body.version
            or (deal["name"], deal["stage"]) != (state["project"], state["stage"])
            or template(db, key, state["template"])["status"] != "published"
        ):
            raise HTTPException(409, RETRY)
        name = (
            documents.clean(state["name"].replace("/", "-").replace("\\", "-")) + "." + row["fmt"]
        )
        uid = deals.store_file(db, key, deal["stage"], name, result, sha(result))
        db.executemany(
            "INSERT INTO quarter_dependencies VALUES(?,?)",
            [(f["id"], uid) for f in state["files"] if f["stage"] != "analysis"],
        )
        state["output"] = uid
        state["version"] += 1
        db.execute(
            "UPDATE form_runs SET output=?,payload=? WHERE id=?", (uid, dump(state), str(rid))
        )
        return visible(state)


def queue(state):
    state["ai"] = dict(
        status="reading",
        token=str(uuid4()),
        until=time.time() + 840,
        done=0,
        policy=answers.VERSION,
    )


@router.post("/runs/{rid}/read")
def read_more(deal_id: UUID, rid: UUID, body: Version, background: BackgroundTasks):
    key = str(deal_id)
    with deals.connection(write=True) as db:
        state = load(db, key, rid, body.version)
        if running(state) and state["ai"]["until"] >= time.time():
            return visible(state)
        if not visible(state)["can_read"]:
            raise HTTPException(409, "Выберите материалы заново для чтения текста.")
        # Recheck only unconfirmed suggestions. A retry never changes approved text.
        for f in state["fields"]:
            if f["reason"] or f["choice"] in ("missing", "manual"):
                continue
            for option in f["options"]:
                if not option.get("model"):
                    continue
                text = answers.grounded_text(option["value"], option["quote"])
                if text != option["value"] and answers.supported(text, option["quote"]):
                    option.update(value=text, policy=answers.VERSION)
        validate_choices(state)
        queue(state)
        state["version"] += 1
        db.execute("UPDATE form_runs SET payload=? WHERE id=?", (dump(state), str(rid)))
    background.add_task(prepare_answers, key, str(rid), state["ai"]["token"])
    return visible(state)


def job(db, key, rid, token):
    state = load(db, key, rid)
    if state["output"] or state.get("ai", {}).get("token") != token:
        raise HTTPException(409, RETRY)
    return state


def original_bytes(db, key, state, ref):
    if ref["stage"] == "analysis":
        deal = validate(db, key, state)
        repo = pitchdeck.get_repository()
        pid = deal["project_id"]
        path = (
            repo.deck_path(pid)
            if ref["version"] == 1
            else repo.folder(pid) / (ref["sha"] + Path(ref["name"]).suffix.lower())
        )
        data = path.read_bytes()
    else:
        row = db.execute(
            "SELECT data FROM blobs WHERE deal_id=? AND sha=?", (key, ref["sha"])
        ).fetchone()
        if not row:
            missing()
        data = row[0]
    if sha(data) != ref["sha"]:
        missing()
    return data


def previous_images(db, key, ref):
    # Reuse only within this deal and for the exact same source, bytes and reading rules.
    row = db.execute(
        """
        SELECT json_extract(r.payload,'$.vision') FROM form_runs AS r,
               json_each(r.payload,'$.files') AS f
        WHERE r.deal_id=? AND json_extract(r.payload,'$.vision.rev')=?
        AND json_extract(r.payload,'$.vision.finished')=1
        AND json_extract(r.payload,'$.vision.failed')=0
        AND json_extract(f.value,'$.id')=? AND json_extract(f.value,'$.sha')=?
        ORDER BY r.rowid DESC LIMIT 1
    """,
        (key, vision.REV, ref["id"], ref["sha"]),
    ).fetchone()
    if not row:
        return {}
    prior = json.loads(row[0])
    return {
        p["page"]: dict(
            p,
            rows=[r for r in prior["rows"] if r["file_id"] == ref["id"] and r["page"] == p["page"]],
        )
        for p in prior["pages"]
        if p["file_id"] == ref["id"]
    }


def checkpoint(key, rid, token, reading, *, finish=False):
    with deals.connection(write=True) as db:
        state = job(db, key, rid, token)
        state["vision"] = reading
        state["ai"]["until"] = time.time() + 840
        if finish:
            reading["finished"] = True
            vision.match(state)
            validate_choices(state)
            pending = answers.pending(state) if state["ai"].get("write") else []
            state["ai"].update(
                stage="writing", total=len(pending), status="reading" if pending else "done"
            )
        state["version"] += 1
        db.execute("UPDATE form_runs SET payload=? WHERE id=?", (dump(state), rid))
        return state


async def prepare_images(key, rid, token, state):
    report = state["vision"]
    inputs = []
    for ref in state["files"]:
        with deals.connection() as db:
            job(db, key, rid, token)
            data = original_bytes(db, key, state, ref)
            cache = previous_images(db, key, ref)
        try:
            pages = await asyncio.to_thread(vision.targets, data, ref["name"])
        except Exception:
            report["failed"] += 1
            continue
        inputs.append((ref, data, pages, cache))
    report["available"] = sum(len(a[2]) for a in inputs)
    report["total"] = min(vision.LIMIT, report["available"])
    checkpoint(key, rid, token, report)
    failures = 0
    async with vision.connection() as client:
        for i in range(max((len(a[2]) for a in inputs), default=0)):
            for ref, data, pages, cache in inputs:
                if i >= len(pages) or report["done"] >= report["total"]:
                    continue
                n = pages[i]
                if n in cache:
                    result = cache[n]
                    rows = result["rows"]
                    report["cached"] += 1
                else:
                    try:
                        if failures >= 3:
                            raise RuntimeError("local model unavailable")
                        result = await asyncio.wait_for(
                            vision.read(client, data, ref["name"], n), timeout=120
                        )
                        rows = vision.evidence(ref, n, result)
                        failures = 0
                    except Exception:
                        failures += 1
                        report["failed"] += 1
                        result = {"route": "failed"}
                        rows = []
                report["rows"].extend(rows)
                report["pages"].append(dict(file_id=ref["id"], page=n, route=result["route"]))
                report["done"] += 1
                if report["done"] % 3 == 0:
                    checkpoint(key, rid, token, report)
    return checkpoint(key, rid, token, report, finish=True)


async def prepare_answers(key, rid, token):
    """No write lock across inference. Keep completed batches if the local service goes away."""
    try:
        with deals.connection() as db:
            state = job(db, key, rid, token)
        if state["ai"].get("stage") == "vision":
            state = await prepare_images(key, rid, token, state)
            if not running(state):
                return
        fields = answers.pending(state)
        client = answers.client()
        try:
            if not (await client.health())["model_installed"]:
                raise ValueError()
            for start in range(0, len(fields), 7):
                group = fields[start : start + 7]
                with deals.connection() as db:
                    job(db, key, rid, token)
                options, used, total = await asyncio.wait_for(
                    answers.propose(client, state, group), timeout=790
                )
                with deals.connection(write=True) as db:
                    current = job(db, key, rid, token)
                    info = current["ai"]
                    for f in current["fields"]:
                        if f["id"] not in options:
                            continue
                        f["options"] = options[f["id"]]
                        if len(f["options"]) == 1:
                            f["choice"] = f["options"][0]["id"]
                    info.update(
                        done=start + len(group),
                        total=len(fields),
                        used=used,
                        available=total,
                        until=time.time() + 840,
                        status="done" if start + len(group) >= len(fields) else "reading",
                    )
                    current["version"] += 1
                    validate_choices(current)
                    db.execute("UPDATE form_runs SET payload=? WHERE id=?", (dump(current), rid))
        finally:
            await client.aclose()
    except HTTPException:
        return
    except Exception:
        # Never record document text, model output or endpoint errors.
        with deals.connection(write=True) as db:
            try:
                cur = job(db, key, rid, token)
            except HTTPException:
                return
            cur["ai"]["status"] = "failed"
            cur["version"] += 1
            db.execute("UPDATE form_runs SET payload=? WHERE id=?", (dump(cur), rid))


@router.get("/runs/{rid}/evidence/{option}")
def evidence_page(deal_id: UUID, rid: UUID, option: str):
    key = str(deal_id)
    with deals.connection() as db:
        state = load(db, key, rid)
        hit = next(
            (
                o
                for f in state["fields"]
                for o in f["options"]
                if o["id"] == option and o.get("page")
            ),
            None,
        )
        if not hit:
            hit = next(
                (r for r in state.get("vision", {}).get("rows", []) if r["id"] == option), None
            )
        if not hit:
            missing()
        doc = next(f for f in state["files"] if f["id"] == hit["file_id"])
        if not hit.get("visual") and not doc["name"].lower().endswith(".pdf"):
            missing()
        data = original_bytes(db, key, state, doc)
    png, _ = vision.page_image(data, doc["name"], hit["page"])
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, no-store"})


class CheckSources(deals.Fields):
    files: list[str] = Field(min_length=1, max_length=6)
    revision: int


def load_check(db, key, uid):
    row = db.execute(
        "SELECT payload FROM financial_checks WHERE deal_id=? AND id=?", (key, str(uid))
    ).fetchone()
    if not row:
        missing()
    result = json.loads(row[0])
    if validate(db, key, result)["name"] != result["project"]:
        missing()
    return result


@router.get("/finance")
def recent_checks(deal_id: UUID):
    key = str(deal_id)
    with deals.connection() as db:
        deals.current(db, key)
        out = []
        for row in db.execute(
            "SELECT id FROM financial_checks WHERE deal_id=? ORDER BY rowid DESC LIMIT 25", (key,)
        ):
            try:
                result = load_check(db, key, row[0])
            except HTTPException:
                continue
            out.append(
                dict(
                    id=result["id"],
                    created=result["created"],
                    files=[f["name"] for f in result["files"]],
                )
            )
        return out


@router.post("/finance")
def compare_files(deal_id: UUID, body: CheckSources):
    key = str(deal_id)
    with deals.connection() as db:
        deal = deals.current(db, key, body.revision)
        pool = originals(deal) if any(f.startswith("analysis-") for f in body.files) else {}
        refs = [brief(pool.get(uid) or source(db, key, uid)) for uid in sorted(body.files)]
        if len(refs) == 1 and not refs[0]["name"].lower().endswith(".xlsx"):
            raise HTTPException(422, "Для проверки одного файла выберите книгу Excel.")
        if len({r["sha"] for r in refs}) != len(refs):
            raise HTTPException(422, "Уберите повторяющиеся документы.")
        if sum(r["size"] for r in refs) > documents.MAX_BYTES:
            raise HTTPException(413, "Допустимо до 60 МБ.")
        if any(Path(f["name"]).suffix.lower() not in {".pdf", ".pptx", ".xlsx"} for f in refs):
            raise HTTPException(422, "Для сверки подходят PDF, PPTX и XLSX.")
        state = dict(project=deal["name"], files=refs, rule=reconcile.RULE)
        graphs = [
            [
                r
                for p in previous_images(db, key, ref).values()
                for r in p["rows"]
                if r["kind"] == "chart"
            ]
            if ref["name"].lower().endswith(".pdf")
            else []
            for ref in refs
        ]
        fingerprint = sha(dump([state, graphs]).encode())
        cached = db.execute(
            "SELECT id FROM financial_checks WHERE deal_id=? AND fingerprint=?", (key, fingerprint)
        ).fetchone()
        if cached:
            return load_check(db, key, cached[0])
        inputs = [
            (ref, original_bytes(db, key, state, ref), rows)
            for ref, rows in zip(refs, graphs, strict=True)
        ]
    try:
        report = reconcile.compare(inputs, state["project"])
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    state.update(id=str(uuid4()), created=deals.now(), **report)
    with deals.connection(write=True) as db:
        deals.current(db, key, body.revision)
        validate(db, key, state)
        db.execute(
            "INSERT OR IGNORE INTO financial_checks VALUES(?,?,?,?)",
            (state["id"], key, fingerprint, dump(state)),
        )
        uid = db.execute(
            "SELECT id FROM financial_checks WHERE deal_id=? AND fingerprint=?", (key, fingerprint)
        ).fetchone()[0]
        return load_check(db, key, uid)


@router.get("/finance/{uid}")
def view_check(deal_id: UUID, uid: UUID):
    with deals.connection() as db:
        return load_check(db, str(deal_id), uid)


@router.get("/finance/{uid}/source/{idx}")
def check_source(deal_id: UUID, uid: UUID, idx: int):
    key = str(deal_id)
    with deals.connection() as db:
        state = load_check(db, key, uid)
        if not 0 <= idx < len(state["items"]):
            missing()
        hit = state["items"][idx]
        ref = state["files"][hit["file"]]
        data = original_bytes(db, key, state, ref)
    headers = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
    if "cell" in hit:
        return Response(
            ref["name"] + "\n\n" + reconcile.cell_text(data, hit),
            media_type="text/plain",
            headers=headers,
        )
    if ref["name"].lower().endswith(".pdf"):
        image, _ = vision.page_image(data, ref["name"], hit["page"])
        return Response(image, media_type="image/png", headers=headers)
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={**headers, "Content-Disposition": "attachment; filename=source.pptx"},
    )


def save_audit(db, key, state, audit):
    state["audit"] = audit
    db.execute(
        "UPDATE financial_checks SET payload=? WHERE id=? AND deal_id=?",
        (dump(state), state["id"], key),
    )


def audit_checkpoint(key, uid, audit):
    with deals.connection(write=True) as db:
        state = load_check(db, key, uid)
        if state.get("audit", {}).get("token") != audit["token"]:
            return False
        save_audit(db, key, state, audit)
        return True


def audit_inputs(key, uid):
    with deals.connection() as db:
        state = load_check(db, key, uid)
        files = [
            (i, original_bytes(db, key, state, f))
            for i, f in enumerate(state["files"])
            if f["name"].lower().endswith(".xlsx")
        ]
    result = finance_audit.calculate(state, files)
    result["findings"] = finance_audit.findings(state, result) if result["books"] else []
    return result


async def run_audit(key, uid, audit):
    try:
        if not audit.get("books"):
            audit.update(await asyncio.to_thread(audit_inputs, key, uid))
        issues = audit["findings"][:7]
        if issues:
            audit.update(status="writing")
            if not await asyncio.to_thread(audit_checkpoint, key, uid, audit):
                return
            client = answers.client()
            try:
                notes = await finance_audit.opinion(client, issues, audit.get("opinion"))
            finally:
                await client.aclose()
            audit.update(opinion=notes, model="qwen4")
        status = "done" if audit["books"] else "unreadable"
        if issues and not all(notes):
            status = "partial"
        audit.update(status=status)
    except HTTPException:
        return
    except Exception:
        audit.update(status="failed")
    try:
        await asyncio.to_thread(audit_checkpoint, key, uid, audit)
    except HTTPException:
        return  # document or deal no longer available


@router.post("/finance/{uid}/audit")
def start_audit(deal_id: UUID, uid: UUID, tasks: BackgroundTasks):
    key = str(deal_id)
    with deals.connection(write=True) as db:
        state = load_check(db, key, uid)
        if not any(f["name"].lower().endswith(".xlsx") for f in state["files"]):
            raise HTTPException(422, "Для аудита нужна финансовая модель Excel.")
        audit = state.get("audit", {})
        if audit.get("version") != finance_audit.VERSION:
            audit = {}
        if audit.get("status") in ("done", "unreadable") or (
            audit.get("status") in ("reading", "writing") and time.time() - audit["started"] < 660
        ):
            return {"status": audit["status"]}
        audit.update(
            version=finance_audit.VERSION, status="reading", token=str(uuid4()), started=time.time()
        )
        save_audit(db, key, state, audit)
        tasks.add_task(run_audit, key, str(uid), audit)
        return {"status": "reading"}


@router.get("/finance/{uid}/audit/source/{idx}")
def audit_source(deal_id: UUID, uid: UUID, idx: int):
    key = str(deal_id)
    with deals.connection() as db:
        state = load_check(db, key, uid)
        refs = state.get("audit", {}).get("refs", [])
        if not 0 <= idx < len(refs):
            missing()
        hit = refs[idx]
        ref = state["files"][hit["file"]]
        data = original_bytes(db, key, state, ref)
    return Response(
        ref["name"] + "\n\n" + reconcile.cell_text(data, hit),
        media_type="text/plain",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
