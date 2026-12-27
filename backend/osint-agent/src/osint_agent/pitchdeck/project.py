"""Private, source-bound project answers. One cache per original, no cross-chat retrieval."""

from __future__ import annotations

import asyncio
import json
import os
import re
from collections import defaultdict
from datetime import datetime, timezone
from urllib.parse import urlsplit

from . import diligence, discovery, independent, intelligence, review_parallel, rival_categories
from .brief import report_brief
from .documents import load, manifest, store
from .evidence_review import highlights
from .project_form import FORM, FORM_CONFIG, GROUPS, PRIORITY, QUESTIONS, methodology
from .project_form import fingerprint as digest
from .reader import (
    accepted,
    audit,
    gap_ids,
    literal,
    normalize_quote,
    read_checked,
    read_title,
    uncertain_order,
    windows,
)
from .reader import passages as passages
from .reader import verified_text as verified_text

RULES = "evidence-1"


def revision(docs, verification, policy=None):
    policy = policy or methodology()
    return _revision(docs, verification, policy.version)


def matches_snapshot(report, docs, verification):
    """Keep the saved edition readable across a prose-only upgrade, never a data change."""
    policy = methodology()
    version = policy.version
    if report.get("methodology") == policy.before_editor:
        version = policy.before_editor
    return report.get("revision") == _revision(docs, verification, version)


def _revision(docs, verification, version):
    key = [RULES, version, [d["sha"] for d in docs], verification]
    if verification and (verification.get("profile") or {}).get("ru"):
        key.append(intelligence.VERSION)
    return digest(key)


def link(url):
    try:
        p = urlsplit(url)
        if p.scheme in ("https", "http") and p.hostname and not p.username:
            return url
    except (TypeError, ValueError):
        pass
    return None


def public_rows(v):
    if not v:
        return

    def row(key, text, url):
        if text and link(url):
            return [
                (
                    key,
                    dict(
                        text=str(text),
                        quote=str(text),
                        url=url,
                        place=v.get("checked", ""),
                        public=True,
                    ),
                )
            ]
        return []

    yield from row(
        "legal", f"{v['company']} · ИНН {v['profile']['inn']} · ОГРН {v['ogrn']}", v.get("registry")
    )
    if status := (v.get("registry_record") or {}).get("status"):
        yield from row("legal", f"{v['company']}. Статус по Чеко. {status}", v["registry"])
    if owner := v.get("product_owner"):
        yield from row("legal", f"Правообладатель {owner['product']} по лицензии — {v['company']}.",
                       owner["source"])
        yield from row(
            "legal", f"Реквизиты правообладателя · ИНН {v['profile']['inn']}", owner["details"]
        )
    elif v.get("profile_only"):
        yield from row("legal", f'Сайт компании {v["company"]}. {v["binding"]}', v["binding_url"])
    elif v.get("binding_url") and v["binding_url"] != v.get("registry"):
        yield from row(
            "legal", f"Реквизиты на сайте компании · ИНН {v['profile']['inn']}", v["binding_url"]
        )
    for year in v.get("years", []):
        if year.get("revenue") is not None:
            revenue = f"{year['revenue']:,}".removesuffix(".0").replace(",", " ")
            entity = "правообладателя по всем направлениям" if v.get("product_owner") else "юрлица"
            yield from row(
                "accounts",
                f"Выручка {entity} за {year['year']} год — {revenue} руб.",
                year.get("url") or v.get("registry"),
            )
    product = v.get("product") or {}
    yield from row("product", product.get("quote"), product.get("url"))
    for s in intelligence.normalized_rows(v):
        yield from row("marketSources", s.get("quote"), s.get("url"))
    for s in v.get("competitor", []):
        name = s.get("label") or s.get("host") or s.get("title", "")
        direct = (s.get("fit") or {}).get("kind") == "direct"
        item = f"{name} — {s.get('quote', '')}"
        yield from row("potential" if direct else "offers", item, s.get("url"))


