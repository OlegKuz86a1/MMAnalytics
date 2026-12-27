"""Separate product specifications, buyer qualifications and actual trials from sales."""

import asyncio
import json
import re
from datetime import date
from pathlib import Path

from ..research import search_routes
from . import depth_peers as dp
from . import discovery as d
from . import qualification_search as qs
from . import underwriting as u
from .checkpoints import checkpoint
from .project_form import fingerprint

RULES = json.loads(
    Path(__file__).with_name("methodology").joinpath("qualification.json").read_text()
)
MODEL = re.compile(r"\b[A-ZА-Я]{2,10}[-]?\d{1,5}[A-ZА-Я]?\b")
METHOD = re.compile(
    r"сравн\w*|различн\w* (?:тип|мар|производител)|относительно|по сравнению"
    r"|контрольн\w+ (?:образ|групп)|compar(?:ed|ison)",
    re.I,
)
RESULT = re.compile(
    r"результат|по итогам|установлено|выявлено|показал|завершил|испыта[нл]|проработа"
    r"|наблюдал|наработк|достиг|выдержал|прош[её]л|proved|tested|test results",
    re.I,
)
APPLIED = re.compile(
    r"допущен[аоы]? (?:к|для)|разреш[её]н[аоы]? (?:к|для)|перечень (?:допущенных"
    r"|разреш[её]нных)|реестр (?:одобренных|аттестованных)|approved (?:products|suppliers|vendors)",
    re.I,
)
REVOKED = re.compile(
    r"исключ[её]|аннулир|не (?:допущен|прош[её]л|разреш)|приостанов|ист[её]к|отозван"
    r"|отмен[её]н|прекращ[её]н|не действует|отказано|запрещ|withdrawn|revoked|expired",
    re.I,
)
INVALID = re.compile(
    r"контракт|купил|внедрил|прямо[йгму] конкурент|конкурирует|побед|отгруз|закупил"
    r"|оплат|продал|лидер|гарантир|заказал|поставил|поставлен|выиграл|превосход",
    re.I,
)
BIBLIO = re.compile(
    r"(?im)^\s*(?:литература|список (?:использованн\w+ )?(?:литературы|источников)"
    r"|references|библиографический список)(?:\s|$)"
)
DATE = re.compile(r"\b(\d\d)\.(\d\d)\.(20\d\d)\b")


def enum(*values):
    return dict(d.STRING, enum=list(values))


SCAN = d.fields(
    kind=enum("test", "comparison", "requirement", "approval", "skip"),
    brand=d.STRING,
    other=d.STRING,
    code=d.STRING,
    buyer=d.STRING,
    passage=d.STRING,
    fact=d.STRING,
)
CHECK = d.fields(verdict=enum("exact", "overreach", "different", "unclear"), basis=d.STRING)


def names_for(profile, offers):
    names = qs.product_words(offers)
    tag = profile.get("domain", "").split(".")[0]
    if qs.public_term(tag) and len(tag) >= 4:
        names[tag] = qs.public.group(profile["domain"])
    return names


def windows(content, terms):
    body = d.flatten(re.sub(r"(?<=[а-яёa-z])-\s+(?=[а-яёa-z])", "", BIBLIO.split(content)[0]))
    body = re.split(r"\b(?:References|Литература|Список литературы)\s+(?:1[. ]|\[1\])", body)[0]
    for m in list(terms.finditer(body))[:40]:
        before = max(0, m.start() - 235)
        # Shift the quote to a complete sentence around the recognised name.
        start = max(
            before,
            body.rfind(". ", before, m.start()) + 2 if ". " in body[before : m.start()] else before,
        )
        stop = min(len(body), start + 920)
        s = body[start:stop]
        problem = d.BAD.search(s)
        if problem:
            if problem.start() > m.start() - start:
                s = s[: problem.start()]
            else:
                s = s[problem.end() :].lstrip()
        if len(s) >= 75 and not d.BAD.search(s):
            yield s


