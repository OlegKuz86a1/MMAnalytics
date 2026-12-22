import re
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal

from . import finance_reader as reader
from .finance_math import MONEY, _fmt


def direct(ref, metric, value, detail):
    amount, currency = reader.number(value)
    if amount is not None and amount > 0 and currency in MONEY:
        return dict(
            metric=metric,
            amount=amount,
            value=value,
            currency=currency,
            scope="раунд",
            period="",
            status="assumption",
            sources=[ref],
            detail=detail,
        )


def controls(refs):
    extra = []
    issues = defaultdict(list)
    for ref in refs:
        t = reader.flat(ref["quote"])

        def flag(block, label, value, detail, status="conflict", ref=ref):
            existing = next(
                (x for x in issues[block] if (x["label"], x["value"]) == (label, value)), None
            )
            if existing:
                if ref not in existing["sources"]:
                    existing["sources"].append(ref)
                return
            issues[block].append(
                dict(label=label, value=value, detail=detail, status=status, sources=[ref])
            )

        if reader.risky_scale(t):
            flag(
                "unit",
                "Цена и себестоимость",
                "Неясный масштаб",
                (
                    "У многозначных сумм стоит пометка «млн». Сверьте единицы с "
                    "прайс-листом. Маржу по этим строкам не считаем."
                ),
            )
        dates = list(dict.fromkeys(reader.YEARS.findall(t)))
        if len(dates) > 1 and "суммарно" in t and "целев" in t and "выручк" in t:
            flag(
                "finance",
                "Период финансовых целей",
                " или ".join(f"{a}–{b}" for a, b in dates[:3]),
                (
                    "На странице указано несколько периодов. Уточните годы для итоговых "
                    "сумм выручки и прибыли."
                ),
            )
        if (
            "выручк" in t
            and not re.search(r"\b(tam|sam|som)\b", t)
            and len(re.findall(rf"{reader.DIGITS} *{reader.MONEY_UNIT}", t)) >= 6
            and not re.search(r"\b20\d\d\b", t)
        ):
            flag(
                "finance",
                "Привязка выручки к периоду",
                "Нужна таблица",
                (
                    "В тексте несколько сумм. Нет однозначного соответствия годам и "
                    "сценариям. Нужна таблица с подписями."
                ),
                "review",
            )
        if re.search(r"запрашиваемый объ[её]м инвестиций\s*:\s*предлагаемый формат", t):
            flag(
                "investment",
                "Размер вложения",
                "",
                (
                    "После строки запроса сразу указан формат сделки. Запросите бюджет, "
                    "размер и график траншей."
                ),
                "missing",
            )
        match = re.search(
            rf"инвестиционный запрос\s*[:–—-]\s*({reader.DIGITS} *{reader.MONEY_UNIT})"
            r"(?!\w| *[–—-] *\d)",
            t,
        )
        if match:
            extra.append(
                direct(
                    ref, "ask", match[1], "Объём запроса. Условия получения доли требуют сверки."
                )
            )
        pair = re.search(
            rf"прямые инвестиции ({reader.DIGITS}) инвестиции ({reader.RUB}) "
            rf"({reader.DIGITS}) оценка pre[- ]money ({reader.RUB})",
            t,
        )
        if pair:
            extra.extend(
                [
                    direct(
                        ref, "ask", pair[1] + " " + pair[2], "Сумма по варианту прямого вложения."
                    ),
                    direct(
                        ref,
                        "pre_money",
                        pair[3] + " " + pair[4],
                        "Оценка до внесения денег по предложению команды.",
                    ),
                ]
            )
        if "конвертируем" in t and "прямые инвестиции" in t:
            flag(
                "investment",
                "Форма сделки",
                "Прямое вложение или заём",
                (
                    "Разберите варианты отдельно. Для займа нужны ставка, срок, условия и "
                    "цена обмена долга на долю."
                ),
                "review",
            )
        if "окупаемости" in t and "сервисной модели" in t:
            m = re.search(
                r"целевой горизонт окупаемости.{0,100}?единицы парка в сервисной модели"
                r".{0,50}? (\d+(?:[.,]\d+)?) (года?|лет)\b",
                t,
            )
            if m:
                extra.append(
                    dict(
                        metric="payback",
                        status="forecast",
                        period="",
                        scope="единица парка в сервисной модели",
                        target_months=Decimal(m[1].replace(",", ".")) * 12,
                        value=m[1] + " " + m[2],
                        amount=None,
                        currency="time",
                        sources=[ref],
                        detail=(
                            "Цель для одной единицы техники. Срок возврата денег фонду "
                            "здесь не указан."
                        ),
                    )
                )
    return [r for r in extra if r], issues


def origin(r):
    ref = r["sources"][0]
    return (ref["file"], ref["part"])


