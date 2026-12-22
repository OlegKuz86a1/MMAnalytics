"""Verify the subject, buyer and manufacturer before comparing acceptance records."""

import asyncio
import json
import re
from datetime import date
from itertools import combinations
from pathlib import Path

from . import depth_peers as dp
from . import discovery as d
from . import execution_search as search
from . import trade_review
from . import underwriting as u
from .checkpoints import checkpoint
from .project_form import fingerprint

RULES = json.loads(Path(__file__).with_name("methodology").joinpath("execution.json").read_text())
LABELS = ("service", "pilot", "goods")
FUTURE = re.compile(
    r"\b(?:поставит|поставят|планирует|планируется|будет изготовлен\w*|предстоит|намерен|должен)\b",
    re.I,
)
PAST = re.compile(
    r"\b(отгрузил[аи]?|поставил[аи]?|поставлен[ыао]?|отгружен[ыао]?|доставлен[оаы]?)\b", re.I
)


async def ask(client, task, rule, rows, schema):
    if not rows:
        return {}
    form = d.fields(**dict.fromkeys(rows, schema))
    text = RULES[rule] + "\n" + u.pack(rows)

    async def work():
        return await u.safe(u.query, client, text, form, 950)

    answer = await checkpoint("execution." + task, [text, form], work, usable=bool)
    return answer if isinstance(answer, dict) else {}


def clean(name):
    name = re.sub(r"^(?:ОАО|ПАО|АО|ЗАО|ООО|ФГУП|МУП|ФГБУ|ГБУ)\s+", "", name, flags=re.I)
    return " ".join(name.translate(str.maketrans('«»"', "   ")).split())


def key(name):
    return re.sub(r"[\W_]+", "", clean(name).lower().replace("ё", "е"))


def subject_rows(rows, profile):
    selections = {}
    for i, r in enumerate(rows):
        for j, act in enumerate(r["acts"] or [None]):
            label = act["label"] if act else ""
            selections[f"r{i}_{j}"] = dict(
                product=profile["quote"][:500], subject=r["subject"][:500], accepted=label
            )
    return selections


async def relevant(client, rows, profile):
    rows_in = subject_rows(rows, profile)
    labels = {}
    for n in range(0, min(40, len(rows_in)), 10):
        part = {k: rows_in[k] for k in list(rows_in)[n : n + 10]}
        labels.update(
            await ask(
                client, "product." + str(n), "class", part, dict(d.STRING, enum=[*LABELS, "skip"])
            )
        )
    found = []
    for i, r in enumerate(rows):
        for j, act in enumerate(r["acts"] or [None]):
            label = labels.get(f"r{i}_{j}")
            if label not in LABELS:
                continue
            if re.search(r"\bОПИ\b|для испытан|опытн\w* партий?|пилотн", r["subject"], re.I):
                label = "pilot"
            found.append(dict({k: v for k, v in r.items() if k != "acts"}, mode=label, act=act))
    return found


def public_candidates(studies, own_rows, profile):
    documents = {}
    for result in studies:
        for doc in result.get("originals", []):
            documents[doc["url"]] = doc
    vocab = search.vocabulary(profile)
    result = []
    for doc in documents.values():
        for row in own_rows:
            name = clean(row["buyer_name"])
            if len(name) < 4:
                continue
            for hit in re.finditer(r"(?<!\w)" + re.escape(name) + r"(?!\w)", doc["body"], re.I):
                start = hit.start()
                bit = doc["body"][max(0, start - 440) : hit.end() + 280]
                if not any(
                    w.search(bit) for w in (FUTURE, PAST, re.compile("испытан|изготовил", re.I))
                ):
                    continue
                tokens = bit.casefold().replace("ё", "е")
                acronym = [w.lower() for w in re.findall(r"\b[А-ЯЁ]{3,5}\b", profile["topic"])]
                if acronym:
                    if not (
                        dp.contains(bit, acronym)
                        or any(all(w in tokens for w in group) for group in vocab[1])
                    ):
                        continue
                elif not search.score(bit, vocab):
                    continue
                if d.BAD.search(bit) or re.search(
                    r"форум|сообщение пользователя|вроде|слышал", bit, re.I
                ):
                    continue
                result.append(
                    dict(
                        buyer=name,
                        reg=row["reg"],
                        source=dict(url=doc["url"], quote=bit, place=doc["place"]),
                    )
                )
                break
    return result[:7]


