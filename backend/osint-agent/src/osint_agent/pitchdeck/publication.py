"""Review the actual assembled memo. The verifier may veto, never write facts or add sources."""

import asyncio
import json
import re
from copy import deepcopy
from pathlib import Path

from . import (
    agent_review,
    chapter_research,
    dated_findings,
    discovery,
    investment,
    review_contracts,
)
from . import underwriting as u
from .checkpoints import checkpoint
from .project_form import fingerprint

RULE = json.loads(Path(__file__).with_name("methodology").joinpath("publication.json").read_text())[
    "audit"
]
BANNED = re.compile(
    r"получател(?:ь|ем)\s+(?:этих\s+)?(?:инвестиций|средств|денег|финансирования)"
    r"\s*(?:является|выступает|станет|—|–|-|:)\s*(?!не\s|неизвест|неясн|нет\b)\S"
    r"|(?:получит инвестиции|привлекает инвестиции)\s+(?:АО|ООО|ГК)\b",
    re.I,
)
TRACE = re.compile(r"\s*\[(?:refs?|source|источник)\s*:?[ \d,;-]+]", re.I)
ORIGINS = (
    "strengths",
    "weaknesses",
    "risks",
    "gates",
    "scenarios",
    "questions",
    "corrections",
    "metrics",
)


def rows(memo):
    for k in ("lead", "demand"):
        if memo.get(k):
            yield k, memo[k]
    for k in ORIGINS:
        for i, row in enumerate(memo.get(k) or []):
            yield f"{k}.{i}", row
    for ch in memo["chapters"]:
        for attr in ("lines", "checks"):
            for i, row in enumerate(ch[attr]):
                if not row.get("missing"):
                    yield f"{ch['id']}.{attr}.{i}", row
        for attr in ("verdict", "gap", "question"):
            if ch.get(attr):
                yield f"{ch['id']}.{attr}", dict(text=ch[attr])
        for i, offer in enumerate(ch.get("alternatives") or []):
            yield f"{ch['id']}.alternatives.{i}", offer


def words(row):
    return " ".join(
        str(row.get(k) or "")
        for k in ("title", "label", "text", "value", "reference", "context", "action")
    ).strip()


def reason(key, row, recipient):
    text = words(row)
    if re.search(r"\b[a-z]{2,}[а-яё]{1,3}\b|\b[а-яё]{2,}[a-z]{2,}\b", row.get("text") or ""):
        return "mixed_spelling"
    if recipient.get("state") != "named" and BANNED.search(text):
        return "recipient"
    if key.startswith("deal.checks") and "размыва" in row.get("label", ""):
        from .criterion_review import answers_question

        if not answers_question("deal.c3", row["text"]):
            return "equity"
        if not re.search("акци|капитал|инвестор|после раунда|доля фонда", row["text"], re.I):
            return "equity"
    links = row.get("sources") or []
    if links and all(a.get("file") and not a.get("url") for a in links):
        if re.search(
            r"(?i)\b(?:продажи|платежи|оплата|при[её]мка)\b[^.]{0,30}(?<!не )подтвержден", text
        ):
            return "payment"
    if key.startswith("metrics.") and not row.get("sources"):
        return "missing_source"
    if (
        (".lines." in key or ".checks." in key)
        and re.search(r"\d", row["text"])
        and not row.get("sources")
    ):
        return "missing_source"
    return ""


def indexed(memo):
    return {key: [words(row), row.get("sources"), row.get("pairs")] for key, row in rows(memo)}


def clean(row):
    if not row.get("text"):
        return
    s = TRACE.sub("", row["text"]).strip()
    links = row.get("sources") or []
    if links and all(a.get("file") and not a.get("url") for a in links):
        s = re.sub(r"^Факт\s*:\s*", "По данным проекта, ", s, flags=re.I)
        if re.search(r"^внедрени|^отгрузки|^продажи|^выручка", s, re.I):
            s = "По данным проекта, " + s[0].lower() + s[1:]
        if row.get("status") == "По материалам проекта":
            row["status"] = "По данным проекта"
    row["text"] = s


