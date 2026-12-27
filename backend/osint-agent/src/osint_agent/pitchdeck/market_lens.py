"""Company-only market analysis. Keep the deck comparison distinct from a supplier check."""

from __future__ import annotations

import asyncio
import json
import re
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit

from ..editorial import for_reader
from . import rival_tables as rt
from . import team_profiles as team
from . import underwriting as u
from .discovery import INT, STRING, fields, flatten, limited, source_url
from .intro import name_key
from .project_form import fingerprint

RULES = json.loads(Path(__file__).with_name("methodology").joinpath("market_lens.json").read_text())
TOPICS = RULES["topics"]
PROSE = fields(text=STRING, refs={"type": "array", "items": INT, "maxItems": 3})
VERDICT = fields(valid={"type": "boolean"}, reason=STRING)
VERSION = fingerprint([RULES, team.RULES, for_reader(""), PROSE, VERDICT])
MISSING = {
    "ai": "Недостаточно информации. Нужны функции продукта и условия доступа к данным клиента.",
    "exit": "Недостаточно информации. Уточните, какие права и активы получит покупатель доли.",
}


def binding(report):
    return fingerprint(
        [
            report.get("revision"),
            report.get("files"),
            report.get("deck_rivals"),
            source_items(report),
            report.get("team_sources"),
            report.get("officers"),
        ]
    )


def source_items(report):
    return (report.get("supplier_sources") or []) + (
        (report.get("intelligence") or {}).get("review_sources") or []
    )


def original_sources(report):
    for item in source_items(report):
        if item.get("mode") not in {"page", "index", "archive"} or item.get("kind") != "offer":
            continue
        url = source_url(item.get("url") or "")
        if url and item.get("quotes"):
            yield dict(
                url=url,
                place=item.get("title", "")[:115],
                quote=flatten(" ".join(item["quotes"]))[:620],
            )


def supplier_links(table, refs):
    # Link only to a document with an explicit organisation or product match.
    links = []
    for i, header in enumerate(table["names"]):
        own = i == table["own"]
        company = rt.brand(header)
        aliases = []
        if re.search(
            "модель|прибор|продукт|решение|product|model", table["features"][0]["label"], re.I
        ):
            aliases = name_key(table["features"][0]["values"][i]).split()
        hit = {}
        for ref in refs:
            text = " " + name_key(ref["place"] + " " + ref["quote"]) + " "
            host = (urlsplit(ref["url"]).hostname or "").removeprefix("www.").split(".")[0]
            firm = company.replace(" ", "")
            product = any(len(a) >= 6 and " " + a + " " in text for a in aliases)
            name = len(company) >= 5 and f" {company} " in text
            near = len(firm) > 6 and SequenceMatcher(None, host, firm).ratio() >= 0.92
            if own or not (name or (near and product)):
                continue
            if not name and product:
                # Correct a typo only when the full publisher name occurs on the supplier site.
                labels = [s.strip() for s in re.split(r"[|—]", ref["place"])]
                canonical = next((x for x in labels if name_key(x).replace(" ", "") == host), None)
                if canonical:
                    hit["publisher"] = canonical
            hit["sources"] = [ref]
            break
        links.append(hit)
    return links


def table_text(table):
    rows = []
    for i, name in enumerate(table["names"]):
        tag = "Проект" if i == table["own"] else "Участник сравнения"
        values = [x["label"] + " = " + x["values"][i] for x in table["features"] if x["values"][i]]
        rows.append(f"{tag} · {name}. " + " | ".join(values))
    return "\n".join(rows)


