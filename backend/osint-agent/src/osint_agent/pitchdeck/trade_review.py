"""Follow the buyer's evidence. Supplier pages and a tender are not receipts."""

import json
import re
from collections import Counter
from pathlib import Path

from . import depth_peers as dp
from . import depth_search as search
from . import discovery as d
from . import underwriting as u
from .checkpoints import checkpoint
from .project_form import fingerprint

RULES = json.loads(Path(__file__).with_name("methodology").joinpath("trade.json").read_text())
EVENTS = {
    "paid": r"оплатил[аи]? |оплачен[аоы]? |плат[её]ж поступил|payment received|has paid",
    "delivered": (
        r"поставил[аи]? |поставлен[аоы]? |отгрузил|отгружен|принял[аи]? |акт при[её]мки "
        r"подписан|delivered|shipment received"
    ),
    "use": (
        r"внедрили|внедр[её]н|примени[лт]|использовал|применя[ел]|эксплуатиру|установлен|"
        r"installed|has applied|deployed|used in"
    ),
    "trial": r"испытан|пилот|опытн\w* эксплуатац|апробац|полев\w+ тест|trial|pilot|testing|tested",
    "award": r"победител|заключил|заключ[её]н|получил заказ|awarded|contracted",
    "requirement": (
        r"техническое задание|требования к|или аналог|должен обеспеч|предмет закупки|предмет "
        r"договора|тендер|запрос предложений"
    ),
    "pricing": (
        r"ценообразовани|формировани\w+ цен|структур\w+ стоимост|оценке стоимости|стоимость "
        r"зависи|зависи\w+ от объ[её]ма"
    ),
}
PATTERNS = {k: re.compile(v, re.I) for k, v in EVENTS.items()}
OWNER = re.compile(
    r"заказчик|в компании|филиал|пресс-служб\w*|оператор|[АО]{2,3} [«\"]|buyer|operator|customer",
    re.I,
)
TERMS = re.compile(
    r"гаранти|при[её]мк|накладн|сертификат|транспортом|мощност|погонных|срок поставки|"
    r"парти[ия]|стоимост|цен[уыа]|рубл|тонн|contract price|per ton",
    re.I,
)
PR = re.compile(
    r"реклам|по материалам поставщика|наша компания|наша продукция|наши решения|press release "
    r"provided by|предоставлен\w* производител",
    re.I,
)
NON_SALE = re.compile(
    r"планиру|намечен|ожидает|не постав|не опла|тендер|должен|в случае|намерен|предстоит|"
    r"заявк|поставит\b|будет постав|not delivered|will deliver|intends to",
    re.I,
)
SALE = re.compile(
    r"продал[аи]? |поставил[аи]? |поставлен[аоы]? |оплачен[аоы]? |при[её]мка состоялась|"
    r"подтверждена поставка|закупил[аи]? |купил[аи]? |отгрузил",
    re.I,
)
LABELS = dict(
    paid="Оплата",
    delivered="Поставка",
    use="Применение",
    trial="Испытания",
    award="Заказ",
    requirement="Условия закупки",
    pricing="Как сравнивать цены",
)
BOOL = {"type": "boolean"}
SCHEMA = d.fields(
    kind=dict(d.STRING, enum=[*EVENTS, "skip"]),
    buyer=d.STRING,
    text=d.STRING,
    refs={"type": "array", "items": d.INT, "maxItems": 4},
)


async def ask(client, stage, key, payload, schema, limit):
    async def work():
        return await u.safe(u.query, client, RULES[key] + "\n" + u.pack(payload), schema, limit)

    return await checkpoint("trade." + stage, [RULES[key], payload, schema], work, usable=bool)


def excerpts(page, names):
    """Use consecutive text including buyer, product and performance terms, even in tables."""
    s = page["body"]
    ranked = []
    # Keep a clean sentence after a filtered phone, standard number or navigation link.
    starts = set(range(0, len(s), 360))
    for m in d.BAD.finditer(s):
        starts.add(m.end())
    for m in re.finditer(
        r"(?i)\b(?:при оценке стоимости|при выполнении работ|нанесение |производственная "
        r"мощность|по сообщению|по данным)\b",
        s,
    ):
        starts.add(m.start())
    for start in sorted(starts):
        bit = s[start : start + 520]
        if bad := d.BAD.search(bit):
            bit = bit[: bad.start()]
        if len(bit) < 55 or search.NOISE.search(bit) or d.BAD.search(bit):
            continue
        scores = sum(1 for pat in PATTERNS.values() if pat.search(bit))
        score = (
            5 * dp.contains(bit, names)
            + 2 * bool(OWNER.search(bit))
            + min(4, len(set(TERMS.findall(bit))))
            + 2 * scores
        )
        if start == 0:
            score += 3
        if PATTERNS["pricing"].search(bit):
            score += 12 if "при оценке стоимости" in bit.lower() else 6
        if re.search(r"\d\s*(?:погонных |тонн|мес\.|руб\.|суток|дней)|или аналог", bit, re.I):
            score += 4
        if score:
            ranked.append(
                (
                    score,
                    dict(
                        url=page["url"],
                        quote=bit,
                        place=page["place"] or d.deep.publisher(page["url"]),
                    ),
                )
            )
    return dp.choose(ranked, 8)


