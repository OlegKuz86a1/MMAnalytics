"""Pure arithmetic on normalized, sourced project facts. Never mix scenarios or FX.

Amounts use base currency units. Stake is in percentage points, net_burn is the
monthly net cash outflow and exit_value is the total equity value at sale.
"""

import re
from collections import defaultdict
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, localcontext

MONEY = {"RUB": "₽", "USD": "$", "EUR": "€"}
STATUS = {"reported": "По документу", "forecast": "Прогноз", "assumption": "Допущение"}
METRICS = {
    "finance": {
        "revenue": "Выручка",
        "expenses": "Расходы",
        "profit": "Чистая прибыль",
        "gross_profit": "Валовая прибыль",
        "ebitda": "Прибыль до процентов, налогов и амортизации",
        "cash": "Остаток денег",
        "net_burn": "Чистый расход денег за месяц",
    },
    "unit": {
        "price": "Цена",
        "unit_cost": "Затраты на единицу",
        "fixed_cost": "Постоянные затраты",
        "units": "Количество единиц",
        "cac": "Стоимость привлечения клиента",
        "ltv": "Валовая прибыль от клиента за весь срок",
    },
    "investment": {
        "capex": "Капитальные затраты",
        "working_capital": "Потребность в оборотных средствах",
        "ask": "Сумма вложения",
        "stake": "Доля инвестора",
        "exit_value": "Стоимость капитала при продаже",
    },
}
LABELS = {key: (block, name) for block, metrics in METRICS.items() for key, name in metrics.items()}


def _fmt(number, *, exact=False):
    # Avoid displaying nonzero fractional prices or percentages as zero.
    digits = 2 if not number else max(2, 1 - abs(number).adjusted())
    if exact:
        digits = max(digits, -number.as_tuple().exponent)
    text = f"{number:,.{digits}f}".rstrip("0").rstrip(".")
    return text.replace(",", " ").replace(".", ",")


def _refs(rows):
    result = []
    for _, sources in rows:
        for ref in sources:
            if ref not in result:
                result.append(ref)
    return result


def _groups(facts):
    groups = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for f in facts:
        key, amount, unit = f.get("metric"), f.get("amount"), f.get("currency")
        scope, period, status = f.get("scope"), f.get("period"), f.get("status")
        sources = f.get("sources")
        if (
            key not in LABELS
            or status not in STATUS
            or not isinstance(scope, str)
            or not scope.strip()
            or not isinstance(period, str)
            or not isinstance(amount, Decimal)
            or not amount.is_finite()
            or abs(amount.adjusted()) > 36
            or abs(amount.as_tuple().exponent) > 36
            or not isinstance(sources, list)
            or not sources
            or not all(isinstance(s, dict) and s for s in sources)
        ):
            continue
        required = {"stake": "%", "units": "count"}.get(key)
        if unit not in ((required,) if required else MONEY):
            continue
        if not period.strip() and (scope != "раунд" or key not in ("ask", "stake")):
            continue
        groups[scope, period.strip(), status][key, unit][amount].extend(sources)
    return groups


def _same_page(rows):
    refs = _refs(rows)
    return bool(refs[0].get("file") and refs[0].get("part")) and all(
        r.get("file") == refs[0]["file"] and r.get("part") == refs[0]["part"] for r in refs
    )