def project(data, base):
    if not data.get("field_review") or not base.get("automatic"):
        return base
    memo = deepcopy(base)
    studies = chapter_research.current(data)
    dated_findings.attach(data, memo, studies)
    people = data.get("team_cards") or []
    if people:
        from .team_cards import roster

        for chapter in memo["chapters"]:
            if chapter["id"] == "team":
                profile = roster(people, data["field_review"].get("year"))
                chapter["lines"].insert(0, profile)
                for card in chapter["checks"]:
                    # PDF text layers may concatenate the name in the next column
                    # with the previous person's role. Link to the verified roster.
                    raw = card.get("text") or ""
                    count = sum(x["name"] in raw for x in people)
                    if count >= 2 and raw.startswith("«") and not card.get("missing"):
                        card.update(
                            text=(
                                "Имена и должности приведены в начале раздела "
                                "по подписям к фотографиям."
                            ),
                            sources=profile["sources"],
                            status="По данным проекта",
                        )
    if data.get("chart_totals"):
        from .chart_totals import describe

        for chapter in memo["chapters"]:
            if chapter["id"] == "traction":
                chapter["lines"].extend(describe(total) for total in data["chart_totals"])
    for _, row in rows(memo):
        clean(row)
    audit = data.get("final_audit") or {}
    blocked = {key for key, row in rows(memo) if reason(key, row, data.get("recipient") or {})}
    if totals := data.get("chart_totals"):
        from .chart_totals import restates_breakdown

        blocked.update(key for key, row in rows(memo) if restates_breakdown(row, totals))
    if people:
        from .team_cards import misattributed

        blocked.update(key for key, row in rows(memo) if misattributed(words(row), people))
    filter_rows(memo, blocked)
    if record := data.get("depth_review"):
        from . import depth_chapters

        if not depth_chapters.attach(data, memo, record):
            record = None
    audited = audit and audit.get("digest") == fingerprint(indexed(memo))
    if audited:
        filter_rows(memo, audit["rejected"])
    if record and "cloud_review" in record:
        from .. import analysis_profile

        def written(row):
            return row.get("author") == analysis_profile.CLOUD

        if not audited:
            filter_rows(memo, {k for k, row in rows(memo) if written(row)})
        count = sum(any(written(row) for row in ch["lines"]) for ch in memo["chapters"])
        summary = written(memo.get("lead") or {})
        memo["cloud_review"] = dict(record["cloud_review"], sections=count, summary=summary)
        if count or summary:
            memo["review"] = (
                f"{memo.get('review', '')} GigaChat 708B подготовила проверенные выводы "
                f"для {count} из 9 разделов."
                + (" Общий тезис прошёл сверку." if summary else "")
            ).strip()
    return memo


def filter_rows(memo, blocked):
    if "lead" in blocked:
        memo["lead"] = dict(text="Инвестиционный тезис требует сверки с источниками.", sources=[])
    if "demand" in blocked:
        memo["demand"] = None
    for attr in ORIGINS:
        if attr in memo:
            memo[attr] = [row for i, row in enumerate(memo[attr]) if f"{attr}.{i}" not in blocked]
    for ch in memo["chapters"]:
        code = ch["id"]
        for attr in ("lines", "alternatives"):
            if attr in ch:
                ch[attr] = [
                    x for i, x in enumerate(ch[attr]) if f"{code}.{attr}.{i}" not in blocked
                ]
        for attr in ("verdict", "gap", "question"):
            if f"{code}.{attr}" in blocked:
                ch[attr] = ""
        for i, row in enumerate(ch["checks"]):
            if f"{code}.checks.{i}" in blocked:
                ch["checks"][i] = dict(
                    label=row["label"],
                    status="Недостаточно данных",
                    text="Сверить основание и период с первичным документом.",
                    missing=True,
                    sources=[],
                )
    return memo


