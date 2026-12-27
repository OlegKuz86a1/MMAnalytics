"""Bind a buyer event to a claim without promoting a pilot or a price estimate to a sale."""

import re
from copy import deepcopy

from . import depth_peers as dp
from . import discovery as d
from . import trade_review as review
from . import trade_search as ts
from . import underwriting as u
from .project_form import fingerprint

SHIP = re.compile(
    r"поставк|поставил|отгруз|выру[чк]|плат[её]ж|прода[жл]|продан|купил|внедр|передано|оплат|"
    r"получил",
    re.I,
)
PRICE = re.compile(r"цена|стоимост|дешевле|дороже|\$|руб\w* за", re.I)
CODE = re.compile(r"\b[A-ZА-ЯЁ]{2,9}[- ]?\d+[A-ZА-ЯЁ]?\b")
TEMPLATES = {
    "trial": (
        "Испытания показывают, что заказчик проверял продукт. Объём отгрузок и оплату по ним "
        "нужно сверить отдельно."
    ),
    "requirement": (
        "Заказчик описал требования. Здесь нет подтверждения выбора поставщика или "
        "исполнения заказа."
    ),
    "award": "Здесь подтверждён выбор поставщика. Исполнение и оплату нужно сверить отдельно.",
    "use": (
        "Источник описывает применение продукта. Стоимость сделки и оплату нужно сверить отдельно."
    ),
    "delivered": "Факт поставки и поступление денег требуют разных документов.",
}


def text_of(card):
    return " ".join(x["quote"] for x in card["sources"])


def buyer_overlap(claim, buyer):
    tokens = re.findall("[а-яёa-z0-9]{5,}", buyer.lower())
    return any(
        re.search(r"(?<!\w)" + re.escape(s) + r"(?!\w)", claim, re.I)
        for s in tokens
        if s
        not in {
            "компания",
            "филиал",
            "покупатель",
            "завод",
            "заказчик",
            "предприятие",
            "группа",
            "нефтяная",
        }
    )


def grade(claim, card, answer, profile):
    """Classify a single comparison. Only the original document may support a transaction."""
    quote = text_of(card)
    kind = card["kind"]
    if (
        card.get("role") != "buyer"
        or not dp.contains(quote, dp.nameset(profile))
        or review.PR.search(quote)
        or not all(s.get("retrieved") == "original" for s in card["sources"])
        or any(
            d.deep.publisher(x["url"]) == ts.public.group(profile.get("domain"))
            for x in card["sources"]
        )
    ):
        return "insufficient"
    common = buyer_overlap(claim, card["buyer"])
    if SHIP.search(claim) and not common:
        return "insufficient"
    if kind in {"trial", "award", "requirement", "use"} and SHIP.search(claim):
        return "context" if common else "insufficient"
    if answer.get("outside") is not True or answer.get("matched") is not True:
        return "insufficient"
    if card["buyer"].lower() not in claim.lower():
        return "context" if common else "insufficient"
    if kind in {"paid", "delivered"} and (
        not review.PATTERNS[kind].search(quote)
        or review.NON_SALE.search(quote)
        or not SHIP.search(claim)
        or not any(
            card["buyer"].casefold() in ref["quote"].casefold()
            and review.PATTERNS[kind].search(ref["quote"])
            for ref in card["sources"]
        )
    ):
        return "insufficient"
    if any(code not in quote for code in CODE.findall(claim)):
        return "insufficient"
    if re.search("выручк|оплат|плат[её]ж", claim, re.I) and kind != "paid":
        return "context"
    units = (
        r"(?<!\w)(?:тн|тонн\w*|шт|штук\w*|кг|литр\w*|метр\w*|парти\w*|комплект\w*|баррел\w*|"
        r"млрд|млн|тыс)(?!\w)"
    )
    has_units = all(token in quote.lower() for token in re.findall(units, claim.lower()))
    if (
        answer.get("exact") is True
        and has_units
        and kind in {"paid", "delivered"}
        and common
        and u.grounded([claim], card["sources"])
        and re.search(r"\d", claim)
        and not review.NON_SALE.search(quote)
    ):
        return "confirmed"
    if answer.get("partial") is True and common and kind in {"paid", "delivered"}:
        return "partial"
    return "context" if common else "insufficient"