async def read_document(folder, doc, client, policy, identity, progress, *, primary=True):
    from . import report_schedule

    compact = report_schedule.compact()
    material = list(passages(doc))
    answers = []
    base = [
        RULES,
        getattr(client, "model", "default"),
        doc["name"],
        doc["sha"],
        identity,
        digest(material),
    ]
    if report_schedule.stable():
        base.append("joint-review-1")
    if report_schedule.products():
        base.append("product-review-1")
    batches = list(windows(material))
    for j, batch in enumerate(batches, 1):
        candidates = []
        prefix = f"Часть {j} из {len(batches)}"

        async def collect(job, j=j, batch=batch, prefix=prefix):
            fields, task, step = job
            token = digest([base, j, fields, task, policy.prompts["read"], policy.prompts["judge"]])
            cache = folder / ("evidence-" + token + ".json")
            data = load(cache, None)
            if data is None:
                progress(f"{prefix} · {step}")
                data = await read_checked(
                    "fields", batch,
                    lambda part: accepted(
                        client, task, part, fields, policy=policy, identity=identity
                    ),
                )
                store(cache, data)
            return data

        # These fields require their own verbatim source or cover check below.
        separate = {"name", *FORM_CONFIG["literal"]} if compact else set()
        jobs = []
        for pos, (topic, keys) in enumerate(GROUPS.items(), 1):
            task = policy.prompts[topic]
            if "focus" in keys:
                task += "\n" + policy.prompts["focus"]
            jobs.append((
                {k: QUESTIONS[k] for k in keys if k not in separate},
                task, f"{pos} из {len(GROUPS)} групп вопросов"
            ))
        # File order determines which quoted answer survives duplicate elimination.
        for group in await review_parallel.ordered(jobs, collect):
            candidates.extend(group)
        covered = {k for k, _ in candidates}
        gaps = {k: QUESTIONS[k] for k in PRIORITY if k not in covered and k not in separate}
        if gaps:
            candidates.extend(await collect((gaps, policy.prompts["retry"], "Проверяю пропуски")))
        candidates[:] = [(k, r) for k, r in candidates if k != "name"]

        async def review_rows(rows):
            token = digest(
                [
                    base,
                    rows,
                    [QUESTIONS[k] for k, _ in rows],
                    policy.prompts["audit"],
                    FORM_CONFIG["criteria"],
                ]
            )
            cache = folder / ("audit-" + token + ".json")
            checked = load(cache, None)
            if checked is None:
                progress(f"{prefix} · Сверяю выводы с источниками")
                checked = await read_checked(
                    "audit", rows, lambda part: audit(client, part, QUESTIONS, policy, identity)
                )
                store(cache, checked)
            return [(k, r) for k, r in checked if k not in FORM_CONFIG["literal"]]

        width = 6
        if report_schedule.stable():
            # Never collapse two different sources, periods or fields.
            unique = {(k, digest(r)): (k, r) for k, r in candidates}
            candidates = list(unique.values())
            width = 9
        batches_to_check = [candidates[i:i + width] for i in range(0, len(candidates), width)]
        async def review_all(batches_to_check=batches_to_check):
            if compact:
                return await review_parallel.ordered(batches_to_check, review_rows)
            return [await review_rows(rows) for rows in batches_to_check]

        async def quotations(j=j, batch=batch, prefix=prefix):
            token = digest(
                [
                    base,
                    j,
                    policy.prompts["literal"],
                    policy.prompts["audit"],
                    FORM_CONFIG["literal"],
                    *(["literal-spill-v1"] if report_schedule.overlap_sources() else []),
                    FORM_CONFIG["criteria"],
                ]
            )
            cache = folder / ("literal-" + token + ".json")
            quoted = load(cache, None)
            if quoted is None:
                progress(f"{prefix} · Проверяю прямые цитаты")
                quoted = await read_checked(
                    "literal", batch, lambda part: literal(client, part, policy, identity)
                )
                store(cache, quoted)
            return quoted

        if report_schedule.overlap_sources() and report_schedule.slots() > 1:
            groups, quoted = await report_schedule.joined(review_all(), quotations())
        else:
            groups, quoted = await review_all(), await quotations()
        for rows in groups:
            answers.extend(rows)
        answers.extend(quoted)
    if primary and material:
        token = digest(
            [
                base,
                policy.prompts["title"],
                policy.prompts["audit"],
                QUESTIONS["name"],
                FORM_CONFIG["criteria"]["name"],
            ]
        )
        cache = folder / ("title-" + token + ".json")
        names = load(cache, None)
        if names is None:
            progress("Сверяю название")
            cover = material[:10]
            proposed = await read_checked(
                "title", [cover], lambda group: read_title(client, policy, group[0])
            )
            names = await read_checked(
                "title_audit", proposed,
                lambda part: audit(client, part, QUESTIONS, policy, identity),
            )
            store(cache, names)
        answers.extend(names)
    # Even on cache hits, only the immutable fragments of this file are eligible.
    sources = {(p["part"], p["place"], p["quote"]) for p in material}
    eligible = [
        (k, r)
        for k, r in answers
        if k in QUESTIONS
        and r["file"] == doc["name"]
        and not r.get("url")
        and not r.get("public")
        and (r["part"], r["place"], r["quote"]) in sources
        and verified_text(r["text"], r["quote"])
    ]

    useful = []
    for i in range(0, len(eligible), 40):
        chunk = eligible[i : i + 40]
        payload = [
            dict(id=j, question=QUESTIONS[k], answer=r["text"]) for j, (k, r) in enumerate(chunk, 1)
        ]
        token = digest([base, payload, policy.prompts["gaps"]])
        cache = folder / ("gaps-" + token + ".json")
        omit = load(cache, None)
        if omit is None:
            progress("Проверяю полноту ответов")
            omit = await gap_ids(client, payload, policy)
            store(cache, omit)
        useful.extend(item for j, item in enumerate(chunk, 1) if j not in omit)
    return useful


