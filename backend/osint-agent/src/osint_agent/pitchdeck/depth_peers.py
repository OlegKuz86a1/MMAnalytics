"""Product-level recheck. Keep customer evidence separate from suppliers' own claims."""

import json
import re
from collections import defaultdict
from pathlib import Path

from . import commercial
from . import depth_search as search
from . import discovery as d
from . import peer_review as peers
from . import underwriting as u
from .checkpoints import checkpoint

RULES = json.loads(Path(__file__).with_name("methodology").joinpath("depth.json").read_text())
AXES = tuple(commercial.AXES)
CONTEXT = re.compile(
    r"технолог|постав|потребител|назначен|эксплуатац|испытан|покупат|издели|проект|заказчи|"
    r"продаж|коррози|производ|выпуск|оператор|эффект|отгруз|покрыт|внедр|operator|customer|"
    r"protect|corrosion|deployed|installed|delivered|used |service|coating|applied",
    re.I,
)
CASE = re.compile(
    r"применен|наработк|скважин|заказч|зафикси|подтвержд|установлен|испытан|внедрен|"
    r"произведен|эксплуатац|операто|installed|results|project|applied|operator|used |"
    r"completed|deployed",
    re.I,
)


def sourced_draft(rule, payload, draft):
    """Only reuse complete writing with in-range citations. Never cache a veto as a draft."""
    if not isinstance(draft, dict) or not isinstance(payload, dict):
        return False
    sources = payload.get("evidence" if rule != "interpret" else "observations", {})

    def cited(item, *fields):
        if not isinstance(item, dict):
            return False
        refs = item.get("refs")
        return bool(
            isinstance(refs, list)
            and 0 < len(refs) <= {"study": 3, "note": 1, "interpret": 2}[rule]
            and all(type(n) is int and n in sources for n in refs)
            and all(isinstance(item.get(k), str) and item[k].strip() for k in fields)
        )

    if rule == "note":
        return cited(draft, "fact", "implication")
    if rule == "interpret":
        return cited(draft, "text")
    answers = draft.get("answers")
    return bool(
        rule == "study" and cited(draft, "finding", "consequence")
        and isinstance(answers, list) and 0 < len(answers) <= 4
        and all(cited(a, "text") and type(a.get("number")) is int
                and a["number"] in payload.get("criteria", {}) for a in answers)
    )


async def ask(client, step, rule, payload, schema, limit):
    prompt = RULES[rule] + "\n" + u.pack(payload)

    async def work():
        return await u.safe(u.query, client, prompt, schema, limit)

    # Evidence is rebuilt for each run. All judges, consistency and final audit run again.
    reuse = rule in ("study", "note", "interpret") and getattr(client, "model", "") == "qwen4"
    return await checkpoint(
        "depth." + step,
        [rule, prompt, schema, limit],
        work,
        reusable=reuse,
        usable=(lambda result: sourced_draft(rule, payload, result)) if reuse else bool,
    )


def pieces(page):
    # Overlapping windows are always contiguous source text.
    body = d.flatten(re.sub(r"<[^>]{1,55}>", " ", page["body"]))
    for m in re.finditer(r"(?:^|(?<=[.!?•])\s+|\s+(?=###))", body):
        start = m.end()
        bit = body[start : start + 480]
        if len(bit) == 480:
            stop = max(bit.rfind(". "), bit.rfind("! "))
            bit = bit[: stop + 1] if stop >= 185 else bit.rsplit(" ", 1)[0]
        if len(bit) > 78 and not search.NOISE.search(bit) and not d.BAD.search(bit):
            yield dict(place=page["place"] or d.deep.host(page["url"]), url=page["url"], quote=bit)


def nameset(p):
    return [
        x
        for x in (p.get("legal"), p.get("brand"), p.get("domain", "").split(".")[0])
        if x and len(x) > 3
    ]


def contains(text, words):
    return any(re.search(r"(?<!\w)" + re.escape(w) + r"(?![а-яa-z])", text, re.I) for w in words)


def choose(ranked, n):
    out = []
    for _, item in sorted(ranked, key=lambda a: -a[0]):
        words = set(item["quote"].lower().split())
        if any(
            len(words & set(r["quote"].lower().split())) / max(len(words), 1) > 0.67 for r in out
        ):
            continue
        out.append(item)
        if len(out) == n:
            break
    return out