def passages(doc, profile, issuers, names):
    buyer = qs.owner(doc["url"], issuers)
    host = d.deep.publisher(doc["url"])
    if host in names.values() and not buyer:
        return
    hints = list(names)
    vocab = qs.ex.vocabulary(profile)

    pattern = r"\b(?:" + "|".join(re.escape(n) for n in hints) + r")\b" if hints else r"(?!)"
    pattern += (
        r"|\b(?:производител[ья]|изготовител[ья]|производства|изготовлено"
        r"|под маркой|предприятие|сопоставление|разных марок|различных производителей)\b"
    )
    if buyer:
        pattern += r"|" + qs.SIGNALS["spec"].pattern + "|" + APPLIED.pattern
    terms = re.compile(pattern, re.I)
    # A model number can connect the bilingual abstract to its manufacturer on another page.
    tied = {}
    for n, t in doc["pages"].items():
        if BIBLIO.search(t):
            continue
        for match in re.finditer(
            r"\b([A-ZА-Я]{2,10}[-]?\d{1,5}[A-ZА-Я]?)\b[^.]{0,80}(?:manufactured by"
            r"|производства|изготовител[ья])\s+([\w-]+)",
            d.flatten(re.sub(r"(?<=[а-яёa-z])-\s+(?=[а-яёa-z])", "", t)),
        ):
            if match[2].lower() in {t.lower() for t in hints}:
                tied[match[1]] = (match[2], n, match[0])
    if tied:
        terms = re.compile(pattern + "|" + r"\b(?:" + "|".join(map(re.escape, tied)) + r")\b", re.I)
    for n, t in doc["pages"].items():
        for q in windows(t, terms):
            origin = None
            hit = [w for w in hints if dp.contains(q, [w])]
            for code, (name, no, s) in tied.items():
                if code in q and not dp.contains(q, [name]):
                    hit.append(name)
                    origin = dict(url=doc["url"], place=f"{host} · стр. {no}", quote=s)
                    break
            if not hit and not buyer and not (MODEL.search(q) and RESULT.search(q)):
                continue
            if not qs.ex.score(q, vocab) and not qs.ex.score(q + " " + doc["title"], vocab):
                continue
            if re.search(
                r"technical specifications |//\s*\w|DOI\s*:|©|ISBN|ISSN|EDN\s*:", q[:220], re.I
            ):
                continue
            tag = bool(buyer and APPLIED.search(q))
            spec = bool(qs.SIGNALS["spec"].search(q))
            trial = bool(RESULT.search(q))
            if not (trial or spec or tag):
                continue
            marks = list(dict.fromkeys(hit))
            grade = (
                18 * tag
                + 5 * bool(buyer)
                + 3 * spec
                + 4 * trial
                + 5 * bool(MODEL.search(q))
                + 4 * bool(METHOD.search(q))
                + 3 * bool(re.search("суток|наработк|стойкост|разрушени|отказ|образцов", q, re.I))
                + 2 * bool(re.search("ООО|ПАО|испытан|объектах", q))
                + 6 * bool(origin)
                + 6 * bool(re.search("испытания образцов|однако|по результатам", q[:280], re.I))
            )
            loc = host + (f" · стр. {n}" if doc["format"] == "pdf" else "")
            src = dict(url=doc["url"], place=loc, quote=q)
            group = (
                "approval"
                if tag
                else "lead"
                if not hit and not buyer
                else "spec"
                if spec and not trial
                else "test"
            )
            yield (
                grade,
                dict(buyer=buyer, marks=marks, group=group, sha=doc["sha"], src=src, origin=origin),
            )


def shortlist(docs, profile, issuers, offers):
    names = names_for(profile, offers)
    rows = [row for doc in docs for row in passages(doc, profile, issuers, names)]
    seen = set()
    pool = []
    for _, row in sorted(rows, key=lambda x: -x[0]):
        group = row["group"]
        key = (row["sha"], group, tuple(sorted(w.lower() for w in row["marks"])))
        if key in seen:
            continue
        seen.add(key)
        if sum(x["sha"] == row["sha"] for x in pool) >= 3:
            continue
        pool.append(row)
    result = []
    for g, limit in (("approval", 4), ("spec", 4), ("test", 8), ("lead", 4)):
        result.extend([r for r in pool if r["group"] == g][:limit])
    return result


