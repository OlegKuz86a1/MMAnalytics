"""Read-only, in-process tools. A capability is always scoped to one immutable input."""

import re
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .project import link, public_rows
from .project_form import fingerprint
from .reader import passages


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Search(Strict):
    query: str = Field(max_length=180)
    kind: Literal[
        "any",
        "deck",
        "registry",
        "accounts",
        "supply",
        "competitor",
        "web",
        "claim",
        "market",
        "officer",
    ] = "any"
    limit: int = Field(default=6, ge=1, le=24)


class Selection(Strict):
    ids: list[int] = Field(min_length=1, max_length=32)


class Evidence(Strict):
    id: int
    kind: str
    status: str
    text: str
    sources: list[dict]
    digest: str


class Results(Strict):
    items: list[Evidence]


TOOLS = {
    "evidence.search": (
        Search,
        "Поиск в материалах текущего проекта",
        {"researcher", "analyst", "critic"},
    ),
    "evidence.read": (
        Selection,
        "Чтение выбранных свидетельств с источниками",
        {"analyst", "critic", "writer", "verifier"},
    ),
}


_snapshot = ContextVar("report_evidence", default=None)


@contextmanager
def evidence_session():
    token = _snapshot.set({})
    try:
        yield
    finally:
        _snapshot.reset(token)


def collect(docs, check, report):
    """Reuse an immutable packet only while the project and every primary input match."""
    snapshot = _snapshot.get()
    if snapshot is None:
        return _collect(docs, check, report)
    from .checkpoints import digest

    sources = ("version", "revision", "date", "intelligence", "officers", "claim_check",
               "deck_rivals", "recipient", "sections", "supplier_sources", "team_sources",
               "field_review", "slide_reading")
    stamp = digest([docs, check, [report.get(k) for k in sources]])
    if stamp not in snapshot:
        rows = _collect(docs, check, report)
        snapshot.clear()
        snapshot[stamp] = rows
    return deepcopy(snapshot[stamp])


