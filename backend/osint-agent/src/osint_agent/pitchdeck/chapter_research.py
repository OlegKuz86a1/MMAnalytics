"""Independent company studies. Each writer sees a separate, bounded set of primary records."""

import asyncio
import json
import os
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..editorial import for_reader
from ..research import search_routes
from . import agent_review as ar
from . import discovery as disc
from . import proof_tools, review_contracts, review_parallel
from . import underwriting as u
from .discovery import INT, STRING, fields, flatten
from .project_form import fingerprint

RULES = json.loads(
    Path(__file__).with_name("methodology").joinpath("chapter_research.json").read_text()
)
PRIMARY = json.loads(
    Path(__file__).with_name("methodology").joinpath("primary_criteria.json").read_text()
)
TOPICS = RULES["topics"]
ENTRY = fields(text=STRING, refs={"type": "array", "items": INT, "maxItems": 3})
POLICY = fingerprint([RULES, for_reader(""), ENTRY])
ORIGINS = dict(
    deck="Материалы проекта",
    registry="Реестр юрлиц",
    officer="Реестр юрлиц",
    accounts="Отчётность юрлица",
    supply="Закупка по теме",
    competitor="Предложение поставщика",
    market="Публикация о рынке",
    web="Публикация",
)
EXTERNAL = {"market", "competitor", "supply", "web"}
EN = dict(
    market="market size industry sales",
    product="performance field trials limitations",
    solution="case study comparison measured benefits",
    problem="cost of failures industry challenges",
    traction="deployment case study customer acceptance",
    business="pricing service cost procurement",
)


def terms(key, text):
    words = re.findall(r"[а-яёa-z]+", text.lower())
    return sum(any(w.startswith(t) for w in words) for t in TOPICS[key]["terms"].split())


def passage(key, topic, profile, item):
    url = disc.source_url(item.get("url") or "")
    title = flatten(item.get("title") or "")[:155]
    text = flatten(item.get("document_text") or "")
    if (
        len(text) < 400
        or not url
        or urlsplit(url).query
        or disc.BAD.search(title)
        or disc.self_match(profile, url, title)
        or disc.deep.publisher(url) in disc.deep.SKIP
        or disc.competitors.dated(item, date.today()) == "after_cutoff"
    ):
        return None
    ranked = []
    for sentence in re.split(r"(?<=[.!?])\s+", text[:16000]):
        if not 75 <= len(sentence) <= 500 or disc.BAD.search(sentence) or sentence.endswith("…"):
            continue
        if (
            not disc.useful(topic, sentence)
            or disc.deep.relevance(topic, title + " " + sentence) < 0.32
        ):
            continue
        value = terms(key, sentence) + sum(t in sentence.lower() for t in EN[key].split())
        if value:
            ranked.append((value, sentence))
    if ranked:
        quote = max(ranked)[1]
        return dict(url=url, place=title or disc.deep.host(url), quote=quote)


def focus_area(profile):
    """Select additional research questions from the category, never from the company."""
    topic = (profile.get("ru", "") + " " + profile.get("en", "")).casefold()
    industrial = re.search(
        r"\b(?:оборудован|станк|прибор|датчик|покрыти|насос|установк|измерител|комплектующ|"
        r"equipment|sensor|hardware|instrument|coating|pump)", topic
    )
    digital = re.search(
        r"\b(?:платформ|программ|приложени|онлайн|цифров|по\b|software|saas|platform|app\b)", topic
    )
    if bool(industrial) == bool(digital):
        return "general"
    return "industrial" if industrial else "digital"


async def science(topic, profile, key):
    """Return one technical passage only. A publication cannot support sales or demand."""
    from ..market.providers.openalex import OpenAlexProvider

    text = topic.en
    if not key or not re.fullmatch(r"[a-z -]{3,68}", text) or len(text.split()) > 7:
        return {}
    brand = (profile.get("brand") or "").strip().casefold()
    if disc.competitors.PRIVATE.search(text) or (brand and brand in text):
        return {}
    async with httpx.AsyncClient(trust_env=False, timeout=12) as http:
        page = await OpenAlexProvider(api_key=key, client=http).search(
            text, filters={"to_publication_date": date.today().isoformat()}, budget=5
        )
    result = dict(query=text, status=page.status.value, provider="OpenAlex")
    for work in page.items:
        url = work.get("doi") or work.get("id") or ""
        if not re.fullmatch(r"https://(?:doi\.org/10\.\d{4,9}/[^\s?#]+|openalex\.org/W\d+)", url):
            continue
        item = dict(url=url, title=work.get("title"), document_text=work.get("abstract"),
                    published_date=work.get("publication_date"))
        if item["document_text"] and (ref := passage("product", topic, profile, item)):
            result["ref"] = dict(ref, place="OpenAlex. " + ref["place"])
            break
    return result