def brief_answers(doc, brief, grouped):
    parts = list(passages(doc))
    for k, topic in FORM_CONFIG["report_fallback"].items():
        if grouped.get(k):
            continue
        row = next((r for r in brief if r["section"] == topic), None)
        if not row:
            continue
        src = next(
            (
                p
                for p in parts
                if p["part"] == row["slide"]
                and normalize_quote(row["evidence"]) in normalize_quote(p["quote"])
            ),
            None,
        )
        if (
            src
            and verified_text(row["text"], src["quote"])
            and not uncertain_order(row["text"], src["quote"])
        ):
            grouped[k].append(dict(src, text=row["text"]))


def add_sources(grouped, rows):
    for key, s in rows:
        if key in QUESTIONS and not any(
            x["text"] == s["text"]
            and x.get("file") == s.get("file")
            and x.get("url") == s.get("url")
            for x in grouped[key]
        ):
            grouped[key].append(s)


def appendix(rec, docs):
    data = rec["result"]
    result = []
    for fact in data.get("facts", []):
        if fact.get("verdict") != "correct":
            continue
        kind = {"fact": "Факт по заявлению авторов", "forecast": "Прогноз", "target": "Цель"}.get(
            fact.get("status"), "Статус не указан"
        )
        if fact.get("needs_review"):
            kind = "Нужно проверить по оригиналу"
        label = " ".join(
            str(fact.get(k) or "") for k in ("label", "value_raw", "unit_raw", "period_raw")
        )
        result.append(
            dict(
                text=kind + " · " + label,
                place=f"{rec['filename']} · фрагмент {fact['slide']}",
                quote=fact.get("quote", ""),
            )
        )
    for flag in data.get("red_flags", []):
        result.append(
            dict(
                text=flag["title"] + " — " + flag["detail"],
                place="Автоматическая проверка · " + ", ".join(map(str, flag.get("slides", []))),
            )
        )
    for d in docs:
        if d["name"].lower().endswith(".xlsx"):
            for p in d["pages"]:
                result.append(dict(text=p["text"], place=d["name"]))
    return result


def source_notes(verification, research=None, *, external=False):
    """Limits of this snapshot. No new investment conclusions are inferred here."""
    if not verification:
        if external:
            return ["Юрлицо не подтверждено. Публикации об отрасли относятся к продукту."]
        return ["Внешняя сверка недоступна. Сведения основаны на документах проекта."]
    notes = list(verification.get("alerts", []))
    rows = verification.get("competitor", [])
    direct = sum((x.get("fit") or {}).get("kind") == "direct" for x in rows)
    if rows:
        notes.append(
            f"Первичный поиск по сайтам дал предложений — {len(rows)}. "
            f"Совпали все четыре признака после повторной проверки — {direct}. "
            "Дополнительное сравнение по отраслевым источникам приведено отдельно."
        )
    elif not external and not (research or {}).get("rivals"):
        notes.append("Поиск не подтвердил сопоставимые предложения. Конкуренты могут существовать.")
    public = any(
        ref.get("url") for m in (research or {}).get("metrics", []) for ref in m.get("sources", [])
    )
    if external and not public:
        notes.append("Отраслевые публикации сами по себе не подтверждают прогнозы проекта.")
    elif not verification.get("market") and not verification.get("library") and not public:
        notes.append("Внешних источников о рынке нет. Оценки авторов требуют независимой проверки.")
    return notes