async def ask(client, task, payload, schema):
    answers = {}
    step = 1 if task in ("review", "narrow") else 4
    from . import review_parallel

    async def inspect_batch(i):
        rows = {k: payload[k] for k in list(payload)[i : i + step]}
        form = d.fields(**dict.fromkeys(rows, schema))
        text = RULES[task] + "\n" + u.pack(rows)

        async def run(text=text, form=form):
            return await u.safe(u.query, client, text, form, 1650)

        answer = await checkpoint(
            f"qualification.{task}.{i}",
            [text, form],
            run,
            usable=lambda a, rows=rows: isinstance(a, dict) and set(a) == set(rows),
        )
        if isinstance(answer, dict):
            return {k: v for k, v in answer.items() if k in rows and isinstance(v, dict)}
        return {}

    for part in await review_parallel.independent(range(0, len(payload), step), inspect_batch):
        answers.update(part)
    return answers


def inputs(pool, profile):
    return {
        f"p{i}": dict(
            topic=profile["topic"],
            marks=x["marks"],
            owner=x["buyer"],
            quote=x["src"]["quote"],
            origin=(x["origin"] or {}).get("quote", ""),
        )
        for i, x in enumerate(pool)
    }


def admission(q, buyer, brand, code, today):
    """Only explicit, dated, product-specific listings by the buyer. Fail closed."""
    if not (
        buyer
        and code
        and dp.contains(q, [buyer])
        and dp.contains(q, [brand])
        and dp.contains(q, [code])
        and APPLIED.search(q)
        and not REVOKED.search(q)
    ):
        return False
    if not re.search(r"\b(?:реестр|перечень|список)\b", q, re.I):
        return False
    valid = re.search(
        r"(?:действ\w*|допуск\w*|срок\w*)[^.]{0,40}(?:с\s+(\d\d\.\d\d\.20\d\d)\s+)?"
        r"(?:до|по)\s+(\d\d\.\d\d\.20\d\d)",
        q,
        re.I,
    )
    if not valid:
        return False
    try:

        def parse(t):
            day, month, year = map(int, t.split("."))
            return date(year, month, day)

        dates = [parse(x[0]) for x in DATE.finditer(q)]
        return bool(
            dates
            and min(dates) <= today < parse(valid[2])
            and (not valid[1] or parse(valid[1]) <= today)
            and len(set(dates)) <= 2
        )
    except ValueError:
        return False