async def read_hits(items, profile, gate):
    """Yandex snippets identify URLs only. Fetch at most two independent sources per query."""
    selected = {}
    for item in items:
        url = disc.source_url(item.get("url") or "")
        title = item.get("title") or ""
        if not url or urlsplit(url).query or disc.BAD.search(title):
            continue
        domain = disc.deep.publisher(url)
        if domain in disc.deep.SKIP or disc.self_match(profile, url, title):
            continue
        selected.setdefault(domain, (url, title))
        if len(selected) == 2:
            break

    async def read(domain, url, title):
        async with gate:
            try:
                doc = await asyncio.wait_for(disc.industry_reader.read(url, domain), 6)
            except (asyncio.TimeoutError, httpx.HTTPError, ValueError, OSError):
                return None
        final = disc.source_url(doc.get("url") or "")
        if doc.get("status") != "read" or not final or disc.deep.publisher(final) != domain:
            return None
        return dict(url=final, title=doc.get("title") or title,
                    document_text=" ".join(doc["pages"][:4])[:16000])

    docs = await asyncio.gather(*(read(k, *v) for k, v in selected.items()))
    return [doc for doc in docs if doc]


async def public_sources(profile, keys):
    """Only public product categories from discovery.focus, never a document or a person's name."""
    from . import report_schedule

    web = search_routes.web(keys)
    api_key = os.getenv("MMA_PUBLIC_OPENALEX_API_KEY") or os.getenv("MMA_DECK_OPENALEX_API_KEY")
    papers = report_schedule.unified() and api_key
    if not profile or os.getenv("MMA_DECK_AUTO") != "1" or not (web or papers):
        return {}
    topic = disc.Topic(ru=profile["ru"], en=profile["en"])
    downloads = asyncio.Semaphore(5)

    focus = focus_area(profile) if report_schedule.unified() else "general"
    extra = {
        "industrial": {"product": "сравнительные испытания технические требования",
                       "traction": "закупка поставка приёмка заказчик"},
        "digital": {"business": "стоимость привлечения клиента экономика продаж тарифы",
                    "traction": "клиенты удержание продление подписки"},
    }.get(focus, {})
    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(
        proxy=disc.v.search_proxy(), trust_env=False, timeout=14
    ) as client:

        async def search(key):
            if not web:
                return dict(attempts=[], refs=[])
            entries = {}
            attempts = []
            queries = [("ru", topic.ru + " " + TOPICS[key]["search"]),
                       ("en", topic.en + " " + EN[key])]
            if key in extra:
                queries.insert(0, ("ru", topic.ru + " " + extra[key]))
            for lang, query in queries:
                async with gate:
                    from .checkpoints import checkpoint

                    page = await checkpoint(
                        "study.search." + key + "." + lang,
                        query,
                        lambda: disc.deep.fetch(client, keys, lang, query),
                        usable=lambda x: x.get("status") == "ok",
                    )
                attempts.append(dict(query=query, status=page["status"], provider=page["provider"]))
                items = page["items"]
                if page["provider"] == "yandex_search":
                    items = await read_hits(items, profile, downloads)
                for raw in items:
                    ref = passage(key, topic, profile, raw)
                    if ref:
                        entries.setdefault(disc.deep.publisher(ref["url"]), ref)
                if len(entries) >= 2:
                    break
            return dict(attempts=attempts, refs=list(entries.values())[:3])

        tasks = [u.safe(search, k) for k in EN]
        if papers:
            tasks.append(disc.limited(science, topic, profile, api_key, seconds=15, default={}))
        results = await report_schedule.joined(*tasks)
        if len(results) > len(EN):
            paper = results.pop()
            product = results[list(EN).index("product")]
            if paper and product:
                ref = paper.pop("ref", None)
                product["attempts"].append(paper)
                if ref and not any(r["url"] == ref["url"] for r in product["refs"]):
                    product["refs"].append(ref)
        return dict(zip(EN, results, strict=True))


def extra_rows(search, rows):
    result = []
    seen = set()
    for key in TOPICS:
        for ref in search.get(key, {}).get("refs", []):
            data = dict(kind="web", status="publication", text=ref["quote"], sources=[ref])
            digest = fingerprint(data)
            if digest not in seen:
                result.append(dict(data, id=len(rows) + len(result) + 1, digest=digest))
                seen.add(digest)
    return result