def material(docs, report, tables):
    pool = {}

    def add(kind, source):
        pool[len(pool) + 1] = dict(kind=kind, source=source)

    if tables:
        t = tables[0]
        body = table_text(t)
        if len(body) <= 4900:
            add("table", dict(t["sources"][0], quote=body))
    stop = {(t["sources"][0]["file"], t["sources"][0]["part"]) for t in tables}
    chapters = (report.get("underwriting") or {}).get("sections", {})
    preferred = {
        (x.get("file"), x.get("part"))
        for k in ("product", "problem", "solution", "traction", "business", "deal")
        for x in chapters.get(k, {}).get("sources", [])
        if x.get("file")
    }
    candidates = []
    for d in docs:
        for page in d["pages"]:
            pair = d["name"], page["number"]
            text = flatten(page.get("text") or "")
            if pair in stop or len(text) < 40:
                continue
            score = (
                8 * (pair in preferred)
                + 2 * (pair[1] <= 4)
                + min(
                    5,
                    len(
                        set(
                            re.findall(
                                "технолог|продук|постав|заказчик|внедрен|решени|договор|производ|владен|выход|продаж|обработ|данн|систем|датчик|платформ|лиценз",
                                text.lower(),
                            )
                        )
                    ),
                )
            )
            candidates.append(
                (score, dict(file=pair[0], part=pair[1], place=f"Стр. {pair[1]}", quote=text[:640]))
            )
    for _, ref in sorted(candidates, key=lambda x: -x[0])[:12]:
        add("deck", ref)
    for ref in list(original_sources(report))[:8]:
        add("public", ref)
    return pool


def checked(row, pool, topic):
    if not isinstance(row, dict):
        return
    ids = row.get("refs")
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 3
        or any(type(i) is not int or i not in pool for i in ids)
        or len(set(ids)) != len(ids)
    ):
        return
    kinds = {pool[i]["kind"] for i in ids}
    if not kinds.intersection({"deck", "table"}):
        return
    if (
        topic == "players"
        and any(v["kind"] == "table" for v in pool.values())
        and "table" not in kinds
    ):
        return
    text = row.get("text")
    if (
        not isinstance(text, str)
        or not 48 <= len(text) <= 680
        or re.search(r"https?://|www\.|[\[\]<>@\u4e00-\u9fff]", text, re.I)
    ):
        return
    if topic == "timing" and re.search(
        "покупк[аи].{0,70}запускается|запускает покупку", text, re.I
    ):
        return
    if topic == "ai" and re.search(
        "накопленн|данные для обучения|запатентован|эксклюзивн", text, re.I
    ):
        return
    if topic == "ai" and re.search(r"\d", text):
        return
    refs = [pool[n]["source"] for n in ids]
    if (
        topic == "exit"
        and "public" not in kinds
        and re.search(r"приобрел|приобрёл|купил|поглотил|сделк\w* состоялась", text, re.I)
    ):
        return
    if topic == "exit" and any(
        n not in " ".join(pool[i]["source"]["quote"] for i in ids if pool[i]["kind"] == "public")
        or not re.fullmatch(r"(?:19|20)\d\d", n)
        for n in re.findall(r"\d+", text)
    ):
        return
    clauses = re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])", text) if len(text) > 490 else [text]
    if not u.grounded(
        [u.normalized(x) for x in clauses], [dict(quote=u.normalized(x["quote"])) for x in refs]
    ):
        return
    if topic in ("exit", "ai") and not re.search(
        r"\b(мож(?:ет|но|ут)|если|могли|возмож\w*|сценар\w*|риск\w*|при условии)\b", text, re.I
    ):
        return
    return dict(text=text.strip(), sources=refs, title=TOPICS[topic][0], topic=topic)


async def review(client, pool, result):
    # Separate facts about acquisitions from substitution scenarios.
    accepted = {}
    history = []
    from . import report_schedule, review_parallel

    async def evaluate(group):
        choices = {
            k: v
            for k, v in pool.items()
            if v["kind"] == "deck"
            and not re.search(
                "преимущества сотрудничества|ожидания от партнерства",
                v["source"]["quote"][:120],
                re.I,
            )
            or (
                v["kind"] == "public"
                and (
                    "exit" in group
                    or "ai" in group
                    and not re.search(
                        "acqui|приобрел|приобрёл|покупк|купил", v["source"]["quote"], re.I
                    )
                )
            )
        }
        return await review_topics(client, choices, group)

    groups = (("ai",), ("exit",), ("timing",))
    if report_schedule.overlap_sources() and report_schedule.slots() > 1:
        for rows, rounds in await review_parallel.ordered(groups, evaluate):
            accepted.update(rows)
            history.extend(rounds)
        result.update(items=accepted, history=history)
    else:
        for group in groups:
            rows, rounds = await evaluate(group)
            accepted.update(rows)
            history.extend(rounds)
            result.update(items=accepted, history=history)
    return accepted, history