async def reconcile(client, claims, cards, profile):
    pairs = {}
    for i, claim in enumerate(claims[:12]):
        if claim.get("status") not in {"insufficient", "partial"}:
            continue
        for j, card in enumerate(cards):
            if card["role"] != "buyer":
                continue
            pairs[f"c{i}_{j}"] = dict(claim=claim["claim"], source=card)
    scores = {}
    schema = d.fields(**dict.fromkeys(("matched", "exact", "partial", "outside"), review.BOOL))
    for n in range(0, len(pairs), 4):
        subset = {key: pairs[key] for key in list(pairs)[n : n + 4]}
        result = await review.ask(
            client, f"claims.{n}", "claim", subset, d.fields(**dict.fromkeys(subset, schema)), 440
        )
        for key in subset:
            if isinstance(result.get(key), dict):
                row = pairs[key]
                scores[key] = grade(row["claim"], row["source"], result[key], profile)
    return scores


def dated(card):
    years = re.findall(r"\b(?:19|20)\d{2}\b", text_of(card))
    return years[0] if years and len(set(years)) == 1 and years[0] not in card["text"] else ""


def line(card, origins=(), level=""):
    kind = card["kind"]
    title = review.LABELS[kind]
    quote = text_of(card)
    txt = card["text"]
    if card["role"] == "peer":
        title = "Опыт применения аналога"
        txt += " Эти результаты относятся к условиям испытаний у этого оператора."
    elif kind == "pricing":
        txt += (
            " Для сравнения запросите цены на одинаковую партию по одной спецификации с "
            "доставкой до одной точки."
        )
    elif kind == "requirement":
        if card["sources"][0]["retrieved"] == "index":
            title = "Условия закупки по архивной копии"
            txt += " Оригинал не открылся. Для проверки нужен документ заказчика."
        txt += " " + TEMPLATES[kind]
    elif level == "confirmed":
        title = "Подтверждение поставки"
    elif level == "partial":
        title = "Поставка подтверждена частично"
    elif card["role"] == "buyer" and kind in TEMPLATES:
        if kind == "trial" and re.search(
            "пресс-служба филиала|пресс-служба заказчика", quote, re.I
        ):
            title = "Испытания по сообщению заказчика"
        txt += " " + TEMPLATES[kind]
    if card["role"] == "buyer" and (year := dated(card)):
        title += f" · {year} год"
    if kind == "trial" and level == "context":
        txt = txt.removesuffix(" " + TEMPLATES[kind]) + (
            " Источник подтверждает испытания. Он не подтверждает заявленный объём "
            "отгрузок и оплату."
        )
    return dict(title=title, text=txt, sources=[*card["sources"], *origins])


def bind(data, offers, cards, scores, stats):
    claims = (data.get("claim_check") or {}).get("items", [])
    return dict(
        policy=2,
        offers=offers,
        events=cards,
        scores=scores,
        stats=stats,
        method=fingerprint(review.RULES),
        claims=fingerprint(claims),
    )


def insert(ch, data, trade):
    claims = (data.get("claim_check") or {}).get("items", [])
    if not trade or fingerprint(claims) != trade.get("claims"):
        return
    rows = []
    seen = set()
    for j, event in enumerate(trade["events"]):
        kind = event["kind"]
        role = event["role"]
        target = (
            "market"
            if role == "peer"
            else "business"
            if kind in {"pricing", "requirement"}
            else "traction"
        )
        if target != ch["id"]:
            continue
        key = event["buyer"].casefold(), kind
        if key in seen:
            continue
        seen.add(key)
        level = ""
        refs = []
        for i, item in enumerate(claims):
            label = trade["scores"].get(f"c{i}_{j}")
            if label in ("confirmed", "partial", "context") or (
                kind == "pricing" and PRICE.search(item["claim"])
            ):
                refs = [s for s in item.get("refs", []) if s.get("file")][:1]
                level = label
                break
        if role == "buyer" and not level and kind in {"delivered", "paid"}:
            continue
        rows.append(line(event, refs, level))
    if rows:
        if ch["id"] == "traction":
            ch["lines"] = [
                x
                for x in ch["lines"]
                if not (
                    re.search(
                        r"текущ\w* повторн\w* заказ|подтвержд[её]н\w* повторн\w* заказ",
                        x["text"],
                        re.I,
                    )
                    and not any(
                        re.search(
                            "подписан|заключил|номер договора|акт при[её]мки",
                            s.get("quote", ""),
                            re.I,
                        )
                        for s in x.get("sources", [])
                    )
                )
            ]
        ch["lines"] = [*rows, *ch["lines"]]


