"""Find contracts on both sides of the purchase. Index hits are pointers, never deliveries."""

import asyncio
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from datetime import date
from itertools import combinations

import httpx

from . import discovery as d
from . import eis, eis_market, supply_eis
from . import eis_client as wire
from . import eis_index as idx
from .checkpoints import checkpoint

BUDGET = 4  # pages per buyer, up to two buyers
SKIP = {
    "услуг",
    "услуга",
    "поставк",
    "поставка",
    "производств",
    "оборудовани",
    "систем",
    "росси",
    "для",
    "выполнени",
    "работ",
    "разработк",
}


def vocabulary(profile):
    words = [w for w in eis_market.stems(profile["topic"]) if w not in SKIP and len(w) >= 3][:5]
    # Expand an abbreviation only when the long name actually occurs beside it.
    extra = []
    for abbr in re.findall(r"\b[А-ЯЁ]{3,5}\b", profile["topic"]):
        match = re.search(
            r"((?:[А-Яа-яЁё]+[ -]+){2,5})\(?" + abbr + r"\b", profile.get("quote", "")
        )
        if match:
            name = re.findall("[а-яё]+", match[1].lower())[-len(abbr) :]
            if "".join(w[0] for w in name) == abbr.lower():
                extra.append(list(eis_market.stems(" ".join(name))))
    return words, extra


def score(text, vocab):
    words, extra = vocab
    tokens = re.findall("[а-яёa-z0-9]+", text.lower().replace("ё", "е"))

    def hit(w):
        return any(t == w or (len(w) > 3 and t.startswith(w)) for t in tokens)

    n = sum(hit(w) for w in words)
    # A spelled-out product name can replace its acronym, not other required attributes.
    for group in extra:
        if group and all(hit(w) for w in group) and not hit("".join(w[0] for w in group)):
            n += 1
    if extra and not (
        any(hit(w) for w in words if len(w) <= 4)
        or any(all(hit(w) for w in group) for group in extra)
    ):
        return 0
    return n if n >= 2 or (n == len(words) == 1 and len(words[0]) >= 5) else 0


def seeds(data, vocab, profile):
    intel = data.get("intelligence") or {}
    own = ((data.get("company_check") or {}).get("profile") or {}).get("inn")
    mark = profile.get("domain", "").split(".")[0]
    out = []
    for x in (intel.get("procurement") or {}).get("items", []):
        if (
            x.get("status") == "verified"
            and x.get("inn") == own
            and eis.russian.legal(own)
            and wire.valid_number(x.get("law"), x.get("reg"))
            and eis.russian.legal(x.get("buyer"))
            and supply_eis.when(x.get("date", ""))
            and (
                score(x.get("product", ""), vocab)
                or (
                    len(mark) >= 4
                    and re.search(r"\b" + re.escape(mark) + r"\b", x.get("product", ""), re.I)
                )
            )
        ):
            out.append(dict(reg=x["reg"], law=x["law"], buyer=x["buyer"], inn=own, date=x["date"]))
    return sorted(out, key=lambda r: r["date"], reverse=True)[:6]


def local(path, vocab, buyers):
    return archive_result(path, vocab, buyers)["items"]


def archive_result(path, vocab, buyers):
    """Keep completed matches when one FTS query exhausts the archive budget."""
    if not path.is_file():
        return dict(items=[], complete=False)
    words, extra = vocab
    groups = list(combinations(words, 2))
    if len(words) == 1 and len(words[0]) >= 5:
        groups = [words]
    for g in extra:
        if len(g) >= 2:
            groups.extend([*g, w] for w in words if len(w) > 3)
    seen = {}
    stop = time.monotonic() + 7
    complete = True
    retried = False
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.set_progress_handler(lambda: int(time.monotonic() > stop), 4000)
        for group in groups[:10]:
            expr = " AND ".join('"' + w + '"' + ("*" if len(w) > 3 else "") for w in group)
            while True:
                try:
                    rows = _ranked(db, expr)
                    break
                except sqlite3.OperationalError as exc:
                    # SQLite error codes are available on Python 3.11 and later.
                    if getattr(exc, "sqlite_errorcode", None) != 9 and str(exc) != "interrupted":
                        raise
                    if retried:
                        complete = False
                        break
                    # Retry only this group on a warm index, once per archive search.
                    retried = True
                    stop = time.monotonic() + 3
            if not complete:
                break
            for (raw,) in rows:
                x = json.loads(raw)
                points = score(x["subject"], vocab)
                if not points and not x.get("multiple"):
                    points = score(" ".join(x["positions"]), vocab)
                if points and x["buyer"] and wire.valid_number(x["law"], x["reg"]):
                    seen[x["reg"]] = dict(
                        reg=x["reg"],
                        buyer=x["buyer"],
                        law=x["law"],
                        date=x["date"],
                        inn=x["inn"],
                        priority=points + 4 * (x["buyer"] in buyers),
                    )
    ranked = sorted(seen.values(), key=lambda x: (x["priority"], x["date"]), reverse=True)
    return dict(items=ranked[:8], complete=complete)