async def leads(client, studies, own_rows, profile):
    choices = await asyncio.to_thread(public_candidates, studies, own_rows, profile)
    questions = {
        f"n{i}": dict(buyer=x["buyer"], topic=profile["topic"], excerpt=x["source"]["quote"])
        for i, x in enumerate(choices)
    }
    kinds = ("planned", "produced", "tested", "shipped")
    answer = await ask(
        client,
        "suppliers",
        "field",
        questions,
        d.fields(kind=dict(d.STRING, enum=[*kinds, "skip"]), name=d.STRING, text=d.STRING),
    )
    leads = []
    seen = set()
    for i, x in enumerate(choices):
        resp = answer.get(f"n{i}")
        if not isinstance(resp, dict) or resp.get("kind") not in kinds:
            continue
        kind, name = resp["kind"], resp.get("name")
        q = x["source"]["quote"]
        text = resp.get("text") or ""
        if (
            not isinstance(name, str)
            or not re.fullmatch(r'[а-яёА-ЯЁa-zA-Z0-9 «»".-]{3,84}', name)
            or name.casefold() not in q.casefold()
            or key(name) == key(x["buyer"])
            or not dp.text_ok(text, [x["source"]])
            or re.search(r"\d\s*(?:тонн|тыс|штук|комплект|единиц|кг)|\d\s?\d{3}\b", text, re.I)
            or key(x["buyer"]) not in key(text)
            or key(name) not in key(text)
            or re.search(
                r"оплат|акт[а-я]* при[её]м|подтвержд|прямой конкурент|стоимость|тыс\.? тонн|рубл",
                text,
                re.I,
            )
        ):
            continue
        if kind == "shipped" and (
            FUTURE.search(q) or not PAST.search(q) or trade_review.NON_SALE.search(q)
        ):
            continue
        if kind != "shipped" and PAST.search(text):
            continue
        if kind == "planned" and not (FUTURE.search(q) and FUTURE.search(text)):
            continue
        if kind == "produced" and not re.search("изготовил|изготовлен|произв[её]л", q, re.I):
            continue
        if kind == "tested" and not re.search("испытан", q, re.I):
            continue
        if (x["reg"], key(name)) in seen:
            continue
        leads.append(dict(x, name=name, text=text, kind=kind))
        seen.add((x["reg"], key(name)))
    return leads[:3]


def compatible(a, b):
    if (
        a["reg"] == b["reg"]
        or a["buyer"] != b["buyer"]
        or a["mode"] != "goods"
        or b["mode"] != "goods"
        or not a["act"]
        or not b["act"]
    ):
        return False
    x, y = a["act"], b["act"]
    if (
        not key(x["maker"])
        or not key(y["maker"])
        or key(x["maker"]) == key(y["maker"])
        or x["unit"].casefold() != y["unit"].casefold()
        or (x["code"] and y["code"] and x["code"] != y["code"])
    ):
        return False
    return abs((date.fromisoformat(x["date"]) - date.fromisoformat(y["date"])).days) <= 1096


def matches(row, own, names):
    maker = key(row["act"]["maker"])
    # The supplier may be a distributor. Its tax number alone cannot identify the maker.
    return maker in names and bool(own)


async def compare(client, rows, own, names):
    names = {key(n) for n in names if len(key(n)) >= 4}
    pairs = []
    for a, b in combinations([r for r in rows if r["act"]], 2):
        if not compatible(a, b):
            continue
        if matches(b, own, names):
            a, b = b, a
        if not matches(a, own, names) or matches(b, own, names):
            continue
        pairs.append((a, b))
        if len(pairs) == 8:
            break
    questions = {
        f"p{i}": [
            dict(product=x["act"]["label"], subject=x["subject"], item=x["act"]["code"])
            for x in pair
        ]
        for i, pair in enumerate(pairs)
    }
    same = await ask(client, "same", "pair", questions, d.fields(same=trade_review.BOOL))
    result = []
    for i, (a, b) in enumerate(pairs):
        decision = same.get(f"p{i}")
        if not isinstance(decision, dict) or decision.get("same") is not True:
            continue
        x, y = a["act"], b["act"]
        direct = bool(
            x["location"]
            and x["location"].casefold() == y["location"].casefold()
            and x["price"]
            and y["price"]
            and x["price"].split()[-1] == y["price"].split()[-1]
            and x["code"]
            and x["code"] == y["code"]
        )
        result.append(dict(first=a, second=b, direct=direct))
    return result