def assess(row, answer, today):
    if not isinstance(answer, dict) or not all(
        isinstance(answer.get(k), str) for k in SCAN["required"]
    ):
        return
    kind = answer["kind"]
    if kind not in {"test", "comparison", "requirement", "approval"}:
        return
    anchor = d.flatten(answer["passage"])
    fact = d.flatten(answer["fact"])
    quote = row["src"]["quote"]
    if (
        not 10 <= len(anchor) <= 144
        or anchor not in quote
        or INVALID.search(fact)
        or d.BAD.search(quote)
    ):
        return
    # Keep the actual source window, regardless of how the model paraphrased it.
    q = quote
    if re.search(
        r"согласно (?:презентации|слайду)|подтвержда\w+ (?:спрос|продаж)|[<>]", fact, re.I
    ):
        return
    fields = {k: answer[k].strip(' «»"') for k in ("brand", "code", "buyer", "other")}
    brand, code, buyer, other = fields.values()
    if not brand and kind != "requirement":
        return
    origin = row["origin"]
    refs = [dict(row["src"], quote=q)]
    if (
        origin
        and code
        and dp.contains(origin["quote"], [code])
        and dp.contains(origin["quote"], [brand])
    ):
        refs.append(origin)
    proof = " ".join(x["quote"] for x in refs)
    for k, value in fields.items():
        if not value:
            continue
        if not re.fullmatch(r'[\w .«»"/+-]{2,68}', value) or not dp.contains(proof, [value]):
            return
        if k != "buyer" and not dp.contains(fact, [value]):
            return
    if row["marks"] and brand and brand.lower() not in {m.lower() for m in row["marks"]}:
        return
    if (
        not row["marks"]
        and brand
        and (
            not code or not re.search("производител|изготовител|производства|изготовлено", q, re.I)
        )
    ):
        return
    if brand and buyer.casefold() == brand.casefold():
        return

    def normal(s):
        return re.sub(r"\bминус\s+(?=\d)", "-", s, flags=re.I)

    numeric = [dict(a, quote=normal(a["quote"])) for a in refs]
    if not dp.text_ok(normal(fact), numeric):
        return

    if kind != "approval" and re.search(
        r"включ[её]н|допущ|допуск|одобрен|разреш[её]н|реестр", fact, re.I
    ):
        return
    if kind == "approval":
        if not (
            buyer
            and buyer.casefold() == row["buyer"].casefold()
            and admission(q, row["buyer"], brand, code, today)
            and not REVOKED.search(quote)
        ):
            return
    elif kind == "requirement":
        if not qs.SIGNALS["spec"].search(q):
            return
        if not row["buyer"] and not brand:
            return
        if (
            re.search(r"требу[ею]т|регламент заказчика|заказчик установил", fact, re.I)
            and not row["buyer"]
        ):
            return
    elif (
        not RESULT.search(q)
        or REVOKED.search(fact)
        or re.search(
            r"продолжаются|позволит|позволя\w+ увелич|запланирован|предстоит провести", q, re.I
        )
    ):
        return
    if kind == "comparison":
        if (
            not other
            or other.casefold() == brand.casefold()
            or not METHOD.search(q)
            or not all(dp.contains(q, [w]) for w in (other, brand))
        ):
            return
        if not re.search(
            r"одинаков|одн\w* услови|одновременн|сравнительн\w* испытан|общей методик"
            r"|в рамках одн|сравнивал|параллельн",
            q,
            re.I,
        ):
            return
    elif other or re.search(
        "лучше|хуже|выше, чем|ниже, чем|по сравнению с конкурент|в \\d+ раз", fact, re.I
    ):
        return
    return dict(
        kind=kind,
        **fields,
        text=re.sub(r"^([^.:]{2,40}): ", r"\1. ", fact),
        sources=refs,
        owner=row["buyer"],
        sha=row["sha"],
    )


def narrow_input(entry, kind):
    # Avoid mixing the result with a different measurement or a neighbouring standard.
    text = entry["quote"]
    if kind == "test":
        sentences = re.split(r"(?<=[.!?])\s+(?=[А-ЯA-Z])", text)
        if len(sentences) > 2 and len(" ".join(sentences[:2])) > 150:
            text = " ".join(sentences[:2])
    if kind == "requirement":
        text = re.split(r"(?<=\.)\s+\d+\.\d+\.?\s+[А-ЯA-Z]", text, maxsplit=1)[0]
    return dict(entry, quote=text, kind=kind)