def sources(key, data, rows, search):
    rule = TOPICS[key]
    base = data["underwriting"]["sections"].get(key, {})
    anchors = {(s.get("file"), s.get("part")) for s in base.get("sources", []) if s.get("part")}
    urls = {x["url"] for x in search.get(key, {}).get("refs", [])}
    candidates = {}
    for row in rows:
        kind = row["kind"]
        if kind != "deck" and kind not in rule["kinds"]:
            continue
        text = flatten(re.sub(r"[\x00-\x08\x0b-\x1f]", " ", row["text"]))
        if len(text) < 15 or ("[участник]" in text and not re.search(r"[а-я]{5}", text)):
            continue
        src = row["sources"][0]
        if kind == "web" and (disc.BAD.search(text) or not src.get("url")):
            continue
        rating = terms(key, text)
        if kind == "deck":
            rating += 7 * ((src.get("file"), src.get("part")) in anchors)
        elif kind == "accounts":
            rating = 1 + row["id"]
        elif kind == "web":
            if row["status"] == "publication" and src["url"] not in urls:
                continue
            rating += 5 * (src["url"] in urls)
        else:
            rating += 2
        if rating > 0:
            candidates.setdefault(kind, []).append((rating, row["id"], text, row))
    picked = {}
    used = set()
    for kind in ["deck", *rule["kinds"]]:
        remaining = {"deck": 7, "accounts": 3, "web": 3, "competitor": 3}.get(kind, 2)
        for _, idx, text, row in sorted(candidates.get(kind, []), reverse=True):
            if text[:100] in used:
                continue
            used.add(text[:100])
            limit = 1750 if kind == "deck" else 610
            if len(text) > limit:
                # Take a continuous excerpt. Do not join remote ends of a table.
                start = max(
                    range(0, len(text) - limit + 1, 300),
                    key=lambda p: terms(key, text[p : p + limit]),
                )
                text = text[start : start + limit]
            picked[idx] = dict(kind=kind, text=text, status=row["status"], sources=row["sources"])
            remaining -= 1
            if not remaining:
                break
    return picked


def questions(key):
    rule = TOPICS[key]
    return {f"p{i}": t for i, t in enumerate(rule["headings"])} | {
        f"c{i}": t for i, t in enumerate(rule["criteria"])
    }


def quote(row):
    return [ORIGINS[row["kind"]], row["status"], row["text"]]


def validate(item, pool):
    row = review_contracts.references(item, pool)
    if row is None:
        return None
    refs = row.refs
    text = flatten(row.text)
    if re.search(r"[\u3400-\u9fff]|[A-Za-z]{4,}(?=[\s,.])", text) and any(
        name.casefold() not in " ".join(pool[i]["text"] for i in refs).casefold()
        for name in re.findall(r"[\u3400-\u9fff]|[A-Za-z]{4,}", text)
    ):
        return None
    evidence = " ".join(pool[i]["text"] for i in refs if pool[i]["kind"] == "deck")
    if re.search(
        r"\b(?:плательщик[аи]?\b|оплатил|выручка поступает|деньги поступают|"
        r"оплачен\w+ заказ|"
        r"обеспечива\w+ регулярный доход|платящие клиент|заказчики платят)",
        text,
        re.I,
    ) and not re.search(r"\b(?:оплатил|получен\w* плат[её]ж|оплачен|плательщик)", evidence, re.I):
        return None
    if re.search(r"\bпартн[её]рство с\b", text, re.I) and not re.search(
        r"\b(?:план|предлага|ожида|намер|возможн|услов|потенциал)", text, re.I
    ):
        if not re.search(r"\b(?:заключ|подпис|действующ|соглашени)", evidence, re.I):
            return None
    if re.search(r"заключ[её]н(?:ный)? (?:договор|контракт)|прямые контракты", text, re.I) and any(
        pool[i]["status"] == "prices" for i in refs
    ):
        return None
    if re.search(
        r"\b(?:невозможн\w*|гарантиру\w*|не способн\w* исполнять"
        r"|не может исполнять|нет шансов|исключает возможность)\b",
        text,
        re.I,
    ):
        return None
    if re.search("банкрот|конкурсное производство", text, re.I) and not any(
        pool[i]["kind"] == "registry"
        and re.search("банкрот|конкурсное производство", pool[i]["text"], re.I)
        for i in refs
    ):
        return None
    if re.search(r"дороже|дешевле|ниже по цене|выше по цене", text, re.I) and not all(
        re.search(r"\d\s*(?:[₽$€]|тыс|млн|руб|usd|евро)", pool[i]["text"], re.I) for i in refs
    ):
        return None
    if re.search(
        r"генерирует выручку|приносит доход|получает выручку|уже зарабатывает", text, re.I
    ) and not re.search(
        r"(?:выручк\w* от|доход\w* от|оплачен\w+ заказ|поступлени\w* от)", evidence, re.I
    ):
        return None
    if disc.BAD.search(text) or re.search(
        r"\[(?:\d|участник)|(?:слайд|источник)\s*№?\s*\d", text, re.I
    ):
        return None
    quotes = [{"quote": pool[i]["text"]} for i in refs]
    if not u.grounded([text], quotes) or not u.validates_names(
        text, " ".join(r["quote"] for r in quotes)
    ):
        return None
    return dict(text=text, refs=refs)


