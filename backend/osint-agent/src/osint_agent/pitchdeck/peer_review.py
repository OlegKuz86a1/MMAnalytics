"""Search by the buyer's task. Only public categories leave the server."""

import asyncio
import json
import re
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from ..research import search_routes
from . import discovery as d
from . import underwriting as u
from .checkpoints import checkpoint
from .discovery import INT, STRING, fields, flatten
from .project_form import fingerprint

RULES = json.loads(Path(__file__).with_name("methodology").joinpath("peer_review.json").read_text())
AXES = dict(product="Назначение", buyers="Покупатели", region="Рынок сбыта", business="Поставка")


async def precision(client, rec, profile):
    pages = d.local_text(rec)
    if not pages:
        return None
    raw = await u.safe(
        u.query,
        client,
        RULES["focus"]
        + "\n"
        + u.pack(dict(category=profile["ru"], pages={k: v[:620] for k, v in pages.items()})),
        fields(ru=STRING, en=STRING, slide=INT),
        240,
    )
    if not isinstance(raw, dict):
        return None
    chosen = d.grounded_choice(dict(raw, brand=profile["brand"]), pages)
    if chosen:
        return chosen
    return None


async def refine(client, profile, pages):
    prompt = (
        RULES["refine"]
        + "\n"
        + u.pack(dict(category=profile["ru"], pages={k: v[:570] for k, v in pages.items()}))
    )
    result = await u.safe(u.query, client, prompt, d.rows(ru=STRING, en=STRING, slide=INT), 380)
    for row in (result or {}).get("items", [])[:4]:
        if not isinstance(row, dict):
            continue
        for n in [str(row.get("slide")), *pages]:
            if n not in pages:
                continue
            option = d.grounded_choice(dict(row, slide=int(n), brand=profile["brand"]), pages)
            if option:
                return option


async def retrieve(client, rec, profile, report=None):
    from . import named_peers

    keys = d.v.credentials()
    if not profile or not search_routes.web(keys):
        return {}
    narrow = await checkpoint(
        "peers.focus",
        [RULES["focus"], profile, d.local_text(rec)],
        lambda: precision(client, rec, profile),
    )
    if not narrow:
        narrow = await checkpoint(
            "peers.refine",
            [RULES["refine"], profile, d.local_text(rec)],
            lambda: refine(client, profile, d.local_text(rec)),
        )
    tag = narrow or profile
    plan = [
        ("ru", tag["ru"] + " производитель решение для заказчиков внедрение Россия"),
        ("ru_exa", tag["ru"] + " внедрили применение на объектах России поставка"),
        ("en", tag["en"] + " product field deployment operator case study"),
        ("ru", profile["ru"] + " аналоги российские поставщики внедрение проекты заказчика"),
        ("en", profile["en"] + " competing products vendors operator applications"),
        (
            "ru_exa",
            tag["ru"] + " функциональные возможности программный комплекс"
            if d.competitors.SOFTWARE.search(profile["en"])
            else tag["ru"] + " технология измерение оборудование",
        ),
        ("en", tag["en"] + " technology solutions applications"),
    ]
    report = report or {}
    labels = report.get("deck_rivals") or []
    if labels:
        plan.extend(
            [
                (
                    "en",
                    tag["en"]
                    + " manufacturers supplier directory product comparison specifications",
                ),
                ("ru", tag["ru"] + " сравнение производителей каталог поставщиков характеристики"),
            ]
        )
    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(proxy=d.v.search_proxy(), trust_env=False, timeout=14) as c:

        async def run(lang, q):
            if not search_routes.international(keys):
                lang = "ru"
            async with gate:
                page = await checkpoint(
                    "peers.search." + fingerprint([lang, q])[:12],
                    [lang, q],
                    lambda: d.deep.fetch(c, keys, lang, q),
                    usable=lambda x: x.get("status") == "ok",
                )
                return dict(query=q, **page)

        pages = await asyncio.gather(*(run(*x) for x in plan))
        pool = [
            *(report.get("supplier_sources") or []),
            *((report.get("intelligence") or {}).get("review_sources") or []),
            *(item for page in pages for item in page.get("items", [])),
        ]
        marks = named_peers.anchors(labels, pool, profile)
        if len(marks) < len(labels):
            # Reuse the same edition's public search, including industry results which
            # lacked market figures. A bare name is only a lead for a new query.
            prior = await d.limited(
                d.lookup, d.Topic(ru=profile["ru"], en=profile["en"]), keys, seconds=38, default=[]
            )
            pool.extend(hit for _, page in prior for hit in page.get("items", []))
            marks = named_peers.anchors(labels, pool, profile)
        extra = []
        for mark in dict.fromkeys(x["mark"] for x in marks.values()):
            lang = "ru" if re.search("[а-яё]", mark, re.I) else "en"
            suffix = (
                "продукция применение заказчики"
                if lang == "ru"
                else "product specifications case study"
            )
            extra.append((lang, f'"{mark}" {tag[lang]} {suffix}'))
        pages = [*await asyncio.gather(*(run(*x) for x in extra)), *pages]
    return dict(tag=tag, pages=pages, marks=marks)