def shortlist(pages, p, items):
    targets = dp.nameset(p)
    peers = [x["name"] for x in items if x["name"] != x["domain"] and len(x["name"]) >= 3]
    ranked = []
    for page in pages:
        if not search.allowed(page, p):
            continue
        host = d.deep.publisher(page["url"])
        if host in {x["domain"] for x in items}:
            continue
        body = page["body"]
        title = page["place"]
        if not search.applicable(body, p) or re.search(
            "ваканси|диссертац|дипломн|бакалавр|магистерск|шаблон|резюме", title, re.I
        ):
            continue
        own = dp.contains(body, targets)
        names = [name for name in peers if dp.contains(body, [name])]
        types = {k for k, pat in PATTERNS.items() if pat.search(body)}
        if not types:
            continue
        named = bool(OWNER.search(body))
        if (
            own
            and "requirement" in types
            and re.search(r"техническое задание|или аналог", body, re.I)
        ):
            group = "spec"
        elif "pricing" in types and re.search("структур|параметр|влия", body, re.I):
            group = "price"
        elif own and named:
            group = "buyer"
        elif names:
            group = "peer"
        elif own:
            group = "brand"
        elif (
            "requirement" in types
            and named
            and TERMS.search(body)
            and re.search("закупк|тендер|заявк|задание|контракт", title, re.I)
        ):
            group = "tender"
        else:
            continue
        rank = (
            6 * bool(re.search("филиал|сообщает|пресс-служб|подписан", body, re.I))
            + 4 * bool(types & {"paid", "delivered"})
            + 2 * bool(TERMS.search(body))
            + 3 * bool(re.search("результат|месторождени|испытали|поступил", body, re.I))
        )
        if re.search(r"по сообщени|об этом сообщает|по информации", body, re.I):
            rank += 8
        if page.get("opened"):
            rank += 10
        if group == "price":
            rank += 9 * bool(re.search("при оценке стоимости|опроса|интервью", body, re.I))
        ranked.append((rank, group, page, targets + names))
    used = set()
    counts = Counter()
    for _, group, page, names in sorted(ranked, key=lambda item: -item[0]):
        host = d.deep.publisher(page["url"])
        if (group, host) in used or counts[group] >= dict(
            buyer=2, spec=1, price=1, peer=2, brand=1, tender=1
        )[group]:
            continue
        refs = excerpts(page, names)
        if not refs:
            continue
        if group in {"buyer", "peer", "spec", "brand"} and not any(
            dp.contains(r["quote"], names) for r in refs
        ):
            continue
        used.add((group, host))
        counts[group] += 1
        yield (
            group,
            [dict(v, retrieved="original" if page.get("opened") else "index") for v in refs],
        )


def concise(text):
    """Retain complete findings only; the trimmed text still goes through both verifiers."""
    if not isinstance(text, str) or len(text) <= 335:
        return text
    if re.search(
        r"\b(?:однако|кроме|исключая|лишь|только при|если|но |при условии|без уч[её]та|при "
        r"этом|ограничен|не (?!менее |более ))",
        text,
        re.I,
    ):
        return text
    stops = [
        m.start()
        for m in re.finditer(
            r"(?<=\.) (?=[А-ЯЁA-Z])|, (?=гарантийный срок|а также|наибольший|максимальный)|; ", text
        )
        if 160 <= m.start() <= 365
    ]
    if not stops:
        return text
    return text[: max(stops)].rstrip(".") + "."