async def verify(client, pool, profile):
    results = await ask(client, "scan", inputs(pool, profile), SCAN)
    approved = {}
    for i, item in enumerate(pool):
        token = f"p{i}"
        proposal = assess(item, results.get(token), date.today())
        if proposal:
            approved[token] = proposal
    review = await ask(
        client,
        "review",
        {
            k: dict(
                topic=profile["topic"],
                kind=x["kind"],
                fact=x["text"],
                buyer=x["buyer"],
                owner=x["owner"],
                sources=[v["quote"] for v in x["sources"]],
            )
            for k, x in approved.items()
        },
        CHECK,
    )
    accepted = [x for k, x in approved.items() if review.get(k, {}).get("verdict") == "exact"]
    # One independent re-extraction after a veto. The original answer stays rejected.
    retry = {
        k: narrow_input(inputs(pool, profile)[k], approved[k]["kind"])
        for k in approved
        if k in review and review[k].get("verdict") in ("overreach", "unclear")
    }
    if retry:
        changed = await ask(client, "narrow", retry, SCAN)
        for k in retry:
            original = pool[int(k[1:])]
            reduced = dict(original, src=dict(original["src"], quote=retry[k]["quote"]))
            if approved[k]["kind"] not in ("test", "requirement"):
                continue
            x = assess(reduced, changed.get(k), date.today())
            if (
                not x
                or len(x["text"]) > 270
                or ";" in x["text"]
                or x["text"] == approved[k]["text"]
                or x["kind"] != approved[k]["kind"]
            ):
                continue
            if (x["code"], x["brand"]) != (approved[k]["code"], approved[k]["brand"]):
                continue
            opinion = await ask(
                client,
                "review",
                {
                    k: dict(
                        topic=profile["topic"],
                        kind=x["kind"],
                        fact=x["text"],
                        buyer=x["buyer"],
                        owner=x["owner"],
                        sources=[v["quote"] for v in x["sources"]],
                    )
                },
                CHECK,
            )
            if opinion.get(k, {}).get("verdict") == "exact":
                accepted.append(x)
    # Do not publish a rejected interpretation. A bounded question can still name
    # two literal test conditions for the same model, with the original references.
    pending = {}
    seen = {x["code"] for x in accepted}
    own = profile.get("domain", "").split(".")[0]
    for k in retry:
        x = approved[k]
        if (
            x["kind"] == "test"
            and x["code"]
            and x["code"] not in seen
            and x["brand"].casefold() == own.casefold()
            and retry[k]["quote"].count(x["code"]) >= 2
        ):
            pending[k] = retry[k]
    if not pending:
        return accepted
    factors = await ask(client, "criteria", pending, d.fields(first=d.STRING, second=d.STRING))
    for k in pending:
        if k not in factors:
            continue
        if question := comparison_question(approved[k], pending[k]["quote"], factors[k]):
            accepted.append(question)
    return accepted


def criterion_present(text, quote):
    """Allow case inflection only in a question. Check the same adjacent words in source order."""
    if text in quote:
        return True
    if not re.fullmatch(r"[а-яёА-ЯЁ]+(?: [а-яёА-ЯЁ]+){1,4}", text):
        return False
    vocab = qs.ex.eis_market._vocab()

    def normal(word):
        return vocab.parse(word.lower())[0].normal_form

    target = list(map(normal, text.split()))
    for sentence in re.findall(r"[а-яёА-ЯЁ]+(?: [а-яёА-ЯЁ]+)+", quote):
        tokens = list(map(normal, sentence.split()))
        if any(tokens[i : i + len(target)] == target for i in range(len(tokens) - len(target) + 1)):
            return True
    return False


def comparison_question(proposal, quote, item):
    a, b = item.get("first"), item.get("second")
    if not all(
        isinstance(s, str)
        and re.fullmatch(r"[а-яёА-ЯЁa-zA-Z -]{7,52}", s)
        and 2 <= len(s.split()) <= 5
        and criterion_present(s, quote)
        for s in (a, b)
    ):
        return
    if a in b or b in a or not dp.contains(quote, [proposal["code"]]):
        return
    if not any(quote in ref["quote"] for ref in proposal["sources"]):
        return
    mark = proposal["brand"] + " " + proposal["code"]
    return dict(
        proposal,
        kind="criteria",
        text=(
            f"Запросите у команды протокол для {mark}. "
            f"Сравните с аналогами два фактора из исследования — {a} и {b}. "
            "Какие результаты получили в каждом случае?"
        ),
    )


def operator_match(row, cases, own):
    """Match the named operator in two publications. It need not be the same product."""
    buyer = row["buyer"]
    if len(buyer) < 5 or not own or not dp.contains(row["text"], [buyer]):
        return
    if row["brand"].casefold() == own.casefold() or buyer.casefold() == own.casefold():
        return
    if not any(dp.contains(r["quote"], [buyer]) for r in row["sources"]):
        return
    for case in cases:
        if case["subject"] != "project" or not dp.contains(case["text"], [buyer]):
            continue
        for ref in case["sources"]:
            q = ref.get("quote", "")
            if not (
                d.source_url(ref.get("url", ""))
                and dp.contains(q, [buyer])
                and dp.contains(q, [own])
            ):
                continue
            if d.deep.publisher(ref["url"]) == d.deep.publisher(row["sources"][0]["url"]):
                continue
            yield ref