def valid_link(item, profile):
    url = d.source_url(item.get("url") or "")
    title = flatten(item.get("title") or "")[:132]
    if (
        not url
        or urlsplit(url).query
        or d.BAD.search(title)
        or d.self_match(profile, url, title)
        or d.deep.publisher(url) in d.deep.SKIP
        or d.competitors.BAD_HOST.search(d.deep.host(url))
        or d.competitors.dated(item, date.today()) == "after_cutoff"
    ):
        return ""
    return url


def rank(text, topics):
    return max(d.deep.relevance(t, text) for t in topics)


def snippets(raw):
    for line in re.split(r"[\n\r]+|(?<=[.!?])\s+(?=[А-ЯA-ZЁ])", raw[:17000]):
        line = flatten(line)
        if len(line) > 490:
            for i in range(0, min(1600, len(line)), 360):
                yield line[i : i + 390]
        else:
            yield line


async def pages_for(info, profile, report):
    from .named_peers import public_token

    marks = list((info.get("marks") or {}).values())
    topics = [d.Topic(ru=p["ru"], en=p["en"]) for p in (info["tag"], profile)]
    sites = {}
    intel = report.get("intelligence") or {}
    seeds = [
        x
        for x in [*intel.get("review_sources", []), *report.get("supplier_sources", [])]
        if x.get("kind") == "offer"
    ]
    for row in intel.get("rivals", []):
        source = (row.get("proof") or {}).get("product") or {}
        if source.get("url") and source.get("quote"):
            seeds.insert(
                0, dict(url=source["url"], title=row.get("name", ""), quotes=[source["quote"]])
            )
    known = set()
    for item in seeds:
        url = valid_link(item, profile)
        if url:
            known.add(d.deep.publisher(url))
            if url not in sites:
                sites[url] = dict(
                    item, document_text="\n".join(item.get("quotes") or []), seed=True
                )
    for page in info["pages"]:
        for item in page["items"]:
            url = valid_link(item, profile)
            if url and len(item.get("document_text") or "") >= 400:
                if url not in sites or sites[url].get("seed"):
                    sites[url] = item
    gate = asyncio.Semaphore(5)

    async def open_page(url):
        async with gate:
            try:
                doc = await asyncio.wait_for(d.industry_reader.read(url, d.deep.publisher(url)), 7)
            except (TimeoutError, httpx.HTTPError, ValueError, OSError):
                return
            if doc and doc.get("pages") and valid_link(doc, profile):
                return dict(doc, document_text="\n".join(doc["pages"])[:17000])

    todo = {}
    for page in info["pages"]:
        for item in page["items"]:
            url = valid_link(item, profile)
            if (
                url
                and url not in sites
                and (
                    rank((item.get("title") or "") + " " + (item.get("passage") or ""), topics)
                    >= 0.34
                    or any(public_token(item, x["mark"]) for x in marks)
                )
            ):
                todo.setdefault(d.deep.publisher(url), url)
    for doc in await asyncio.gather(*(open_page(x) for x in list(todo.values())[:10])):
        if doc:
            sites[doc["url"]] = doc
    buckets = {}
    for url, item in sites.items():
        name = d.deep.publisher(url)
        title = flatten(item.get("title") or name)[:122]
        choices = buckets.setdefault(name, {})
        for q in snippets(item.get("document_text") or ""):
            if (
                len(q) < 42
                or d.BAD.search(q)
                or q.endswith("…")
                or re.search(r"cookie|политик[аи] конфид|copyright|all rights|sign in", q, re.I)
            ):
                continue
            value = rank(q, topics)
            score = (
                0.46 * bool(item.get("seed"))
                + value
                + 0.18 * rank(title, topics)
                + 0.13 * bool(d.BUYER.search(q))
                + 0.12 * bool(d.BUSINESS.search(q))
                + 0.16 * bool(d.GEO.search(q))
            )
            # A division or brand can be named only in the body of a product
            # page, far from the highest-scoring sales or specifications text.
            if (
                marks
                and any(
                    re.search(r"(?<!\w)" + re.escape(x["mark"]) + r"(?!\w)", q, re.I) for x in marks
                )
                and (value > 0 or rank(title, topics) > 0 or score >= 0.2)
            ):
                score += 1
            if value > 0 or score >= 0.2 or item.get("seed"):
                choices.setdefault(q[:80], (score, dict(url=url, place=title, quote=q)))
    ranked = []
    for domain, choices in buckets.items():
        best = sorted(choices.values(), key=lambda x: -x[0])
        if not best or (domain not in known and best[0][0] < 0.32):
            continue
        weight = best[0][0] + 0.45 * (domain in known) + 0.14 * domain.endswith(".ru")
        if any(public_token(ref, x["mark"]) for _, ref in best[:6] for x in marks):
            weight += 2
        ranked.append((weight, domain, [x[1] for x in best[:6]]))
    return {name: x for _, name, x in sorted(ranked, reverse=True)[:12]}


