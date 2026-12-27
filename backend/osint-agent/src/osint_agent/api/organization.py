"""Private fund directory. The trusted launcher fixes the principal, never the browser."""

import os
import re
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from threading import RLock
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import Field, model_validator
from starlette.concurrency import run_in_threadpool

from .. import fund_scope
from ..pitchdeck.repository import PitchDeckRepository
from . import committee, deals, pitchdeck

ACCOUNT = r"^[a-z][a-z0-9._-]{0,62}$"
MISSING = "Фонд недоступен."
STALE = "Настройки уже изменились. Обновите страницу."
SCHEMA = """
CREATE TABLE IF NOT EXISTS organization(
 singleton INTEGER PRIMARY KEY CHECK(singleton=1), name TEXT, role TEXT, version INTEGER);
CREATE TABLE IF NOT EXISTS funds(
 id TEXT PRIMARY KEY, title TEXT NOT NULL, normalized TEXT NOT NULL UNIQUE,
 version INTEGER NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS members(
 fund TEXT REFERENCES funds(id), account TEXT NOT NULL, PRIMARY KEY(fund,account));
CREATE TABLE IF NOT EXISTS directory_log(
 stamp TEXT NOT NULL, actor TEXT NOT NULL, fund TEXT, action TEXT, version INTEGER);
"""


class Manager(deals.Fields):
    name: committee.Short
    role: Literal["Управляющий товарищ", "Управляющая компания"]
    version: int = Field(ge=0)


class Fund(deals.Fields):
    profile: committee.Profile
    accounts: list[Annotated[str, Field(pattern=ACCOUNT)]] = Field(max_length=250)

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.accounts)) != len(self.accounts) or "owner" in self.accounts:
            raise ValueError("account")
        return self