async def study(client, key, data, pool, only=None, defer=False):
    if not pool:
        return {}
    task = TOPICS[key]["task"]
    labels = questions(key)
    if only:
        labels = {c: labels[c] for c in only}
    core = {k: v["fact"] for k, v in data["underwriting"]["sections"].items() if v.get("fact")}
    primary = (
        only
        and all(code.startswith("c") for code in only)
        and all(r["kind"] == "deck" for r in pool.values())
    )
    instruction = PRIMARY["writer"] if primary else RULES["retry"] if only else RULES["writer"]
    prompt = (
        for_reader(instruction)
        + "\n"
        + u.pack(
            dict(
                task=task,
                questions=labels,
                avoid_repeating=core.get(key, ""),
                sources={i: quote(r) for i, r in pool.items()},
            )
        )
    )
    from . import report_schedule

    schema = fields(**dict.fromkeys(labels, ENTRY))
    if report_schedule.stable():
        prompt += (
            "\nЕсли источников недостаточно, верните null вместо пустого объекта. "
            "Для критериев c дайте один факт, до 120 знаков. "
            "Не сокращайте имена, суммы, периоды и единицы. В p сохраните обоснование."
        )
        schema = fields(**dict.fromkeys(labels, {"anyOf": [ENTRY, {"type": "null"}]}))
    draft = await u.safe(u.query, client, prompt, schema, 1100 if only else 1650)
    if not isinstance(draft, dict):
        return {}
    if report_schedule.stable():
        draft = {k: v for k, v in draft.items() if isinstance(v, dict)}
    submitted = {}
    for code, label in labels.items():
        line = validate(draft.get(code), pool)
        if line and report_schedule.products():
            from .section_review import supported

            if not supported(line["text"], [pool[i]["text"] for i in line["refs"]]):
                continue
        if line:
            submitted[code] = dict(
                question=label, text=line["text"], sources=[quote(pool[i]) for i in line["refs"]]
            )
    if defer:
        return dict(ids=list(pool), draft=draft, submitted=submitted)
    accepted = {}
    if submitted:
        prompt = RULES["critic"] + "\n" + u.pack(dict(task=task, claims=submitted, context=core))
        accepted = await u.safe(
            u.query, client, prompt, fields(**dict.fromkeys(submitted, {"type": "boolean"})), 390
        )
    return dict(
        ids=list(pool), draft=draft, accepted=accepted if isinstance(accepted, dict) else {}
    )


def binding(data):
    return fingerprint(
        [
            ar.cross_binding(data),
            data.get("agent_review"),
            json.loads(json.dumps(data.get("market_lens"))),
            data.get("company_check", {}).get("company"),
            data.get("supplier_sources"),
            data.get("team_sources"),
            data.get("recipient"),
        ]
    )


async def run(client, docs, check, report, progress, record=None):
    data = ar.scope(report, check)
    if (
        not isinstance(client, u.LocalTextClient)
        or client.model != "qwen4"
        or not ar.investment_case.valid(data)
    ):
        return
    # Recheck the underlying source packet. Never use a previous memo as an input.
    if record and record.get("_evidence_only"):
        await recheck(client, docs, check, report, progress, record)
        return
    rows = proof_tools.collect(docs, check, report)
    studies = dict(
        binding=binding(data), policy=POLICY, search={}, digest=fingerprint(rows), chapters={}
    )
    pending = None
    if record and os.getenv("MMA_DECK_AUTO") == "1":
        progress("Ищу отраслевые источники для разделов отчёта")
        profile = await disc.limited(disc.focus, record, client, seconds=50)
        from . import report_schedule

        pending = asyncio.create_task(report_schedule.chapter_sources(profile))
    peers = None
    try:
        if pending and report_schedule.focused() and report_schedule.slots() > 1:
            # Peer evidence belongs in the comparison. It is not input to the nine studies.
            async def compare_offers():
                standalone = {}
                await peer_search(client, record, rows, report, progress, standalone)
                report_schedule.prepare_depth(record, report, standalone, progress)
                return standalone

            peers = asyncio.create_task(compare_offers())
        elif record:
            await peer_search(client, record, rows, report, progress, studies)
        if pending and peers is None:
            report_schedule.prepare_depth(record, report, studies, progress)
        search = studies["search"] = await pending if pending else {}
        all_rows = rows + extra_rows(search, rows)
        prior = (record or {}).get("_prior_study")
        if prior:
            await develop(
                client,
                data,
                all_rows,
                studies,
                progress,
                reusable_chapters(prior, data, rows, all_rows, search),
            )
        else:
            await develop(client, data, all_rows, studies, progress)
        if peers is not None:
            studies.update(await peers)
    finally:
        if peers is not None:
            peers.cancel()
            await asyncio.gather(peers, return_exceptions=True)
        if pending:
            pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
        seal(data, studies, rows)
        report["chapter_research"] = studies


async def peer_search(client, record, rows, report, progress, studies):
    from . import peer_review

    if os.getenv("MMA_DECK_AUTO") == "1":
        studies["peers"] = await disc.limited(
            peer_review.investigate, client, record, rows, report, progress, seconds=425, default={}
        )