def packet(data, memo, docs):
    from . import report_schedule

    strict = report_schedule.continuity()
    listings = {}
    origins = {}
    pages = {(doc["name"], p["number"]): p["text"] for doc in docs for p in doc["pages"]}
    refused = {}
    for key, row in rows(memo):
        keytext = words(row)
        if not keytext:
            continue
        refs = []
        refs_raw = list(row.get("sources") or [])
        for pair in (row.get("pairs") or {}).values():
            refs_raw.extend(x for x in pair if x)
        for ref in refs_raw:
            item = (ref.get("file"), ref.get("part"))
            if ref.get("url"):
                if not discovery.source_url(ref["url"]):
                    refused[key] = "invalid_url"
                    continue
                context = ref.get("quote") or ref.get("place") or ""
            elif item in pages:
                context = ref.get("quote") or pages[item][:700]
            else:
                refused[key] = "invalid_page"
                continue
            if context:
                # An operating limit can be in the next sentence of the same test.
                limit = 920 if row.get("qualification") else 340
                snippet = discovery.flatten(str(context))[:limit]
                refs.append(origins.setdefault(snippet, len(origins) + 1))
        if strict and not refs and (".lines." in key or ".checks." in key):
            refused.setdefault(key, "missing_source")
        listings[key] = [keytext[:650], refs[:4]]
    check = data.get("company_check") or {}
    header = dict(
        company=check.get("company"),
        role=check.get("binding"),
        recipient=(data.get("recipient") or {}).get("text"),
        year=data["field_review"].get("year"),
        accounts=memo["accounts"],
        decision=memo["decision"],
        chart_totals=data.get("chart_totals", []),
        team=[(r["name"], r["role"]) for r in data.get("team_cards", [])],
    )
    return listings, origins, header, refused


async def run(client, rec, report, docs, folder, progress):
    from . import chart_totals, proof_tools, team_cards

    studies = report.get("chapter_research") or {}
    if (
        studies
        and "peers" in studies
        and not studies.get("peers")
        and (report.get("sector") or {}).get("profile")
        and report.get("deck_rivals")
        and not rec.get("_evidence_only")
    ):
        data = agent_review.scope(report, rec.get("verification"))
        if not chapter_research.current(data):
            return
        pool = proof_tools.collect(docs, rec.get("verification"), report)
        progress("Повторяем прерванную сверку конкурентов по сохранённым источникам")
        retry = {}
        await chapter_research.peer_search(client, rec, pool, report, progress, retry)
        if retry.get("peers"):
            studies["peers"] = retry["peers"]
            chapter_research.seal(data, studies, pool)
        else:
            report.setdefault("research_status", {})["issue"] = (
                "Поиск по названиям из презентации не завершён. "
                "Совпадение по продукту требует отдельной проверки."
            )

    if docs:
        from . import report_schedule

        for key, read in (("team_cards", team_cards.read), ("chart_totals", chart_totals.check)):
            ready = await report_schedule.source_task(key, str(folder), docs[0])
            if ready is None:
                ready = await discovery.limited(
                    asyncio.to_thread, read, folder / "deck.pdf", docs[0], seconds=28, default=[]
                )
            report[key] = ready
    if report.get("research_status", {}).get("publications"):
        from . import project

        report["source_notes"] = project.source_notes(
            rec.get("verification"), report.get("intelligence"), external=True
        )
    data = agent_review.scope(report, rec.get("verification"))
    data.pop("final_audit", None)
    prepared = data.pop("depth_review", None)
    report.pop("depth_review", None)
    view = investment.compose(data, rec["result"], docs, folder) or {}
    memo = view.get("memo") or {}
    if not memo.get("automatic"):
        return
    if isinstance(client, u.LocalTextClient) and chapter_research.current(data):
        from .. import analysis_profile
        from . import depth_chapters as depth

        if (
            not depth.current(data, memo, prepared)
            or analysis_profile.cloud() != ("cloud_review" in prepared)
            or (prepared.get("cloud_review") or {}).get("error")
        ):
            prepared = await depth.prepare(client, rec, docs, data, memo, progress)
        before = deepcopy(memo)
        if not depth.attach(data, memo, prepared) or not depth.current(data, before, prepared):
            return
        report["depth_review"] = prepared
        data["depth_review"] = prepared
    return await audit_memo(client, data, memo, docs, progress)