def _collect(docs, check, report):
    records = []
    seen = set()

    def add(kind, status, text, sources):
        refs = []
        for s in sources:
            ref = {k: s[k] for k in ("place", "file", "part", "quote") if s.get(k)}
            if link(s.get("url")):
                ref["url"] = s["url"]
            if ref.get("url") or ref.get("file") and ref.get("part"):
                refs.append(ref)
        if not refs or not text:
            return
        value = dict(kind=kind, status=status, text=str(text).strip(), sources=refs)
        h = fingerprint(value)
        if h not in seen:
            records.append(dict(value, id=len(records) + 1, digest=h))
            seen.add(h)

    for doc in docs:
        if not doc.get("pages"):
            continue
        for part in passages(doc):
            add("deck", "declared", part["quote"], [part])
    if (
        check
        and check.get("company")
        and check.get("ogrn")
        and (check.get("profile") or {}).get("inn")
    ):
        for field, row in public_rows(check):
            category = {"legal": "registry", "accounts": "accounts"}.get(field, "web")
            add(category, "record" if category != "web" else "excerpt", row["quote"], [row])
    intel = report.get("intelligence") or {}
    # Keep one original excerpt per origin here. A search result is never a direct rival.
    for ref in intel.get("review_sources") or []:
        if ref.get("kind") not in ("market", "offer") or ref.get("mode") not in (
            "page",
            "index",
            "archive",
        ):
            continue
        title = ref.get("title", "")
        quotes = ref.get("quotes") or []
        if not quotes:
            continue
        quote = " ".join(quotes)
        add(
            "market" if ref["kind"] == "market" else "competitor",
            "publication" if ref["kind"] == "market" else "review",
            " ".join((title, quote)),
            [dict(url=ref.get("url"), quote=quote, place=title)],
        )
    for metric in intel.get("metrics") or []:
        urls = {x["url"] for x in metric.get("sources", []) if link(x.get("url"))}
        if len(urls) == 1:
            for quote in metric.get("breakdown", []):
                if isinstance(quote, str):
                    add("market", "publication", quote, [dict(url=next(iter(urls)), quote=quote)])
    for rival in intel.get("rivals") or []:
        proof = (rival.get("proof") or {}).get("product") or {}
        if proof.get("quote") and proof.get("url"):
            add("competitor", "review", proof["quote"], [proof])
    inn = ((check or {}).get("profile") or {}).get("inn")
    if inn and link(check.get("registry")):
        for person in (report.get("officers") or {}).get(inn, []):
            if person.get("name") and person.get("role"):
                text = f"{check.get('company', '')}. {person['name']}. {person['role']}"
                add(
                    "officer",
                    "record",
                    text,
                    [dict(url=check["registry"], place="Чеко", quote=text)],
                )
    for x in (intel.get("supply") or {}).get("items", []):
        text = " · ".join(
            str(x[k])
            for k in ("date", "published", "buyer_name", "subject", "supplier")
            if x.get(k)
        )
        add(
            "supply",
            x["stage"],
            text,
            [dict(url=x.get("url"), place=x.get("buyer_name") or x.get("heading") or "Закупка")],
        )
    for x in (intel.get("commercial") or {}).get("items", []):
        s = x.get("source") or {}
        add(
            "competitor",
            x.get("status") or "review",
            str(x.get("name", "")) + " · " + str(s.get("quote", "")),
            [s],
        )
    claims = report.get("claim_check") or {}
    for x in claims.get("items", []):
        add("claim", x["status"], x.get("claim"), x.get("refs") or [])

    # Index nested original excerpts, including customer documents and technical comparisons.
    # Generated reasons, earlier memos and arbitrary model text are never primary sources.
    def walk(v):
        if isinstance(v, list):
            for i in v:
                walk(i)
        elif isinstance(v, dict):
            if v.get("quote") and link(v.get("url")):
                add("web", "excerpt", v["quote"], [v])
            for i in v.values():
                walk(i)

    for data in (
        intel,
        check,
        claims,
        report.get("deck_rivals"),
        report.get("recipient"),
        report.get("sections"),
    ):
        walk(data)
    # Append supplemental company sources last so old evidence IDs stay stable.
    for ref in report.get("supplier_sources") or []:
        if ref.get("kind") == "offer" and ref.get("mode") in {"page", "index", "archive"}:
            excerpt = " ".join(ref.get("quotes") or [])
            title = ref.get("title", "")
            if excerpt and link(ref.get("url")):
                add("competitor", "review", title + " " + excerpt,
                    [dict(url=ref["url"], place=title, quote=excerpt)])
    for ref in report.get("team_sources") or []:
        if ref.get("summary") and ref.get("quote") and link(ref.get("url")):
            add("web", "review", ref["quote"], [ref])
    if report.get("field_review"):
        from .field_review import evidence

        for text, ref in evidence(report["field_review"]):
            add("deck", "declared", text, [ref])
    if report.get("slide_reading"):
        from .visual_evidence import edition, evidence_text

        reading = report["slide_reading"]
        if reading.get("edition") == edition(report, docs):
            for row in reading["rows"]:
                add("deck", "declared", evidence_text(row), row["sources"])
    return records


class Tools:
    def __init__(self, rows):
        self.rows = {x["id"]: x for x in rows}
        self.calls = []

    def list_tools(self, role):
        return [
            dict(
                name=k,
                description=title,
                inputSchema=schema.model_json_schema(),
                outputSchema=Results.model_json_schema(),
                annotations={"readOnlyHint": True},
            )
            for k, (schema, title, roles) in TOOLS.items()
            if role in roles
        ]

    def call(self, role, name, arguments):
        if name not in TOOLS or role not in TOOLS[name][2]:
            raise PermissionError("tool denied")
        q = TOOLS[name][0].model_validate(arguments)
        if name == "evidence.read":
            if any(i not in self.rows for i in q.ids):
                raise ValueError("foreign evidence")
            result = [self.rows[i] for i in dict.fromkeys(q.ids)]
        else:
            terms = set(re.findall(r"\w{3,}", q.query.casefold()))
            scored = []
            for row in self.rows.values():
                if q.kind not in ("any", row["kind"]):
                    continue
                hay = row["text"].casefold()
                score = sum(term[:7] in hay for term in terms)
                if score or not terms:
                    scored.append((score, row))
            result = [r for _, r in sorted(scored, key=lambda x: -x[0])[: q.limit]]
        out = Results(items=result).model_dump()["items"]
        self.calls.append(
            dict(role=role, name=name, args=fingerprint(arguments), ids=[x["id"] for x in out])
        )
        return out

    def search(self, role, kind, query="", limit=6):
        return self.call(role, "evidence.search", dict(query=query, kind=kind, limit=limit))

    def read(self, role, ids):
        return self.call(role, "evidence.read", dict(ids=ids))