def combine(direct_rows, checked):
    rows = list(direct_rows)
    for r in checked:
        quote = reader.flat(r["sources"][0]["quote"])
        if r["metric"] == "stake" and not re.search(
            r"дол[ияю]\s+(?:фонд|инвестор)|фонд\w* (?:получ\w* )?дол", quote
        ):
            continue
        if r["metric"] == "ask" and not re.search(
            r"инвестици|вложени|раунд|за[ей]м|финансировани|привлеч", quote
        ):
            continue
        if r["metric"] in {"price", "unit_cost"} and not re.search(
            r"цен[аы]|прайс|себестоим|тариф|лицензи|руб\.?/[а-я]", quote
        ):
            continue
        if r["metric"] == "revenue" and not re.search(r"выручк|доход|revenue", quote):
            continue
        if r["metric"] == "revenue" and re.search(
            r"юридическ\w+ лиц|действующ\w+ предприяти|инн/кпп", quote
        ):
            r = dict(
                r, scope="юрлицо", detail="Показатель юрлица. Требуется выделить долю проекта."
            )
        if any(
            origin(old) == origin(r)
            and old["metric"] == r["metric"]
            and (
                old["value"] == r["value"]
                or (r["amount"] is not None and old["amount"] == r["amount"])
                or old.get("table")
            )
            for old in direct_rows
        ):
            continue
        rows.append(r)
    result = []
    keys = set()
    for r in rows:
        if (
            r["metric"] == "ask"
            and r["amount"]
            and any(
                old["metric"] == "ask"
                and old["amount"] == r["amount"]
                and old["period"] == r["period"]
                and old["scope"] == r["scope"]
                and old["currency"] == r["currency"]
                and origin(old)[0] == origin(r)[0]
                and "Заёмное финансирование" in old.get("detail", "")
                and "Объём запроса" in r.get("detail", "")
                for old in result
            )
        ):
            continue
        key = (origin(r), r["metric"], r["value"], r["scope"], r["period"], r["status"])
        if key not in keys:
            keys.add(key)
            result.append(r)
    return result


def compare_periods(rows, issues):
    groups = defaultdict(dict)
    for r in rows:
        if r["metric"] == "revenue" and r["period"] and r["amount"] is not None:
            groups[r["scope"], r["period"], r["currency"]].setdefault(r["status"], []).append(r)
    for (scope, period, unit), group in groups.items():
        if len(group.get("reported", [])) != 1 or len(group.get("forecast", [])) != 1:
            continue
        a, b = group["reported"][0], group["forecast"][0]
        if a["amount"] < 0 or b["amount"] <= 0 or unit not in MONEY:
            continue
        issues["finance"].append(
            dict(
                label=f"Приведённый результат к плану · {period}",
                value=_fmt(
                    (a["amount"] * 100 / b["amount"]).quantize(
                        Decimal("0.01"), rounding=ROUND_HALF_UP
                    )
                )
                + "%",
                status="calculated",
                detail=(
                    f"{scope}. {a['value']} ÷ {b['value']} × 100%. Уточните дату среза. По "
                    "промежуточному результату нельзя судить об исполнении годового плана."
                ),
                sources=a["sources"] + b["sources"],
            )
        )


def direct_checks(refs, issues):

    rows = []
    for ref in refs:
        t = reader.flat(ref["quote"])
        # Link an incorporated entity's scale to the legal entity, not its new project.
        if "инн" in t:
            m = re.search(
                rf"выручка в (20\d\d) году ({reader.DIGITS} *{reader.MONEY_UNIT})"
                r"(?!\w| *[–—-] *\d)",
                t,
            )
            if m and (
                r := direct(
                    ref,
                    "revenue",
                    m[2],
                    (
                        "Отдельная выручка юридического лица. Продажи нового продукта "
                        "требуют расшифровки."
                    ),
                )
            ):
                rows.append(dict(r, period=m[1], status="reported", scope="юрлицо"))
        if "эффективност" not in t or not re.search(r"руб\./км собственные силы руб\./км", t):
            continue
        price = r"(\d{1,3}(?: \d{3})*,\d\d)"
        pattern = rf"^([А-Яа-яЁё -]{{3,30}}) +{price} +{price} +([+-]?\d+(?:,\d+)?)$"
        for line in ref["quote"].splitlines():
            m = re.fullmatch(pattern, " ".join(line.split()))
            if not m:
                continue
            offer, base, stated = (
                Decimal(x.replace(" ", "").replace(",", ".")) for x in m.groups()[1:]
            )
            if base <= 0:
                continue
            saving = (base - offer) * 100 / base
            delta = abs(saving - stated)
            value = ("Дешевле на " if saving >= 0 else "Дороже на ") + _fmt(abs(saving)) + "%"
            issues["unit"].append(
                dict(
                    label=m[1] + " · 1 км",
                    value=value,
                    status="conflict" if delta > Decimal("0.1") else "calculated",
                    detail=(
                        f"Экономия покупателя относительно собственных сил. ({m[3]} − "
                        f"{m[2]}) ÷ {m[3]} × 100%. В документе указана эффективность "
                        f"{m[4]}%."
                    )
                    + (" Уточните знак и базу расчёта." if delta > Decimal("0.1") else ""),
                    sources=[ref],
                )
            )
    return rows


