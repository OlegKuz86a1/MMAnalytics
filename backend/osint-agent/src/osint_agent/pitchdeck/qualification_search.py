"""Public specifications, product approvals and comparative trials. Never search slide text."""

import asyncio
import re
from collections import Counter
from urllib.parse import urlsplit

import httpx

from ..research import search_routes
from . import depth_peers as dp
from . import depth_search as ds
from . import discovery as d
from . import execution_search as ex
from . import independent_sources as public
from .checkpoints import checkpoint

SIGNALS = {
    "spec": r"техническ\w* (?:требован|задани|услови|регламент)|требования к|стандарт организац|"
    r"приёмочн|приемочн|должн\w* (?:соответств|выдерж|обеспеч)|спецификаци"
    r"|specification|shall meet",
    "register": r"реестр|перечень|допуск|допущен|разрешен|разрешён|аттестов|одобрен|"
    r"квалифицированн\w* производител|approved (?:vendor|product|supplier)|qualified products",
    "trial": r"испытани|сравнени|сравнительн|эксперимент|опыт эксплуатации|наработк|"
    r"разных производител|field test|comparative|field trial|test results",
}
SIGNALS = {k: re.compile(v, re.I) for k, v in SIGNALS.items()}


def public_term(t):
    return bool(
        isinstance(t, str) and public.PUBLIC.fullmatch(t) and not d.competitors.PRIVATE.search(t)
    )


def customers(execution):
    rows = {}
    for x in execution.get("records", []):
        # EIS identifiers and names are already verified at source, including buyer role.
        if ex.public_queries({"topic": "технология"}, [x]):
            name = " ".join(
                x["buyer_name"].split(" ", 1)[1].translate(str.maketrans('«»"', "   ")).split()
            )
            if public_term(name):
                rows[x["buyer"]] = name
    return rows


async def issuer_domains(actors):
    key = d.v.credentials().get("CHECKO_API_KEY")
    if not key or not actors:
        return {}

    async def lookup():
        from .execution_review import key as normalized

        result = {}
        async with httpx.AsyncClient(trust_env=False, timeout=7) as c:
            for inn, name in list(actors.items())[:4]:
                try:
                    record = await ex.eis.russian.registry(c, key, inn)
                    info = ex.eis.russian.identify(inn, record)
                    if normalized(info["legal_name"]) != normalized(name):
                        continue
                    host = info["domain"]
                    if host and public.group(host) not in public.DIRECTORIES | d.deep.SKIP:
                        result[inn] = dict(name=name, host=host, source=info["registry"])
                except (ValueError, httpx.HTTPError, RuntimeError, KeyError, TypeError):
                    continue
        return result

    return await d.limited(
        checkpoint, "qualification.issuers", actors, lookup, seconds=32, default={}
    )


def labels(offers):
    names = {}
    for x in offers:
        src = x.get("pairs", {}).get("product", [{}, {}])[1]
        name = x.get("name", "").strip(' «»"')
        domain = x.get("domain", "")
        if not (
            public_term(name)
            and domain
            and name != domain
            and len(name) <= 36
            and d.source_url(src.get("url", ""))
            and d.deep.publisher(src["url"]) == domain
        ):
            continue
        if dp.contains(src.get("quote", "") + " " + src.get("place", ""), [name]):
            names[name] = domain
    return names


def plan(profile, actors, issuers, offers):
    topic = profile.get("topic")
    if not public_term(topic):
        return []
    names = labels(offers)
    tasks = []

    def add(kind, q):
        if not d.competitors.PRIVATE.search(q):
            tasks.append((kind, "ru_exa", q))

    add("spec", f"{topic} технические требования заказчика условия приемки методы испытаний")
    add("spec", f"{topic} техническое задание требования к поставщику или аналог filetype:pdf")
    add("register", f"{topic} реестр продукции допущенной к применению перечень производителей")
    add("register", f"{topic} перечень аттестованных поставщиков изготовителей допуск к закупкам")
    add("trial", f"{topic} результаты сравнительных испытаний разных производителей таблица")
    add(
        "trial", f"{topic} опыт эксплуатации результаты испытаний эффективность применение заказчик"
    )
    if public_term(profile.get("en")):
        add("register", profile["en"] + " approved manufacturers list operator qualification")
        add("trial", profile["en"] + " comparative field tests performance comparison operators")
    for inn, name in list(actors.items())[:4]:
        if not public_term(name):
            continue
        host = issuers.get(inn, {}).get("host")
        query = f'"{name}" {topic}'
        add("spec", query + " технические требования стандарт закупки")
        add("register", query + " реестр допущенных материалов производителей")
        if host and d.source_url("https://" + host + "/"):
            add("register", f"site:{host} {topic} перечень разрешенных к применению")
    mark = profile.get("domain", "").split(".")[0]
    if public_term(mark) and len(mark) >= 4:
        add("trial", f'"{mark}" {topic} сравнение результаты испытаний конкуренты аналоги')
        add("register", f'"{mark}" {topic} допущен к применению реестр технические требования')
    for name in list(names)[:8]:
        add(
            "trial",
            f'"{name}" {topic} результаты испытаний опыт применения заказчик -site:{names[name]}',
        )
    return list(dict.fromkeys(tasks))[:28]