def pool(web, prior):
    if not web:
        return {}, []
    p = web["topic"]
    names = nameset(p)
    marks = [x["mark"] for x in web.get("marks", {}).values()]
    known = defaultdict(list)
    for row in prior.get("named", []):
        for x in row["matched"]:
            if peers.supplier_url(x["source"], p) and x["domain"] not in {
                "handle.net",
                "archive.org",
            }:
                known[x["domain"]].append((9, x["source"]))
    articles = []
    vendor = {}
    for page in web["pages"]:
        dom = d.deep.publisher(page["url"])
        if not search.allowed(page, p):
            continue
        body = page["body"]
        title = page["place"]
        tag = next((x for x in marks if contains(body, [x])), None)
        own = contains(body, names)
        parts = list(pieces(page))
        if not parts:
            continue
        if own or (tag and dom not in known):
            key = names if own else [tag]
            ranked = []
            for ref in parts:
                s = ref["quote"]
                score = (
                    5 * contains(s, key)
                    + len(set(CASE.findall(s)))
                    + 2 * bool(re.search(r"\d{2,4}\s*(?:сут|дн|скваж|час|%|day|well)", s, re.I))
                )
                if score and not re.search("литератур|references|doi.org|ссылк", s, re.I):
                    ranked.append((score, ref))
            refs = choose(ranked, 5)
            if refs and any(contains(r["quote"], key) for r in refs):
                articles.append((max(v[0] for v in ranked), dom, "project" if own else tag, refs))
            if own:
                continue
        if not peers.supplier_url(dict(url=page["url"], title=title), p):
            continue
        if dom.endswith((".gov.ua", ".edu", ".edu.ru")):
            continue
        if dom in {"gov.ua", "handle.net", "archive.org", "researchgate.net", "cyberleninka.ru"}:
            continue
        if dom not in known and page["kind"] not in ("catalog", "offer", "customer"):
            continue
        if not search.applicable(title + " " + body[:1000], p):
            continue
        if dom not in known and re.search(
            r"диссертац|введение|автореферат|выпуск журн|abstract|техническое задание",
            title + " " + body[:560],
            re.I,
        ):
            continue
        t = d.Topic(ru=p["topic"], en=p["en"])
        for x in parts:
            s = x["quote"]
            if not search.applicable(s + " " + title, p) and not tag:
                continue
            acronyms = re.findall(r"\b[А-ЯЁA-Z]{3,}\b", p["topic"] + " " + p["en"])
            precise = contains(title + " " + s, acronyms)
            if dom not in known and acronyms and not precise:
                continue
            val = (
                1.6 * precise
                + d.deep.relevance(t, s)
                + 0.4 * d.deep.relevance(t, title)
                + 0.11 * len(set(CONTEXT.findall(s)))
                + 0.4 * bool(tag and contains(s, [tag]))
            )
            if val > 0.42:
                vendor.setdefault(dom, []).append((val, x))
    vendors = {}
    for dom, raw in known.items():
        vendors[dom] = choose(raw + vendor.pop(dom, []), 6)
    for dom, raw in sorted(vendor.items(), key=lambda z: -max(q[0] for q in z[1])):
        if len(vendors) >= 7:
            break
        vendors[dom] = choose(raw, 5)
    papers = {}
    for _, domain, subject, refs in sorted(articles, key=lambda z: -z[0]):
        papers.setdefault((domain, subject), (subject, refs))
    return vendors, list(papers.values())[:6]


def project_docs(docs, p):
    scored = []
    for doc in docs[:3]:
        for x in doc["pages"][:60]:
            s = d.flatten(x["text"])
            if not s:
                continue
            if re.search(r"конкурент|сравнени[ея] с аналог", s[:160], re.I):
                continue
            weight = (
                len(set(CONTEXT.findall(s)))
                + 3 * search.applicable(s, p)
                + 8 * (x["number"] == p["slide"] and doc == docs[0])
            )
            for i in range(0, min(len(s), 1650), 510):
                text = s[i : i + 580]
                if len(text) < 40 or len(re.findall(r"\d+", text)) > 22:
                    continue
                score = (
                    weight
                    + 0.7 * len(set(CONTEXT.findall(text)))
                    + 2 * bool(commercial.SIGNALS.search(text))
                )
                scored.append(
                    (
                        score,
                        dict(
                            file=doc["name"],
                            part=x["number"],
                            place=f"Стр. {x['number']}",
                            quote=text,
                        ),
                    )
                )
    return choose(scored, 12)


