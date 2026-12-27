"""Local mention extraction and source-bound role proposals for the registry search."""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import threading
from collections import defaultdict
from contextvars import ContextVar
from pathlib import Path

from . import checkpoints, discovery, entities, identity_search, team_search
from .intro import LEGAL, name_key, normalized
from .models import Slide

PROMPT = (Path(__file__).parent / "methodology/identity_roles.txt").read_text(encoding="utf-8")
CHECK = (Path(__file__).parent / "methodology/identity_role_check.txt").read_text(encoding="utf-8")
VERSION = "roles-2"
EXTERNAL = ("customer", "partner", "competitor", "employer", "investor")
ROLES = ("applicant", "owner", "parent", *EXTERNAL, "product", "team")
SCHEMA = discovery.fields(
    **{key: {"type": "array", "items": discovery.INT, "maxItems": 10} for key in ROLES},
    brand=discovery.STRING,
    logo=discovery.STRING,
)
FORM = re.compile(
    r"^(?:(?:ООО|АО|ОАО|ПАО|ЗАО|АНО|ФГУП)\b|"
    r"(?:акционерное общество|общество с ограниченной ответственностью)\b)",
    re.I,
)
PREFIX = re.compile(
    r'(?<![\w-])(?:ООО|АО|ОАО|ПАО|ЗАО|АНО|ФГУП)[\s«"„“”]{1,6}'
    r'(?:(?:НПП|НТЦ|НПО|АНП|НПФ)[\s«"„“”]{1,6})?$',
    re.I,
)
PROFILE = re.compile(
    r"о компании|заявител|команд|наименование компании|инициатор|реквизит|менеджмент|"
    r"основател|финансирован|генеральный директор|инвестиции привлекает",
    re.I,
)
LOCK = threading.Lock()


def configured():
    return bool(os.getenv("MMA_GLINER_DIR", "").strip())


def revision():
    from . import official_sources

    return [
        VERSION, checkpoints.digest([PROMPT, CHECK]), configured(),
        official_sources.VERSION, bool(os.getenv("MMA_LOCAL_TOOLS")),
    ]


async def gliner(slides):
    if not configured():
        return []
    env = {
        k: v
        for k, v in os.environ.items()
        if k in ("PATH", "HOME", "HF_HOME", "MMA_GLINER_DIR", "LANG", "LC_ALL", "LD_LIBRARY_PATH")
    }
    if path := os.getenv("MMA_GLINER_HOME"):
        env["HF_HOME"] = path
    binary = os.getenv("MMA_GLINER_PYTHON") or sys.executable
    proc = await asyncio.create_subprocess_exec(
        binary,
        "-I",
        str(Path(__file__).with_name("identity_ner.py")),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=env,
    )
    try:
        payload = json.dumps({s.number: s.text for s in slides}, ensure_ascii=False).encode()
        out, _ = await proc.communicate(payload)
        if proc.returncode:
            raise RuntimeError("GLiNER worker unavailable")
        return json.loads(out)
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            await proc.wait()


_names = ContextVar("local_names", default=None)


def names_key(slides):
    return checkpoints.digest([(s.number, s.text) for s in slides])


def start_names(raws):
    """The check task inherits this upload's context. A restart simply reads the slides."""
    slides = [Slide(number=x.number, text=x.text) for x in raws]
    return _names.set((names_key(slides), asyncio.create_task(asyncio.to_thread(tag, slides))))


def tag(slides):
    with LOCK:
        return entities.extract_entities(slides)


async def names_for(slides):
    cached = _names.get()
    if cached and cached[0] == names_key(slides):
        return [x.model_copy(deep=True) for x in await asyncio.shield(cached[1])]
    return await asyncio.to_thread(tag, slides)


async def finish_names(token):
    _, task = _names.get()
    _names.reset(token)
    if not task.done():
        task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def native(slides):
    # Reuse the same Natasha pipeline as the deck reader.
    with LOCK:
        return [
            e.model_dump()
            for e in entities.extract_entities(slides)
            if e.kind in ("organization", "person")
        ]