async def review_topics(client, pool, group):
    evidence = {k: f"{v['kind']} · {v['source']['quote']}" for k, v in pool.items()}
    todo = {
        k: v[1]
        for k, v in TOPICS.items()
        if k in group and (k != "players" or any(x["kind"] == "table" for x in pool.values()))
    }
    accepted = {}
    history = []
    for attempt in range(2):
        if not todo:
            break
        prompt = for_reader(RULES["write"] + (" " + RULES["retry"] if attempt else ""))
        draft = await u.safe(
            u.query,
            client,
            prompt + "\n" + u.pack(dict(questions=todo, evidence=evidence)),
            fields(**dict.fromkeys(todo, PROSE)),
            550 * len(todo),
        )
        valid = {}
        for key in todo:
            if x := checked((draft or {}).get(key), pool, key):
                valid[key] = x
        checks = {
            k: dict(
                question=TOPICS[k][1], text=v["text"], sources=[r["quote"] for r in v["sources"]]
            )
            for k, v in valid.items()
        }
        verdicts = (
            await u.safe(
                u.query,
                client,
                RULES["check"] + "\n" + u.pack(checks),
                fields(**dict.fromkeys(checks, VERDICT)),
                950,
            )
            if checks
            else {}
        )
        history.append(dict(drafts=draft, checks=verdicts))
        for key, entry in valid.items():
            reply = (verdicts or {}).get(key) or {}
            if reply.get("valid") is True and isinstance(reply.get("reason"), str):
                accepted[key] = entry
        todo = {
            k: dict(
                question=TOPICS[k][1],
                issue=((verdicts or {}).get(k) or {}).get(
                    "reason", "Нужна ссылка на слайд проекта. Используй «может» в условных выводах."
                ),
            )
            for k in todo
            if k not in accepted
        }
    return accepted, history


async def prepare(client, docs, check, report, paths):
    tables = []
    for doc, path in zip(docs, paths, strict=True):
        if len(tables) >= 3:
            break
        tables.extend(await asyncio.to_thread(rt.extract, doc, path, report, check))
    public = list(original_sources(report))
    for t in tables:
        t["vendors"] = supplier_links(t, public)
    result = dict(binding=binding(report), policy=VERSION, tables=tables[:3], items={})
    report["market_lens"] = result
    if isinstance(client, u.LocalTextClient) and client.model == "qwen4":
        pool = material(docs, report, tables)
        if pool:
            result["evidence"] = pool
            from . import report_schedule

            async def people():
                await limited(team.prepare, client, docs, report, paths, pool, seconds=115)
                await limited(team.execution, client, report, seconds=75)
                await limited(team.recover, client, report, seconds=65)

            if report_schedule.overlap_sources() and report_schedule.slots() > 1:
                await report_schedule.joined(people(), review(client, pool, result))
            else:
                await people()
                await review(client, pool, result)
    else:
        await limited(team.prepare, client, docs, report, paths, {}, seconds=32)


def attach(report, memo):
    lens = report.get("market_lens") or {}
    if (
        not lens
        or lens.get("binding") != binding(report)
        or any(x.get("note") for s in report.get("sections", []) for x in s.get("fields", []))
    ):
        return memo
    chapter = next(c for c in memo["chapters"] if c["id"] == "market")
    team.attach(lens.get("team"), memo)
    chapter["tables"] = [rt.display(t) for t in lens["tables"]]
    for key in TOPICS:
        if key == "players" and chapter["tables"]:
            chapter["lines"].append(
                dict(
                    topic=key,
                    title=TOPICS[key][0],
                    text=" ".join(x for t in chapter["tables"] for x in t["insights"])
                    or "Сравнение по материалам проекта.",
                    sources=[s for t in chapter["tables"] for s in t["sources"]],
                )
            )
        elif (item := lens["items"].get(key)) and not (
            key == "timing"
            and re.search("покупк[аи].{0,70}запускается|запускает покупку", item["text"], re.I)
        ):
            chapter["lines"].append(item)
        elif key in MISSING:
            chapter["lines"].append(
                dict(topic=key, title=TOPICS[key][0], text=MISSING[key], sources=[])
            )
    return memo