def _ranked(db, expr):
    # Fetch only the 50 winning documents. Never return an interrupted result set.
    return db.execute(
        """SELECT data FROM (
            SELECT contracts.id AS cid FROM terms JOIN contracts ON terms.rowid=contracts.id
            WHERE terms MATCH ? AND excluded=0 AND signed<=date('now')
            ORDER BY bm25(terms,5,2,0),signed DESC,contracts.id LIMIT 50
        ) AS top_hits CROSS JOIN contracts ON contracts.id=top_hits.cid""",
        ("{title lines} : (" + expr + ")",),
    ).fetchall()


async def buyer_pages(client, key, seed, vocab):
    """Seek around the contract date. Never assume that the first page covers the buyer."""
    found = {}
    page = 1
    lo, hi = 1, None
    visited = set()
    target = seed["date"]
    buyer = seed["buyer"]
    law = seed["law"]
    for _ in range(BUDGET):
        if page in visited or page < 1:
            break
        visited.add(page)
        resp = await client.post(
            eis.CheckoConnector.BASE_URL + "/contracts",
            json=dict(
                key=key, inn=buyer, law=law, role="customer", limit=100, sort="date", page=page
            ),
            follow_redirects=False,
        )
        if resp.status_code != 200:
            break
        payload = resp.json()
        info = payload.get("data") or {}
        if (
            (payload.get("meta") or {}).get("status") != "ok"
            or (payload.get("company") or {}).get("ИНН") != buyer
            or info.get("СтрТекущ") != page
        ):
            break
        rows = info.get("Записи") or []
        dates = []
        for x in rows[:100]:
            day = supply_eis.when(x.get("Дата") or "")
            if not day:
                continue
            dates.append(day)
            reg = x.get("РегНомер")
            if not wire.valid_number(law, reg) or (x.get("Заказ") or {}).get("ИНН") != buyer:
                continue

            def relevant(label):
                if score(label, vocab):
                    return True
                # Checko often indexes only the generic catalogue name. The EIS subject
                # must still pass the full product check before a lead enters the report.
                return any(
                    all(re.search(r"\b" + w, label, re.I) for w in group) for group in vocab[1]
                )

            if not any(relevant(o.get("Наим") or "") for o in (x.get("Объекты") or [])[:160]):
                continue
            sellers = x.get("Постав") or []
            inn = sellers[0].get("ИНН") if len(sellers) == 1 else ""
            found[reg] = dict(
                law=law, reg=reg, buyer=buyer, date=day, inn=inn if eis.russian.legal(inn) else ""
            )
        if not dates or dates != sorted(dates):
            break
        total = info.get("СтрВсего")
        if type(total) is not int or total <= 1:
            break
        if hi is None:
            hi = total
        if min(dates) <= target <= max(dates) or lo > hi:
            page = next(
                (x for x in [page - 1, page + 1] if 1 <= x <= total and x not in visited), 0
            )
        elif max(dates) < target:
            lo = page + 1
            page = (
                lo
                if len(visited) < 3
                or (date.fromisoformat(target) - date.fromisoformat(max(dates))).days <= 90
                else (lo + hi) // 2
            )
        else:
            hi = page - 1
            page = (lo + hi) // 2
        if page > total:
            break
    return list(found.values())


