"""Private single-fund meeting workbench. There is deliberately no mail transport."""

import json
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import Field, model_validator

from .. import fund_scope
from ..fund_docs import committee_checks as checks
from ..fund_docs import committee_output as output
from . import deals

RETRY = "Данные изменились. Обновите страницу."
MISSING = "Заседание или его исходный документ недоступны."
LINE = r"^[^\x00-\x1f]+$"
Short = Annotated[str, Field(min_length=1, max_length=180, pattern=LINE)]
Email = Annotated[str, Field(max_length=254, pattern=r"^[^\s@,;<>]+@[^\s@,;<>]+\.[^\s@,;<>]+$")]


class Member(deals.Fields):
    name: Short
    email: Email | Literal[""] = ""


class Profile(deals.Fields):
    version: int = Field(ge=0)
    name: Short
    committee: Short = "Инвестиционный комитет"
    mode: Short = "Заочное голосование"
    zone: Short = "Europe/Moscow"
    members: list[Member] = Field(min_length=1, max_length=60)
    cc: list[Email] = Field(default_factory=list, max_length=80)
    greeting: Short = "Уважаемые члены комитета!"
    signature: Short
    reply: Short
    footer: str = Field("", max_length=800)

    @model_validator(mode="after")
    def unique(self):
        try:
            ZoneInfo(self.zone)
        except (ValueError, ZoneInfoNotFoundError) as exc:
            raise ValueError("zone") from exc
        emails = [e.casefold() for e in [*(m.email for m in self.members), *self.cc] if e]
        if len(set(emails)) != len(emails) or len({m.name.casefold() for m in self.members}) != len(
            self.members
        ):
            raise ValueError("duplicate")
        return self


class Source(deals.Fields):
    id: UUID
    role: Literal["notice", "minutes", "ballot", "mail", "shift", "contract", "memo", "other"]
    link: bool = False


class Meeting(deals.Fields):
    revision: int = Field(ge=1)
    profile_version: int = Field(ge=1)
    previous: UUID | None = None
    number: str = Field(pattern=r"^[1-9]\d{0,7}$")
    purpose: Short
    action: Literal["call", "update", "shift"] = "call"
    deadline: str = Field("", max_length=16)
    agenda: list[Annotated[str, Field(min_length=1, max_length=1600, pattern=LINE)]] = Field(
        default_factory=list, max_length=20
    )
    motions: list[Annotated[str, Field(max_length=12000)]] = Field(
        default_factory=list, max_length=20
    )
    reason: str = Field("", max_length=2000)
    url: str = Field("", max_length=1200)
    opinion: bool = True
    files: list[Source] = Field(default_factory=list, max_length=60)

    @model_validator(mode="after")
    def constraints(self):
        from urllib.parse import urlsplit

        if (
            self.deadline
            and datetime.strptime(self.deadline, "%Y-%m-%dT%H:%M").isoformat(timespec="minutes")
            != self.deadline
        ):
            raise ValueError("deadline")
        if self.url:
            url = urlsplit(self.url)
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username is not None
                or any(c.isspace() for c in self.url)
            ):
                raise ValueError("url")
        if len(set(r.id for r in self.files)) != len(self.files):
            raise ValueError("duplicate")
        if self.motions and len(self.motions) != len(self.agenda):
            raise ValueError("motions")
        return self