async def prepare(client, data, web, progress, offers=()):
    profile = web.get("topic") or {}
    if not profile.get("topic") or not search.token():
        return {}
    progress("Ищем акты приёмки и договоры тех же заказчиков с другими поставщиками")
    result = await search.collect(data, profile)
    if not result.get("records"):
        return {}
    own = ((data.get("company_check") or {}).get("profile") or {}).get("inn")
    records = result["records"]

    async def extra(source, *args):
        return await d.limited(source, *args, seconds=58, default={})

    public, field, shipped, rows = await asyncio.gather(
        extra(search.originals, web, records),
        extra(search.field_studies, web, records, own),
        extra(lambda: search.field_studies(web, records, own, delivery=True)),
        relevant(client, records, profile),
    )
    if not rows:
        return {}
    own_rows = [r for r in rows if own and r["inn"] == own]
    progress("Сопоставляем принятые партии, производителей и условия у одного заказчика")
    signals = await d.limited(
        leads, client, [shipped, field], own_rows, profile, seconds=50, default=[]
    )
    for row in rows:
        row["copies"] = signed_document(row, public.get("excerpts", []))
    for signal in signals:
        domains = {
            x["domain"]
            for x in offers
            if key(x["name"]) == key(signal["name"])
            or dp.contains(x["pairs"]["product"][1]["quote"], [signal["name"]])
            or any(
                d.deep.publisher(page["url"]) == x["domain"]
                and dp.contains(page["place"], [signal["name"]])
                and page["place"].rsplit("::", 1)[-1].strip()
                == x["pairs"]["product"][1].get("place", "").rsplit("::", 1)[-1].strip()
                and "::" in page["place"]
                for page in shipped.get("originals", [])
            )
        }
        signal["notice"] = supplier_notice([shipped, field], signal, domains)
    names = [profile.get("legal", ""), *[r["supplier"] for r in own_rows]]
    pairs = await compare(client, rows, own, names)
    stats = dict(
        contracts=len({r["reg"] for r in rows}),
        buyers=len({r["buyer"] for r in rows}),
        supplier=len({r["reg"] for r in own_rows}),
        acts=sum(bool(r["act"]) for r in rows),
        pairs=len(pairs),
        direct=sum(p["direct"] for p in pairs),
        messages=sum(len(r["messages"]) for r in rows),
        missed=result.get("unverified", 0),
        leads=len(signals),
        searches=sum(s.get("requested", 0) for s in (public, field, shipped)),
    )
    return dict(
        records=rows, signals=signals, pairs=pairs, own=own, stats=stats, method=fingerprint(RULES)
    )


def signed_document(record, refs):
    """External copies are pointers for the analyst. A web page never creates an EIS act."""
    result = []
    for ref in refs:
        text = ref["quote"]
        if (
            record["reg"] not in text
            or not record["buyer_name"]
            or clean(record["buyer_name"]).lower() not in text.lower()
            or not re.search(
                r"акт[а-я]* (?:о |сдачи-)?при[её]м\w* (?:№|от)|товарн\w* накладн\w* №", text, re.I
            )
            or re.search(
                "проект договора|форм[аы] акта|образец|должен|вправе|не подписан", text, re.I
            )
        ):
            continue
        if d.source_url(ref["url"]):
            result.append(ref)
    return result[:1]


def supplier_notice(studies, entry, domains):
    """Require a reopened original naming the buyer, the maker and a multi-buyer shipment."""
    if entry["kind"] != "planned":
        return
    for study in studies:
        for page in study.get("originals", []):
            if d.deep.publisher(page["url"]) not in domains:
                continue
            for hit in re.finditer(re.escape(entry["buyer"]), page["body"], re.I):
                text = page["body"][max(0, hit.start() - 508) : hit.end() + 620]
                year = re.search(
                    r"В (20\d\d) году те же (?:дочерние общества|компании|предприятия) "
                    r"получили[^.]{5,175}\.",
                    text,
                )
                if (
                    not year
                    or not FUTURE.search(text[: year.start()])
                    or not dp.contains(text, [entry["name"]])
                    or d.BAD.search(text)
                    or year.start() < text.casefold().find(entry["buyer"].casefold())
                ):
                    continue
                product_ids = set(
                    re.findall(r"\b[A-ZА-ЯЁ]{2,6}(?: [A-Z]{2,6}){1,3}\b", entry["text"])
                )
                common = sorted(
                    pid for pid in product_ids if pid in text[: year.start()] and pid in year[0]
                )
                if len(common) != 1:
                    continue
                offset = min(hit.start(), 508)
                # Footers often include related news published years later.
                stamps = list(re.finditer(r"\b\d\d\.\d\d\.(20\d\d)\b", text[:offset]))
                if len(stamps) != 1 or int(stamps[0][1]) <= int(year[1]):
                    continue
                stamp = stamps[0]
                origin = dict(place=page["place"], url=page["url"])
                return dict(
                    year=year[1],
                    published=stamp[1],
                    product=common[0],
                    announcement=dict(origin, quote=text[stamp.start() : stamp.start() + 278]),
                    ref=dict(origin, quote=year[0]),
                    buyers=dict(origin, quote=text[max(0, offset - 172) : offset + 155]),
                )