async def discover(data, profile):
    vocab = await asyncio.to_thread(vocabulary, profile)
    anchors = seeds(data, vocab, profile)
    actors = {}
    for seed in anchors:
        actors.setdefault((seed["buyer"], seed["law"]), seed)
    buyers = {x["buyer"] for x in anchors}

    async def lookup():
        return await asyncio.to_thread(archive_result, idx.database(), vocab, buyers)

    async def lookup_checked():
        return await checkpoint(
            "execution.archive", [2, vocab, sorted(buyers)], lookup, usable=lambda r: r["complete"]
        )

    result = await d.limited(lookup_checked, seconds=12, default={})
    archive = result.get("items", [])
    key = d.v.credentials().get("CHECKO_API_KEY")
    leads = []
    if key and actors:
        async with httpx.AsyncClient(trust_env=False, timeout=8) as client:

            async def pages(seed):
                async def visit():
                    return await buyer_pages(client, key, seed, vocab)

                return await d.limited(
                    checkpoint,
                    "execution.buyer." + seed["buyer"] + seed["law"],
                    [seed, vocab],
                    visit,
                    seconds=28,
                    default=[],
                )

            for batch in await asyncio.gather(*(pages(s) for s in list(actors.values())[:2])):
                leads.extend(batch)
    plan = {}
    for row in [*anchors, *leads[:8], *archive]:
        plan.setdefault(row["reg"], row)
    return list(plan.values())[:16]


def token():
    return (os.getenv("MMA_DECK_EIS_TOKEN") or os.getenv("EIS_TOKEN") or "").strip()


async def collect(data, profile):
    from . import execution_records

    secret = token()
    if not secret:
        return {}
    targets = await discover(data, profile)
    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(verify=wire.russian_tls(), trust_env=False, timeout=14) as client:

        async def resolve(item):
            async def check():
                docs = await supply_eis.records(
                    client, secret, wire.SERVICES[item["law"]], item["reg"]
                )
                return execution_records.inspect(docs, item)

            async with gate:
                return await d.limited(
                    checkpoint, "execution.eis." + item["reg"], [2, item], check, seconds=22
                )

        selected = await asyncio.gather(*(resolve(t) for t in targets))
    return dict(
        requested=len(targets), records=[x for x in selected if x], unverified=selected.count(None)
    )


def public_queries(profile, rows):
    """Only public legal entities from registry responses and the previously validated topic."""
    from . import independent_sources as public

    term = profile.get("topic") or ""
    if not public.PUBLIC.fullmatch(term) or d.competitors.PRIVATE.search(term):
        return []
    queries = []
    seen = set()
    for row in rows:
        buyer = row["buyer_name"]
        if not (
            eis.russian.legal(row["buyer"])
            and re.fullmatch(
                r'(?:[ОПЗ]?АО|ООО|ФГУП|МУП|ГБУ|ФГБУ) [А-ЯЁа-яёA-Z0-9 .«»"\-]{3,76}', buyer
            )
            and wire.valid_number(row["law"], row["reg"])
            and not d.competitors.PRIVATE.search(buyer)
        ):
            continue
        name = " ".join(buyer.split(" ", 1)[1].translate(str.maketrans('«»"', "   ")).split())
        if len(name) < 4:
            continue
        if row["buyer"] not in seen:
            queries.append(
                (
                    "execution",
                    "ru_exa",
                    f'"{name}" {term} поставленные партии производители результаты применения',
                )
            )
            seen.add(row["buyer"])
        ref = row.get("number", "")
        if not re.fullmatch(r"(?:3\d{10}|\d{19})", ref):
            ref = row["reg"]
        queries.append(
            (
                "execution",
                "ru_exa",
                f'"{ref}" исполнение договора акт приёмки поставщик товарная накладная',
            )
        )
    return queries[:10]