def criterion_path(data, visible, refused):
    """Trace gaps without retaining excerpts or adding client data to telemetry."""
    study = data.get("chapter_research") or {}
    review = study.get("verification") or {}
    depth = (data.get("depth_review") or {}).get("chapters") or {}
    result = {}
    for chapter in visible["chapters"]:
        key = chapter["id"]
        for n, row in enumerate(chapter["checks"]):
            code = f"{key}.c{n}"
            if not row.get("missing"):
                state = "published"
            elif reason := refused.get(f"{key}.checks.{n}"):
                state = "final_" + reason
            elif code in (study.get("cross") or {}).get("conflicts", []):
                state = "conflict"
            elif ["check", n] in depth.get(key, {}).get("remove", []):
                state = "editor_removed"
            elif code in study.get("approved", {}):
                state = "filtered"
            elif code in review.get("accepted", {}):
                state = "quote_" + review["accepted"][code]
            elif code in review.get("decisions", {}):
                state = "draft_" + review["decisions"][code]
            else:
                state = review.get("lookup", {}).get(code, "no_proposal")
            result[code] = state
    return result


async def audit_memo(client, data, memo, docs, progress):
    """Run the same final veto on a complete memo or on an isolated evaluation draft."""
    progress("Сверяем итоговый отчёт, даты, основания и статус получателя средств")
    listings, origins, header, refused = packet(data, memo, docs)
    keys = list(listings)
    inputs = dict(
        checks=header,
        rows={n: [key, *listings[key]] for n, key in enumerate(keys, 1)},
        sources={i: text for text, i in origins.items()},
    )
    ids = {"type": "array", "items": discovery.INT, "maxItems": 16}

    async def verify():
        return await u.safe(
            u.query,
            client,
            RULE + "\n" + u.pack(inputs),
            discovery.fields(conflicts=ids, overclaims=ids),
            400,
        )

    def valid(result):
        return (
            review_contracts.positions(review_contracts.FinalCheck, result, len(keys)) is not None
        )

    outcome = await checkpoint("review.publication", [RULE, inputs], verify, usable=valid)
    if not valid(outcome):
        # Bound prompt size on local profiles with smaller context. Keep all conclusions.
        inputs["sources"] = {i: x[:95] for i, x in inputs["sources"].items()}
        outcome = await checkpoint("review.publication.short", [RULE, inputs], verify, usable=valid)
        if not valid(outcome):
            return
    for kind in ("overclaims", "conflicts"):
        for n in outcome[kind]:
            refused.setdefault(keys[n - 1], kind)
    # A rejected claim cannot return in a second card under a different title.
    unsafe = {
        row["text"] for key, row in rows(memo) if key in refused and len(row.get("text", "")) >= 24
    }
    for key, row in rows(memo):
        if row.get("text") in unsafe:
            refused.setdefault(key, "repeat")
    visible = filter_rows(deepcopy(memo), refused)
    if data.get("source_map"):
        from . import source_mapper

        mapping = (data.get("intelligence") or {}).get("collection") or {}
        traced = source_mapper.citations(mapping.get("routes", []), visible)
    else:
        traced = []
    from . import report_schedule

    ledger = {}
    if report_schedule.ledger():
        from . import fact_ledger, proof_tools

        proof = proof_tools.collect(docs, data.get("company_check") or None, data)
        ledger = fact_ledger.publish(data, visible, proof, fingerprint(indexed(visible)))
    return dict(
        **({"ledger": ledger} if ledger else {}),
        **({"source_trace": traced} if traced else {}),
        **({"criterion_path": criterion_path(data, visible, refused)}
           if (data.get("chapter_research") or {}).get("verification", {}).get("lookup") else {}),
        published=fingerprint(indexed(visible)),
        digest=fingerprint(indexed(memo)),
        checked=len(keys),
        chapters=len(memo["chapters"]),
        rejected=refused,
        policy=fingerprint(RULE),
    )