async def build(folder, rec, docs, client, progress):
    from .checkpoints import checkpoint

    prev = load(folder / "summary.json", {})
    policy = methodology()
    grouped = defaultdict(list)
    review = defaultdict(list)
    verification = rec.get("verification")
    identity = (verification or {}).get("company", "")
    from . import report_schedule

    async def primary():
        nonlocal identity
        for n, doc in enumerate(docs, 1):

            def step(msg, n=n):
                progress(f"Проверяю документ {n} из {len(docs)} · {msg}")

            rows = await checkpoint(
                f"document.{n}", [doc.get("sha"), policy.version, identity, n],
                lambda: read_document(folder, doc, client, policy, identity, step, primary=n == 1),
                usable=bool,
            )
            for key, row in rows:
                if uncertain_order(row["text"], row["quote"]):
                    # Store only source evidence, never the ambiguous attribution.
                    review[key].append({k: row[k] for k in ("file", "part", "place", "quote")})
                else:
                    add_sources(grouped, [(key, row)])
            if n == 1:
                brief = await report_brief(client, rec["result"], folder, grouped, policy, progress)
                brief_answers(doc, brief, grouped)
                if grouped["name"]:
                    identity = identity + " / " + grouped["name"][0]["text"]
        return brief

    async def market():
        intelligence_report = await asyncio.to_thread(intelligence.snapshot, folder, rec)
        market_inputs = [rec.get("_sector"), intelligence_report]
        if rec.get("_mapper"):
            market_inputs.append(rec["_mapper"])
        intelligence_report = await checkpoint(
            "market", market_inputs,
            lambda: discovery.enrich(rec, client, intelligence_report, progress),
            usable=lambda item: bool(item.get("topic")),
        )
        if os.getenv("MMA_DECK_AUTO") == "1" and intelligence_report.get("topic"):
            report_schedule.prepare_sources(rec, intelligence_report["topic"], docs, client)
            upgraded = await checkpoint(
                "suppliers", intelligence_report,
                lambda: discovery.limited(
                    diligence.enrich, rec, intelligence_report, client, progress, seconds=600
                ), usable=bool,
            )
            if upgraded is not None:
                intelligence_report = upgraded
            else:
                intelligence_report["study_error"] = (
                    "Углублённая сверка не завершена. Показан первичный отбор."
                )
            intelligence_report = await checkpoint(
                "publications", intelligence_report,
                lambda: independent.enrich(rec, intelligence_report, client, progress), usable=bool,
            )
        return intelligence_report

    if report_schedule.slots() > 1 or report_schedule.unified():
        brief, intelligence_report = await report_schedule.joined(primary(), market())
    else:
        brief = await primary()
        intelligence_report = await market()
    report_schedule.materials_ready()
    add_sources(grouped, public_rows(verification))
    if os.getenv("MMA_DECK_AUTO") == "1" and intelligence_report.get("topic"):
        intelligence_report = await checkpoint(
            "competitors", [brief, intelligence_report],
            lambda: rival_categories.enrich(
                dict(rec, reviewed_brief=brief), intelligence_report, client, progress, docs=docs
            ), usable=bool,
        )
    elif os.getenv("MMA_DECK_AUTO") == "1":
        from . import technical_profile

        intelligence_report = await technical_profile.enrich(
            rec, intelligence_report, client, docs, progress
        )
    add_sources(grouped, discovery.extra_answers(intelligence_report))
    previous = {f["id"]: f for s in prev.get("sections", []) for f in s["fields"]}
    sections = []
    for title, items in FORM.items():
        fields = []
        for k, q in items.items():
            old = previous.get(k, {})
            fields.append(
                dict(
                    id=k,
                    question=q,
                    answers=grouped[k],
                    review=review[k],
                    note=old.get("note", ""),
                    changed=bool(prev)
                    and (
                        grouped[k] != old.get("answers", []) or review[k] != old.get("review", [])
                    ),
                )
            )
        sections.append(dict(title=title, fields=fields, note=""))
    version = prev.get("version", 0) + 1
    result = dict(
        intelligence=intelligence_report,
        name=rec["filename"],
        date=datetime.now(timezone.utc).isoformat(),
        version=version,
        methodology=policy.version,
        brief=brief,
        revision=revision(docs, verification, policy),
        sections=sections,
        highlights=highlights(grouped, docs, verification),
        source_notes=(
            [
                "Юрлицо не подтверждено. Рынок изучен по продукту из презентации. "
                "Финансы и реквизиты компании не привязаны."
            ]
            if not verification and intelligence_report.get("collection")
            else source_notes(verification, intelligence_report)
        ),
        page_images=[s["number"] for s in rec["result"]["slides"] if s.get("has_image")],
        sales=rec["result"].get("checks", []),
        files=manifest(docs),
        appendix=appendix(rec, docs),
    )
    # Retain checked public material only for the same document and registry snapshot.
    if result["revision"] and result["revision"] == prev.get("revision"):
        for collection in ("team_sources", "supplier_sources"):
            if prev.get(collection):
                result[collection] = prev[collection]
    diligence.align_answers(result)
    from . import company_memo, recipient
    from . import verification as registry
    from .ocr import recognize

    cover = folder / "slide-1.png"
    cover_text = ""
    if verification and cover.is_file() and not recipient.signals(docs)[0]:
        cover_text = await asyncio.to_thread(recognize, cover.read_bytes())
    result["recipient"] = await discovery.limited(
        recipient.assess,
        docs,
        verification,
        registry.credentials().get("CHECKO_API_KEY"),
        cover_text,
        seconds=32,
        default=dict(state="review", text="Сверка получателя инвестиций с Чеко не завершилась."),
    )
    if verification:
        result["officers"] = await discovery.limited(
            company_memo.officers, verification, registry.credentials().get("CHECKO_API_KEY"),
            seconds=10, default={},
        )
    if os.getenv("MMA_DECK_AUTO") == "1":
        from . import claim_check, deck_rivals

        async def rivals():
            return await discovery.limited(
                deck_rivals.extract, docs, client, verification, seconds=65, default=[]
            )

        async def claims():
            return await discovery.limited(
                claim_check.analyze, rec, docs, result, client, progress, seconds=165,
                default={"error": "Проверка заявлений не завершилась. Обновите отчёт."},
            )

        if report_schedule.compact():
            result["deck_rivals"], result["claim_check"] = await report_schedule.joined(
                rivals(), claims()
            )
        else:
            result["deck_rivals"] = await rivals()
            result["claim_check"] = await claims()
    return result