def mentions(report, spans, names):
    pages = identity_search.pages(report)
    raw = {x["number"]: x["text"] for x in report["slides"]}
    unique = {}

    def add(n, kind, name, idx, via):
        text = pages[n]
        name = normalized(name)
        key = name_key(name)
        if len(key) < 3 or len(name) > 96 or not re.search("[а-яa-z]", key):
            return
        if kind == "person" and not re.fullmatch(
            r"[а-яёa-z-]{2,40}(?: [а-яёa-z-]{2,40}){1,2}", name, re.I
        ):
            return
        if kind == "organization" and (m := PREFIX.search(text, 0, idx)):
            name = text[m.start() : idx] + name
            idx = m.start()
            key = name_key(name)
        where = (n, kind, key)
        if where in unique:
            if via not in unique[where]["sources"]:
                unique[where]["sources"].append(via)
            return
        unique[where] = dict(
            slide=n,
            kind=kind,
            name=name,
            sources=[via],
            context=text[max(0, idx - 75) : idx + len(name) + 82],
        )

    for n, text in pages.items():
        for m in LEGAL.finditer(text):
            add(n, "organization", m[0], m.start(), "legal")
    for e in spans:
        n, a, b = e["slide"], e["start"], e["end"]
        if (
            n not in raw
            or not (0 <= a < b <= len(raw[n]))
            or e["kind"] not in ("organization", "person")
        ):
            continue
        label = normalized(raw[n][a:b])
        idx = pages[n].find(label)
        if idx >= 0:
            add(n, e["kind"], label, idx, "gliner")
    for e in names:
        for n in e["slides"]:
            name = normalized(e["text"])
            idx = pages.get(n, "").find(name)
            if idx >= 0:
                add(n, e["kind"], name, idx, "natasha")
    return list(unique.values())


def packet(report, items):
    pages = identity_search.pages(report)
    by_name = defaultdict(list)
    for e in items:
        by_name[(e["kind"], name_key(e["name"]))].append(e)

    def priority(item):
        n = item["slide"]
        line = pages[n][:120]
        return (
            5 * (n == 1)
            + 4 * bool(FORM.match(item["name"]))
            + 4 * bool(PROFILE.search(line))
            + 3 * bool(PROFILE.search(item["context"]))
            + 2 * ("gliner" in item["sources"])
            + min(3, len(by_name[item["kind"], name_key(item["name"])]))
            - 6 * bool(team_search.OUTSIDE.search(line))
        )

    ranked = sorted(
        [max(group, key=priority) for group in by_name.values()], key=priority, reverse=True
    )
    chosen = [x for x in ranked if x["kind"] == "organization"][:20]
    chosen.extend([x for x in ranked if x["kind"] == "person"][:8])
    return dict(
        cover=pages.get(1, "")[:380],
        logo=normalized(report.get("_cover_ocr", ""))[:390],
        mentions=[dict(id=i, **e) for i, e in enumerate(chosen, 1)],
    )


def grounded(label, text):
    return bool(
        isinstance(label, str)
        and 3 <= len(label) <= 60
        and re.fullmatch(r"[а-яёa-z0-9 .&-]+", label, re.I)
        and name_key(label)
        and name_key(label) not in team_search.GENERIC
        and re.search(r"(?<!\w)" + re.escape(label) + r"(?!\w)", text, re.I)
    )


def validate(data, result):
    if not isinstance(result, dict):
        return None
    ids = defaultdict(set)
    rows = data["mentions"]
    for role in ROLES:
        values = result.get(role)
        if not isinstance(values, list) or len(values) > 10:
            return None
        for num in values:
            if type(num) is not int or not 1 <= num <= len(rows):
                return None
            if (role == "team") != (rows[num - 1]["kind"] == "person"):
                return None
            ids[num].add(role)
    selected = []
    for num, roles in ids.items():
        selected.append(
            dict(rows[num - 1], role=next(iter(roles)) if len(roles) == 1 else "conflict")
        )
    labels = {}
    for k in ("brand", "logo"):
        name = result.get(k)
        sources = (
            [(1, data["logo"])]
            if k == "logo"
            else [(1, data["cover"])]
            + [(e["slide"], e["name"]) for e in rows if e["kind"] == "organization"]
        )
        for page, text in sources:
            if grounded(name, text):
                labels[k] = dict(name=name, slide=page)
                break
    return dict(mentions=selected, **labels)