async def recheck(client, docs, check, report, progress, record):
    """Reuse a sealed set of primary documents and dated publications, then repeat validation."""
    from copy import deepcopy

    previous = record["_prior_study"]
    data = ar.scope(report, check)
    prior = current(previous)
    rows = proof_tools.collect(docs, check, report)
    if (
        not prior
        or prior.get("policy") != POLICY
        or prior.get("digest") != fingerprint(rows)
        or previous.get("revision") != data.get("revision")
        or previous.get("underwriting") != data.get("underwriting")
        or not prior.get("cross")
        or set(prior["chapters"]) != set(TOPICS)
    ):
        raise ValueError("Source collection changed")
    studies = dict(
        binding=binding(data),
        policy=POLICY,
        search=deepcopy(prior["search"]),
        digest=fingerprint(rows),
        chapters=deepcopy(prior["chapters"]),
        reused=list(TOPICS),
        source_version=previous["version"],
    )
    all_rows = rows + extra_rows(studies["search"], rows)
    for k in TOPICS:
        if sources(k, data, all_rows, studies["search"]) != sources(
            k, previous, all_rows, prior["search"]
        ):
            raise ValueError("Source selection changed")
    await peer_search(client, record, rows, report, progress, studies)
    await finish(client, data, all_rows, studies, progress)
    seal(data, studies, rows)
    report["chapter_research"] = studies


def reusable_chapters(previous, data, rows, all_rows, search):
    """Reuse an audited first pass only when the exact prompts and ordered evidence match."""
    prior = current(previous)
    if (
        not prior
        or prior.get("policy") != POLICY
        or prior.get("digest") != fingerprint(rows)
        or previous.get("revision") != data.get("revision")
        or previous.get("underwriting") != data.get("underwriting")
    ):
        return {}
    old_search = prior.get("search", {})
    old_rows = rows + extra_rows(old_search, rows)
    keep = {}
    for key in TOPICS:
        old = prior["chapters"].get(key, {})
        pool = sources(key, data, all_rows, search)
        if list(pool) != old.get("ids") or pool != sources(key, previous, old_rows, old_search):
            continue
        frozen = {k: v for k, v in old.items() if k in {"ids", "draft", "accepted", "retry"}}
        if approved(key, pool, frozen):
            keep[key] = frozen
    return keep


async def develop(client, data, all_rows, studies, progress, reusable=None):
    from .checkpoints import checkpoint

    search = studies["search"]

    async def chapter(k):
        progress("Проверяю выводы раздела «" + u.cm.CHAPTERS[k][0] + "»")
        pool = sources(k, data, all_rows, search)

        async def investigate(k=k, pool=pool):
            if reusable and k in reusable:
                return reusable[k]
            chapter = await u.safe(study, client, k, data, pool)
            await recover(client, k, data, pool, chapter)
            return chapter

        return await checkpoint(
            "study." + k, [POLICY, pool, studies["binding"]], investigate, usable=bool
        )

    from . import report_schedule, research_context

    if report_schedule.products() and not reusable:
        from . import section_review

        studies["chapters"].update(
            await section_review.research(client, data, all_rows, studies, progress)
        )
    else:
        results = await review_parallel.ordered(TOPICS, chapter)
        studies["chapters"].update(zip(TOPICS, results, strict=True))
        if reusable:
            studies["reused"] = sorted(reusable)

    async def review_stage(name, fn, field):
        snapshot = studies
        if report_schedule.slots() > 1:
            from copy import deepcopy

            snapshot = deepcopy(studies)
            for chapter in snapshot["chapters"].values():
                for previous in ("conclusion", "context", "contrast"):
                    if not (field == "context" and previous == "contrast"):
                        chapter.pop(previous, None)

        async def run_stage():
            await u.safe(fn, client, snapshot, data, all_rows)
            return {k: item[field] for k, item in snapshot["chapters"].items() if field in item}

        revisions = await checkpoint("review." + name, [POLICY, snapshot], run_stage, usable=bool)
        for code, revision in revisions.items():
            studies["chapters"][code][field] = revision

    progress("Сопоставляю проект с независимыми источниками")

    async def comparisons():
        await review_stage("compare", research_context.compare, "contrast")
        await review_stage("context", research_context.context, "context")

    async def conclusions():
        progress("Проверяю условия инвестиционного решения")
        await review_stage("conclusions", research_context.conclusions, "conclusion")

    if report_schedule.slots() > 1:
        await report_schedule.joined(comparisons(), conclusions())
    else:
        await comparisons()
        await conclusions()
    if os.getenv("MMA_PRIMARY_CRITERIA_RECHECK") == "1":
        await recover_documents(client, data, all_rows, studies, progress)
    await finish(client, data, all_rows, studies, progress)


async def finish(client, data, all_rows, studies, progress):
    from . import criterion_review
    from .checkpoints import checkpoint

    if isinstance(client, u.LocalTextClient) and client.model == "qwen4":
        await criterion_review.run(client, data, studies, all_rows, progress)
        if studies.get("verification"):
            progress("Проверяем, что меняют найденные факты для фонда")
            await criterion_review.insights(client, studies, all_rows, data)
    progress("Сверяю выводы между разделами")

    async def check_consistency():
        await reconcile(client, data, studies, all_rows)
        return studies.get("cross")

    cross = await checkpoint("review.cross", [POLICY, studies], check_consistency, usable=bool)
    if cross:
        studies["cross"] = cross


