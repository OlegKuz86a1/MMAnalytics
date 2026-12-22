"""Company analysis workflow. Only the orchestrator can commit a reviewed result."""

import asyncio
import json
import re
from collections import Counter
from pathlib import Path

from ..editorial import for_reader
from . import cross_review, eis_summary, investment_case
from . import underwriting as u
from .discovery import INT, STRING, fields
from .project_form import fingerprint
from .proof_tools import Tools, collect

RULES = json.loads(
    Path(__file__).with_name("methodology").joinpath("agent_review.json").read_text()
)
STAGES = {
    "contract": "Заключён договор на сопоставимые работы",
    "accepted": "Приёмка сопоставимых работ",
    "prices": "Запрос цен",
    "declared": "По документам проекта",
    "record": "Данные юрлица",
    "excerpt": "Выдержка из публикации",
    "insufficient": "Заявление без подтверждения",
    "partial": "Частичное подтверждение",
    "conflict": "Расхождение",
    "confirmed": "Подтверждённое заявление",
}
QUESTION = fields(risk=STRING, query=STRING, source=INT)
DRAFT = fields(text=STRING, refs={"type": "array", "items": INT, "maxItems": 3})
TYPES = {"finance": "accounts", "traction": "supply"}


def scope(report, check):
    data = dict(report, company_check=check or {})
    if report.get("intelligence"):
        data["eis_summary"] = eis_summary.summarize(report["intelligence"], report.get("date"))
    return data


def binding(data):
    return fingerprint(
        [u.binding(data), data.get("underwriting"), data.get("claim_check"), data.get("version")]
    )


def cross_binding(data):
    intel = data.get("intelligence") or {}
    return fingerprint(
        [
            binding(data),
            data.get("officers"),
            intel.get("review_sources"),
            intel.get("metrics"),
            intel.get("rivals"),
        ]
    )


def current(data):
    review = data.get("agent_review") or {}
    if "cross_binding" in review and review["cross_binding"] != cross_binding(data):
        return {}
    return review if review.get("binding") == binding(data) and investment_case.valid(data) else {}


def render(rows):
    return {r["id"]: STAGES.get(r["status"], r["status"]) + ". " + r["text"][:1100] for r in rows}


async def request(client, role, payload, schema):
    if not isinstance(client, u.LocalTextClient):
        return {}
    prompt = for_reader(RULES[role]) + "\n" + RULES["rule"] + "\n" + u.pack(payload)
    return await asyncio.wait_for(u.query(client, prompt, schema, 950), timeout=65)


class Researcher:
    def __init__(self, docs, check, report):
        self.tools = Tools(collect(docs, check, report))

    def follow_up(self, query):
        return (
            [r["id"] for r in self.tools.search("researcher", "deck", query, 2)]
            if query.strip()
            else []
        )


class Analyst:
    async def run(self, tools, client, docs, check, report, path, progress):
        if not investment_case.valid(scope(report, check)):
            report.pop("underwriting", None)
            from .checkpoints import checkpoint
            result = await checkpoint(
                "analysis", [u.binding(scope(report, check)), u.VERSION, u.RULES],
                lambda: u.evaluate(client, docs, check, report, path, progress), usable=bool)
            if result:
                report["underwriting"] = result
        financials = tools.search("analyst", "accounts", limit=24)
        financials.sort(key=lambda r: re.findall(r"\b(?:19|20)\d\d\b", r["text"])[:1], reverse=True)
        supply = tools.search("analyst", "supply", limit=5)
        pools = {}
        for k, external in (("finance", financials[:1]), ("traction", supply[:3])):
            if not external:
                continue
            section = ((report.get("underwriting") or {}).get("sections") or {}).get(k) or {}
            matches = tools.search("analyst", "deck", section.get("fact", "")[:180], 1)
            claims = tools.search(
                "analyst",
                "claim",
                "продаж выруч цен доля"
                if k == "finance"
                else "заказчик внедрен проект реализован клиент",
                2,
            )
            extra = tools.search(
                "analyst",
                "deck",
                "выручка рост продаж прогноз прибыль"
                if k == "finance"
                else "заказчик контракт продаж внедрение",
                2,
            )
            pools[k] = list(dict.fromkeys(r["id"] for r in external + claims + extra + matches))
        return pools