def accept(raw, refs):
    if not isinstance(raw, dict) or not isinstance(raw.get("refs"), list):
        return
    ids = raw["refs"]
    if not 1 <= len(ids) <= 4 or any(type(i) is not int or not 1 <= i <= len(refs) for i in ids):
        return
    used = [refs[i - 1] for i in dict.fromkeys(ids)]
    if len({s["url"] for s in used}) != 1:
        return
    q = " ".join(x["quote"] for x in used)
    kind = raw.get("kind")
    buyer = raw.get("buyer")
    text = concise(raw.get("text"))
    if (
        not isinstance(kind, str)
        or kind not in PATTERNS
        or not PATTERNS[kind].search(q)
        or not dp.text_ok(text, used)
    ):
        return
    if not isinstance(buyer, str) or (
        buyer and (not 3 <= len(buyer) <= 82 or buyer.lower() not in q.lower())
    ):
        return
    if kind in {"paid", "delivered", "use", "award", "requirement"} and not buyer:
        return
    if kind in {"paid", "delivered", "use"} and (
        NON_SALE.search(q) or re.search("пилот|испытани|trial|pilot", q, re.I)
    ):
        return
    if (
        kind == "trial"
        and SALE.search(text)
        and (
            not PATTERNS["delivered"].search(q)
            or not PATTERNS["trial"].search(text)
            or re.search("оплат|контракт|купил", text, re.I)
        )
    ):
        return
    if kind not in {"paid", "delivered", "trial"} and SALE.search(text):
        return
    if kind in {"requirement", "award"} and not TERMS.search(q):
        return
    if kind in {"paid", "delivered"} and (
        not PATTERNS[kind].search(text)
        or not any(buyer in r["quote"] and PATTERNS[kind].search(r["quote"]) for r in used)
    ):
        return
    if kind == "pricing" and not PATTERNS["pricing"].search(q):
        return
    if kind == "paid" and not PATTERNS["delivered"].search(q):
        return
    return dict(
        kind=kind,
        buyer=buyer,
        text=text.replace("учитываются: ", "учитываются ").replace(
            "п.м/мес", "погонных метров в месяц"
        ),
        sources=used,
    )


async def events(client, web, pages, items, progress, *, prefix=""):
    p = web["topic"]
    short = list(shortlist(pages, p, items))
    from . import review_parallel

    async def examine(job):
        n, (role, refs) = job
        progress(f"Сверяем сведения о покупателях и поставках · {n} из {len(short)}")
        payload = dict(
            product=p["topic"],
            document=refs[0]["place"],
            passages=dp.commercial.numbered(refs),
            focus={
                "price": (
                    "Ищите факторы цены по опросу производителей. Сделка не требуется. kind=pricing"
                ),
                "spec": "Только требования заказчика, марка и условия исполнения. kind=requirement",
            }.get(role, "Укажите точную стадию. Дата статьи не равна дате события."),
        )
        if role == "peer":
            ref = refs[0]
            page = next(x for x in pages if x["url"] == ref["url"])
            names = [x["name"] for x in items if dp.contains(page["body"], [x["name"]])]
            if page.get("opened") and names:
                if case := await outcome(client, page, names):
                    return dict(case, role=role)
            return None
        if role == "brand" or (role == "buyer" and refs[0].get("retrieved") != "original"):
            return None
        raw = await ask(client, f"{prefix}event.{n}", "event", payload, SCHEMA, 520)
        if card := accept(raw, refs):
            if role in {"buyer", "spec"} and not dp.contains(card["text"], dp.nameset(p)):
                return None
            if role == "buyer" and not card["buyer"]:
                return None
            if role == "tender" and card["kind"] != "requirement":
                return None
            return dict(card, role=role)
        return None

    cards = await review_parallel.independent(enumerate(short, 1), examine)
    tests = {str(n): card for n, card in enumerate(cards, 1) if card}
    result = []
    for i in range(0, len(tests), 3):
        part = {k: tests[k] for k in list(tests)[i : i + 3]}
        ok = await ask(
            client,
            f"{prefix}events.{i}",
            "check",
            dict(category=p["topic"], events=part),
            d.fields(**dict.fromkeys(part, BOOL)),
            270,
        )
        for k, row in part.items():
            if ok.get(k) is True:
                result.append(row)
    return result


async def originals(pages, p, items):
    """Check primary text separately from the index. Indexed copies cannot prove a sale."""
    import asyncio

    selected = {refs[0]["url"] for _, refs in shortlist(pages, p, items)}
    names = dp.nameset(p)
    for x in pages:
        if len(selected) >= 13:
            break
        if OWNER.search(x["body"]) and dp.contains(x["body"], names):
            selected.add(x["url"])
    gate = asyncio.Semaphore(4)

    async def read(url):
        host = d.deep.publisher(url)
        async with gate:
            doc = await d.limited(d.industry_reader.read, url, host, seconds=10, default={})
            if (
                doc
                and doc.get("pages")
                and search.allowed(doc, p)
                and d.deep.publisher(doc["url"]) == host
            ):
                return d.flatten(" ".join(doc["pages"]))[:54000]
        return ""

    async def lookup():
        urls = sorted(selected)
        return dict(zip(urls, await asyncio.gather(*(read(u) for u in urls)), strict=True))

    checked = await checkpoint(
        "trade.originals", sorted(selected), lookup, usable=lambda result: any(result.values())
    )
    out = []
    for page in pages:
        body = checked.get(page["url"], "")
        if len(body) > 290 and search.applicable(body, p):
            page = dict(page, body=body, sha=fingerprint(body.casefold()), opened=True)
        out.append(page)
    return out