async def recover_documents(client, data, rows, studies, progress):
    """Retry sparse chapters with primary documents alone. Never borrow an older conclusion."""
    from .checkpoints import checkpoint

    pending = []
    for key, chapter in studies["chapters"].items():
        pool = sources(key, data, rows, studies["search"])
        deck = {i: r for i, r in pool.items() if r["kind"] == "deck"}
        if not deck or len(deck) == len(pool):
            continue
        kept = approved(key, pool, chapter)
        criteria = [code for code in questions(key) if code.startswith("c")]
        missing = [code for code in criteria if code not in kept]
        count = len(criteria) - len(missing)
        if count <= 1 and len(missing) >= 3:
            pending.append((count, key, deck, missing))
    for _, key, deck, missing in sorted(pending)[:2]:
        progress("Ищем основания в документах проекта · " + u.cm.CHAPTERS[key][0])
        extra = await checkpoint(
            "review.documents." + key,
            [POLICY, PRIMARY, studies["binding"], deck, missing],
            lambda: u.safe(study, client, key, data, deck, missing),
            usable=bool,
        )
        if extra:
            extra["method"] = fingerprint(PRIMARY)
            studies["chapters"][key]["documents"] = extra


def approved(key, pool, result):
    labels = questions(key)
    items = {}
    labels["comparison"] = "Сверка с внешним источником"
    labels["position"] = "Что это меняет для фонда"
    for turn in (
        result,
        result.get("retry") or {},
        result.get("contrast") or {},
        result.get("context") or {},
        result.get("conclusion") or {},
    ):
        if turn.get("ids") != list(pool):
            continue
        for code, ok in turn.get("accepted", {}).items():
            if ok is not True or code not in labels or code in items:
                continue
            row = validate(turn.get("draft", {}).get(code), pool)
            if not row:
                continue
            kinds = {pool[i]["kind"] for i in row["refs"]}
            if code == "comparison" and (
                "deck" not in kinds or len(kinds) != 2 or len(row["refs"]) != 2
            ):
                continue
            if kinds <= EXTERNAL and (
                code.startswith("p") or key not in {"market", "solution", "problem"}
            ):
                # A peer's field trial does not qualify as a start-up's validation.
                continue
            if key == "deal" and "deck" not in kinds and code != "c0":
                continue
            refs = []
            for idx in row["refs"]:
                for s in pool[idx]["sources"]:
                    if s not in refs:
                        refs.append(s)
            status = (
                "По материалам проекта"
                if kinds == {"deck"}
                else "По отрасли"
                if kinds <= EXTERNAL
                else "Сопоставление"
                if "deck" in kinds
                else "По юрлицу"
            )
            items[code] = dict(row, title=labels[code], status=status, sources=refs)
    extra = result.get("documents") or {}
    if extra:
        deck = {i: r for i, r in pool.items() if r["kind"] == "deck"}
        # Evaluate against the original subset, not a renumbered combined pool.
        isolated = {k: extra[k] for k in ("ids", "accepted", "draft") if k in extra}
        for code, item in approved(key, deck, isolated).items():
            if code.startswith("c") and code[1:].isdigit():
                items.setdefault(code, item)
    return items


async def recover(client, key, data, pool, task):
    if not pool:
        return
    keep = approved(key, pool, task)
    missing = [i for i in ("p0", "p1", "p2") if i not in keep]
    if "p0" in keep and "p1" in keep and len(keep) >= 5:
        return
    todo = missing + [c for c in questions(key) if c.startswith("c") and c not in keep][:3]
    from . import report_schedule

    if report_schedule.focused() and keep:
        # Retry disputed claims and missing conclusions. Empty criteria get a separate
        # primary-source lookup below; asking again on the identical pool adds no evidence.
        todo = [c for c in todo if c.startswith("p") or c in task.get("draft", {})]
    if todo:
        task["retry"] = await u.safe(study, client, key, data, pool, todo)


def extract(data, studies, rows):
    items = {}
    for key, task in studies["chapters"].items():
        pool = sources(key, data, rows, studies["search"])
        for code, entry in approved(key, pool, task).items():
            items[key + "." + code] = entry
    audit = studies.get("verification")
    if audit:
        from . import criterion_review

        criterion_review.apply(items, rows, audit)
        criterion_review.expose(items, rows, audit)
    if data.get("field_review"):
        if (data.get("recipient") or {}).get("state") != "named":
            items.pop("deal.c0", None)
        equity = items.get("deal.c3")
        if equity:
            from .criterion_review import answers_question

            if not answers_question("deal.c3", equity["text"]):
                items.pop("deal.c3")
    return items


async def reconcile(client, data, studies, rows):
    items = extract(data, studies, rows)
    if not items:
        return
    indices = list(items)
    context = {k: x["fact"] for k, x in data["underwriting"]["sections"].items()}
    review = {n: [key, items[key]["text"]] for n, key in enumerate(indices, 1)}
    schema = {"type": "array", "items": INT, "maxItems": 20}
    result = await u.safe(
        u.query,
        client,
        RULES["reconcile"] + "\n" + u.pack(dict(original=context, findings=review)),
        fields(conflicts=schema, duplicates=schema),
        320,
    )
    checked = review_contracts.positions(review_contracts.Comparison, result, len(indices))
    if checked is not None:
        studies["cross"] = {k: [indices[i - 1] for i in ids] for k, ids in checked.items()}


