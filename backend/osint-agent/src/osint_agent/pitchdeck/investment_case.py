"""Evaluate the business separately from the transaction. No judgment from field counts."""

import re

from . import company_memo as cm
from . import underwriting as u

# These are explicit screening assumptions, not estimated returns or thresholds learned from deals.
BASIS = {
    "team": ("Есть распределение функций", "Команда показывает опыт по сходным задачам"),
    "market": ("Определён сегмент покупателей", "Есть расчёт рынка через число применений и цену"),
    "product": (
        "Понятен механизм работы",
        "Есть результат на объекте или сверка с контрольным методом",
    ),
    "problem": ("Названа задача клиента", "Измерены потери клиента"),
    "solution": ("Заявлено преимущество", "Показан эффект при сопоставимых условиях"),
    "business": ("Описан источник дохода", "Раскрыты цена и прямые затраты на единицу"),
    "finance": ("Есть ориентир для проверки", "Представлены данные для расчёта маржи по продукту"),
    "traction": ("Есть примеры работ или пилотов", "Показаны суммы и даты повторных оплат"),
    "deal": ("Указаны сумма и назначение", "Описаны доля и условия выхода"),
}
METHOD = (
    "Предварительная оценка. Негативный результат даёт 2 балла, исходное обоснование даёт 5, "
    "конкретный результат или проверяемый расчёт даёт 8 из 10. "
    "При нехватке сведений балл остаётся открытым. Доходность по этой шкале предсказать нельзя."
)
BUSINESS = (
    "Учитываем команду, рынок, продукт и продажи. Умножаем балл каждого фактора на его вес, "
    "складываем и делим на сумму весов этих четырёх факторов (75 %)."
)


def corroborated(key, x):
    """High marks require evidence in a single cited passage, not keywords across files."""
    patterns = {
        "traction": (r"повторн", r"оплач|получен\w* плат", r"\d\s*(?:тыс|млн|₽|руб)", r"20\d\d"),
        "market": (r"(?:цена|тариф|стоимость)", r"\d", r"руб|₽|евро|долл"),
        "team": (r"опыт|стаж|лет|работал|руководил",),
        "product": (r"измерен|эталон|испытан|приёмк|приемк", r"\d"),
        "solution": (r"\d", r"сравнен|сократил|снизил|увеличил"),
        "problem": (r"\d", r"потер|убыт|ущерб", r"руб|₽|евро|долл"),
        "business": (r"цен[аы]|тариф", r"себестоим|прямые затрат", r"\d"),
        "finance": (
            r"марж|валов.{1,4} прибыл",
            r"себестоим|прямые затрат",
            r"выручк|цен[аы]",
            r"\d",
        ),
        "deal": (r"\d", r"дол[яию]|акци", r"выход|выкуп"),
    }
    return any(
        all(re.search(p, s.get("quote", ""), re.I) for p in patterns[key]) for s in x["sources"]
    )


def reason(key, x):
    if not x or x["signal"] == "none":
        return None, "Нет основания для оценки"
    if key == "team" and x.get("basis") == "quoted":
        return 5, "Есть сведения о составе команды"
    if x["signal"] == "concern":
        return 2, "Есть отрицательный результат"
    positive = x["signal"] == "positive" and corroborated(key, x)
    return (8 if positive else 5), BASIS[key][int(positive)]


def risk(title, text, action, sources, high=False):
    return dict(
        title=title, text=text, action=action, sources=sources, level="high" if high else "medium"
    )


def item(text, sources, title=""):
    return dict(title=title, text=text, sources=sources)


def facts(x):
    return item(x["fact"], x["sources"])


def records(report):
    result = []
    for r in (report.get("claim_check") or {}).get("items", []):
        if r.get("status") == "conflict" and r.get("refs"):
            result.append(
                risk(
                    "Расхождение в данных",
                    r["claim"] + " " + r["reason"],
                    r.get("question") or "Запросите первичный документ.",
                    r["refs"],
                    True,
                )
            )
    analysis = (report.get("investment") or {}).get("analysis") or {}
    for pair in (analysis.get("cross") or {}).get("items", []):
        if pair.get("status") == "conflict" and pair.get("sources"):
            result.append(
                risk(
                    "Расхождение в документах", pair["text"], pair["action"], pair["sources"], True
                )
            )
    return result