def anchors(result, rows):
    deck = {x["id"]: x for x in rows if x["kind"] == "deck"}
    return {a: deck[i] for a in AXES if type(i := result.get(a)) is int and i in deck}


def prepare_hit(raw, site, profile):
    name = raw.get("name")
    description = raw.get("summary")
    if (
        not isinstance(name, str)
        or d.BAD.search(name)
        or not isinstance(description, str)
        or not 24 < len(description) <= 250
        or d.BAD.search(description)
        or not re.search("[а-яё]{4}", description)
        or re.search(r"\d", description)
    ):
        return
    selected = {
        a: site[n - 1] for a in AXES if type(n := raw.get(a)) is int and 1 <= n <= len(site)
    }
    if "product" not in selected:
        return
    origin = selected["product"]
    proof = origin["place"] + " " + origin["quote"]
    if not 3 <= len(d.deep.fold(name)) <= 72 or d.deep.fold(name) not in d.deep.fold(proof):
        name = d.deep.publisher(origin["url"])
    if (
        d.self_match(profile, origin["url"], name)
        or not u.validates_names(description, proof)
        or any(
            w.casefold() not in proof.casefold() for w in re.findall("[A-Za-z]{3,}", description)
        )
    ):
        return
    return dict(name=name, summary=description, selected=selected)


def decide(hit, match, anchor):
    if match.get("product") is not True or re.search(r"[\u3400-\u9fff]", hit["summary"]):
        return
    pairs = {}
    for key, source in hit["selected"].items():
        if match.get(key) is not True or key not in anchor:
            continue
        if key == "region" and not d.credible_axis("region", source["quote"], anchor[key]["text"]):
            continue
        if key == "business" and not re.search(
            r"услуг|постав|продаж|лиценз|подписк|сервисн|аренд|тендер|заказ|service|deliver|license|licence|sold|rental|subscription|purchase",
            source["quote"],
            re.I,
        ):
            continue
        pairs[key] = [anchor[key]["sources"][0], source]
    if not pairs.get("product"):
        return
    level = "technical"
    if match.get("same") is True and "buyers" in pairs:
        level = "likely"
    gaps = [v.lower() for k, v in AXES.items() if k not in pairs]
    return dict(
        name=hit["name"],
        domain=d.deep.publisher(pairs["product"][1]["url"]),
        category=level,
        text=hit["summary"],
        pairs=pairs,
        gaps=gaps,
    )


async def ask(client, label, rule, payload, schema, limit):
    async def work():
        return await u.safe(u.query, client, RULES[rule] + "\n" + u.pack(payload), schema, limit)

    return await checkpoint("peers." + label, [RULES[rule], payload, schema], work, usable=bool)