def insight_text(value):
    """Normalise presentation only. Never remove digits inside a claim or add content."""
    if not isinstance(value, str):
        return ""
    text = " ".join(value.split())
    # Only treat numbering as formatting when there is a sequence of list items.
    if re.match(r"1[.)]\s+", text) and re.search(r"(?<=[.!?])\s+2[.)]\s+", text):
        text = re.sub(r"^1[.)]\s+", "", text)
        text = re.sub(r"(?<=[.!?])\s+2[.)]\s+", " ", text, count=1)
    return text


def supported_insight(text, rows):
    """Check claims against the cited observations. The local judge assesses meaning."""
    if not text or d.BAD.search(text) or not rows:
        return False
    refs = [dict(quote=r["text"]) for r in rows]
    # The number checker operates on passages. Keep the whole conclusion for the judge.
    parts = re.split(r"(?<=[.!?])\s+(?=[А-ЯЁA-Z])", text) if len(text) > 500 else [text]
    return u.grounded(parts, refs)


async def prepare_insight(client, key, text, rows):
    """Repair accidental language switches locally, preserving every other word and citation."""
    if not supported_insight(text, rows):
        return ""
    proof = " ".join(r["text"] for r in rows)
    parts = re.split(r"([\u3400-\u9fff]+)", text)
    missing = {f"word{i}": parts[i] for i in range(1, len(parts), 2) if parts[i] not in proof}
    if not missing:
        return text
    translations = await ask(
        client, f"translate.{key}", "translate_insertions", dict(text=text, fragments=missing),
        d.fields(**dict.fromkeys(missing, d.STRING)), 180,
    )
    for k in missing:
        value = translations.get(k)
        if not isinstance(value, str) or not re.fullmatch(r"[а-яёА-ЯЁ -]+", value.strip()):
            return ""
        parts[int(k[4:])] = " " + value.strip() + " "
    repaired = re.sub(r"\s+([,.!?])", r"\1", " ".join("".join(parts).split()))
    return repaired if supported_insight(repaired, rows) else ""


def text_ok(txt, refs):
    if not isinstance(txt, str) or not 22 <= len(txt) <= 480 or d.BAD.search(txt):
        return False
    if re.search(r"https?://|\[|\]|[\u3400-\u9fff]|[а-яё][a-z]+[а-яё]", txt):
        return False
    proof = " ".join(x["quote"] for x in refs)
    return (
        u.grounded([txt], refs)
        and u.validates_names(txt, proof)
        and all(w.lower() in proof.lower() for w in re.findall("[A-Za-z]{3,}", txt))
    )


def select(refs, n):
    return refs[n - 1] if type(n) is int and 0 < n <= len(refs) else None


def candidate(obj, site, project, domain, p):
    if not isinstance(obj, dict):
        return
    pairs = {}
    for axis in AXES:
        ids = obj.get(axis)
        if not isinstance(ids, dict):
            continue
        left = select(project, ids.get("p"))
        right = select(site, ids.get("s"))
        if not right or (not left and axis != "deployment"):
            continue
        if not commercial.admissible(axis, (left or {}).get("quote", ""), right["quote"]):
            continue
        if axis == "deployment":
            name = obj.get("customer")
            if (
                not isinstance(name, str)
                or not 3 <= len(name) <= 90
                or name not in right["quote"]
                or not re.search("[А-ЯЁA-Z]", name)
            ):
                continue
        pairs[axis] = [left or {}, right]
    if "product" not in pairs:
        return
    ref = pairs["product"][1]
    name = obj.get("name")
    if (
        not isinstance(name, str)
        or not 3 <= len(name) <= 70
        or name.casefold() not in (ref["place"] + " " + ref["quote"]).casefold()
    ):
        name = domain
    if d.self_match(p, ref["url"], name) or not text_ok(obj.get("text"), [ref]):
        return
    return dict(name=name, domain=domain, pairs=peers.aligned(pairs, domain), text=obj["text"])