def rating(report, sections):
    role = report.get("recipient") or {}
    check = report.get("company_check") or {}
    inn = (check.get("profile") or {}).get("inn")
    record = check.get("registry_record") or {}
    inactive = record.get("active") is False
    party = bool(
        inn
        and role.get("state") == "named"
        and role.get("inn") == inn
        and record.get("inn") == inn
        and record.get("active") is True
    )
    risks = records(report)
    gates = []
    conflict = bool(risks)
    if inactive:
        url = record.get("url") or check.get("registry")
        risks.insert(
            0,
            risk(
                "Статус юрлица",
                record.get("status") or "Компания не действует.",
                "Проверьте права на технологию, активы и действующие договоры.",
                [dict(url=url, place="Чеко")] if url else [],
                True,
            ),
        )
    if not party:
        risks.append(
            risk(
                "Сторона сделки",
                (
                    "Нужно сверить реквизиты и статус получателя с реестром."
                    if role.get("state") == "named"
                    else role.get("text") or "Получатель денег не подтверждён."
                ),
                "Получите проект условий с ИНН получателя. Сверьте его с действующей компанией.",
                role.get("sources") or [],
                True,
            )
        )
    else:
        gates.append(
            dict(
                title="Получатель средств",
                status="Реквизиты совпали",
                text=role.get("text") or "Получатель указан в документах.",
                sources=role.get("sources") or [],
            )
        )
    factors = []
    for key, (_, weight, _, _) in cm.CHAPTERS.items():
        if not weight:
            continue
        x = sections.get(key)
        score, why = reason(key, x)
        sources = x["sources"] if x else []
        if (
            key == "deal"
            and score in (5, 8)
            and not any(
                re.search(r"\d", s.get("quote", ""))
                and re.search(r"инвестиц|раунд|привлеч", s.get("quote", ""), re.I)
                for s in sources
            )
        ):
            score, why = None, "Нет суммы и назначения инвестиций"
        if key == "deal" and not party:
            score, why = None, "Нет подтверждённой стороны сделки"
            sources = role.get("sources") or sources
        if key == "finance" and score in (None, 5):
            score, why = None, "Нет расчёта маржи по продукту"
        if (
            key == "market"
            and any(
                m.get("topic") == "market" and m.get("calculation") == "volume"
                for m in report.get("underwriting", {}).get("metrics", [])
            )
            and x
            and x["signal"] == "basic"
        ):
            score, why = 8, BASIS[key][1]
            sources = next(
                m["sources"]
                for m in report["underwriting"]["metrics"]
                if m.get("calculation") == "volume"
            )
        if x and x["signal"] == "concern":
            risks.append(risk(cm.CHAPTERS[key][0], x["fact"], x["ask"], sources, True))
        factors.append(
            dict(
                id=key,
                title=cm.CHAPTERS[key][0],
                score=score,
                weight=weight,
                why=why,
                sources=sources,
            )
        )
    for key, x in sections.items():
        if x["signal"] == "concern" and not cm.CHAPTERS[key][1]:
            risks.append(risk(cm.CHAPTERS[key][0], x["fact"], x["ask"], x["sources"], True))
    high = any(r["level"] == "high" for r in risks)
    # Normalize only the fixed four operating dimensions. Never silently reweight unknowns.
    operating = [f for f in factors if f["id"] in {"team", "market", "product", "traction"}]
    business = None
    if all(f["score"] is not None for f in operating):
        business = round(
            sum(f["score"] * f["weight"] for f in operating) / sum(f["weight"] for f in operating),
            2,
        )
    if inactive:
        decision = "Приостановить сделку. Выяснить, у кого активы и права на продукт."
    elif conflict or any(x["signal"] == "concern" for x in sections.values()):
        decision = "До обсуждения условий проверить выявленные риски и расхождения."
    elif not party:
        decision = (
            "Продолжить проверку продукта. Уточнить, кто получит инвестиции."
            if business is not None
            else "Уточнить получателя инвестиций и запросить основания для оценки бизнеса."
        )
    elif business is None:
        decision = "Запросить недостающие доказательства до оценки бизнеса."
    elif any(x["score"] is None for x in factors):
        decision = "Проверить экономику продукта и запросить условия раунда."
    else:
        decision = "Передать материалы на разбор инвестиционному аналитику."
    total = None if high else cm.grading(factors)[1]
    if high:
        outcome = "Оценка сделки отложена. Сначала нужно снять существенные риски."
    elif total is None:
        outcome = "Оценка сделки отложена. Для итогового балла нужны данные по всем шести факторам."
    else:
        outcome = "Балл учитывает шесть факторов. Решение принимает инвесткомитет."
    return dict(
        factors=factors,
        decision=decision,
        risks=risks,
        gates=gates,
        business=business,
        business_basis=BUSINESS,
        total=total,
        outcome=outcome,
    )