def vendor_quotes(catalog):
    """Match the relevant product, not a component of a different line."""
    from collections import defaultdict

    rows = defaultdict(list)
    p = catalog["topic"]
    for page in catalog["pages"]:
        dom = d.deep.publisher(page["url"])
        if not dp.peers.supplier_url(page, p):
            continue
        for match in re.finditer(r"(?:^|(?<=[.!?;])\s+|\s+-\s+|\s+#\s+)", page["body"]):
            s = page["body"][match.end() : match.end() + 540]
            if bad := d.BAD.search(s):
                s = s[: bad.start()]
            if (
                len(s) < 85
                or search.NOISE.search(s)
                or not search.applicable(s + " " + page["place"], p)
            ):
                continue
            val = (
                3 * search.applicable(s, p)
                + len(set(dp.CONTEXT.findall(s)))
                + 2 * dp.buyer_segment(s)
            )
            if re.search("предназначен|внутренн|обеспечива|защитн|нанесени|решает", s, re.I):
                val += 4
            if re.search("внутренн|назначени", page["place"], re.I):
                val += 2
            rows[dom].append((val, dict(url=page["url"], quote=s, place=page["place"])))
    return {k: dp.choose(v, 7) for k, v in rows.items() if v}


async def offerings(client, docs, catalog, progress):
    evidence = vendor_quotes(catalog)
    if not evidence:
        return [], []
    info = await dp.research(
        client, docs, catalog, {}, progress, prefix="trade.", suppliers=evidence
    )
    tests = {x["domain"]: x for x in info["items"]}
    if not tests:
        return [], []
    ok = await ask(
        client, "verify_offers", "offer_check", tests, d.fields(**dict.fromkeys(tests, BOOL)), 320
    )
    # A rejected product match is still a lead to search in third-party papers.
    # It never enters the validated offers table via this route.
    leads = []
    for host, x in tests.items():
        names = {x["name"]}
        for page in catalog["pages"]:
            if d.deep.publisher(page["url"]) == host:
                names.update(re.findall(r"«([А-ЯЁA-Zа-яёa-z-]{5,32})»", page["place"]))
        leads.extend(dict(name=name, domain=host) for name in sorted(names))
    return [x for k, x in tests.items() if ok.get(k) is True], leads


async def outcome(client, page, targets):
    ranked = []
    for m in re.finditer(r"(?i)(?:^|(?<=[.!?])\s+)", page["body"]):
        bit = page["body"][m.end() : m.end() + 495]
        if len(bit) < 100 or d.BAD.search(bit) or search.NOISE.search(bit):
            continue
        score = 5 * dp.contains(bit, targets) + 4 * bool(PATTERNS["delivered"].search(bit))
        score += 6 * bool(
            re.search("окупаемости|сократились|снизил|payback", bit, re.I) and re.search(r"\d", bit)
        )
        score += 4 * bool(re.search(r"внедрени|в объ[её]ме|эффект", bit, re.I))
        if score:
            ranked.append(
                (score, dict(url=page["url"], quote=bit, place=page["place"], retrieved="original"))
            )
    refs = dp.choose(ranked, 8)
    if not refs or not any(dp.contains(r["quote"], targets) for r in refs):
        return
    raw = await ask(
        client,
        "outcome." + d.deep.publisher(page["url"]),
        "outcome",
        dp.commercial.numbered(refs),
        SCHEMA,
        520,
    )
    card = accept(raw, refs)
    if not card or not dp.contains(card["text"], targets) or not card["buyer"]:
        return
    return card


async def additional_deliveries(client, web, seen, fresh, items, progress):
    """Do not count copies of a press release or an invitation as a second purchase."""
    old = {x["url"] for x in seen}
    p = web["topic"]
    names = dp.nameset(p) + [x["name"] for x in items if x["name"] != x["domain"]]
    pending = []
    for page in fresh:
        if page["url"] in old or not search.applicable(page["body"], p):
            continue
        if not any(PATTERNS[k].search(page["body"]) for k in ("paid", "delivered")):
            continue
        if not dp.contains(page["body"], names):
            continue
        pending.append(page)
    if not pending:
        return []
    pages = await originals(pending, p, items)
    hits = await events(
        client, web, [x for x in pages if x.get("opened")], items, progress, prefix="receipts."
    )
    return [
        x for x in hits if x["kind"] in {"paid", "delivered"} and x["role"] in {"buyer", "peer"}
    ]