async def overlaps(client, findings, cases, profile):
    own = profile.get("domain", "").split(".")[0]
    rows = {}
    refs = {}
    for i, x in enumerate(findings):
        if x["kind"] != "test":
            continue
        match = next(operator_match(x, cases, own), None)
        if not match:
            continue
        k = f"m{i}"
        rows[k] = dict(
            operator=x["buyer"],
            project=own,
            case=match["quote"][:850],
            compared=x["brand"],
            trial=x["sources"][0]["quote"],
        )
        refs[k] = match
    answers = await ask(
        client,
        "operator",
        rows,
        d.fields(same=enum("different", "similar", "uncertain"), product=d.STRING, other=d.STRING),
    )
    for k, item in rows.items():
        a = answers.get(k, {})
        if a.get("same") not in {"different", "similar"}:
            continue
        x = findings[int(k[1:])]
        pair = [a.get("product"), a.get("other")]
        # A Russian case ending may differ. Use only a literal brand + model in that case.
        if isinstance(pair[0], str) and pair[0] not in item["case"]:
            name = re.search(
                r"(?<!\w)" + re.escape(own) + r"\s+[A-Za-z][A-Za-z0-9-]{2,30}\b", item["case"], re.I
            )
            if name and dp.contains(pair[0], [name[0]]):
                pair[0] = name[0]
        if not all(
            isinstance(s, str)
            and 5 <= len(s) <= 84
            and s in t
            and not d.BAD.search(s)
            and dp.contains(s, [brand])
            for s, t, brand in zip(
                pair, [item["case"], item["trial"]], [own, x["code"] or x["brand"]], strict=True
            )
        ):
            continue
        x["overlap"] = dict(relation=a["same"], project=pair[0], other=pair[1], source=refs[k])


async def prepare(client, profile, execution, offers, cases, progress):
    if not qs.public_term(profile.get("topic")):
        return {}
    if not search_routes.web(d.v.credentials()):
        return {}
    progress("Ищем требования заказчиков и реестры допущенных производителей")
    actors = qs.customers(execution)
    issuers = await qs.issuer_domains(actors)
    base = await d.limited(qs.index, profile, actors, issuers, offers, seconds=92, default={})
    extra = await d.limited(qs.refine, profile, offers, seconds=45, default={})
    bundle = [*base.get("pages", []), *extra.get("pages", [])]
    if not bundle:
        return {}
    progress("Читаем регламенты и ищем результаты испытаний")
    originals = await qs.open_sources(profile, bundle, issuers, offers)
    cited = await d.limited(qs.citations, profile, originals, offers, seconds=40, default={})
    first = {x["url"] for x in bundle}
    linked = [x for x in cited.get("pages", []) if x["url"] not in first]
    further = await qs.open_sources(profile, linked, issuers, offers, step="qualification.papers")
    docs = {x["sha"]: x for pack in (originals, further) for x in pack.get("documents", [])}
    pool = await asyncio.to_thread(shortlist, list(docs.values()), profile, issuers, offers)
    progress("Сверяем марки, покупателей и условия испытаний")
    findings = await verify(client, pool, profile)
    await overlaps(client, findings, cases, profile)
    own = profile.get("domain", "").split(".")[0]
    stats = dict(
        queries=sum(x.get("requested", 0) for x in (base, extra, cited)),
        replies=sum(x.get("answered", 0) for x in (base, extra, cited)),
        pages=len(first | {x["url"] for x in linked}),
        checked=originals.get("requested", 0) + further.get("requested", 0),
        documents=len(docs),
        issuers=len(issuers),
        buyers=len(actors),
        sections=len(pool),
        verified=sum(x["kind"] != "criteria" for x in findings),
        questions=sum(x["kind"] == "criteria" for x in findings),
        common=sum(bool(x.get("overlap")) for x in findings),
        **{
            k: sum(x["kind"] == k for x in findings)
            for k in ("test", "comparison", "requirement", "approval")
        },
    )
    return dict(own=own, issuers=issuers, items=findings, stats=stats, method=fingerprint(RULES))