async def investigate(client, rec, rows, report, progress):
    profile = (rec.get("_sector") or report.get("sector") or {}).get("profile")
    if not profile:
        return {}
    progress("Ищем альтернативные продукты по задаче покупателя")
    from . import named_peers

    info = await retrieve(client, rec, profile, report)
    if not info:
        return {}
    sites = await checkpoint(
        "peers.pages",
        [
            "evidence-3",
            info,
            profile,
            report.get("supplier_sources"),
            report.get("intelligence", {}).get("review_sources"),
            report.get("intelligence", {}).get("rivals"),
        ],
        lambda: pages_for(info, profile, report),
        usable=bool,
    )
    result = dict(
        policy=fingerprint(RULES),
        requests=[{k: p[k] for k in ("query", "status", "provider")} for p in info["pages"]],
        named=named_peers.survey(report.get("deck_rivals") or [], info.get("marks") or {}, sites),
        checked=len(sites),
        items=[],
    )
    if not sites:
        return result
    await named_peers.describe(client, result["named"], sites, profile)
    result["requests"].extend(await extend(sites, profile, info, report))
    deck = {x["id"]: flatten(x["text"])[:650] for x in rows if x["kind"] == "deck"}
    goal = await ask(
        client,
        "need",
        "need",
        dict(category=profile["ru"], sources=dict(list(deck.items())[:28])),
        fields(focus=STRING, **dict.fromkeys(AXES, INT)),
        250,
    )
    anchor = anchors(goal or {}, rows)
    if "product" not in anchor:
        return result
    named = {
        x["domain"]: x["source"]
        for item in result["named"]
        for x in item["matched"]
        if supplier_url(x["source"], profile)
    }
    subjects = [*named, *(k for k in sites if k not in named)]
    for offset in range(0, len(subjects), 4):
        progress(
            "Сверяем продукты, покупателей и условия поставки · "
            + str(offset + 1)
            + " из "
            + str(len(sites))
        )
        batch = subjects[offset : offset + 4]
        for targeted in (True, False):
            subset = {k: sites[k] for k in batch if (k in named) == targeted}
            if not subset:
                continue
            label = f"named.{offset}" if targeted else offset
            result["items"].extend(
                await confirm(
                    client,
                    subset,
                    profile,
                    anchor,
                    report,
                    rows,
                    label,
                    focus=info.get("marks") if targeted else None,
                )
            )
    await deployments(client, result["items"], sites)
    result["items"].sort(
        key=lambda x: (["direct", "likely", "technical"].index(x["category"]), -len(x["pairs"]))
    )
    return result


def knowledge_rows(review, start):
    seen = set()
    for hit in review.get("items", []):
        refs = [pair[1] for pair in hit["pairs"].values()]
        if hit.get("identity"):
            refs.append(hit["identity"])
        for ref in refs:
            key = (ref["url"], ref["quote"])
            if key in seen:
                continue
            seen.add(key)
            data = dict(kind="competitor", status=hit["category"], text=ref["quote"], sources=[ref])
            yield dict(data, id=start + len(seen), digest=fingerprint(data))