def disputed(report, roles):
    """Expand the context for rival applicant names and long lists under a heading."""
    pages = identity_search.pages(report)
    companies = []
    lists = defaultdict(list)
    for row in roles["mentions"]:
        if row["role"] == "applicant" and FORM.match(row["name"]):
            companies.append(row)
        if row["role"] in EXTERNAL:
            lists[row["slide"]].append(row)
    check = companies if len({name_key(x["name"]) for x in companies}) > 1 else []
    for slide, items in lists.items():
        if len(items) >= 3 and team_search.OUTSIDE.search(pages[slide]):
            check.extend(items)
    if not check or len(check) > 16:
        return None
    data = {}
    for item in check:
        text = pages[item["slide"]]
        index = text.find(item["name"])
        if index < 0:
            return None
        entry = data.setdefault(item["slide"], dict(items={}, text=""))
        entry["items"][str(item["id"])] = item["name"]
        if not entry["text"]:
            entry["text"] = text[max(0, index - 540) : index + 750]
        if item["name"] not in entry["text"]:
            entry["text"] += " … " + item["context"]
    return check, data


async def refine(report, roles, model):
    case = disputed(report, roles)
    if case is None:
        return roles
    items, data = case
    # A second read may demote a proposed applicant. It may never turn a customer
    # or other third party into the recipient of an investment.
    options = {
        str(x["id"]): [*EXTERNAL, "other"]
        + (["applicant", "owner", "parent"] if x["role"] == "applicant" else [])
        for x in items
    }
    schema = discovery.fields(
        **{k: dict(type="string", enum=values) for k, values in options.items()}
    )

    async def verify():
        result = await model.chat_json(
            CHECK + json.dumps(data, ensure_ascii=False), schema=schema, max_tokens=310
        )
        if (
            not isinstance(result, dict)
            or set(result) != set(options)
            or any(result[k] not in allowed for k, allowed in options.items())
        ):
            return None
        return result

    checked = await checkpoints.checkpoint(
        "identity_role_check", [revision(), data, schema], verify, usable=bool
    )
    if not checked:
        return roles
    updated = []
    for row in roles["mentions"]:
        val = checked.get(str(row["id"]))
        if val and val != row["role"]:
            row = dict(row, initial_role=row["role"], role="conflict" if val == "other" else val)
        updated.append(row)
    return dict(roles, mentions=updated, rechecked=True)


async def analyze(report, model):
    if not report.get("slides") or getattr(model, "model", None) != "qwen4":
        return None
    slides = [Slide(number=p["number"], text=p["text"]) for p in report["slides"]]

    async def read_names():
        if _names.get() is not None:
            return [x.model_dump() for x in await names_for(slides)
                    if x.kind in ("organization", "person")]
        return await asyncio.to_thread(native, slides)

    async def read():
        spans, names = await asyncio.gather(
            discovery.limited(gliner, slides, seconds=90),
            discovery.limited(read_names, seconds=18),
        )
        return dict(spans=spans, names=names)

    inputs = [revision(), [(s.number, s.text) for s in slides]]
    found = await checkpoints.checkpoint(
        "identity_mentions",
        inputs,
        read,
        usable=lambda x: x["spans"] is not None and x["names"] is not None,
    )
    data = packet(report, mentions(report, found["spans"] or [], found["names"] or []))
    if not data["mentions"] and not data["cover"]:
        return None

    async def classify():
        raw = await model.chat_json(
            PROMPT + json.dumps(data, ensure_ascii=False), schema=SCHEMA, max_tokens=520
        )
        return validate(data, raw)

    roles = await checkpoints.checkpoint(
        "identity_roles", [revision(), data], classify, usable=lambda x: bool(x)
    )
    if not roles:
        return None
    roles = await discovery.limited(refine, report, roles, model, seconds=32, default=roles)
    return dict(
        roles,
        version=VERSION,
        gliner=bool(found["spans"] is not None and configured()),
        natasha=found["names"] is not None,
    )