class Critic:
    async def run(self, client, research, pools):
        inputs = {k: render(research.tools.read("critic", ids)) for k, ids in pools.items()}
        findings = (
            await u.safe(
                request, client, "critic", inputs, fields(**dict.fromkeys(inputs, QUESTION))
            )
            if inputs
            else {}
        )
        for k, ids in pools.items():
            term = (findings.get(k) or {}).get("query") or (
                "оплата выручка договор" if k == "finance" else "акт приёмки внедрение"
            )
            more = research.follow_up(term[:180])
            findings.setdefault(k, {})["extra"] = list(dict.fromkeys(ids + more))[:12]
            ids[:] = list(dict.fromkeys(ids + more))
            # Give the editor one source on each side so every number can be attributed.
            rows = research.tools.read("critic", ids)
            pair = [
                r["id"]
                for r in rows
                if r["kind"] in {"claim", "deck"} and any(s.get("file") for s in r["sources"])
            ]
            selected = (findings.get(k) or {}).get("source")
            if pair:
                ids[:] = [
                    ids[0],
                    selected if type(selected) is int and selected in pair else pair[0],
                ]
        return findings


class Writer:
    async def run(self, client, tools, pools, findings):
        inputs = {
            k: dict(
                question=findings.get(k, {}).get("query", "")[:160],
                evidence=render(tools.read("writer", ids)),
            )
            for k, ids in pools.items()
        }
        return (
            await u.safe(request, client, "writer", inputs, fields(**dict.fromkeys(inputs, DRAFT)))
            if inputs
            else {}
        )


def names_evidence(text):
    forms = {
        "закрытое акционерное общество": "ЗАО",
        "общество с ограниченной ответственностью": "ООО",
        "публичное акционерное общество": "ПАО",
        "акционерное общество": "АО",
    }
    for form, short in forms.items():
        text = re.sub(r"\b" + form + r"\b", lambda m: m.group(0) + " " + short, text, flags=re.I)
    return text


def checked(tools, key, row, allowed):
    if key in cross_review.TOPICS:
        return cross_review.checked(tools, key, row, allowed)
    ids = row.get("refs")
    if (
        not isinstance(ids, list)
        or not 2 <= len(ids) <= 3
        or any(type(i) is not int or i not in allowed for i in ids)
    ):
        return
    rows = tools.read("verifier", ids)
    kinds = {r["kind"] for r in rows}
    if TYPES[key] not in kinds or kinds.isdisjoint({"deck", "claim"}):
        return
    text = row.get("text")
    if isinstance(text, str):
        # Resolve only tags that point at actual cited IDs, never strip other numbers.
        for i in ids:
            text = re.sub(
                rf"\s*(?:\(\s*(?:источник\s*{i}|\[{i}\])\s*\)|\[{i}\])", "", text, flags=re.I
            )
        text = u.scrub(dict(fact=text))["fact"]
    if (
        not isinstance(text, str)
        or not 24 <= len(text) <= 500
        or re.search(r"https?://|www\.|[\[\]<>]", text, re.I)
    ):
        return
    refs = [dict(quote=u.normalized(r["text"][:1100])) for r in rows]
    if not u.grounded([u.normalized(text)], refs) or not u.validates_names(
        text, names_evidence(" ".join(x["quote"] for x in refs))
    ):
        return
    sources = []
    for r in rows:
        for ref in r["sources"]:
            if r["kind"] == "claim" and not ref.get("file"):
                continue
            if ref not in sources:
                sources.append(ref)
    if not any(s.get("file") for s in sources) or not any(s.get("url") for s in sources):
        return
    if key == "finance":
        income = next(r["text"] for r in rows if r["kind"] == "accounts")

        def normalized(value):
            return re.sub(r"\s+", " ", u.normalized(value).casefold())

        if normalized(income).rstrip(".") not in normalized(text):
            return
    if key == "traction":
        if not re.search(
            r"команд|проект|заяв|презентац|указанн\w* заказчик|в материалах", text, re.I
        ):
            return
        if re.search(
            r"единственн|(?:лишь|только)\s+(?:один\s+)?(?:контракт|договор)|всего\s+один",
            text,
            re.I,
        ):
            return
        stage = next(r["status"] for r in rows if r["kind"] == "supply")
        if stage == "prices" and re.search(
            r"направил|объявил|опубликовал|выступил|инициировал|разместил|запросил", text, re.I
        ):
            return
        if stage == "prices" and not re.search(r"запрос\w*\s+цен", text, re.I):
            return
        if stage == "contract" and not re.search(r"договор|контракт", text, re.I):
            return
    return dict(text=text, refs=ids, sources=sources)