def scope(response: Response):
    response.headers["Cache-Control"] = "private, no-store"
    if not deals.documents_enabled():
        raise HTTPException(404, MISSING)
    with deals.connection(write=True) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS committee_profiles(
            version INTEGER PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS committee_drafts(
            id TEXT PRIMARY KEY,deal_id TEXT NOT NULL REFERENCES deals(id),
            series TEXT NOT NULL, edition INTEGER NOT NULL,
            profile INTEGER NOT NULL REFERENCES committee_profiles(version),
            created TEXT NOT NULL,payload TEXT NOT NULL,
            UNIQUE(deal_id,series,edition)
        );
        """)


router = APIRouter(
    prefix=deals.router.prefix + "/{deal_id}/committee", dependencies=[Depends(scope)]
)


def profile(db):
    row = db.execute(
        "SELECT payload FROM committee_profiles WHERE version > 0 ORDER BY version DESC LIMIT 1"
    ).fetchone()
    return json.loads(row[0]) if row else None


def dump(data):
    return json.dumps(data, ensure_ascii=False)


def available(db, key, refs):
    if not refs:
        return True
    pool = dict(db.execute("SELECT id,sha FROM filings WHERE deal_id=? AND removed=0", (key,)))
    return all(pool.get(f["id"]) == f["sha"] for f in refs)


def draft(db, key, uid):
    row = db.execute(
        "SELECT payload FROM committee_drafts WHERE deal_id=? AND id=?", (key, str(uid))
    ).fetchone()
    if not row:
        raise HTTPException(404, MISSING)
    state = json.loads(row[0])
    if not available(db, key, state["files"] + state["prior_files"]):
        raise HTTPException(409, MISSING)
    return state


@router.get("")
def index(deal_id: UUID):
    key = str(deal_id)
    with deals.connection() as db:
        deals.current(db, key)
        meetings = []
        for row in db.execute(
            "SELECT payload FROM committee_drafts WHERE deal_id=? ORDER BY rowid DESC", (key,)
        ):
            s = json.loads(row[0])
            ok = available(db, key, s["files"] + s["prior_files"])
            meetings.append(
                dict(
                    id=s["id"],
                    series=s["series"],
                    edition=s["edition"],
                    number=s["input"]["number"],
                    purpose=s["input"]["purpose"] if ok else MISSING,
                    deadline=s["deadline"],
                    created=s["created"],
                    available=ok,
                    conflicts=len(s["conflicts"]),
                    action=s["input"]["action"],
                )
            )
        return dict(
            profile=profile(db), meetings=meetings, roles=checks.ROLES, actions=output.ACTIONS
        )


@router.post("/profile")
def save_profile(deal_id: UUID, body: Profile):
    if fund_scope.current.get():
        raise HTTPException(403, "Изменяйте профиль в настройках организации.")
    with deals.connection(write=True) as db:
        deals.current(db, str(deal_id))
        current = profile(db) or {"version": 0}
        if current["version"] != body.version:
            raise HTTPException(409, RETRY)
        data = body.model_dump()
        data["version"] += 1
        db.execute(
            "INSERT INTO committee_profiles VALUES (?,?,?)",
            (data["version"], deals.now(), dump(data)),
        )
        return data


def prepare(db, key, body):
    deal = deals.current(db, key, body.revision)
    p = profile(db)
    if not p or p["version"] != body.profile_version:
        raise HTTPException(409, "Сначала сохраните или обновите профиль фонда.")
    previous = draft(db, key, body.previous) if body.previous else None
    if previous:
        latest = db.execute(
            "SELECT max(edition) FROM committee_drafts WHERE deal_id=? AND series=?",
            (key, previous["series"]),
        ).fetchone()[0]
        if latest != previous["edition"] or previous["input"]["number"] != body.number:
            raise HTTPException(409, "Откройте последнюю редакцию заседания. Номер менять нельзя.")
    prev = previous["files"] if previous else []
    selected = []
    for src in body.files:
        r = db.execute(
            "SELECT id,name,stage,version,sha,size FROM filings "
            "WHERE id=? AND deal_id=? AND removed=0",
            (str(src.id), key),
        ).fetchone()
        if not r:
            raise HTTPException(404, MISSING)
        selected.append(dict(r, role=src.role, link=src.link))
    if len({s["sha"] for s in selected}) != len(selected):
        raise HTTPException(422, "Уберите повторное включение одного файла.")
    return deal, p, previous, prev, selected


@router.post("")
def save(deal_id: UUID, body: Meeting):
    key = str(deal_id)
    with deals.connection() as db:
        deal, p, previous, prev, selected = prepare(db, key, body)
        inputs = {s["id"]: s for s in prev + selected if s["name"].lower().endswith(".docx")}
        if sum(s["size"] for s in inputs.values()) > 60 * 1024**2:
            raise HTTPException(
                413, "Для сравнения выберите до 60 МБ документов Word за две редакции."
            )
        blobs = {
            uid: db.execute(
                "SELECT data FROM blobs WHERE deal_id=? AND sha=?", (key, s["sha"])
            ).fetchone()[0]
            for uid, s in inputs.items()
        }
    incoming = body.model_dump(mode="json")
    result = checks.review(incoming, selected, prev, blobs)
    incoming["agenda"] = result["agenda"]
    incoming["deadline"] = result["deadline"]
    uid = str(uuid4())
    state = dict(
        id=uid,
        series=previous["series"] if previous else uid,
        edition=previous["edition"] + 1 if previous else 1,
        created=deals.now(),
        deal_name=deal["name"],
        profile=p,
        input=incoming,
        files=selected,
        prior_files=prev,
        **result,
    )
    if scope := fund_scope.current.get():
        state["fund_id"] = scope.fund_id
        state["manager"] = {"name": scope.organization, "role": scope.role}
    state["letter"] = output.letter(state)
    notes = state["notes"]
    if not all(m["email"] for m in p["members"]):
        notes.append("В профиле указаны не все адреса участников.")
    if body.action != "call" and not body.reason:
        notes.append("Укажите основание изменения материалов или срока.")
    if not body.url and state["letter"]["linked"]:
        notes.append("Добавьте ссылку на выбранные материалы.")
    if not body.motions or not all(body.motions):
        notes.append("Заполните проекты решений по каждому вопросу.")
    if previous and (
        previous["profile"] != p or previous.get("manager") != state.get("manager")
        or previous.get("fund_id") != state.get("fund_id")
    ):
        notes.append("Изменилась версия профиля. Сверьте участников и настройки письма.")
    if previous and previous["agenda"] != state["agenda"]:
        notes.append("Повестка изменилась. Проверьте вопросы и решения.")
    with deals.connection(write=True) as db:
        prepare(db, key, body)
        db.execute(
            "INSERT INTO committee_drafts VALUES(?,?,?,?,?,?,?)",
            (
                uid,
                key,
                state["series"],
                state["edition"],
                p["version"],
                state["created"],
                dump(state),
            ),
        )
    return state


@router.get("/{uid}")
def view(deal_id: UUID, uid: UUID):
    with deals.connection() as db:
        return draft(db, str(deal_id), uid)


@router.get("/{uid}/bundle")
def archive(deal_id: UUID, uid: UUID):
    state = view(deal_id, uid)
    content = output.bundle(state)
    view(deal_id, uid)
    return Response(
        content,
        media_type="application/zip",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="draft-{uid}.zip"',
            "X-Content-Type-Options": "nosniff",
        },
    )