def valid(report):
    data = report.get("underwriting") or {}
    return (
        data.get("method") == u.VERSION
        and data.get("model") == "qwen4"
        and data.get("input_hash") == u.binding(report)
        and bool(data.get("sections"))
        and not any(f.get("note") for s in report.get("sections", []) for f in s.get("fields", []))
    )


def shape(report, memo):
    from . import agent_review

    review = agent_review.current(report)
    data = report["underwriting"]
    sections = data["sections"]
    cards = data["cards"]
    rating_data = rating(report, sections)
    metrics = data["metrics"]
    memo.update(rating_data)
    memo["automatic"] = True
    memo["method"] = METHOD
    memo["metrics"] = metrics
    memo["coverage"] = len(sections)
    memo["quoted"] = sum(x.get("basis") == "quoted" for x in sections.values())
    memo["review"] = (
        f"Qwen4 и автоматическая сверка. Тем с источниками — {len(sections)} из 9. "
        f"Тем с прямыми выдержками из документов — {memo['quoted']}."
    )
    memo["scenarios"] = [cards[k] for k in ("upside", "downside") if k in cards]
    memo["lead"] = cards.get("lead") or next(
        (facts(sections[k]) for k in ("product", "problem", "solution") if k in sections),
        item("Недостаточно данных о продукте.", []),
    )
    for label, keys in (
        ("strengths", ("advantage", "advantage2")),
        ("weaknesses", ("limitation", "limitation2")),
    ):
        memo[label] = [cards[k] for k in keys if k in cards]
    if not memo["strengths"]:
        memo["strengths"] = [
            item(x["fact"], x["sources"], cm.CHAPTERS[k][0])
            for k, x in sections.items()
            if x["signal"] == "positive"
        ][:2]
    if not memo["strengths"]:
        memo["strengths"] = [
            item(sections[k]["fact"], sections[k]["sources"], cm.CHAPTERS[k][0])
            for k in ("product", "team")
            if k in sections and sections[k]["signal"] == "basic"
        ]
    if not memo["weaknesses"]:
        memo["weaknesses"] = [item(x["text"], x["sources"], x["title"]) for x in memo["risks"][:2]]
    memo["questions"] = []
    for c in memo["chapters"]:
        key = c["id"]
        x = sections.get(key)
        f = next((v for v in memo["factors"] if v["id"] == key), None)
        score, why = reason(key, x) if not f else (f["score"], f["why"])
        c.update(score=score, why=why, checks=[], lines=[], gap="", verdict="", question="")
        if x:
            c.update(lines=[facts(x)], verdict=x["effect"], gap=x["gap"])
            memo["questions"].append(item(x["ask"], x["sources"], c["title"]))
            if (
                key in ("finance", "traction", "deal")
                and score in (None, 5)
                and x["signal"] != "concern"
            ):
                memo["risks"].append(risk(c["title"], x["effect"], x["ask"], x["sources"]))
        if (
            key == "market"
            and f["score"] == 8
            and any(row.get("calculation") == "volume" for row in metrics)
        ):
            line = next(row for row in metrics if row.get("calculation") == "volume")
            c.update(verdict=line["context"])
            c["lines"].append(
                item(line["value"] + " по расчёту " + line["reference"] + ".", line["sources"])
            )
        for name, topic in agent_review.cross_review.TOPICS.items():
            detail = review.get("lines", {}).get(name)
            if topic["chapter"] == key and detail:
                label = (
                    "по документам проекта"
                    if detail["basis"] == "documents"
                    else "сверка с внешним источником"
                )
                c["lines"].append(dict(detail, title=f"{topic['title']} ({label})"))
        if key in agent_review.TYPES and (line := review.get("lines", {}).get(key)):
            title = "Выручка и продукт" if key == "finance" else "Что подтверждает закупка"
            c["lines"].append(dict(line, title=title))
            if key == "traction":
                memo["demand"] = None
        if key == "deal":
            c["lines"].extend(memo["scenarios"])
        if not x:
            memo["questions"].append(item(cm.CHAPTERS[key][2], [], c["title"]))
    for r in memo["risks"]:
        memo["gates"].append(
            dict(
                title=r["title"],
                status="До переговоров" if r["level"] == "high" else "Уточнить",
                text=r["action"],
                sources=r["sources"],
            )
        )
    return memo