def compare_plans(rows, refs, issues):
    """Flag a labelled plan only if two overlapping years independently anchor the series."""
    for ref in refs:
        lines = [" ".join(x.split()) for x in ref["quote"].splitlines() if x.strip()]
        for n, line in enumerate(lines):
            if not re.fullmatch(r"20\d\d(?: 20\d\d)+(?: 20\d\d П)+", line):
                continue
            if not any("выручк" in x.lower() for x in lines[:n]):
                continue
            years = re.findall(r"(20\d\d)( П)?", line)
            data = lines[n + 1 : n + 1 + len(years)]
            if len(data) != len(years) or not data[0].startswith("млн руб. "):
                continue
            data[0] = data[0][len("млн руб. ") :]
            if not all(re.fullmatch(reader.DIGITS, x) for x in data):
                continue
            previous = {
                r["period"]: r
                for r in rows
                if r.get("table")
                and r["metric"] == "revenue"
                and r["currency"] == "RUB"
                and r["status"] == "assumption"
                and origin(r)[0] == ref["file"]
            }
            values = [reader.number(x + " млн руб.")[0] for x in data]
            if any(x is None for x in values):
                continue
            if (
                sum(
                    1
                    for (y, tag), v in zip(years, values, strict=True)
                    if not tag and y in previous and previous[y]["amount"] == v
                )
                < 2
            ):
                continue
            for (year, tag), v, x in zip(years, values, data, strict=True):
                if not tag or year not in previous or previous[year]["amount"] == v:
                    continue
                old = previous[year]
                issues["finance"].append(
                    dict(
                        label="Сопоставимость выручки · " + year,
                        value=old["value"] + " и " + x + " млн ₽",
                        status="review",
                        detail=(
                            f"За {year} год на графике {old['value']} без статуса, в плане "
                            f"{x} млн ₽. Нужна отчётность за год, чтобы установить "
                            "результат."
                        ),
                        sources=[*old["sources"], ref],
                    )
                )


def historical_inputs(refs, issues):
    """Previous funding or a multi-year plan never stands in for current sales."""
    for ref in refs:
        t = reader.flat(ref["quote"])
        number = rf"{reader.DIGITS} *{reader.MONEY_UNIT}"
        lead = re.search(rf"(?:^|[•▪] )({number}) вложено в проект\b", t)
        used = re.search(
            rf"использованный совокупный объем инвестиций в продукт.{{0,80}}?"
            rf"(> *{number})(?!\w)",
            t,
        )
        if used or lead:
            value = (used or lead)[1]
            issues["finance"].append(
                dict(
                    label="Вложено ранее",
                    status="reported",
                    value=value,
                    detail="Средства, вложенные в проект по данным команды. "
                    "Новое финансирование и поступления от клиентов учитываются отдельно.",
                    sources=[ref],
                )
            )
        for line in ref["quote"].splitlines():
            match = re.fullmatch(
                rf"[•▪-]? *выручка по проекту *[–—:] *({number})", reader.flat(line)
            )
            if match:
                issues["finance"].append(
                    dict(
                        label="Выручка проекта без периода",
                        status="reported",
                        value=match[1],
                        detail="Уточните даты и приложите реестр оплат. "
                        "Сумма без периода исключена из сравнения по годам.",
                        sources=[ref],
                    )
                )
        interval = re.search(r"расчет произведен на период (20\d\d) *[–—-] *(20\d\d)", t)
        if not interval or "выручка" not in t or "цел" not in t:
            continue
        for line in ref["quote"].splitlines():
            m = re.fullmatch(
                rf"({number}) *[–—-] *\(?от продаж (в |на )([^:()*]{{3,60}})\)?[:*]*",
                " ".join(line.split()),
                re.I,
            )
            if m:
                issues["finance"].append(
                    dict(
                        label=f"Продажи {m[2]}{m[3]}",
                        status="forecast",
                        value=m[1],
                        detail=f"За весь период {interval[1]}–{interval[2]}. "
                        "Уточните объёмы поставок по годам и пересечение каналов сбыта.",
                        sources=[ref],
                    )
                )


def order_threshold(rows, issues):
    """An illustrative inverse calculation, never a forecast of the customer count."""
    points = [
        r
        for r in rows
        if r["metric"] == "revenue"
        and r["status"] == "forecast"
        and r["currency"] in MONEY
        and (r["amount"] or 0) > 0
        and "первый год" in r.get("detail", "")
    ]
    if len(points) != 1:
        return
    r = points[0]
    values = " · ".join(
        f"{n} заказов — {_fmt(r['amount'] / n)} {MONEY[r['currency']]}" for n in (5, 10, 20)
    )
    issues["unit"].append(
        dict(
            label="Нужный доход с заказа",
            value=values,
            status="calculated",
            detail=f"Цель {r['value']} ÷ условное число равных заказов за первый год. "
            "Число заказов выбрано для проверки плана. Фактические цены и затраты неизвестны.",
            sources=r["sources"],
        )
    )