async def index(profile, actors, issuers, offers):
    queries = plan(profile, actors, issuers, offers)
    return await fetch(queries, "qualification.search", profile)


async def fetch(queries, step, profile):
    keys = d.v.credentials()
    if not queries or not search_routes.web(keys):
        return {}

    async def run():
        answers = await public.request(queries, keys)
        docs = {}
        for kind, answer in answers:
            for entry in answer.get("items") or []:
                url = public.clean(entry.get("url") or "")
                if not url or not ds.allowed(entry, profile):
                    continue
                doc = docs.setdefault(
                    url, dict(url=url, title=(entry.get("title") or "")[:170], kinds=[], body="")
                )
                if kind not in doc["kinds"]:
                    doc["kinds"].append(kind)
                body = entry.get("document_text") or entry.get("passage") or ""
                if len(body) > len(doc["body"]):
                    doc["body"] = body[:24000]
        return dict(
            requested=len(queries),
            answered=sum(bool(ans.get("items")) for _, ans in answers),
            providers=dict(Counter(ans.get("provider", "none") for _, ans in answers)),
            pages=list(docs.values()),
        )

    return await checkpoint(step, queries, run, usable=lambda r: bool(r["answered"]))


def product_words(offers):
    from .team_search import latin

    names = labels(offers)
    for x in offers:
        name = x.get("name", "")
        domain = x.get("domain", "")
        src = x.get("identity") or {}
        if not (public_term(name) and domain and name != domain and len(name) <= 36):
            continue
        if (len(name) >= 4 and latin(name) in domain.split(".")[0].split("-")) or (
            d.source_url(src.get("url", ""))
            and d.deep.publisher(src["url"]) == domain
            and dp.contains(src.get("place", ""), [name])
        ):
            names[name] = domain
    return names


async def refine(profile, offers):
    topic = profile["topic"]
    names = product_words(offers)
    tasks = []
    if not public_term(topic):
        return {}
    known = labels(offers)
    for name in sorted(names, key=lambda n: n in known)[:6]:
        tasks.append(
            (
                "trial",
                "ru_exa",
                f'"{name}" {topic} результаты ОПИ сравнительные испытания '
                f"условия применения -site:{names[name]}",
            )
        )
    for abbr in re.findall(r"\b[А-ЯЁ]{3,5}\b", topic)[:1]:
        tasks.extend(
            [
                (
                    "register",
                    "ru_exa",
                    f"{abbr} {topic} перечень разрешенных к применению изделий марок "
                    "список допущенной продукции filetype:pdf",
                ),
                (
                    "trial",
                    "ru_exa",
                    f'"{abbr}" {topic} результаты ОПИ на объектах разные марки эффективность',
                ),
            ]
        )
    return await fetch(tasks, "qualification.refine", profile)


def owner(url, issuers):
    h = (urlsplit(url).hostname or "").removeprefix("www.")
    return next((v["name"] for v in issuers.values() if h == v["host"].removeprefix("www.")), "")


def select(bundle, profile, issuers, offers):
    vocab = ex.vocabulary(profile)
    names = list(product_words(offers))
    own = profile.get("domain", "").split(".")[0]
    by_kind = {k: [] for k in SIGNALS}
    for page in bundle:
        title = page["title"]
        url = page["url"]
        if re.search(
            r"\b(?:tender|bt\.su)|bicotender|zakupki\.tochka|tender|poisktender",
            urlsplit(url).hostname or "",
            re.I,
        ):
            continue
        txt = title + " " + page["body"]
        title_hit = ex.score(title, vocab)
        topic_hit = title_hit or ex.score(txt, vocab)
        site = owner(url, issuers)
        if not topic_hit and not site:
            continue
        tags = {k for k, rx in SIGNALS.items() if rx.search(txt)}
        score = (
            4 * bool(title_hit)
            + 10 * bool(site)
            + 7 * bool(own and dp.contains(txt, [own]))
            + 6 * dp.contains(txt, names)
            + 2 * url.lower().endswith(".pdf")
            + 3
            * bool(
                re.search("сравнительн|разных производител|результаты ОПИ|или аналог", txt, re.I)
            )
        )
        for k, r in by_kind.items():
            if k in tags or (site and k in page["kinds"]):
                r.append(
                    (score + 2 * (k in page["kinds"]) + 4 * bool(SIGNALS[k].search(title)), page)
                )
    picks = {}
    for k, seq in by_kind.items():
        seen = Counter()
        for _, item in sorted(seq, key=lambda pair: -pair[0]):
            url = item["url"]
            host = d.deep.publisher(url)
            if seen[host] >= 3 or url in picks:
                continue
            picks[url] = item["title"]
            seen[host] += 1
            if sum(seen.values()) >= (15 if k == "trial" else 8):
                break
    return picks