def seal(record, trade):
    result = deepcopy(record)
    result.pop("seal")
    result["trade"] = trade
    result["stats"]["transactions"] = trade["stats"]
    return dict(result, seal=fingerprint(result))


async def prepare(client, docs, data, record, web, extra, progress):
    trade = await research(client, docs, data, record["peers"]["items"], web, extra, progress)
    return seal(record, trade) if trade else record


async def research(client, docs, data, items, web, extra, progress):
    if not web.get("topic") or not web.get("pages"):
        return None
    progress("Ищем подтверждения поставок со стороны покупателей")
    found = await d.limited(ts.gather, web, items, seconds=125, default={})
    known = {x["domain"] for x in items}
    visit = await d.limited(ts.visit, web, found, known, seconds=75, default={})
    catalog = ts.catalog(web, found, visit, known)
    offers, targets = await d.limited(
        review.offerings, client, docs, catalog, progress, seconds=170, default=([], [])
    )
    candidates = [*items, *targets]
    pages = ts.corpus(web, extra, found, visit)
    pages = await d.limited(
        review.originals, pages, web["topic"], candidates, seconds=65, default=pages
    )
    cards = await d.limited(
        review.events, client, web, pages, candidates, progress, seconds=215, default=[]
    )
    receipts = {}
    if cards:
        progress("Ищем исполненные заказы по покупателям и маркам из открытых публикаций")
        receipts = await d.limited(ts.receipts, web, cards, items + offers, seconds=75, default={})
        fresh = ts.corpus(receipts)
        new = await d.limited(
            review.additional_deliveries,
            client,
            web,
            pages,
            fresh,
            candidates,
            progress,
            seconds=130,
            default=[],
        )
        cards = [*new, *cards]
    all_pages = ts.corpus(dict(pages=pages), receipts)
    claims = (data.get("claim_check") or {}).get("items", [])
    progress("Сверяем имена покупателей, условия поставки и данные презентации")
    scores = await d.limited(
        reconcile, client, claims, cards, web["topic"], seconds=105, default={}
    )
    stats = dict(
        queries=sum(x.get("requested", 0) for x in (found, visit, receipts)),
        answered=sum(x.get("responses", 0) for x in (found, visit, receipts)),
        pages=len(all_pages),
        domains=len({d.deep.publisher(x["url"]) for x in all_pages}),
        originals=sum(bool(x.get("opened")) for x in pages),
        events=len(cards),
        comparisons=len(scores),
        checked=len({k.split("_")[0] for k in scores}),
    )
    return bind(data, offers, cards, scores, stats)


SERIES = re.compile(
    r"подтвержда\w*\s+(?:серийн\w* поставк|повторн\w* (?:заказ|продаж))|"
    r"(?:отгрузк|поставк|платеж|продаж)\w*[^.!?]{0,80}(?:повторяющ\w* характер|"
    r"нос\w+ регулярн|были регулярн)|текущ\w+ повторн\w+ заказ|"
    r"подтвержд[её]н\w* (?:факт )?повторн\w* заказ",
    re.I,
)
CAUTION = re.compile(r"не (?:подтвержд|доказ)|нужн\w* подтверд|подтвержда[ею]т ли|^если |\?", re.I)


def consistency(memo):
    """An aggregate, a forecast or one pilot cannot establish repeat orders."""
    from . import publication

    for key, row in publication.rows(memo):
        text = row.get("text", "")
        if not SERIES.search(text) or CAUTION.search(text):
            continue
        refs = row.get("sources") or []
        if not refs:
            continue
        # A separate, dated customer record can support recurrence. A range of years cannot.
        if any(
            s.get("url")
            and re.search(
                r"повторн\w* заказ|повторно заказал|второй контракт|repeat order",
                s.get("quote", ""),
                re.I,
            )
            and not CAUTION.search(s["quote"])
            for s in refs
        ):
            continue
        if key.startswith("risks."):
            row["text"] = (
                "По общему объёму отгрузок нельзя отличить поставки по одному договору "
                "от новых заказов того же покупателя."
            )
        elif ".checks." in key:
            row.update(
                status="Недостаточно данных",
                missing=True,
                sources=[],
                text=(
                    "Для проверки повторных продаж нужны даты отдельных заказов и платежей "
                    "одного покупателя."
                ),
            )
        elif ".lines." in key or key == "demand":
            row["text"] = (
                "Регулярность закупок требует проверки. Сверьте даты заказов, "
                "приёмки и оплаты по каждому покупателю."
            )
