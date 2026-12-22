"""Conservative, document-local supplements to the financial reader.

Rules match labelled expressions, not isolated numbers in slide text. A sale,
revenue, or equity stake can never be inferred from a market size or a loan.
"""

import re

from . import finance_reader as reader

_AMOUNT = rf"{reader.DIGITS} *{reader.MONEY_UNIT}(?!\w)"
_YEARLY = rf"[≈~]? *{_AMOUNT} */ *год\b"
_SEP = r" *[—–:-] *"
_BULLET = r" *[▪•●]? *"

# SOM alone is a market figure. Require an explicit first-year income caption.
_FIRST_YEAR = re.compile(
    rf"(?P<value>{_AMOUNT})\.? *SOM +(?:доход|выручка) в первый год *\((?P<year>20\d\d)\)",
    re.I,
)
_CAPACITY = re.compile(
    rf"на проектной мощности *\((?P<period>год \d+, загрузка {reader.DIGITS} *%)\)"
    rf"{_SEP}выручка +(?P<revenue>{_YEARLY}) *, *EBITDA +(?P<ebitda>{_YEARLY})",
    re.I,
)
_PRICE = re.compile(
    rf"\bцена *: *(?P<value>[≈~]? *{_AMOUNT} */ *(?:т|тонн[ау])) +в +"
    r"(?P<year>год \d+)\b(?P<tax> *\((?:без|с) НДС\))?",
    re.I,
)
_TARIFF = re.compile(
    rf"(?P<type>лицензия on-premises?|техническая поддержка|cloud лицензия|облачная лицензия)"
    rf"{_SEP}(?P<value>{_AMOUNT} */ *чел\.? +год)\b",
    re.I,
)
_EQUITY = re.compile(
    rf"\b(?:предполагаемая|предлагаемая) доля фонда{_SEP}(?P<stake>{reader.DIGITS} *%)"
    rf"{_BULLET}инвестиции фонда(?: «[^»]{{1,80}}»)?{_SEP}(?P<ask>{_AMOUNT})"
    r"(?= *[▪•●]|$)",
    re.I,
)
_LOAN = re.compile(
    rf"\bраунд +(?P<ask>{_AMOUNT}) +финансирование от (?:венчурного )?фонда +"
    rf"условия +CAPEX{_SEP}(?P<capex>{_AMOUNT}) *: *"
    rf"(?P<rate>{reader.DIGITS} *%) годовых, тело погашается .{{1,290}}?"
    rf"оборотный капитал{_SEP}(?P<working_capital>{_AMOUNT}) *: *фиксированный лимит, *"
    rf"(?P<rate_wc>{reader.DIGITS} *%) годовых, погашение",
    re.I,
)
_PAYBACK = re.compile(
    rf"(?P<simple>{reader.DIGITS} (?:года?|лет|месяц\w*)) +простая окупаемость от начала монтажа "
    rf"\(дисконтированная{_SEP}(?P<discounted>{reader.DIGITS} (?:года?|лет|месяц\w*))\)",
    re.I,
)
_FUNDING = re.compile(
    rf"\bзапрос *: *(?P<ask>{_AMOUNT}){_SEP}запрашиваемая сумма инвестиций, из которых *:"
    rf"{_BULLET}(?P<working_capital>{_AMOUNT}){_SEP}на финансирование оборотного капитала",
    re.I,
)
_COMPONENT = re.compile(
    rf"^(?:[▪•●\uf0a7] +)?(?P<value>{_AMOUNT})(?: +[–—-])? +"
    r"(?:затраты на )?(?P<label>[а-яё][^()]{1,75}?)(?: *\([^)]*\))?$",
    re.I,
)