async def extend(sites, profile, info, report):
    """Search for actual use, with public supplier domains and a sanitized category only."""
    intel = report.get("intelligence") or {}
    seeds = set()
    for r in intel.get("rivals", []):
        ref = (r.get("proof") or {}).get("product") or {}
        if url := valid_link(ref, profile):
            seeds.add(d.deep.publisher(url))
    keys = d.v.credentials()
    topics = [d.Topic(ru=p["ru"], en=p["en"]) for p in (info["tag"], profile)]
    from .named_peers import public_token

    marked = {
        name
        for name, refs in sites.items()
        if any(
            public_token(ref, x["mark"]) for ref in refs for x in (info.get("marks") or {}).values()
        )
    }
    shortlist = sorted(
        sites, key=lambda x: (x not in marked, x not in seeds, not x.endswith(".ru"))
    )[:6]
    gate = asyncio.Semaphore(3)
    async with httpx.AsyncClient(proxy=d.v.search_proxy(), trust_env=False, timeout=14) as c:

        async def one(domain):
            ru = domain.endswith(".ru")
            q = (
                "site:"
                + domain
                + " "
                + (
                    info["tag"]["ru"] + " заказчики внедрение лицензии на объектах"
                    if ru
                    else profile["en"] + " customers operator deployment contract"
                )
            )
            lang = "ru_exa" if ru else "en"
            if not search_routes.international(keys):
                lang = "ru"
            async with gate:
                page = await checkpoint(
                    "peers.follow." + domain,
                    [q, lang],
                    lambda: d.deep.fetch(c, keys, lang, q),
                    usable=lambda x: x.get("status") == "ok",
                )
            extra = {}
            for item in page["items"]:
                url = valid_link(item, profile)
                body = item.get("document_text") or ""
                if not url or d.deep.publisher(url) != domain or len(body) < 400:
                    continue
                title = flatten(item.get("title") or domain)[:124]
                if rank(title + " " + body[:2600], topics) < 0.24:
                    continue
                for s in snippets(body):
                    if not 54 <= len(s) <= 480 or d.BAD.search(s) or s.endswith("…"):
                        continue
                    if not re.search(
                        r"компани|применя|внедр|постав|заказчик|предприяти|использу|проект|лиценз|оператор|эксплуат|customer|operator|deliver|client|deploy|implement|install|license",
                        s,
                        re.I,
                    ):
                        continue
                    score = (
                        rank(s, topics)
                        + 0.4 * bool(d.GEO.search(s))
                        + 0.24 * bool(d.BUSINESS.search(s))
                    )
                    extra.setdefault(s[:85], (score, dict(url=url, place=title, quote=s)))
            kept = sites[domain][:4]
            for _, ref in sorted(extra.values(), key=lambda x: -x[0]):
                if ref not in kept and len(kept) < 7:
                    kept.append(ref)
            sites[domain] = kept if len(kept) > 4 else sites[domain]
            return dict(query=q, status=page["status"], provider=page["provider"])

        return await asyncio.gather(*(one(dom) for dom in shortlist))


async def confirm(client, sites, profile, anchor, report, rows, offset, *, focus=None):
    base = dict(anchor)
    sections = report["underwriting"]["sections"]
    for axis, section in (("product", "product"), ("business", "business")):
        if focus and axis in anchor:
            continue
        for ref in sections.get(section, {}).get("sources", []):
            match = next(
                (
                    x
                    for x in rows
                    if x["kind"] == "deck"
                    and ref.get("part") == x["sources"][0].get("part")
                    and ref.get("file") == x["sources"][0].get("file")
                ),
                None,
            )
            if match:
                base[axis] = match
                break
    target = {a: flatten(r["text"])[:1200] for a, r in base.items()}
    group = {
        k: {i: [ref["place"], ref["quote"]] for i, ref in enumerate(sites[k], 1)} for k in sites
    }
    form = fields(name=STRING, text=STRING, **dict.fromkeys(AXES, INT))
    inputs = dict(target=target, sites=group)
    if focus:
        from .named_peers import public_token

        inputs["brands"] = {
            k: [
                x["mark"]
                for x in focus.values()
                if any(public_token(ref, x["mark"]) for ref in refs)
            ]
            for k, refs in sites.items()
        }
    results = await ask(
        client,
        "match." + str(offset),
        "match",
        inputs,
        fields(**dict.fromkeys(group, form)),
        1050,
    )
    hits = {}
    for dom in group:
        raw = (results or {}).get(dom)
        if isinstance(raw, dict) and (
            hit := prepare_hit(dict(raw, summary=raw.get("text")), sites[dom], profile)
        ):
            if focus:
                ref = hit["selected"]["product"]
                names = [name for name in inputs["brands"][dom] if public_token(ref, name)]
                if not names:
                    continue
                if len(names) == 1 and hit["name"] == dom:
                    hit["name"] = names[0]
            hits[dom] = hit
    if not hits:
        return []
    tests = {
        dom: dict(
            name=x["name"],
            summary=x["summary"],
            pairs={a: [target[a], ref] for a, ref in x["selected"].items() if a in target},
        )
        for dom, x in hits.items()
    }
    schema = fields(
        **dict.fromkeys(hits, fields(**dict.fromkeys([*AXES, "same"], {"type": "boolean"})))
    )
    verdict = await ask(client, "verify." + str(offset), "verify", tests, schema, 520)
    verified = []
    for dom, hit in hits.items():
        decision = (verdict or {}).get(dom)
        if isinstance(decision, dict) and (row := decide(hit, decision, base)):
            verified.append(row)
    return verified