def grade(item, decision):
    if not isinstance(decision, dict) or decision.get("product") is not True:
        return
    pairs = {k: v for k, v in item["pairs"].items() if decision.get(k) is True}
    category = "technical"
    if decision.get("same") is True and "buyers" in pairs:
        category = "direct" if set(pairs) == set(AXES) else "likely"
    return dict(item, pairs=pairs, category=category)


def pdesc(web, project):
    p = web["topic"]
    return dict(
        category=p["ru"],
        purpose=p["en"],
        project_ids=[i for i, row in enumerate(project, 1) if row["part"] == p.get("slide")],
    )


async def research(client, docs, web, prior, progress, *, prefix="", suppliers=None):
    vendors, papers = pool(web, prior) if suppliers is None else (suppliers, [])
    if not web:
        return dict(items=[], cases=[])
    project = project_docs(docs, web["topic"])
    found = []
    pair = d.fields(p=d.INT, s=d.INT)
    obj = d.fields(name=d.STRING, text=d.STRING, customer=d.STRING, **dict.fromkeys(AXES, pair))
    check = d.fields(same={"type": "boolean"}, **dict.fromkeys(AXES, {"type": "boolean"}))
    from . import report_schedule, review_parallel

    async def compare(start):
        subset = list(vendors)[start : start + 2]
        progress(
            "Сопоставляем условия поставки и реальное применение · "
            f"{min(start + 2, len(vendors))} из {len(vendors)}"
        )
        payload = dict(
            product=pdesc(web, project),
            project={i: x["quote"] for i, x in enumerate(project, 1)},
            suppliers={
                k: {i: [x["place"], x["quote"]] for i, x in enumerate(vendors[k], 1)}
                for k in subset
            },
        )
        out = await ask(
            client,
            f"{prefix}match.{start}",
            "compare",
            payload,
            d.fields(**dict.fromkeys(subset, obj)),
            1060,
        )
        tests = {}
        for dom in subset:
            if x := candidate(out.get(dom), vendors[dom], project, dom, web["topic"]):
                tests[dom] = x
        if not tests:
            return []
        verdict = await ask(
            client,
            f"{prefix}compare.{start}",
            "verify_pair",
            tests,
            d.fields(**dict.fromkeys(tests, check)),
            560,
        )
        return [ok for k, x in tests.items() if (ok := grade(x, verdict.get(k)))]

    async def article(job):
        i, (tag, refs) = job
        progress(f"Читаем публикацию о применении продукта · {i + 1} из {len(papers)}")
        labels = nameset(web["topic"]) if tag == "project" else [tag]
        out = await ask(
            client,
            f"{prefix}article.{i}",
            "external",
            dict(subject=labels, passages={j: x["quote"] for j, x in enumerate(refs, 1)}),
            d.fields(
                text=d.STRING, limit=d.STRING, refs={"type": "array", "items": d.INT, "maxItems": 2}
            ),
            520,
        )
        cited = [select(refs, idx) for idx in out.get("refs", []) if type(idx) is int]
        text = out.get("text", "")
        limit = out.get("limit", "")
        if (
            not cited
            or len(cited) > 2
            or not all(cited)
            or not text_ok(text, cited)
            or not any(contains(x["quote"], labels) for x in cited)
            or not isinstance(limit, str)
            or len(limit) > 220
            or re.search(r"\d|https?:|[\[\]]", limit)
        ):
            return None
        verdict = await ask(
            client,
            f"{prefix}article_check.{i}",
            "external_check",
            dict(subject=labels, text=text, limit=limit, sources=[x["quote"] for x in cited]),
            d.fields(accepted={"type": "boolean"}),
            150,
        )
        if verdict.get("accepted") is True:
            return dict(subject=tag, text=text, limit=limit, sources=cited)
        return None

    offsets = range(0, len(vendors), 2)
    if report_schedule.continuity():
        async def inspect(job):
            kind, value = job
            return await (compare(value) if kind == "vendor" else article(value))

        jobs = [("vendor", i) for i in offsets] + [("article", x) for x in enumerate(papers)]
        rows = await review_parallel.ordered(jobs, inspect)
        batches, articles = rows[:len(offsets)], rows[len(offsets):]
    elif report_schedule.compact():
        batches = await review_parallel.ordered(offsets, compare)
        articles = await review_parallel.ordered(enumerate(papers), article)
    else:
        batches = [await compare(i) for i in offsets]
        articles = [await article(job) for job in enumerate(papers)]
    for batch in batches:
        found.extend(batch)
    cases = [row for row in articles if row]
    return dict(items=found, cases=cases, domains=list(vendors), papers=len(papers))


