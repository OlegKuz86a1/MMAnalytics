"""Public research only. Facts and URLs come exclusively from the selected snapshot."""

import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from urllib.parse import urlsplit

from osint_agent.research.evidence import public_url
from osint_agent.research.patents import publication
from osint_agent.research.signals import market_signals, period_issue

SECTIONS = ("market", "competitors", "technology", "patents")
VERSION = "grounded-1"
CHECKS = {
    "scope": (
        "В обзорах могут отличаться границы продукта.",
        "Включают ли авторы комплектующие, монтаж и сервис? Сверьте определения в методиках.",
    ),
    "basis": (
        "Метод учёта продаж может влиять на оценку.",
        "Как авторы учитывают перепродажи, налоги и поставки между предприятиями?",
    ),
    "parameters": (
        "Различия рабочих режимов могут помешать замене.",
        "Какие параметры совпадают в паспортах при одинаковых условиях эксплуатации?",
    ),
    "buyers": (
        "Похожие продукты могут решать разные задачи покупателя.",
        "Есть ли закупка, где заказчик сравнивал эти решения для одной задачи?",
    ),
    "scale": (
        "При переходе на производственную линию результат может измениться.",
        "Какие измерения команда повторила на объекте заказчика при штатной нагрузке?",
    ),
    "repeat": (
        "Результат может зависеть от условий испытания.",
        "Есть ли независимый протокол с контрольным образцом, сроком и повторными измерениями?",
    ),
    "features": (
        "Один общий признак может встречаться в разных конструкциях.",
        "Какие обязательные признаки совпадают при построчном "
        "сравнении с полным независимым пунктом?",
    ),
    "territory": (
        "Объём прав в разных странах может отличаться.",
        "Каковы действующая формула и статус в официальном реестре каждой целевой страны?",
    ),
}
RULES = {
    "market": ("scope", "basis"),
    "competitors": ("parameters", "buyers"),
    "technology": ("scale", "repeat"),
    "patents": ("features", "territory"),
}
LIMITS = {
    "market": "До сравнения оценок проверьте границы рынка, период и методику подсчёта.",
    "competitors": "Каталог сам по себе не подтверждает заменяемость или "
    "конкуренцию за одного покупателя.",
    "technology": "Публикация не подтверждает готовность продукта или права команды на технологию.",
    "patents": "Фрагмента недостаточно для оценки объёма прав, нарушения или патентной чистоты.",
}


def digest(value):
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def usable(item, cutoff):
    if not public_url(item.get("url", "")):
        return False
    if not item.get("date"):
        return True
    try:
        return date.fromisoformat(item["date"]) <= cutoff
    except (ValueError, TypeError):
        return False


def line(value, n=250):
    s = " ".join(str(value or "").split())
    if re.search(r"https?://|@|[<>]|\+\d[\d ()-]{8,}", s, re.I):
        return ""
    return s[:n] + ("…" if len(s) > n else "")


def catalog(report):
    """Build short, attributed observation cards. Never read notes, chat or private deal fields."""
    sections = report.get("sections", {})
    cutoff = date.fromisoformat(report["cutoff"])
    cards = {k: {} for k in SECTIONS}

    def add(section, kind, text, refs):
        if not text or not refs or not all(public_url(x) for x in refs):
            return
        target = cards[section]
        key = section[0].upper() + str(len(target) + 1)
        if len(target) < 3:
            target[key] = dict(
                kind=kind,
                text=text,
                sources=[dict(url=u, label=urlsplit(u).hostname) for u in refs],
            )

    market = [
        dict(x, host=urlsplit(x["url"]).hostname.removeprefix("www."))
        for x in sections.get("market", [])
        if usable(x, cutoff)
        and x.get("title")
        and x.get("excerpt")
        and x.get("label")
        and x.get("level")
        and not period_issue(x["excerpt"], x.get("date"), cutoff.year)
    ]
    # Re-extract from the actual quotations. Do not trust cached numbers in market_signals.
    for signal in market_signals(market, cutoff.year):
        obs = {o["url"]: o["million_usd"] for o in signal["observations"]}
        if len({urlsplit(u).hostname.removeprefix("www.") for u in obs}) < 2:
            continue
        obs = dict(list(obs.items())[:4])
        amounts = [
            urlsplit(url).hostname.removeprefix("www.")
            + " — "
            + format(Decimal(v), ",f").replace(",", " ").replace(".", ",")
            for url, v in obs.items()
        ]
        add(
            "market",
            "Оценки авторов",
            f"За {signal['period']} год, млн долл. США. " + " · ".join(amounts),
            list(obs),
        )
    if not cards["market"]:
        for item in market:
            if item.get("label") == "Прогноз":
                continue
            add("market", "Выдержка из обзора", line(item.get("excerpt")), [item["url"]])
    for t in report.get("comparisons", []):
        if not usable(t, cutoff):
            continue
        for row in t.get("rows", [])[:1]:
            cells = [(line(c.get("brand"), 50), line(c.get("model"), 65)) for c in row[:4]]
            if len({b.lower() for b, m in cells if b and m}) >= 2:
                add(
                    "competitors",
                    "В одной строке таблицы подбора",
                    " · ".join(f"{b} {m}" for b, m in cells if b and m),
                    [t["url"]],
                )
    if not cards["competitors"]:
        for item in sections.get("competitors", []):
            if usable(item, cutoff) and item.get("label") != "Подборка":
                add(
                    "competitors",
                    "Заголовок страницы кандидата",
                    line(item.get("title")),
                    [item["url"]],
                )
    for item in sections.get("technology", []):
        if usable(item, cutoff) and item.get("level") == "Аннотация":
            add("technology", "Название научной работы", line(item.get("title")), [item["url"]])
    for group in sections.get("patents", []):
        for p in group.get("publications", []):
            if (
                not p.get("relevant")
                or not p.get("published")
                or not usable({"url": p["url"], "date": p["published"]}, cutoff)
            ):
                continue
            if (
                not p.get("number")
                or urlsplit(p["url"]).hostname != "patents.google.com"
                or publication(p) != p["number"]
            ):
                continue
            for claim in p.get("claims", [])[:1]:
                number = claim.get("number")
                quote = line(claim.get("excerpt"), 220)
                if quote and isinstance(number, int) and number > 0:
                    add("patents", f"{p['number']} · фрагмент пункта {number}", quote, [p["url"]])
    return cards