def save_report(folder, report, *, knowledge=None):
    from .eis_market import compare

    compare(report, load(folder / "summary.json", {}))
    if knowledge is not None:
        from .company_knowledge import store_version

        if knowledge["head"]["version"] != report["version"]:
            raise ValueError("unbound project edition")
        store_version(folder, knowledge)
        report["knowledge_title"] = knowledge["head"].get("project","")
    else:
        report.pop("agent_review", None)
    store(folder / f"summary-v{report['version']}.json", report)
    store(folder / "summary.json", report)


async def ask(client, docs, question, history, v):
    policy = methodology()
    prior = [
        x["question"] + " " + " ".join(a["text"] for a in x["answers"][:2]) for x in history[-2:]
    ]

    def terms(q):
        return {word[:5] for word in re.findall(r"\w{3,}", q.lower())}

    def score(p):
        words = terms(p["quote"] + " " + p["place"] + " " + p.get("file", ""))
        return 5 * len(words & terms(question)) + len(words & terms(" ".join(prior)))

    # Reserve room for each attachment even when one presentation dominates the ranking.
    groups = [sorted(passages(d), key=score, reverse=True) for d in reversed(docs)]
    groups.append(sorted([s for _, s in public_rows(v)], key=score, reverse=True))
    batch = [p[0] for p in groups if p]
    others = sorted([p for group in groups for p in group[1:]], key=score, reverse=True)
    for p in others:
        if len(batch) >= 32 or sum(len(s["quote"]) for s in batch) + len(p["quote"]) > 36000:
            break
        batch.append(p)
    rows = await accepted(
        client,
        policy.prompts["chat"] + "\nИстория " + json.dumps(prior, ensure_ascii=False),
        batch,
        {"reply": question},
        policy=policy,
        identity=(v or {}).get("company", ""),
    )
    return dict(
        methodology=policy.version,
        question=question,
        answers=[r for k, r in rows if not uncertain_order(r["text"], r["quote"])],
        time=datetime.now(timezone.utc).isoformat(),
    )