def _allocation(quote, total):
    """Only show a breakdown when the contiguous list reconciles to the request."""
    lines = quote.splitlines()
    start = next(
        (i + 1 for i, t in enumerate(lines) if "финансирование оборотного" in t.lower()), 0
    )
    if not start:
        return ""
    amount, currency = reader.number(total)
    parts = []
    cost = 0
    for line in lines[start:]:
        item = _COMPONENT.fullmatch(" ".join(line.split()))
        if not item:
            break
        value, code = reader.number(item["value"])
        if value is None or code != currency:
            return ""
        cost += value
        parts.append(f"{item['label']} — {item['value']}")
    if len(parts) < 2 or cost != amount:
        return ""
    return "Сумма статей совпадает с запросом. " + " · ".join(parts)


def extract_literals(docs):
    refs = reader.relevant(docs)
    result = []
    for i, ref in enumerate(refs, 1):
        text = " ".join(ref["quote"].split())

        def add(metric, value, scope, period="", status="assumption", detail=""):
            row = reader.candidate(
                dict(
                    ref=i,
                    metric=metric,
                    value=value.strip(),
                    scope=scope,
                    period=period,
                    status=status,
                ),
                refs,
            )
            if not row:
                return
            # Explicit approximation only. Bounds and ranges never become midpoints.
            if row["value"].startswith(("≈", "~")):
                row["amount"], _ = reader.number(row["value"][1:].strip())
            if row["amount"] is not None:
                result.append(dict(row, detail=detail))

        # Require line boundaries so a range or a 'more than' cannot become a point.
        for start in re.finditer(r"(?m)^[ \t]*(?=\d)", ref["quote"]):
            line = " ".join(ref["quote"][start.end() : start.end() + 180].split())
            if m := _FIRST_YEAR.match(line):
                add(
                    "revenue",
                    m["value"],
                    "проект",
                    m["year"],
                    "forecast",
                    "Ориентир дохода за первый год. Выполнение плана требует подтверждения.",
                )
        for m in _CAPACITY.finditer(text):
            for key in ("revenue", "ebitda"):
                add(
                    key,
                    m[key],
                    "проект",
                    m["period"],
                    "forecast",
                    "Оценка за год при проектной мощности. Расчёты по округлённым данным.",
                )
        for m in _PRICE.finditer(text):
            add("price", m["value"], "тонна", m["year"], detail=f"Цена за тонну{m['tax'] or ''}.")
        for line in ref["quote"].splitlines():
            if m := _TARIFF.fullmatch(" ".join(line.split())):
                add(
                    "price",
                    m["value"],
                    m["type"] + " за человека в год",
                    detail="Тариф за одного пользователя в год.",
                )
        for m in _EQUITY.finditer(text):
            if re.search(r"конвертируем|за[её]м|кредит|транш", text, re.I):
                continue
            add("stake", m["stake"], "раунд", detail="Предложенная доля фонда.")
            add("ask", m["ask"], "раунд", detail="Предложенные условия вложения фонда.")
        for m in _LOAN.finditer(text):
            add("ask", m["ask"], "раунд", detail="Заёмное финансирование с погашением долга.")
            for key, scope, rate in [
                ("capex", "капитальные затраты", "rate"),
                ("working_capital", "оборотная линия", "rate_wc"),
            ]:
                add(key, m[key], "раунд", detail=f"Заём под {m[rate]} годовых.")
                add("interest", m[rate], scope, detail="Годовая ставка по займу.")
        for m in _PAYBACK.finditer(text):
            for key, scope in [("simple", "простая"), ("discounted", "дисконтированная")]:
                add(
                    "payback",
                    m[key],
                    scope,
                    status="forecast",
                    detail="От начала монтажа по оценке авторов. Денежные потоки требуют проверки.",
                )
        for m in _FUNDING.finditer(text):
            detail = ""
            if reader.number(m["ask"]) == reader.number(m["working_capital"]):
                detail = _allocation(ref["quote"], m["ask"])
            add("ask", m["ask"], "раунд", detail=detail or "Запрашиваемая сумма инвестиций.")
            add(
                "working_capital",
                m["working_capital"],
                "раунд",
                detail="Часть запроса на оборотные средства.",
            )
    return result