def seal(data, studies, rows):
    if studies["digest"] != fingerprint(rows) or studies["binding"] != binding(data):
        raise ValueError("unbound source collection")
    all_rows = rows + extra_rows(studies["search"], rows)
    lines = extract(data, studies, all_rows)
    for code in studies.get("cross", {}).get("conflicts", []):
        lines.pop(code, None)
    # A model can confuse an implication with a repetition of the underlying fact.
    # Retain it unless the same wording survives elsewhere in the report.
    for code in studies.get("cross", {}).get("duplicates", []):
        if code not in lines:
            continue
        # A checked row still needs its citation even when the narrative says the same thing.
        if studies.get("verification") and re.fullmatch(r"\w+\.c\d+", code):
            continue

        def tokens(text):
            return set(re.findall(r"\w{4,}", text.casefold()))

        words = tokens(lines[code]["text"])
        others = [x["text"] for k, x in lines.items() if k != code]
        others.extend(x["fact"] for x in data["underwriting"]["sections"].values())
        if words and any(len(words & tokens(t)) / len(words) >= 0.78 for t in others):
            lines.pop(code)
    studies["approved"] = lines
    studies["seal"] = fingerprint({k: v for k, v in studies.items() if k != "seal"})


def current(data):
    studies = data.get("chapter_research") or {}
    if (
        studies
        and ar.investment_case.valid(data)
        and studies.get("binding") == binding(data)
        and studies.get("seal") == fingerprint({k: v for k, v in studies.items() if k != "seal"})
    ):
        return studies
    return {}


def grade(key, entries, chapter):
    """Reward an observable intermediate milestone. Unknowns and adverse signals stay intact."""
    gate = TOPICS[key].get("intermediate")
    if chapter["score"] != 5 or not gate:
        return []
    evidence = []
    for code in gate["criteria"]:
        x = entries.get(code)
        if not x or x["status"] != "По материалам проекта":
            return []
        if re.search(
            r"\b(?:не\s+(?:определ|указ|раскры|извест|привед|ясн|подтвержд|описан)|нет\b|отсутств|планиру|намеч|ожида|предполага|требу)",
            x["text"],
            re.I,
        ):
            return []
        evidence.append(x)
    text = evidence[-1]["text"]
    if key in {"market", "product", "problem", "business"} and not re.search(r"\d", text):
        return []
    if key == "business" and not re.search(r"руб|₽|€|\$|евро|долл", text, re.I):
        return []
    if key == "traction" and not re.search(
        r"реализова|внедр[еиё]|выполн|провед|испытал", text, re.I
    ):
        return []
    chapter.update(score=6, why=gate["why"])
    return [s for x in evidence for s in x["sources"]]


def accounts_line(data):
    check = data.get("company_check") or {}
    years = {
        str(y.get("year")): y
        for y in check.get("years") or []
        if str(y.get("year")).isdigit()
        and y.get("revenue") is not None
        and disc.source_url(y.get("url") or "")
    }
    if not years or not check.get("company"):
        return
    year = max(years, key=int)
    current = years[year]
    prev = years.get(str(int(year) - 1))
    refs = [dict(place=year, url=current["url"])]
    sales = current["revenue"]
    text = f"Выручка {check['company']} за {year} год составила {u.cm.amount(sales)}."
    if prev and prev["revenue"] > 0:
        pct = round(100 * (sales / prev["revenue"] - 1), 1)
        refs.append(dict(place=str(prev["year"]), url=prev["url"]))
        diff = "снизилась" if pct < 0 else "выросла"
        text += (
            f" За год выручка {diff} на {abs(pct):.1f} %.".replace(".", ",", 1)
            if pct
            else " За год выручка не изменилась."
        )
    if (
        sales > 0
        and current.get("net_profit") is not None
        and not (data.get("chapter_research") or {}).get("verification")
    ):
        margin = f"{100 * current['net_profit'] / sales:.1f}".replace(".", ",")
        text += f" Отношение чистой прибыли к выручке составило {margin} %."
    text += " Для оценки продукта нужна разбивка доходов и затрат по направлениям."
    return dict(title="Динамика по юрлицу", text=text, sources=refs)


def calculated_checks(data):
    """Reuse the table reader's arithmetic. Never parse new values from generated prose."""
    checks = {}
    for m in data["underwriting"].get("metrics", []):
        if not m.get("sources"):
            continue
        label = m["label"]
        if m.get("calculation") == "volume":
            key = "market.c1"
        elif label.startswith("Прогноз выручки на "):
            key = "finance.c2"
        else:
            key = {
                "Цель команды": "market.c3",
                "Оценка сегмента": "market.c2",
                "Цена по таблице команды": "business.c1",
                "Два крупнейших направления": "finance.c1",
            }.get(label)
        if key:
            checks[key] = dict(
                status="Расчёт по источникам",
                sources=m["sources"],
                text=f"{label}. {m['value']} ({m['reference']}). {m['context']}",
            )
    if result := accounts_line(data):
        checks["finance.c0"] = dict(
            status="По юрлицу", sources=result["sources"], text=result["text"]
        )
    return checks