EVENT = re.compile(
    r"поставил|поставлен|заключен|заключён|поставк\w+ в|внедр[её]н|реализова|заказчик|"
    r"испытания проведены|испытаны|прошли испытан|awarded|contract to|delivered|installed|"
    r"deployed|selected|field trial",
    re.I,
)


def contracts(item, extra, profile):
    ranked = []
    host = item["domain"]
    labels = [x for x in [host.split(".")[0], item["name"]] if len(x) >= 3]
    for page in extra.get("pages", []):
        if page["source"] != host:
            continue
        own = d.deep.publisher(page["url"]) == host
        for part in pieces(page):
            text = part["quote"]
            if not EVENT.search(text) or not search.applicable(text, profile):
                continue
            mention = contains(text, labels)
            if not own and not mention:
                continue
            val = (
                3 * mention
                + 2 * bool(re.search(r"\d{2,}", text))
                + len(set(EVENT.findall(text)))
                + 2 * bool(EVENT.search(text[:93]))
            )
            ranked.append((val, part))
    return choose(ranked, 5)


async def applications(client, peers, extra, web, progress):
    from . import review_parallel

    if not extra:
        return []

    async def examine(item):
        refs = contracts(item, extra, web["topic"])
        if not refs:
            return None
        host = item["domain"]
        progress("Сверяем сведения о заказах · " + host)
        scope = dict(domain=host, name=item["name"], product=item["pairs"]["product"][1]["quote"])
        picked = await ask(
            client,
            "order." + host,
            "delivery",
            dict(scope, excerpts={i: x["quote"] for i, x in enumerate(refs, 1)}),
            d.fields(status=d.STRING, mark=d.STRING, text=d.STRING, ref=d.INT),
            460,
        )
        ref = select(refs, picked.get("ref"))
        kind = picked.get("status")
        mark = picked.get("mark")
        if (
            not ref
            or kind not in ("award", "trial", "delivered")
            or not isinstance(mark, str)
            or len(mark.strip()) < 3
        ):
            return None
        check = ref
        if not re.search("[а-яё]", ref["quote"], re.I):
            clean = re.sub(
                r"\b(\d{1,3}),(\d{3})(?= (?:ft|pieces|units|tons|tonnes)\b)", r"\1 \2", ref["quote"]
            ).replace("™", "")
            check = dict(ref, quote=clean)
        if mark not in ref["quote"] or not text_ok(picked.get("text"), [check]):
            return None
        if (
            kind == "delivered"
            and re.search(r"испытани|испытан[а-я]+|пилот", picked["text"], re.I)
            and re.search(r"испытания проводились|прошли испытания", ref["quote"], re.I)
        ):
            kind = "trial"
            picked = dict(picked, status=kind)
        if kind == "award" and not re.search(
            r"контракт|выиграл|заключ[её]н|awarded|contract to", ref["quote"], re.I
        ):
            return None
        if kind == "delivered" and not re.search(
            r"поставлен|поставил|внедр[её]н|delivered|installed|deployed", ref["quote"], re.I
        ):
            return None
        accepted = await ask(
            client,
            "order_check." + host,
            "verify_delivery",
            dict(scope, event=picked, source=ref),
            d.fields(accepted={"type": "boolean"}),
            160,
        )
        if accepted.get("accepted") is True:
            return dict(
                domain=host,
                status=kind,
                text=picked["text"],
                sources=[ref],
                supplier=d.deep.publisher(ref["url"]) == host,
            )
        return None

    orders = await review_parallel.independent(peers["items"], examine)
    return [o for o in orders if o]


def buyer_segment(text):
    if re.search(r"guests|участник\w* выстав|гост[ия]|делегац|на выставке", text, re.I):
        return False
    return bool(
        re.search(
            r"заказчик|предприяти|отрасл|оператор|добывающ|добыч|нефтян|скважин|клиент|"
            r"компани|потребител|пользовател|производител|покупател|поставля|завод|"
            r"месторожден|комбинат|operator|customer|buyer|client|producers?|industr(?:ies|y)|"
            r"downhole|oilfield",
            text,
            re.I,
        )
    )