def model_packet(report, cards):
    return dict(
        topic=line(report["ru"], 110),
        sections={
            s: {
                "options": {k: x[1] for k, x in CHECKS.items() if k in RULES[s]},
                "evidence": {
                    ref: {"kind": v["kind"], "quote": v["text"]} for ref, v in rows.items()
                },
            }
            for s, rows in cards.items()
        },
    )


def output_schema(cards):
    props = {}
    for section, refs in cards.items():
        props[section] = {
            "type": "object",
            "properties": {
                "ref": {"type": "string", "enum": [*refs, "none"]},
                "check": {"type": "string", "enum": [*RULES[section], "none"]},
            },
            "required": ["ref", "check"],
            "additionalProperties": False,
        }
    return {
        "type": "object",
        "properties": props,
        "additionalProperties": False,
        "required": list(props),
    }


def review_prompt(section, evidence, check):
    """Translate a validated check category into a question for the actual source."""
    if section == "market" and re.search(
        r"\b(?:units?|шт|штук\w*|единиц\w*)\b", evidence["text"], re.I
    ):
        if check == "basis":
            return (
                "Отгрузки за год могут отличаться от числа установленных и работающих устройств.",
                "Что считали авторы — отгрузки, новые установки или весь парк? За какой период?",
            )
        return (
            "Разные группы оборудования могут попадать в одну оценку.",
            "Какие типы оборудования и страны вошли в подсчёт? Совпадают ли они с целевым рынком?",
        )
    if section == "competitors" and evidence["kind"] == "Заголовок страницы кандидата":
        if check == "buyers":
            return (
                "У поставщика из каталога может быть другой круг покупателей.",
                "Кто покупает этот продукт? Есть ли пример закупки для той "
                "же задачи, что решает проект?",
            )
        return (
            "Сходное название продукта может скрывать разные рабочие характеристики.",
            "Какая конкретная модель подходит для сравнения? Сверьте "
            "её паспорт с требованиями покупателя.",
        )
    return CHECKS[check]


def validate(cards, choices=None):
    """Only allow selections, never return generated strings. A rejected section stays rejected."""
    out = {}
    for section, options in cards.items():
        row = {"limit": LIMITS[section], "state": "insufficient"}
        out[section] = row
        if not options:
            row["reason"] = "missing_evidence"
            continue
        if choices is None:
            row.update(state="sources", evidence=next(iter(options.values())))
            continue
        choice = choices.get(section) if isinstance(choices, dict) else None
        if choice == {"ref": "none", "check": "none"}:
            row["reason"] = "abstained"
            continue
        if (
            not isinstance(choice, dict)
            or set(choice) != {"ref", "check"}
            or not isinstance(choice["ref"], str)
            or choice["ref"] not in options
            or choice["check"] not in RULES[section]
        ):
            row["state"] = "rejected"
            continue
        hypothesis, question = review_prompt(section, options[choice["ref"]], choice["check"])
        row.update(
            state="linked",
            evidence=options[choice["ref"]],
            hypothesis=hypothesis,
            question=question,
        )
    return out