def profit_check(data):
    check = data.get("company_check") or {}
    years = [
        r
        for r in check.get("years", [])
        if str(r.get("year", "")).isdigit()
        and r.get("net_profit") is not None
        and disc.source_url(r.get("url") or "")
    ]
    if not years or not check.get("company"):
        return
    row = max(years, key=lambda r: int(r["year"]))
    year = str(row["year"])
    profit = row["net_profit"]
    value = "Чистая прибыль" if profit >= 0 else "Чистый убыток"
    text = (
        f"{value} за {year} год по всем направлениям компании составил"
        + ("а " if profit >= 0 else " ")
        + u.cm.amount(abs(profit))
        + "."
    )
    if (row.get("revenue") or 0) > 0:
        pct = f"{profit / row['revenue'] * 100:.1f}".replace(".", ",")
        text += f" Рентабельность по чистой прибыли {pct} %."
    return dict(status="По юрлицу", text=text, sources=[dict(place=year, url=row["url"])])


def attach(data, memo):
    studies = current(data)
    if not studies.get("approved"):
        return memo
    calculations = calculated_checks(data)
    if studies.get("verification") and (profit := profit_check(data)):
        calculations["finance.c4"] = profit
    total = 0
    factors = {x["id"]: x for x in memo["factors"]}
    for chapter in memo["chapters"]:
        key = chapter["id"]
        rule = TOPICS[key]
        entries = {
            code: studies["approved"][key + "." + code]
            for code in [*questions(key), "comparison", "position", "insight", "survey"]
            if key + "." + code in studies["approved"]
        }
        if key == "market" and studies.get("verification"):
            from .peer_review import comparison

            chapter["alternatives"] = comparison(data, studies.get("peers") or {})
        if (
            not entries
            and not studies.get("verification")
            and not any(k.startswith(key + ".") for k in calculations)
        ):
            continue
        total += 1
        chapter["research_method"] = rule["method"]
        extra = grade(key, entries, chapter)
        if extra and key in factors:
            factor = factors[key]
            factor.update(score=chapter["score"], why=chapter["why"], sources=extra)
        # Keep richer specialist assessments intact (roster and head-to-head comparisons).
        specialist = key == "team" and bool(chapter["checks"])
        if not specialist:
            for n, label in enumerate(rule["criteria"]):
                ref = calculations.get(f"{key}.c{n}") or entries.get(f"c{n}")
                chapter["checks"].append(
                    dict(
                        label=label,
                        status=ref["status"] if ref else "Недостаточно данных",
                        text=ref["text"] if ref else rule["evidence_needed"][n],
                        missing=not ref,
                        sources=ref["sources"] if ref else [],
                    )
                )
        if key == "finance" and "finance.c0" in calculations and "position" in entries:
            if re.search(
                r"нет (?:сведений|данных)|не (?:раскрыт|приведен|указан)|отсутств|в выдержках",
                entries["position"]["text"],
                re.I,
            ):
                entries.pop("position")
        if "insight" in entries:
            entries["position"] = entries.pop("insight")
        blocks = [
            entries[k]
            for k in (
                "p0",
                "p1",
                "survey",
                "comparison",
                "position" if "position" in entries else "p2",
            )
            if k in entries
        ]
        if key == "finance" and (line := calculations.get("finance.c0")):
            chapter["lines"].insert(0, dict(line, title="Динамика по юрлицу"))
            chapter["checks"][0]["text"] = "Динамика выручки приведена в начале раздела."
        for block in blocks:
            if not any(x["text"] == block["text"] for x in chapter["lines"]):
                chapter["lines"].append(dict(block, basis="research"))
        if "position" in entries or ("p1" in entries and "p2" in entries):
            # One conclusion per chapter. Preserve explicit adverse findings.
            section = data["underwriting"]["sections"].get(key, {})
            if section.get("signal") != "concern":
                chapter["verdict"] = ""
    if not total:
        return memo
    memo["review"] += f" Разделов с дополнительной проверкой — {total} из {len(TOPICS)}."
    if not studies.get("cross"):
        memo["review"] += " Сверку выводов между разделами завершить не удалось."
    memo["method"] = memo["method"].replace(
        "исходное обоснование даёт 5,",
        "исходное обоснование даёт 5, промежуточный результат по критериям раздела даёт 6,",
    )
    if memo["business"] is not None:
        operating = [factors[k] for k in ("team", "market", "product", "traction")]
        memo["business"] = round(
            sum(f["score"] * f["weight"] for f in operating) / sum(f["weight"] for f in operating),
            2,
        )
    if memo["total"] is not None:
        memo["total"] = u.cm.grading(memo["factors"])[1]
    return memo
