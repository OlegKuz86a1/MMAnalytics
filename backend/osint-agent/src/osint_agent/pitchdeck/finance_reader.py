"""Private, source-indexed financial extractions. Model replies are untrusted."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from decimal import Decimal
from pathlib import Path

from ..editorial import writers
from . import documents as d
from .discovery import INT, STRING, fields, rows
from .llm import LocalTextClient
from .project_form import fingerprint
from .reader import ACCEPT, passages, verified_text

log = logging.getLogger(__name__)
RULES = json.loads((Path(__file__).parent / "methodology/finance.json").read_text())
RULES = writers(RULES, "writer")
LABELS = dict(
    revenue="Выручка",
    expenses="Расходы",
    ebitda="Прибыль до процентов, налогов и амортизации",
    profit="Чистая прибыль",
    gross_profit="Валовая прибыль",
    price="Цена",
    unit_cost="Себестоимость единицы",
    fixed_cost="Постоянные затраты",
    ask="Запрос финансирования",
    stake="Доля фонда",
    capex="Капитальные затраты",
    working_capital="Оборотный капитал",
    exit_value="Стоимость долей при продаже",
    cash="Остаток денег",
    net_burn="Чистый расход в месяц",
    cac="Стоимость привлечения клиента",
    ltv="Валовая прибыль от клиента за весь срок",
    interest="Ставка по займу",
    payback="Срок окупаемости",
    margin="Маржа",
)
SCHEMA = rows(
    ref=INT,
    metric=dict(type="string", enum=list(LABELS)),
    value=STRING,
    period=STRING,
    scope=STRING,
    status=dict(type="string", enum=["reported", "forecast", "assumption"]),
)
SCHEMA["properties"]["items"]["maxItems"] = 12
PRIORITY = re.compile("|".join(RULES["priority"]), re.I)
MONEY = re.compile(r"млрд|млн|₽|тыс\.|руб\b|рубл|\$|€|USD|EUR|%|RUB", re.I)


def pack(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def relevant(docs):
    result = []
    choices = []
    for n, doc in enumerate(docs):
        for slot, row in enumerate(passages(doc)):
            t = row["quote"]
            score = len(set(PRIORITY.findall(t.lower()))) + 2 * min(len(MONEY.findall(t)), 6)
            if "распознано с изображения" in row["place"]:
                continue
            if score or slot == 0:
                choices.append((score, n, slot, row))
    # Take the best piece from every file, then use the remaining budget across files.
    selected = set()
    available = 16200
    for require_new in (True, False):
        for _, n, slot, row in sorted(choices, key=lambda t: (-t[0], t[1], t[2])):
            if (require_new and n in selected) or row in result:
                continue
            if len(row["quote"]) > available or len(result) >= 35:
                continue
            selected.add(n)
            available -= len(row["quote"])
            result.append(row)
    return result


async def request(client, prompt, schema, limit):
    return await asyncio.wait_for(client.chat_json(prompt, schema=schema, max_tokens=limit), 95)


def identity(docs):
    return fingerprint([[(d["name"], d["sha"]) for d in docs], relevant(docs)])


async def extract(folder, docs, client):
    if not isinstance(client, LocalTextClient):
        return []
    refs = relevant(docs)
    if not refs:
        return []
    digest = fingerprint([identity(docs), client.model, SCHEMA, RULES["extract"], RULES["format"]])
    path = folder / f"finance-input-{digest}.json"
    if path.exists():
        return d.load(path, [])
    prompt = (
        RULES["extract"]
        + pack({i: s["quote"] for i, s in enumerate(refs, 1)})
        + "\n"
        + RULES["format"]
    )
    raw = await request(client, prompt, SCHEMA, 1750)
    items = raw["items"][:12]
    if folder.exists() and isinstance(items, list):
        d.store(path, items)
    return items


COMMENT = fields(
    ref=INT,
    observation=STRING,
    implication=STRING,
    question=STRING,
)


def clean_row(entry, refs):
    if not isinstance(entry, dict):
        return None
    ids = [entry.get("ref")]
    if (
        not isinstance(ids, list)
        or not 1 <= len(ids) <= 2
        or any(type(n) is not int or n not in refs for n in ids)
    ):
        return None
    quote = " ".join(refs[n]["quote"] for n in ids)
    for k in ("observation", "implication", "question"):
        text = entry.get(k)
        if (
            not isinstance(text, str)
            or not 12 <= len(text) <= 400
            or not verified_text(text, quote)
        ):
            return None
        if re.search(r"(?<!\w)\d|[а-я][a-z]|[a-z][а-я]", text, re.I):
            return None
    return dict(entry, refs=ids)


async def comments(folder, docs, client):
    if not isinstance(client, LocalTextClient):
        return {}
    refs = dict(enumerate(relevant(docs), 1))
    inputs = pack({i: r["quote"] for i, r in refs.items()})
    rows_in = {}
    checked = {}
    for i, (key, task) in enumerate(RULES["sections"].items(), 1):
        digest = fingerprint(
            [identity(docs), client.model, COMMENT, RULES["writer"], task, RULES["review"]]
        )
        path = folder / f"finance-{key}-{digest}.json"
        if path.exists():
            checked[key] = d.load(path, None)
            continue
        try:
            raw = await request(client, RULES["writer"] + inputs + "\n" + task, COMMENT, 540)
            row = clean_row(raw, refs)
            if row:
                rows_in[i] = (key, path, row)
        except Exception as exc:
            log.warning("finance_writer_failed %s", type(exc).__name__)
    if rows_in:
        packet = {
            "rows": {n: x[2] for n, x in rows_in.items()},
            "sources": {i: refs[i]["quote"] for _, _, x in rows_in.values() for i in x["refs"]},
        }
        try:
            reply = await request(client, RULES["review"] + pack(packet), ACCEPT, 130)
            for i in reply["accepted"]:
                if type(i) is not int or i not in rows_in:
                    continue
                key, path, row = rows_in[i]
                checked[key] = dict(row, sources=[refs[n] for n in row["refs"]])
                if folder.exists():
                    d.store(path, checked[key])
        except Exception as exc:
            log.warning("finance_review_failed %s", type(exc).__name__)
    return checked


def flat(s):
    return " ".join(s.lower().replace("ё", "е").replace("−", "-").split())


DIGITS = r"(?:\d{1,3}(?: \d{3})+|\d+)(?:[,.]\d+)?"
RUB = r"(?:руб(?:л(?:ей|я|ь))?\.?|₽|rub)"
UNIT = r"(?:млрд|млн|тыс|миллион\w*|миллиард\w*)\.?"
MONEY_UNIT = rf"(?:(?:{UNIT})? *(?:{RUB}|€|\$|usd|eur|доллар\w*|евро))"
NUMBER = re.compile(
    rf"(?P<limit>не менее |более |не более |свыше |до |от |[~≈><] *)?(?P<num>-?{DIGITS}) *"
    rf"(?P<unit>{MONEY_UNIT}|%|года?|лет|мес\w*\.?)(?:[/ ](?:за )?[а-яa-z./ ]{{1,22}})?$"
)
RANGE = re.compile(
    rf"(?:от )?{DIGITS} *(?:до|[–—-]) *{DIGITS} *{MONEY_UNIT}(?:[/ ][а-яa-z./ ]{{1,18}})?$"
)
BAD_SCALE = re.compile(r"\b\d{1,3}(?: \d{3}){2,}\b")
YEARS = re.compile(r"\b(20\d{2}) *[–—-] *(20\d{2})\b")


def unit_code(s):
    if s == "%":
        return "%"
    if re.search(RUB, s):
        return "RUB"
    if re.search(r"\$|usd|доллар", s):
        return "USD"
    if re.search(r"€|евро|eur", s):
        return "EUR"
    return "time"


def number(value):
    m = NUMBER.fullmatch(flat(value))
    if not m:
        return None, None
    unit = m["unit"]
    scale = (
        10**9
        if re.match("млрд|миллиард", unit)
        else 10**6
        if re.match("млн|миллион", unit)
        else 1000
        if unit.startswith("тыс")
        else 1
    )
    amount = Decimal(m["num"].replace(" ", "").replace(",", ".")) * scale
    if m["limit"] or (scale > 1 and BAD_SCALE.fullmatch(m["num"])):
        amount = None
    return amount, unit_code(unit)


def risky_scale(text):
    return bool(
        BAD_SCALE.search(text)
        and re.search(r"млн *руб(?:лей)?\.? *(?:млн|себестоим|цена)", text)
        and re.search("себестоим|цена", text)
    )


def anchored(value, text):
    # Reject partial fragments of a larger amount, negative value or a range.
    for m in re.finditer(r"(?<![\d.,−-])" + re.escape(value) + r"(?!\w)", text):
        before = text[: m.start()]
        if re.search(r"(?:\d [–—-]?|\d+[,.]|\d+ *[–—-] *|(?:от|до|более|менее|свыше) )$", before):
            continue
        return True
    return False


def candidate(r, refs):
    if not isinstance(r, dict) or not all(
        isinstance(r.get(k), str) for k in ("metric", "value", "scope", "status", "period")
    ):
        return None
    n = r.get("ref")
    if type(n) is not int or not 1 <= n <= len(refs):
        return None
    ref = refs[n - 1]
    text = flat(ref["quote"])
    metric = r["metric"]
    if metric not in LABELS or r["status"] not in ("forecast", "reported", "assumption"):
        return None
    if not 1 <= len(r["scope"]) <= 80 or len(r["period"]) > 55 or len(r["value"]) > 80:
        return None
    if (
        re.search(r"https?://|[\x00-\x1f]", r["scope"] + r["period"] + r["value"])
        or flat(r["period"]) not in text
    ):
        return None
    value = flat(r["value"])
    if not anchored(value, text) or risky_scale(text):
        return None
    amount, unit = number(value)
    if not unit and RANGE.fullmatch(value):
        unit = unit_code(value)
    expected = {"stake": "%", "interest": "%", "margin": "%", "payback": "time"}.get(metric)
    if (
        not unit
        or (expected and unit != expected)
        or (not expected and unit not in ("RUB", "USD", "EUR"))
    ):
        return None
    if metric == "expenses" and not re.search(
        "общие расходы|итого расходов|расходы за|расходы,|сумма расходов", text
    ):
        return None
    if metric == "stake" and (amount is None or not 0 < amount <= 100):
        return None
    if (
        metric == "revenue"
        and not r["period"]
        and len(list(re.finditer(rf"{DIGITS} *{MONEY_UNIT}", text))) >= 6
    ):
        return None
    if (
        metric in {"revenue", "profit", "expenses", "ebitda"}
        and len(set(YEARS.findall(text))) > 1
        and re.search("целев|суммарно", text)
    ):
        return None
    if metric in {"price", "unit_cost", "cac", "ltv"} and flat(r["scope"]) in (
        "проект",
        "компания",
        "единица",
        "продукт",
    ):
        amount = None
    if (
        metric in {"price", "unit_cost", "ask", "stake", "interest", "capex", "working_capital"}
        and r["status"] == "reported"
    ):
        return None
    if (
        metric == "revenue"
        and re.search("прогноз|план|целев|сценар", text)
        and r["status"] == "reported"
        and not re.search("факт|получен|составил", text)
    ):
        return None
    if metric in {"ask", "stake"} and r["status"] == "forecast":
        r = dict(r, status="assumption")
    return dict(r, amount=amount, currency=unit, sources=[ref])


async def facts(folder, docs, client):
    if not isinstance(client, LocalTextClient):
        return []
    raw = await extract(folder, docs, client)
    refs = relevant(docs)
    selected = {i: row for i, r in enumerate(raw, 1) if (row := candidate(r, refs))}
    if not selected:
        return []
    packet = {
        "items": {i: raw[i - 1] for i in selected},
        "sources": {v["ref"]: v["sources"][0]["quote"] for v in selected.values()},
    }
    path = folder / (
        "finance-audit-"
        + fingerprint([client.model, identity(docs), ACCEPT, RULES["check"], packet])
        + ".json"
    )
    if path.exists():
        reply = d.load(path, {})
    else:
        reply = await request(client, RULES["check"] + pack(packet), ACCEPT, 180)
        if folder.exists():
            d.store(path, reply)
    accepted = {i for i in reply["accepted"] if type(i) is int}
    return [r for i, r in selected.items() if i in accepted]