def alternatives(data, old, items):
    """Reuse complete records, never combine claims from separate products."""
    ranks = list(peers.LABELS)
    rows = peers.comparison(data, dict(items=items))
    offers = {}
    for x in [*old, *rows]:
        host = x["domain"]
        if "buyers" in x["pairs"] and not buyer_segment(x["pairs"]["buyers"][1]["quote"]):
            pairs = {k: v for k, v in x["pairs"].items() if k != "buyers"}
            x = dict(
                x,
                category="technical",
                label=peers.LABELS["technical"],
                pairs=pairs,
                gaps=[
                    "взаимозаменяемость",
                    *[v.lower() for k, v in commercial.AXES.items() if k not in pairs],
                ],
            )
        offer = x["pairs"]["product"][1]
        if x["name"] == host and "::" in offer.get("place", ""):
            last = offer["place"].rsplit("::", 1)[-1].strip()
            if (
                re.fullmatch(r"[a-zа-яёA-ZА-ЯЁ-]{3,30}", last, re.I)
                and last.casefold() in host.casefold()
            ):
                x = dict(x, name=last)

        def rank(v):
            return ranks.index(v["category"]), -len(v["pairs"]), v["name"] == host

        if host not in offers or rank(x) <= rank(offers[host]):
            offers[host] = x
    return sorted(offers.values(), key=lambda x: (ranks.index(x["category"]), -len(x["pairs"])))


def unconfirmed_offers(data, included):
    """Separate leads from verified offers. An archived mention never proves a sale."""
    seen = set(included)
    intel = data.get("intelligence") or {}
    archive = intel.get("review_sources") or []
    profile = (data.get("company_check") or {}).get("profile") or {}
    for item in (intel.get("commercial") or {}).get("items", []):
        domain = item.get("domain")
        ref = item.get("source") or {}
        url = ref.get("url") or ""
        quote = ref.get("quote") or ""
        if (item.get("status") != "review" or not domain or domain in seen
                or not d.source_url(url) or d.deep.publisher(url) != domain
                or not 30 <= len(quote) <= 480 or d.BAD.search(quote)
                or commercial.OFF_TOPIC.search(quote) or domain == profile.get("domain")
                or any(x.get("state") == "different" for x in item.get("evidence", []))):
            continue
        if not any(r.get("kind") == "offer" and r.get("url") == url
                   and quote in (r.get("quotes") or []) for r in archive):
            continue
        seen.add(domain)
        yield dict(
            lead_only=True, title=f"Кандидат для проверки · {domain}",
            text="Нужно сверить назначение продукта и покупателей. "
                 "Источник пока не подтверждает прямую конкуренцию.",
            sources=[dict(place=domain, url=url, quote=quote)],
        )


def trial_notices(peers, extra, web):
    """Report a vendor's own test literally; never infer a delivery from it."""
    if not extra or not web:
        return []
    items = {x["domain"]: x for x in peers["items"]}
    result = {}
    for page in extra.get("pages", []):
        domain = page["source"]
        if domain not in items or d.deep.publisher(page["url"]) != domain:
            continue
        if not search.allowed(page, web["topic"]):
            continue
        body = d.flatten(page["body"])
        trial = re.search(
            r"\b(?:[Оо]пытно-промысловые |[Пп]олевые )?[Ии]спытания (?:проводились|длились) "
            r"\d{1,4} (?:суток|дней|часов)(?: и завершились успешно)?\.",
            body,
        )
        if not trial:
            continue
        excerpt = body[max(0, trial.start() - 1080) : trial.end()]
        # Require the same specific object on the offer and the test page.
        product = items[domain]["pairs"]["product"][1]["quote"]
        shared = set(re.findall(r"\b[А-ЯЁ]{3,6}\b", web["topic"]["topic"]))
        if not any(
            contains(product, [w]) and contains(excerpt, [w]) and contains(page["place"], [w])
            for w in shared
        ):
            continue
        if not re.search("клиент|компани|заказчик|предприяти", excerpt, re.I):
            continue
        if not 12 <= len(page["place"]) <= 125 or search.NOISE.search(page["place"]):
            continue
        start = max(0, trial.start() - 530)
        start = body.find(". ", start, trial.start()) + 2
        if start < 2:
            start = trial.start()
        citation = body[start : trial.end()]
        if search.NOISE.search(citation) or not contains(citation, shared):
            continue
        result[domain] = dict(
            domain=domain,
            status="trial",
            supplier=True,
            text=page["place"].strip(". ")
            + ". По данным поставщика, "
            + trial[0][0].lower()
            + trial[0][1:],
            sources=[dict(url=page["url"], quote=citation, place=page["place"])],
        )
    return list(result.values())