async def originals(web, records):
    """Find published acceptance documents. Do not retain or cite search snippets."""
    from . import depth_search
    from . import trade_search as ts

    plan = public_queries(web["topic"], records)
    if not plan:
        return {}

    async def read():
        result = await ts.search_pages(web, [], tasks=plan)
        terms = [t for r in records for t in (r["reg"], r.get("number", ""), r["buyer"]) if t]
        candidates = ts.corpus(result)
        hits = [
            p
            for p in candidates
            if any(t in p["body"] for t in terms)
            or re.search(
                r"акт[а-я]* (?:о |сдачи-)?при[её]м|накладн\w* №|поставлен[аоы]? |закупил|внедрил",
                p["body"],
                re.I,
            )
        ]
        gate = asyncio.Semaphore(4)

        async def open_doc(page):
            host = d.deep.publisher(page["url"])
            async with gate:
                doc = await d.limited(
                    d.industry_reader.read, page["url"], host, seconds=10, default={}
                )
            if not (
                doc
                and doc.get("pages")
                and depth_search.allowed(doc, web["topic"])
                and d.deep.publisher(doc["url"]) == host
            ):
                return []
            excerpts = []
            for text in doc["pages"]:
                body = d.flatten(text)
                for term in terms:
                    if term not in body:
                        continue
                    start = body.index(term)
                    bit = body[max(0, start - 440) : start + 940]
                    if not d.BAD.search(bit.replace(term, "")) and not depth_search.NOISE.search(
                        bit
                    ):
                        excerpts.append(dict(url=doc["url"], place=page["place"], quote=bit))
            return excerpts[:4]

        docs = await asyncio.gather(*(open_doc(page) for page in hits[:10]))
        return dict(
            requested=len(plan),
            answered=result.get("responses", 0),
            pages=len(candidates),
            checked=len(docs),
            excerpts=[e for group in docs for e in group],
        )

    return await checkpoint(
        "execution.public", plan, read, usable=lambda x: bool(x.get("answered"))
    )


async def field_studies(web, rows, own, *, delivery=False):
    """Trials from the same operator are leads only, never acceptance or payment."""
    from . import depth_search
    from . import independent_sources as public
    from . import trade_search as ts

    term = web["topic"].get("topic", "")
    if not public.PUBLIC.fullmatch(term) or d.competitors.PRIVATE.search(term):
        return {}
    buyers = {row["buyer"]: row["buyer_name"] for row in rows if row["inn"] == own and own}
    plan = []
    for _, _, q in public_queries(web["topic"], [x for x in rows if x["buyer"] in buyers]):
        if not q.endswith("применения"):
            continue
        name = q.split('"')[1]
        if delivery:
            plan.extend(
                [
                    (
                        "execution",
                        "ru_exa",
                        f'"{name}" {term.split()[-1]} отгрузили партию продукция поставил завод',
                    ),
                    (
                        "execution",
                        "ru_exa",
                        f'"{name}" {term.split()[-1]} изготовили партию для заказчика '
                        "результаты применения",
                    ),
                ]
            )
            continue
        plan.extend(
            [
                (
                    "trial",
                    "ru_exa",
                    f'"{name}" {term} опыт эксплуатации результаты сравнительных испытаний',
                ),
                (
                    "trial",
                    "ru_exa",
                    f'"{name}" {term.split()[-1]} разные производители сравнение '
                    "применяемых технологий",
                ),
            ]
        )
    if not plan:
        return {}

    async def read():
        result = await ts.search_pages(web, [], tasks=plan[:6])
        hits = []
        for page in ts.corpus(result):
            text = page["place"] + " " + page["body"]
            if not any(
                w.casefold() in text.casefold() for w in (q.split('"')[1] for _, _, q in plan)
            ):
                continue
            if re.search("закупк|тендер|заявок|резюме", page["place"], re.I):
                continue
            hits.append(page)
        gate = asyncio.Semaphore(3)

        async def open_doc(page):
            host = d.deep.publisher(page["url"])
            async with gate:
                doc = await d.limited(
                    d.industry_reader.read, page["url"], host, seconds=10, default={}
                )
            if not (
                doc
                and doc.get("pages")
                and depth_search.allowed(doc, web["topic"])
                and d.deep.publisher(doc["url"]) == host
            ):
                return
            text = d.flatten(" ".join(doc["pages"]))[:54000]
            if not any(q.split('"')[1].casefold() in text.casefold() for _, _, q in plan):
                return
            return dict(place=page["place"], url=doc["url"], body=text)

        docs = await asyncio.gather(*(open_doc(x) for x in hits[:10]))
        return dict(
            requested=result.get("requested", 0),
            answered=result.get("responses", 0),
            pages=len(result.get("pages", [])),
            originals=[x for x in docs if x],
        )

    return await checkpoint(
        "execution.shipments" if delivery else "execution.fields",
        plan[:6],
        read,
        usable=lambda result: bool(result["answered"]),
    )