async def open_sources(profile, bundle, issuers, offers, *, step="qualification.originals"):
    selected = await asyncio.to_thread(select, bundle, profile, issuers, offers)
    if not selected:
        return {}

    async def work():
        gate = asyncio.Semaphore(5)
        related = {}
        seen = set()

        async def open_doc(url, title):
            host = d.deep.publisher(url)
            async with gate:
                doc = await d.limited(d.industry_reader.read, url, host, seconds=11, default={})
            if not (
                doc
                and doc.get("pages")
                and ds.allowed(doc, profile)
                and d.deep.publisher(doc["url"]) == host
                and doc["sha"] not in seen
            ):
                return
            seen.add(doc["sha"])
            for label, link in doc.get("links", []):
                if (
                    d.deep.publisher(link) == host
                    and link not in selected
                    and public.clean(link)
                    and any(rx.search(label) for rx in SIGNALS.values())
                    and (link.lower().endswith(".pdf") or ex.score(label, ex.vocabulary(profile)))
                ):
                    related[link] = label
            # Keep original page numbers and bound the private checkpoint.
            pages = {}
            for n, body in enumerate(doc["pages"][:80], 1):
                if len(body) > 60 and (
                    any(rx.search(body) for rx in SIGNALS.values())
                    or n == 1
                    or ex.score(body[:24000], ex.vocabulary(profile))
                ):
                    pages[str(n)] = body[:60000]
                if sum(map(len, pages.values())) >= 155000:
                    break
            if pages:
                return dict(
                    url=doc["url"],
                    sha=doc["sha"],
                    format=doc["format"],
                    title=doc.get("title") or title,
                    pages=pages,
                )

        async def batch(items):
            return list(
                filter(None, await asyncio.gather(*(open_doc(url, title) for url, title in items)))
            )

        docs = await batch(selected.items())
        follow = sorted(related.items())[:6]
        docs += await batch(follow)
        return dict(requested=len(selected) + len(follow), documents=docs)

    return await checkpoint(step, selected, work, usable=lambda r: bool(r["documents"]))


async def citations(profile, originals, offers):
    """Follow cited papers and branded product codes, including negative test outcomes."""
    names = product_words(offers)
    topic = profile["topic"]
    if not public_term(topic):
        return {}
    tasks = []
    seen = set()
    for doc in originals.get("documents", []):
        for body in doc["pages"].values():
            text = d.flatten(body)
            for name in names:
                if name in seen or not dp.contains(text, [name]):
                    continue
                match = re.search(
                    r"(?:применение|результаты|испытания|сравнение|оценка)\s[\w «»\-]{5,90}(?<!\w)"
                    + re.escape(name)
                    + r"(?!\w)[\w «»\-]{1,65}\s*//",
                    text,
                    re.I,
                )
                if match:
                    query = re.sub("[«»/]", "", match[0]).strip()
                    if not d.competitors.PRIVATE.search(query) and ex.score(
                        query, ex.vocabulary(profile)
                    ):
                        tasks.append(("trial", "ru_exa", query))
                        seen.add(name)
    for name in names:
        if len(tasks) >= 6:
            break
        for doc in originals.get("documents", []):
            if d.deep.publisher(doc["url"]) == names[name]:
                continue
            t = " ".join(doc["pages"].values())
            if not dp.contains(t, [name]):
                continue
            code = re.search(
                r"(?<!\w)"
                + re.escape(name)
                + r"(?!\w)[^.;]{0,80}?\b([A-ZА-Я]{2,9}[-]?\d{1,5}[A-ZА-Я]?)\b",
                t,
            )
            if code and public_term(code[1]):
                tasks.append(
                    (
                        "register",
                        "ru_exa",
                        f'"{name}" {code[1]} {topic} реестр допуск результаты применения',
                    )
                )
                break
            if len(name) > 3 and re.search("сравни|полев|промыслов|испыта", t, re.I):
                tasks.append(
                    (
                        "trial",
                        "ru_exa",
                        f'"{name}" {topic} результаты ОПИ испытаний на скважинах'
                        if re.search(r"\bскважин\w*", profile.get("quote", "") + " " + t, re.I)
                        else f'"{name}" {topic} результаты испытаний сравнение практика применения',
                    )
                )
                break
    return await fetch(tasks[:6], "qualification.references", profile)