def vendor_identity(item, notice):
    """Use a quoted division only when the supplier's own product URL also identifies it."""
    from urllib.parse import urlsplit

    from .team_search import latin

    host = item["domain"]
    if item["name"] != host or not notice.get("supplier") or host != notice["domain"]:
        return
    ref = notice["sources"][0]
    if d.deep.publisher(ref["url"]) != host:
        return
    hostname = urlsplit(item["pairs"]["product"][1]["url"]).hostname or ""
    if not hostname.endswith("." + host):
        return
    label = hostname.split(".")[0]
    if label in {"www", "app", "shop", "store", "news"}:
        return
    title = ref.get("place") or ""
    match = re.search(
        r"(?:дивизион|компания|производитель|группа компаний)\s+«([а-яёA-Z -]{3,48})»", title, re.I
    )
    if not match or latin(match[1].split()[0]) != label:
        return
    item.update(name=match[1], identity=dict(ref, quote=title))


async def grouped(client, prefix, rule, inputs, schema, limit):
    """Batch independent short drafts. Each section gets a disjoint range of source IDs."""
    from copy import deepcopy

    from . import report_schedule, review_parallel

    async def single(key):
        reply = await ask(client, prefix + "." + key, rule, inputs[key], schema, limit)
        return reply if isinstance(reply, dict) else {}

    keys = list(inputs)
    if not report_schedule.ledger():
        return dict(zip(keys, await review_parallel.ordered(keys, single), strict=True))
    field = "observations" if rule == "interpret" else "evidence"
    groups = []
    part = []
    size = 0
    for key in keys:
        chars = len(u.pack(inputs[key]))
        if part and (len(part) == 3 or size + chars > 23000):
            groups.append(part)
            part, size = [], 0
        part.append(key)
        size += chars
    if part:
        groups.append(part)

    async def prepare(group):
        if len(group) == 1:
            return {group[0]: await single(group[0])}
        data, types, sources = {}, {}, {}
        serial = 0
        for key in group:
            ids = {}
            for n in inputs[key][field]:
                serial += 1
                ids[serial] = n
            sources[key] = ids
            data[key] = dict(inputs[key])
            data[key][field] = {i: inputs[key][field][n] for i, n in ids.items()}
            types[key] = deepcopy(schema)
            types[key]["properties"]["refs"]["items"] = dict(d.INT, enum=list(ids))
        prompt = (
            RULES[rule] + "\nКаждый раздел независим. Используй только номера его источников. "
            "Для каждого раздела верни отдельный ответ. Если основания нет, верни пустой "
            "список refs. Сохрани суммы, периоды и единицы.\n" + u.pack(data)
        )
        shape = d.fields(**types)
        tokens = min(limit * len(group), 1600)

        async def generate():
            return await u.safe(u.query, client, prompt, shape, tokens)

        result = await checkpoint(
            "depth." + prefix + "." + ".".join(group), [prompt, shape, tokens], generate,
            usable=lambda x: isinstance(x, dict) and x.keys() == types.keys(),
        )
        mapped = {}
        for key in group:
            raw = result.get(key) if isinstance(result, dict) else None
            refs = raw.get("refs") if isinstance(raw, dict) else None
            if (not isinstance(refs, list)
                    or any(type(i) is not int or i not in sources[key] for i in refs)
                    or len(refs) != len(set(refs))):
                mapped[key] = await single(key)
            else:
                mapped[key] = dict(raw, refs=[sources[key][i] for i in refs])
        return mapped

    replies = await review_parallel.ordered(groups, prepare)
    return {k: val for group in replies for k, val in group.items()}