class Directory:
    def __init__(self, path: Path, actor: str, original: Path):
        if (
            not path.is_absolute()
            or path.is_symlink()
            or path.resolve().is_relative_to(original.resolve())
            or not re.fullmatch(ACCOUNT, actor)
        ):
            raise ValueError("Проверьте хранилище фондов и учётную запись закрытого стенда.")
        path.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.root, self.actor = path.resolve(), actor
        self.original = original.resolve()
        self.admin = actor == "owner"
        self._repos: dict[str, PitchDeckRepository] = {}
        self._lock = RLock()
        with self.db() as db:
            db.executescript(SCHEMA)

    @contextmanager
    def db(self, write=False):
        with closing(sqlite3.connect(self.root / "organization.db", timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db

    def manage(self):
        if not self.admin:
            raise HTTPException(403, "Изменять настройки может управляющий.")

    def folder(self, uid):
        path = self.root / str(UUID(uid))
        if path.is_symlink():
            raise HTTPException(404, MISSING)
        return path

    def repo(self, uid):
        path = self.folder(uid)
        if not path.is_dir() or not all(
            (path / f).is_file() and not (path / f).is_symlink()
            for f in ("deals.sqlite3", "pitchdeck.db")
        ):
            raise HTTPException(503, "Хранилище фонда недоступно.")
        with self._lock:
            if uid not in self._repos:
                self._repos[uid] = PitchDeckRepository(path)
            return self._repos[uid]

    def rows(self, db):
        return db.execute(
            "SELECT id,title,version FROM funds WHERE ? OR id IN "
            "(SELECT fund FROM members WHERE account=?) ORDER BY created,id",
            (self.admin, self.actor),
        ).fetchall()

    @staticmethod
    def manager(db):
        row = db.execute("SELECT name,role,version FROM organization").fetchone()
        return dict(row) if row else None

    def select(self, uid):
        with self.db() as db:
            if not any(row["id"] == uid for row in self.rows(db)):
                raise HTTPException(404, MISSING)
            org = self.manager(db)
        return fund_scope.Scope(uid, self.repo(uid), org["name"], org["role"], self.admin)

    def list(self, counts=False):
        with self.db() as db:
            org = self.manager(db)
            result = [dict(row) for row in self.rows(db)]
        if counts:
            for fund in result:
                try:
                    path = self.folder(fund["id"])
                    if any((path / f).is_symlink() for f in ("deals.sqlite3", "pitchdeck.db")):
                        raise OSError()
                    with closing(
                        sqlite3.connect((path / "deals.sqlite3").as_uri() + "?mode=ro", uri=True)
                    ) as db:
                        deals_count, portfolio = db.execute(
                            "SELECT count(*), count(*) FILTER(WHERE stage='monitoring') FROM deals"
                        ).fetchone()
                        meetings = db.execute(
                            "SELECT count(DISTINCT series) FROM committee_drafts"
                        ).fetchone()[0]
                    with closing(
                        sqlite3.connect((path / "pitchdeck.db").as_uri() + "?mode=ro", uri=True)
                    ) as db:
                        projects = db.execute("SELECT count(*) FROM analyses").fetchone()[0]
                    fund["counts"] = dict(
                        projects=projects, deals=deals_count, portfolio=portfolio, meetings=meetings
                    )
                except (sqlite3.Error, OSError):
                    fund["counts"] = None
        return dict(organization=org, funds=result, admin=self.admin)

    def update_org(self, body):
        self.manage()
        with self.db(True) as db:
            prev = self.manager(db)
            if body.version != (prev["version"] if prev else 0):
                raise HTTPException(409, STALE)
            db.execute(
                "INSERT OR REPLACE INTO organization VALUES(1,?,?,?)",
                (body.name, body.role, body.version + 1),
            )
            self.log(db, None, "organization", body.version + 1)
            return self.manager(db)

    def log(self, db, uid, action, version):
        db.execute(
            "INSERT INTO directory_log VALUES (?,?,?,?,?)",
            (deals.now(), self.actor, uid, action, version),
        )

    def edit_data(self, uid):
        self.manage()
        with fund_scope.activate(self.select(uid)), deals.connection() as local, self.db() as db:
            accounts = [
                r[0]
                for r in db.execute(
                    "SELECT account FROM members WHERE fund=? ORDER BY account", (uid,)
                )
            ]
            return dict(profile=committee.profile(local), accounts=accounts)

    def save(self, body, uid=None):
        self.manage()
        p = body.profile
        normalized = " ".join(p.name.casefold().replace("ё", "е").split())
        key = uid or str(uuid4())
        path = self.folder(key)
        with self.db(True) as db:
            if not self.manager(db):
                raise HTTPException(409, "Сначала укажите управляющую организацию.")
            if db.execute(
                "SELECT 1 FROM funds WHERE normalized=? AND id<>?", (normalized, key)
            ).fetchone():
                raise HTTPException(409, "Фонд с таким названием уже есть.")
            if uid:
                row = db.execute("SELECT version FROM funds WHERE id=?", (key,)).fetchone()
                if not row:
                    raise HTTPException(404, MISSING)
                if p.version != row[0]:
                    raise HTTPException(409, STALE)
                self.repo(key)
            else:
                if p.version:
                    raise HTTPException(409, STALE)
                path.mkdir(mode=0o700)
                repository = PitchDeckRepository(path)
                with fund_scope.activate(fund_scope.Scope(key, repository, "", "", True)):
                    committee.scope(Response())
            # SQLite rollback journals keep directory and profile in a single transaction.
            db.execute("ATTACH DATABASE ? AS local", (str(path / "deals.sqlite3"),))
            version = p.version + 1
            if (
                db.execute(
                    "SELECT coalesce(max(version),0) FROM local.committee_profiles"
                ).fetchone()[0]
                != p.version
            ):
                raise HTTPException(409, STALE)
            db.execute(
                "INSERT INTO local.committee_profiles VALUES (?,?,?)",
                (version, deals.now(), committee.dump({**p.model_dump(), "version": version})),
            )
            db.execute(
                "INSERT INTO funds VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "title=excluded.title, normalized=excluded.normalized, version=excluded.version",
                (key, p.name, normalized, version, deals.now()),
            )
            db.execute("DELETE FROM members WHERE fund=?", (key,))
            db.executemany("INSERT INTO members VALUES (?,?)", [(key, a) for a in body.accounts])
            self.log(db, key, "update" if uid else "create", version)
        return dict(id=key, version=version)

    def resume(self):
        if self.admin:
            for fund in self.list()["funds"]:
                try:
                    scope = self.select(fund["id"])
                except HTTPException:
                    import logging

                    logging.getLogger(__name__).exception("fund unavailable during recovery")
                    continue
                with fund_scope.activate(scope):
                    scope.repository.fail_interrupted()
                    pitchdeck.resume_checks()
                    pitchdeck.resume_reports()


def configured():
    root = os.getenv("MMA_FUND_DIRECTORY")
    if not root:
        return None
    private = os.getenv("MMA_DOCUMENTS_PRIVATE_ROOT")
    if not private or os.getenv("MMA_WORKSPACE_ENABLED", "").lower() == "true":
        raise RuntimeError("Управление фондами доступно только на закрытом стенде.")
    original = Path(private)
    if (
        not original.is_absolute()
        or original.resolve() != Path(pitchdeck.settings.pitchdeck_data_dir).resolve()
    ):
        raise RuntimeError("Проверьте путь к исходному пространству.")
    return Directory(Path(root), os.getenv("MMA_FUND_PRINCIPAL", ""), original)


def directory(request: Request, response: Response) -> Directory:
    response.headers["Cache-Control"] = "private, no-store"
    return request.app.state.funds


async def select(fund_id: UUID, registry: Directory = Depends(directory)):
    scope = await run_in_threadpool(registry.select, str(fund_id))
    with fund_scope.activate(scope):
        yield


router = APIRouter(prefix="/api/v1/organization", tags=["funds"])


@router.get("")
def index(counts: bool = False, registry: Directory = Depends(directory)):
    return registry.list(counts)


@router.put("")
def update(body: Manager, registry: Directory = Depends(directory)):
    return registry.update_org(body)


@router.post("/funds")
def create(body: Fund, registry: Directory = Depends(directory)):
    return registry.save(body)


@router.get("/funds/{uid}")
def edit(uid: UUID, registry: Directory = Depends(directory)):
    return registry.edit_data(str(uid))


@router.put("/funds/{uid}")
def replace(uid: UUID, body: Fund, registry: Directory = Depends(directory)):
    return registry.save(body, str(uid))


class AdoptTemplates(deals.Fields):
    version: int = Field(ge=1)
    ids: list[UUID] = Field(min_length=1, max_length=50)
    reviewed: Literal[True]


def _library(registry, uid, body=None):
    """Only the owner can approve copies of published forms from the unassigned space."""
    registry.manage()
    from . import sample_forms

    scope = registry.select(str(uid))
    with fund_scope.activate(None):
        if pitchdeck.get_repository().root.resolve() != registry.original:
            raise HTTPException(409, MISSING)
        sample_forms.tables()
    with fund_scope.activate(scope):
        sample_forms.tables()
    with registry.db(body is not None) as db:
        fund = db.execute("SELECT version FROM funds WHERE id=?", (str(uid),)).fetchone()
        if not fund or (body and fund[0] != body.version):
            raise HTTPException(409, STALE)
        for tag, path in (("original", registry.original), ("target", scope.repository.root)):
            file = path / "deals.sqlite3"
            if file.is_symlink() or not file.is_file():
                raise HTTPException(409, MISSING)
            db.execute(f"ATTACH DATABASE ? AS {tag}", (str(file),))

        def published(schema):
            return [
                sample_forms.item(row)
                for row in db.execute(
                    f"SELECT * FROM {schema}.form_library WHERE status='published' ORDER BY name,id"
                )
            ]

        if body:
            ids = [str(x) for x in body.ids]
            if len(ids) != len(set(ids)):
                raise HTTPException(422, "Уберите повторы в списке форм.")
            for key in ids:
                row = db.execute(
                    "SELECT * FROM original.form_library WHERE id=? AND status='published'", (key,)
                ).fetchone()
                if (
                    not row
                    or db.execute(
                        "SELECT 1 FROM target.form_library WHERE id=? OR family=? OR "
                        "(status='published' AND (name=? OR sha=?))",
                        (key, row["family"], row["name"], row["sha"]),
                    ).fetchone()
                ):
                    raise HTTPException(409, "Список форм изменился. Обновите страницу.")
                db.execute(
                    "INSERT INTO target.form_library "
                    "(id,family,edition,origin,name,fmt,status,sha,reference_sha,meta,blank) "
                    "SELECT id,family,edition,NULL,name,fmt,status,sha,reference_sha,meta,blank "
                    "FROM original.form_library WHERE id=?",
                    (key,),
                )
                registry.log(db, str(uid), "form.import." + key, body.version)
        local = published("target")
        available = [
            sample_forms.item(row)
            for row in db.execute(
                "SELECT * FROM original.form_library AS form WHERE status='published' "
                "AND NOT EXISTS(SELECT 1 FROM target.form_library AS used "
                "WHERE used.id=form.id OR used.family=form.family OR (used.status='published' "
                "AND (used.name=form.name OR used.sha=form.sha))) ORDER BY name,id"
            )
        ]
        return dict(version=fund[0], forms=local, available=available)


@router.get("/funds/{uid}/templates")
def templates(uid: UUID, registry: Directory = Depends(directory)):
    return _library(registry, uid)


@router.post("/funds/{uid}/templates")
def adopt(uid: UUID, body: AdoptTemplates, registry: Directory = Depends(directory)):
    return _library(registry, uid, body)