def _calculate(data, previous, context, currency, year, undated):
    rows = []
    symbol = MONEY[currency]

    def money(amount, *, rounded=False):
        return f"{_fmt(amount, exact=not rounded)} {symbol}"

    def add(block, label, value, formula, *keys):
        rows.append(
            dict(
                block=block,
                label=label,
                value=value,
                detail=f"{context}. {formula}",
                status="calculated",
                sources=_refs(data[k] for k in keys),
            )
        )

    def n(key):
        return data[key][0] if key in data else None

    revenue = n("revenue")
    if revenue is not None and revenue >= 0:
        if previous and previous[0] > 0:
            data["previous"] = previous
            growth = (revenue - previous[0]) * 100 / previous[0]
            add(
                "finance",
                "Изменение выручки за год",
                _fmt(growth) + "%",
                f"({money(revenue)} ÷ {money(previous[0])} за {year - 1} год − 1) × 100%.",
                "revenue",
                "previous",
            )
        if revenue > 0:
            for key, label in [
                ("gross_profit", "Валовая маржа"),
                ("ebitda", "Маржа EBITDA"),
                ("profit", "Рентабельность продаж"),
            ]:
                if key in data:
                    add(
                        "finance",
                        label,
                        _fmt(n(key) * 100 / revenue) + "%",
                        f"{LABELS[key][1]} {money(n(key))} ÷ выручка {money(revenue)} × 100%.",
                        key,
                        "revenue",
                    )
        if "expenses" in data and n("expenses") >= 0:
            add(
                "finance",
                "Выручка за вычетом указанных расходов",
                money(revenue - n("expenses")),
                f"{money(revenue)} − {money(n('expenses'))}. Состав расходов требует сверки.",
                "revenue",
                "expenses",
            )

    if "cash" in data and "net_burn" in data and n("cash") >= 0 and n("net_burn") > 0:
        add(
            "finance",
            "На сколько хватит денег",
            _fmt(n("cash") / n("net_burn")) + " мес.",
            f"Остаток {money(n('cash'))} ÷ чистый расход {money(n('net_burn'))} в месяц. "
            "Расход остаётся постоянным, новых вложений нет.",
            "cash",
            "net_burn",
        )

    if "ltv" in data and "cac" in data and n("cac") > 0:
        add(
            "unit",
            "Валовая прибыль от клиента к затратам на привлечение",
            _fmt(n("ltv") / n("cac")) + " ×",
            f"{money(n('ltv'))} ÷ {money(n('cac'))}. Для одной группы клиентов. "
            "Срок возврата денег из этого отношения определить нельзя.",
            "ltv",
            "cac",
        )

    price, cost, fixed = n("price"), n("unit_cost"), n("fixed_cost")
    if price is not None and cost is not None and price > 0 and cost >= 0:
        margin = price - cost
        expr = f"Цена {money(price)} − затраты {money(cost)}."
        add("unit", "Маржа на единицу", money(margin), expr, "price", "unit_cost")
        add(
            "unit",
            "Маржа в процентах от цены",
            _fmt(margin * 100 / price) + "%",
            f"({money(price)} − {money(cost)}) ÷ {money(price)} × 100%.",
            "price",
            "unit_cost",
        )
        if "units" in data and n("units") > 0:
            add(
                "unit",
                "Маржа со всего объёма",
                money(n("units") * margin),
                f"{_fmt(n('units'), exact=True)} ед. × ({money(price)} − {money(cost)}). "
                "При продаже всего объёма по указанной цене.",
                "units",
                "price",
                "unit_cost",
            )
        if fixed is not None and fixed > 0:
            if margin > 0:
                qty = (fixed / margin).to_integral_value(rounding=ROUND_CEILING)
                value = _fmt(qty) + " ед."
                formula = f"{money(fixed)} ÷ ({money(price)} − {money(cost)}), округляем вверх."
            else:
                value = "Недостижима"
                formula = f"{expr} При такой цене не покрыть постоянные затраты {money(fixed)}."
            add(
                "unit",
                "Точка безубыточности",
                value,
                formula + " Для целых единиц, если указаны все переменные затраты без постоянных.",
                "fixed_cost",
                "price",
                "unit_cost",
            )

    if (
        "capex" in data
        and "working_capital" in data
        and n("capex") >= 0
        and n("working_capital") >= 0
    ):
        initial = n("capex") + n("working_capital")
        add(
            "investment",
            "Капитальные затраты и оборотные средства",
            money(initial),
            f"Капитальные затраты {money(n('capex'))} + оборотные средства "
            f"{money(n('working_capital'))}. Только эти две статьи, если они не пересекаются.",
            "capex",
            "working_capital",
        )

    ask, stake = n("ask"), n("stake")
    if ask is not None and ask > 0 and stake is not None and 0 < stake <= 100:
        if undated and not _same_page([data["ask"], data["stake"]]):
            return rows
        post = ask * 100 / stake
        formula = f"{money(ask)} ÷ {_fmt(stake, exact=True)}%"
        condition = "Если всё вложение поступит в капитал компании в обмен на указанную долю."
        add(
            "investment",
            "Оценка после вложения",
            money(post, rounded=True),
            f"{formula}. {condition}",
            "ask",
            "stake",
        )
        add(
            "investment",
            "Оценка до вложения",
            money(post - ask, rounded=True),
            f"{formula} − {money(ask)}. {condition}",
            "ask",
            "stake",
        )
        if "exit_value" in data and n("exit_value") >= 0:
            proceeds = n("exit_value") * stake / 100
            add(
                "investment",
                "Возврат при продаже доли",
                _fmt(proceeds / ask) + " ×",
                f"{money(n('exit_value'))} × {_fmt(stake, exact=True)}% = {money(proceeds)}. "
                f"Делим на вложение {money(ask)}. Доля неизменна, выплаты пропорциональны. "
                "Без налогов, комиссий и промежуточных выплат. Это кратность, без учёта срока.",
                "exit_value",
                "stake",
                "ask",
            )
    return rows


def derive(facts):
    """Return display-ready rows with just the sources used in each formula."""
    groups = _groups(facts)
    out = []
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 120, ROUND_HALF_UP
        for (scope, period, status), group in groups.items():
            context = " · ".join([STATUS[status], scope, period or "дата не указана"])
            year = int(period) if re.fullmatch(r"[1-9][0-9]{3}", period) else None
            previous = groups.get((scope, str(year - 1), status), {}) if year else {}
            for (key, unit), values in group.items():
                if len(values) <= 1:
                    continue
                block, label = LABELS[key]
                tag = MONEY.get(unit, "ед." if unit == "count" else "%")
                out.append(
                    dict(
                        block=block,
                        label=label,
                        value=" или ".join(f"{_fmt(x, exact=True)} {tag}" for x in sorted(values)),
                        detail=f"{context}. Значения расходятся. Показатель исключён из расчётов.",
                        status="conflict",
                        sources=_refs(values.items()),
                    )
                )
            for currency in MONEY:
                data = {
                    k: next(iter(v.items()))
                    for (k, c), v in group.items()
                    if c == currency and len(v) == 1
                }
                if not data:
                    continue
                # A dimensionless fact must never silently attach to two currencies.
                for metric, unit, anchor in [("stake", "%", "ask"), ("units", "count", "price")]:
                    values = group.get((metric, unit), {})
                    if len(values) == 1 and sum(k == anchor for k, _ in group) == 1:
                        data[metric] = next(iter(values.items()))
                old = previous.get(("revenue", currency), {})
                prior = next(iter(old.items())) if len(old) == 1 else None
                out.extend(_calculate(data, prior, context, currency, year, not period))
    return out