def insert(ch, review):
    """Only add grounded details to the existing market and technology chapters."""
    if ch["id"] not in ("market", "product"):
        return
    own = review["own"].casefold()
    seen = {
        d.deep.publisher(r["url"])
        for row in ch["lines"]
        for r in row.get("sources", [])
        if r.get("url")
    }
    additions = []
    ranked = sorted(
        review["items"],
        key=lambda x: (
            not x.get("overlap"),
            x["kind"] not in ("comparison", "approval"),
            x["kind"] == "requirement",
        ),
    )
    for x in ranked:
        subject = x["brand"].casefold() == own and bool(own)
        if (ch["id"] == "product") != (subject and x["kind"] != "comparison"):
            continue
        sources = list(x["sources"])
        host = d.deep.publisher(sources[0]["url"])
        if (
            x["kind"] == "test"
            and host in seen
            and x["code"]
            and any(dp.contains(v["text"], [x["code"]]) for v in ch["lines"])
        ):
            continue
        text = x["text"].rstrip(". ") + "."
        if match := x.get("overlap"):
            sources.append(match["source"])
            title = "Один эксплуатант для двух решений"
            text += f" У того же оператора отдельно применяли «{match['project']}»."
            if match["relation"] == "different":
                text += " Это разные изделия. Их взаимозаменяемость не доказана."
            else:
                text += (
                    " Запросите у оператора результаты по одной методике и условия обеих поставок."
                )
        elif x["kind"] == "approval":
            title = "Допуск у заказчика"
            text += (
                " Допуск позволяет участвовать в отборе. Факт заказа требует отдельной проверки."
            )
        elif x["kind"] == "requirement":
            title = "Требования заказчика" if x["owner"] else "Технические условия для сравнения"
            text += " Сверьте эти условия с протоколом испытаний проекта."
            if not x["owner"]:
                text += " Для проверки допуска нужна запись в реестре заказчика."
        elif x["kind"] == "comparison":
            title = "Сравнительное испытание"
            text += " Результат относится к испытанным образцам и условиям опыта."
        elif x["kind"] == "criteria":
            title = "Что сравнить в протоколах испытаний"
            text = x["text"]
        elif subject:
            title = "Что показала проверка изделия"
            text += " Для оценки ресурса в других условиях нужен отдельный протокол."
        else:
            title = "Кандидат по результатам испытаний"
            text += " Испытания сами по себе не подтверждают закупку."
        additions.append(dict(title=title, text=text, sources=sources, qualification=x["kind"]))
        if len(additions) >= 3:
            break
    if not additions:
        return
    if ch["id"] == "market":
        # Promote a technically relevant lead within its class. No commercial axes change.
        brands = {
            x["brand"].casefold() for x in ranked if x["kind"] in ("test", "comparison", "approval")
        }
        rows = ch.get("alternatives", [])
        for category in {r["category"] for r in rows}:
            places = [i for i, r in enumerate(rows) if r["category"] == category]
            same = sorted(
                [rows[i] for i in places], key=lambda r: r["name"].casefold() not in brands
            )
            for i, r in zip(places, same, strict=True):
                rows[i] = r
    if ch["id"] == "product" and any(a["qualification"] == "test" for a in additions):
        for row in ch["checks"]:
            if re.search(
                r"\b(?:единственн\w*|только один)\b.{0,55}\b(?:полев\w*|испыта\w*)",
                row.get("text", ""),
                re.I,
            ):
                row.update(
                    text="Результаты зависят от исполнения изделия и условий испытаний.",
                    status="Частично",
                    sources=additions[0]["sources"],
                    missing=False,
                    qualification="test",
                )
    ch["lines"] = [*additions, *ch["lines"]]