EXCLUDED = frozenset(
    {
        "scribd.com",
        "tadviser.ru",
        "cyberleninka.ru",
        "elibrary.ru",
        "doi.org",
        "soware.ru",
        "habr.com",
        "neftegaz.ru",
        "wikipedia.org",
        "b2b-center.ru",
        "researchgate.net",
        "cnews.ru",
        "iaassaaspaas.ru",
        "youtube.com",
        "toolsinfo.com",
        "vnesenie-v-reestr.ru",
    }
)
LABELS = dict(
    direct="Прямой конкурент", likely="Вероятный конкурент", technical="Технологический аналог"
)


def supplier_url(ref, profile):
    url = valid_link(ref, profile)
    return bool(
        url
        and d.deep.publisher(url) not in EXCLUDED
        and not d.deep.host(url).endswith((".gov.ru", ".elpub.ru"))
    )


def same_offer(primary, other, domain):
    """A second page on the supplier's site needs a common product identifier."""
    if primary["url"] == other["url"]:
        return True

    def identifiers(src):
        tokens = re.findall(r"\b[\w-]{3,}\b", src.get("place", "") + " " + src.get("quote", ""))
        return {
            word.casefold()
            for word in tokens
            if (
                word.isupper()
                or any(c.isupper() for c in word[1:])
                or (word.istitle() and len(word) > 5)
            )
            and not word.isnumeric()
        }

    names = identifiers(primary) & identifiers(other)
    excluded = (
        set(domain.lower().split("."))
        | d.competitors.GENERIC
        | {
            "software",
            "solutions",
            "products",
            "systems",
            "services",
            "production",
            "modeling",
            "modelling",
            "monitoring",
            "integrated",
            "management",
            "россии",
            "российской",
            "компания",
            "датчик",
            "система",
            "оборудование",
            "мониторинг",
            "проект",
            "описание",
            "отрасль",
            "каталог",
            "лицензия",
            "внедрение",
            "разработка",
            "группа",
            "ооо",
            "пао",
            "usa",
        }
    )
    return bool(names - excluded)


def aligned(pairs, domain):
    if "product" not in pairs:
        return {}
    ref = pairs["product"][1]
    return {key: pair for key, pair in pairs.items() if same_offer(ref, pair[1], domain)}