class Verifier:
    def __init__(self, issues):
        self.issues = issues

    async def run(self, client, tools, pools, drafts):
        checks = {}
        candidates = {}
        for i, k in enumerate(pools, 1):
            item = checked(tools, k, drafts.get(k) or {}, pools[k])
            if item:
                candidates[i] = (k, item)
                sources = tools.read("verifier", item["refs"])
                evidence = list(render(sources).values())
                for r in sources:
                    if r["kind"] == "claim":
                        evidence.extend(
                            s["quote"][:1700]
                            for s in r["sources"]
                            if s.get("file") and s.get("quote")
                        )
                other = [
                    j for j in self.issues.get(k, {}).get("extra", []) if j not in item["refs"]
                ]
                context = list(render(tools.read("verifier", other)).values())[:4] if other else []
                checks[i] = dict(text=item["text"], evidence=evidence, check_conflicts_only=context)
        audit = dict(accepted=[], contradicted=[])
        for number, record in checks.items():
            decision = await u.safe(
                request,
                client,
                "verifier",
                record,
                fields(result={"type": "string", "enum": ["supported", "conflict", "unclear"]}),
            )
            if decision.get("result") == "supported":
                audit["accepted"].append(number)
            if decision.get("result") == "conflict":
                audit["contradicted"].append(number)
        self.audit = dict(
            result=audit,
            submitted={str(i): candidates[i][0] for i in candidates},
            rejected=[k for k in pools if not any(k == v[0] for v in candidates.values())],
        )
        if not isinstance(audit.get("accepted"), list) or not isinstance(
            audit.get("contradicted"), list
        ):
            return {}
        good = {n for n in audit.get("accepted", []) if type(n) is int}
        return {
            k: x
            for i, (k, x) in candidates.items()
            if i in good and i not in audit.get("contradicted", [])
        }


async def run(client, docs, check, report, path, progress):
    """Reuse only a source-bound, unedited assessment. Never use an earlier memo as evidence."""
    from .checkpoints import checkpoint

    model = getattr(client, "model", None)
    if isinstance(model, str) and model != "qwen4":
        raise ValueError("Only the shared qwen4 model is enabled for project agents")
    progress("Собираю доказательства по проекту")
    research = Researcher(docs, check, report)
    tools = research.tools
    rows = list(tools.rows.values())
    cached = investment_case.valid(scope(report, check))
    progress("Сопоставляю данные проекта и внешних источников")
    pools = await Analyst().run(tools, client, docs, check, report, path, progress)
    data = scope(report, check)
    if not investment_case.valid(data):
        return None
    progress("Проверяю возражения и ищу недостающие доказательства")
    async def challenge():
        issues = await Critic().run(client, research, pools)
        return issues, pools

    issues, pools = await checkpoint("critic", [rows, pools, RULES], challenge)
    progress("Готовлю выводы по финансам и спросу")
    drafts = await checkpoint("writer", [rows, pools, issues, RULES],
                              lambda: Writer().run(client, tools, pools, issues))
    progress("Сверяю выводы с документами и реестрами")
    verifier = Verifier(issues)
    lines = await verifier.run(client, tools, pools, drafts)
    audits = [verifier.audit]
    retry = {k: ids for k, ids in pools.items() if k not in lines}
    revisions = {}
    if retry:
        progress("Повторно сверяю неподтверждённые формулировки")
        revisions = await u.safe(
            request,
            client,
            "revise",
            {k: render(tools.read("writer", ids)) for k, ids in retry.items()},
            fields(**dict.fromkeys(retry, DRAFT)),
        )
        lines.update(await verifier.run(client, tools, retry, revisions))
        audits.append(verifier.audit)
    # Keep the original assessment if the optional second pass times out.
    extra = {}
    if isinstance(client, u.LocalTextClient):
        try:
            more, extra = await asyncio.wait_for(
                cross_review.review(client, research, progress), timeout=cross_review.REVIEW_SECONDS
            )
            lines.update(more)
        except (TimeoutError, asyncio.TimeoutError):
            extra = {"outcomes": dict.fromkeys(cross_review.TOPICS, "unavailable")}
    steps = dict(
        researcher=len(rows),
        analyst=len(report["underwriting"]["sections"]),
        critic=len(issues) + len(extra.get("issues", {})),
        writer=len(drafts.keys() | revisions.keys()) + len(extra.get("tasks", {})),
        verifier=len(lines),
    )
    review = dict(
        binding=binding(data),
        policy=fingerprint([for_reader(RULES["writer"]), RULES, cross_review.VERSION]),
        cross_binding=cross_binding(data),
        outcomes=extra.get("outcomes", {}),
        steps=steps,
        lines=lines,
        counts=dict(Counter(r["kind"] for r in rows)),
        digest=fingerprint(rows),
        cached=cached,
    )
    report["agent_review"] = review
    return dict(
        rows=rows,
        trace=tools.calls,
        cross_review=extra,
        issues=issues,
        drafts=drafts,
        audits=audits,
        revisions=revisions,
    )
