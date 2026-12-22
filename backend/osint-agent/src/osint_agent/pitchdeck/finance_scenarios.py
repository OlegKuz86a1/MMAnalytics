"""Show what must hold, without predicting valuation or success probabilities."""

from decimal import Decimal

from .finance_controls import origin
from .finance_math import MONEY, _fmt


def refs(rows):
    out = []
    for r in rows:
        for s in r["sources"]:
            if s not in out:
                out.append(s)
    return out


def money(n, currency):
    return (_fmt(n / 10**6) + " млн " if abs(n) >= 1000000 else _fmt(n) + " ") + MONEY[currency]


def scenarios(rows, calculated, blocks):
    def one(name):
        found = [r for r in rows if r["metric"] == name]
        if len(found) == 1 and (found[0]["amount"] or 0) > 0:
            return found[0]

    def case(title, cond, result, check, sources):
        return dict(title=title, condition=cond, result=result, check=check, sources=sources)

    ask = one("ask")
    stake = one("stake")
    pre = one("pre_money")
    if (
        ask
        and stake
        and origin(ask) == origin(stake)
        and any(c["label"] == "Оценка после вложения" for c in calculated)
    ):
        cash = ask["amount"]
        share = stake["amount"] / 100
        unit = ask["currency"]
        return [
            case(
                title,
                (
                    f"Доля фонда остаётся {_fmt(share * 100)}%. Выплаты пропорциональны "
                    "долям, без комиссий, налогов и промежуточных выплат."
                ),
                (
                    f"Для выплаты {money(cash * n, unit)} стоимость всех долей при продаже "
                    f"должна составить около {money(cash * n / share, unit)}. Расчёт по "
                    "формуле «выплата ÷ доля»."
                ),
                (
                    "Уточнить срок, возможное уменьшение доли и первоочередные выплаты "
                    "другим инвесторам."
                ),
                refs([ask, stake]),
            )
            for n, title in [
                (1, "Вернуть вложенное"),
                (2, "Вернуть две суммы вложения"),
                (3, "Вернуть три суммы вложения"),
            ]
        ]
    if ask and pre and origin(ask) == origin(pre) and ask["currency"] == pre["currency"]:
        a, p = ask["amount"], pre["amount"]
        unit = ask["currency"]
        return [
            case(
                title,
                (
                    f"Весь взнос {money(a, unit)} поступает компании. Оценка до сделки "
                    f"равна {_fmt(f * 100)}% от предложенной суммы {money(p, unit)}."
                ),
                (
                    f"После вложения капитал оценён в {money(p * f + a, unit)}. Доля нового "
                    f"инвестора {_fmt(100 * a / (p * f + a))}% = взнос ÷ оценка после "
                    "сделки."
                ),
                (
                    "Только для прямого вложения. Проверить права владельцев и условия "
                    "обмена займа на долю."
                ),
                refs([ask, pre]),
            )
            for f, title in [
                (Decimal("0.8"), "Оценка ниже на 20%"),
                (Decimal(1), "Оценка из предложения"),
                (Decimal("1.2"), "Оценка выше на 20%"),
            ]
        ]
    rates = [r for r in rows if r["metric"] == "interest"]
    cap, wc = one("capex"), one("working_capital")
    if (
        ask
        and cap
        and wc
        and len(rates) == 2
        and len({origin(r) for r in [ask, cap, wc, *rates]}) == 1
        and len({r["currency"] for r in [ask, cap, wc]}) == 1
        and cap["amount"] + wc["amount"] == ask["amount"]
        and len({r["amount"] for r in rates}) == 1
        and (rates[0]["amount"] or 0) > 0
    ):
        rate = rates[0]["amount"]
        unit = ask["currency"]
        return [
            case(
                title,
                (
                    f"Заём на оборудование выбран полностью. Использовано {f}% оборотной "
                    f"линии. Ставка {_fmt(rate)}% годовых."
                ),
                (
                    "При постоянном долге "
                    f"{money(cap['amount'] + wc['amount'] * f / 100, unit)} проценты за год "
                    "составят "
                    f"{money((cap['amount'] + wc['amount'] * f / 100) * rate / 100, unit)}. "
                    "Долг × годовая ставка."
                ),
                (
                    "Проверить даты выдачи, комиссии и график погашения. Возврат основной "
                    "суммы считается отдельно."
                ),
                refs([ask, cap, wc, *rates]),
            )
            for f, title in [
                (0, "Без оборотной линии"),
                (50, "Половина оборотной линии"),
                (100, "Полный лимит"),
            ]
        ]
    if (
        ask
        and wc
        and origin(ask) == origin(wc)
        and ask["amount"] == wc["amount"]
        and ask["currency"] == wc["currency"]
    ):
        a = ask["amount"]
        u = ask["currency"]
        return [
            case(
                title,
                (
                    f"Потребность в оборотном капитале составит {n}% от {money(a, u)}. "
                    "Финансирование остаётся неизменным."
                ),
                f"Понадобится {money(a * n / 100, u)}. "
                + (
                    "Средств будет достаточно без запаса."
                    if n == 100
                    else ("Запас " if n < 100 else "Дефицит ")
                    + money(abs(a * (100 - n) / 100), u)
                    + "."
                ),
                (
                    "Проверить сроки оплаты заказчиками и закупки сырья по месяцам. Бюджет "
                    "статей может отличаться от пика потребности в деньгах."
                ),
                refs([ask, wc]),
            )
            for n, title in [
                (80, "Потребность ниже"),
                (100, "Бюджет команды"),
                (120, "Потребность выше"),
            ]
        ]
    forecasts = [
        r
        for r in rows
        if r["metric"] == "revenue"
        and r["status"] == "forecast"
        and (r["amount"] or 0) > 0
        and r["period"]
        and not r["scope"].startswith("юрлицо")
        and " · с " not in r["scope"]
    ]
    if forecasts:
        # Prefer the first complete budget with both costs and revenue. Never pool customer rows.
        def costs(r):
            return [
                x
                for x in rows
                if x["metric"] == "expenses"
                and x["amount"] is not None
                and all(x[k] == r[k] for k in ("period", "scope", "currency", "status"))
            ]

        r = min(forecasts, key=lambda x: (len(costs(x)) != 1, len(x["scope"]), x["period"]))
        same = [x for x in forecasts if all(x[k] == r[k] for k in ("scope", "period", "currency"))]
        if len({x["amount"] for x in same}) == 1:
            result = []
            for factor, title in [
                (80, "На 20% ниже ориентира"),
                (100, "Ориентир из документа"),
                (120, "На 20% выше ориентира"),
            ]:
                target = r["amount"] * factor / 100
                cond = (
                    f"{r['scope']} · {r['period']}. Доход равен {factor}% от "
                    f"{r['value'].rstrip('.')}."
                )
                desc = f"Расчётный доход {money(target, r['currency'])}."
                used = [r]
                if len(costs(r)) == 1:
                    cost = costs(r)[0]
                    used.append(cost)
                    desc += f" При неизменных расходах {cost['value']} разница"
                    desc += f" составит {money(target - cost['amount'], r['currency'])}."
                    desc += " Чистая прибыль требует отдельного расчёта."
                result.append(
                    case(
                        title,
                        cond,
                        desc,
                        (
                            "Сверить оплаченные заказы, затраты и даты платежей. Доход "
                            "проекта сам по себе не определяет возврат фонду."
                        ),
                        refs(used),
                    )
                )
            return result
    fleet = [r for r in rows if r.get("target_months")]
    if len(fleet) == 1:
        target = fleet[0]
        months = target["target_months"]
        if months == int(months) and 12 <= months <= 120:
            return [
                case(
                    title,
                    f"Срок окупаемости прибора {target['value']} ({months.normalize():f} мес.). "
                    f"За весь срок оплачены {int(months) - idle} мес.",
                    f"Нужный денежный поток за оплаченный месяц после всех расходов — "
                    f"{_fmt(100 / (months - idle))}% первоначальных затрат. "
                    f"Расчёт равен 100% ÷ {int(months) - idle}.",
                    "Уточнить стоимость оборудования и простой. Расчёт без дисконтирования "
                    "и перепродажи относится к единице парка, без оценки дохода фонда.",
                    target["sources"],
                )
                for idle, title in [
                    (0, "Без простоев"),
                    (3, "Три месяца простоя"),
                    (6, "Шесть месяцев простоя"),
                ]
            ]
    # If numbers are not safely comparable, describe what changes the investment decision.
    b = {x["id"]: x for x in blocks}
    out = []
    for group, title, condition, result in [
        (
            "finance",
            "Продажи задержатся",
            "Если оплата заказов придёт позже плана.",
            (
                "Определить максимальный кассовый разрыв по месяцам и пересчитать "
                "потребность в деньгах."
            ),
        ),
        (
            "unit",
            "Поставка повторится",
            "Если второй заказ потребует такой же настройки и сопровождения.",
            (
                "Сравнить оплату и прямые затраты по двум поставкам. Повторный заказ может "
                "не снизить расходы."
            ),
        ),
        (
            "investment",
            "Вложение по частям",
            "Если финансирование привязать к проверяемому результату.",
            (
                "Согласовать подтверждение результата и бюджет до следующего платежа. "
                "Условий для расчёта доходности пока недостаточно."
            ),
        ),
    ]:
        block = b[group]
        evidence = block["sources"] or refs(block["items"])[:2]
        if evidence:
            out.append(case(title, condition, result, block["question"], evidence))
    return out