def comparison(data, study):
    """Do not combine a deployment of one product with another offer on the same host."""
    from . import commercial

    intel = data.get("intelligence") or {}
    profile = (data.get("sector") or {}).get("profile") or {}
    existing = {
        x["domain"]: x
        for x in (intel.get("commercial") or {}).get("items", [])
        if x.get("domain") and supplier_url(x.get("source") or {}, profile)
    }
    blocked = {
        dom
        for dom, x in existing.items()
        if x.get("blocked") or any(a.get("state") == "different" for a in x.get("evidence", []))
    }
    blocked.update((intel.get("procurement") or {}).get("inactive") or {})
    blocked.update(
        r["domain"]
        for r in intel.get("rivals", [])
        if r.get("domain")
        and (r.get("needs_review") or r.get("category") in {"indirect", "technical"})
    )
    selections = {}
    for hit in study.get("items", []):
        domain = hit["domain"]
        pairs = {}
        for axis, (lhs, rhs) in hit["pairs"].items():
            if (
                axis in commercial.AXES
                and rhs.get("quote")
                and (
                    axis == "deployment"
                    or (lhs.get("quote") and lhs.get("file") and lhs.get("part"))
                )
                and supplier_url(rhs, profile)
                and d.deep.publisher(rhs["url"]) == domain
                and commercial.admissible(axis, lhs.get("quote", ""), rhs["quote"])
            ):
                pairs[axis] = [lhs, rhs]
        pairs = aligned(pairs, domain)
        if "product" not in pairs or re.search(r"[\u3400-\u9fff]", hit["text"]):
            continue
        level = "technical"
        if domain not in blocked and "buyers" in pairs and hit["category"] in {"likely", "direct"}:
            level = (
                "direct"
                if set(pairs) == set(commercial.AXES) and hit["category"] == "direct"
                else "likely"
            )
        selections[domain] = dict(hit, pairs=pairs, category=level)
    for domain, old in existing.items():
        facts = {}
        for entry in old.get("evidence", []):
            lhs, rhs = entry.get("project") or {}, entry.get("supplier") or {}
            key = entry["k"]
            if (
                key not in commercial.AXES
                or entry["state"] != "same"
                or not rhs.get("quote")
                or not supplier_url(rhs, profile)
                or d.deep.publisher(rhs["url"]) != domain
                or (
                    key != "deployment"
                    and not (lhs.get("file") and lhs.get("part") and lhs.get("quote"))
                )
                or not commercial.admissible(key, lhs.get("quote", ""), rhs["quote"])
            ):
                continue
            facts[key] = [lhs, rhs]
        facts = aligned(facts, domain)
        if "product" not in facts:
            continue
        level = "technical"
        if domain not in blocked and "buyers" in facts and old["status"] in {"likely", "direct"}:
            level = (
                "direct"
                if set(facts) == set(commercial.AXES) and old["status"] == "direct"
                else "likely"
            )
        selected = selections.get(domain)
        if selected and (list(LABELS).index(selected["category"]), -len(selected["pairs"])) <= (
            list(LABELS).index(level),
            -len(facts),
        ):
            continue
        # A host is not a product identifier. Retain the entire stronger assessment as a unit.
        selections[domain] = dict(
            name=old["name"],
            domain=domain,
            category=level,
            text=facts["product"][1]["quote"],
            pairs=facts,
        )
    out = []
    for hit in selections.values():
        level = hit["category"]
        if hit["name"] == hit["domain"]:
            for src in data.get("supplier_sources") or []:
                title = src.get("title", "")
                if (
                    supplier_url(src, profile)
                    and d.deep.publisher(src["url"]) == hit["domain"]
                    and re.fullmatch(r"[А-ЯЁA-Z][а-яёА-ЯЁa-zA-Z-]{3,37}", title)
                    and title in " ".join(src.get("quotes") or [])
                ):
                    hit["name"] = title
                    hit["identity"] = dict(
                        place=title,
                        url=src["url"],
                        quote=next(s for s in src["quotes"] if title in s),
                    )
                    break
        labels = [v.lower() for k, v in commercial.AXES.items() if k not in hit["pairs"]]
        if level == "technical":
            labels.insert(0, "взаимозаменяемость")
        out.append(dict(hit, label=LABELS[level], gaps=labels))
    return sorted(out, key=lambda item: (list(LABELS).index(item["category"]), -len(item["pairs"])))


async def deployments(client, items, sites):
    """Existing suppliers can only be promoted with a named, completed application."""
    from . import commercial

    candidates = {}
    for hit in items:
        if hit["category"] != "likely" or not set(AXES) <= hit["pairs"].keys():
            continue
        options = [
            q for q in sites[hit["domain"]] if commercial.admissible("deployment", "", q["quote"])
        ]
        if options:
            candidates[hit["domain"]] = dict(
                name=hit["name"],
                product=hit["pairs"]["product"][1],
                examples=dict(enumerate(options, 1)),
            )
    if not candidates:
        return
    schema = fields(**dict.fromkeys(candidates, fields(number=INT, customer=STRING)))
    out = await ask(client, "deployments", "deployment", candidates, schema, 430)
    for hit in items:
        dom = hit["domain"]
        choice = (out or {}).get(dom)
        if (
            dom not in candidates
            or not isinstance(choice, dict)
            or type(choice.get("number")) is not int
        ):
            continue
        ref = candidates[dom]["examples"].get(choice["number"])
        name = choice.get("customer")
        if (
            not ref
            or not isinstance(name, str)
            or not 3 <= len(name) <= 100
            or name not in ref["quote"]
        ):
            continue
        if not re.search(r"[А-ЯЁA-Z]", name) or d.deep.fold(name) == d.deep.fold(hit["name"]):
            continue
        hit["pairs"]["deployment"] = [{}, ref]
        hit["category"] = "direct"
