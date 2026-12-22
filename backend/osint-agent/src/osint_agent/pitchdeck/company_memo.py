"""One source of company-report figures, chapter order and evidence for HTML and DOCX."""

import asyncio
from decimal import Decimal

import httpx

from ..research import russian
from . import registry_match


def entities(check):
    if not check:
        return []
    root = check.get("registry_record") or {}
    inn = root.get("inn") or (check.get("profile") or {}).get("inn")
    return [
        dict(
            inn=inn,
            company=check.get("company"),
            url=root.get("url") or check.get("registry"),
            ogrn=root.get("ogrn") or check.get("ogrn"),
            status=root.get("status"),
            active=root.get("active"),
        ),
        *(check.get("related_entities") or []),
    ]


def people(data, entry):
    info = registry_match.record(data, entry["inn"])
    if not info or (entry.get("ogrn") and info["ogrn"] != entry["ogrn"]):
        return []
    out = []
    for group, default in [
        (data.get("Руковод"), "Руководитель"),
        ((data.get("Учред") or {}).get("ФЛ"), "Учредитель"),
    ]:
        for row in group or []:
            if name := row.get("ФИО"):
                item = dict(name=name.title(), role=(row.get("НаимДолжн") or default).capitalize())
                if item not in out:
                    out.append(item)
    return out


async def officers(check, key):
    if not key:
        return {}
    async with httpx.AsyncClient(timeout=6, trust_env=False) as client:

        async def fetch(entry):
            data = (await russian.registry(client, key, entry["inn"]))["data"]
            return entry["inn"], people(data, entry)

        found = await asyncio.gather(
            *(fetch(e) for e in entities(check)[:6] if e.get("inn") and russian.legal(e["inn"])),
            return_exceptions=True,
        )
    return dict(x for x in found if isinstance(x, tuple))


def amount(value):
    if value is None:
        return "Нет данных"
    return f"{value:,.0f} ₽".replace(",", " ")


def accounts(check):
    records = {
        int(a["year"]): a
        for a in check.get("years") or []
        if a.get("year") and any(a.get(k) is not None for k in ("revenue", "net_profit"))
    }
    result = []
    for year in sorted(records)[-3:]:
        a = records[year]
        prev = records.get(year - 1, {}).get("revenue")
        sales = a.get("revenue")
        change = (
            f"{(sales / prev - 1) * 100:+.1f} %".replace(".", ",")
            if sales is not None and prev and prev > 0
            else "Нет базы"
        )
        result.append(
            dict(
                year=year,
                revenue=amount(sales),
                profit=amount(a.get("net_profit")),
                change=change,
                sources=[
                    dict(url=u, place=str(y))
                    for y in ([year, year - 1] if change != "Нет базы" else [year])
                    if (u := records[y].get("url") or check.get("registry"))
                ],
            )
        )
    return result


# Every factor has five explicit questions. An empty field gives no evidence,
# but can never prove a negative fact about the company.
CHAPTERS = {
    "team": (
        "Команда и ответственность",
        30,
        "Кто сохранит права и продолжит работу после сделки?",
        [
            ("Состав команды", "members team"),
            ("Роли", "duties management"),
            ("Отраслевой опыт", "experience engineering scientific"),
            ("Штат и найм", "staff hiring"),
            ("Мотивация и доли", "motivation capital"),
        ],
    ),
    "market": (
        "Рынок и выбор заказчика",
        25,
        "Какую часть рынка можно занять при текущих ценах и сроках продаж?",
        [
            ("Сегмент", "market"),
            ("Рынок России", "ru"),
            ("Зарубежный рынок", "world"),
            ("Темпы роста", "growth"),
            ("Альтернативы", "rivals comparison"),
        ],
    ),
    "product": (
        "Продукт и готовность технологии",
        10,
        "Что работает в штатном режиме и кто принял результат?",
        [
            ("Характеристики", "product"),
            ("Зрелость", "stage ready prototype"),
            ("Производство", "production process"),
            ("Испытания", "acts near"),
            ("Защита разработки", "ip patents protect cert"),
        ],
    ),
    "problem": (
        "Задача и потери клиента",
        0,
        "Сколько стоит бездействие в расчёте на одного клиента?",
        [
            ("Покупатель", "buyers"),
            ("Задача", "pain"),
            ("Ограничения аналогов", "comparison"),
            ("Проверка у клиента", "cases tests"),
            ("Размер эффекта", "effect"),
        ],
    ),
    "solution": (
        "Какую пользу получает клиент",
        0,
        "Что меняется при переходе с действующего решения?",
        [
            ("Принцип работы", "description"),
            ("Преимущество", "benefit"),
            ("Сравнение", "comparison"),
            ("Измеримый результат", "effect"),
            ("Проверка результата", "tests acts"),
        ],
    ),
    "business": (
        "Экономика продаж",
        0,
        "Сколько остаётся после производства, внедрения и поддержки?",
        [
            ("Предложение", "offer"),
            ("Источник дохода", "business"),
            ("Цена", "prices offers"),
            ("Затраты", "cost"),
            ("Договоры", "contracts"),
        ],
    ),
    "finance": (
        "Финансы проекта",
        15,
        "Какие платежи подтверждают выручку именно по продукту?",
        [
            ("Фактические продажи", "actual"),
            ("План", "plan"),
            ("Основания прогноза", "assumptions"),
            ("Риски финансирования", "money"),
            ("Обязательства", "debt"),
        ],
    ),
    "traction": (
        "Продажи и исполнение планов",
        10,
        "Какие пилоты привели к оплате и повторным заказам?",
        [
            ("Воронка", "pipeline"),
            ("Спрос", "demand"),
            ("Результаты пилотов", "tests"),
            ("Приёмка", "acts"),
            ("Доли клиентов", "share"),
        ],
    ),
    "deal": (
        "Условия входа и возврат капитала",
        10,
        "Кто получит деньги, на каких условиях и как фонд сможет выйти?",
        [
            ("Сторона сделки", "legal"),
            ("Структура владения", "capital"),
            ("Условия раунда", "deal"),
            ("Цель вложений", "uses"),
            ("Права на продукт", "ip"),
        ],
    ),
}


def grading(grids):
    factors = [
        dict(title=g["title"], weight=g["weight"], score=g["score"]) for g in grids if g["weight"]
    ]
    total = None
    if sum(f["weight"] for f in factors) == 100 and all(f["score"] is not None for f in factors):
        total = float(sum(Decimal(str(f["score"])) * f["weight"] for f in factors) / 100)
    return factors, total


def chapter(key, row, answer, notes):
    title, weight, ask, criteria = CHAPTERS[key]
    checks = []
    for label, fields in criteria:
        ref = answer(fields.split())
        checks.append(
            dict(label=label, text=ref["text"] if ref else "", sources=[ref] if ref else [])
        )
    # A reviewed exhibit can qualify a prior field or correct a PDF table
    # without changing the source documents or the cached extraction.
    for index, check in enumerate(checks):
        extra = (notes.get("basis") or {}).get(str(index))
        if extra and extra.get("sources") and extra.get("text"):
            check.update(text=extra["text"], sources=extra["sources"])
            check["status"] = "Частично" if extra.get("partial") else "Есть данные"
    score = sum(1 if c.get("status") == "Частично" else 2 for c in checks if c["sources"])
    answered = [c for c in checks if c["sources"]]
    quote = row.get("sources") or []
    lines = []
    if quote and row.get("status") in ("limited", "ready"):
        lines = [
            dict(title="", text=t, sources=quote)
            for t in (row.get("evidence"), row.get("conclusion"))
            if t
        ]
    if lines and notes.get("verdict"):
        lines = lines[:1]
    if not lines and answered:
        lines = [dict(title="", text=c["text"], sources=c["sources"]) for c in answered[:2]]
    return dict(
        id=key,
        title=title,
        weight=weight,
        score=score if answered else None,
        checks=checks,
        lines=notes.get("lines") or lines,
        question=notes.get("question") or row.get("question") or ask,
        gap=notes.get("gap") or ", ".join(c["label"].lower() for c in checks if not c["sources"]),
        verdict=notes.get("verdict") or "",
    )


def demand(report):
    intel = report.get("intelligence") or {}
    supply = intel.get("supply") or {}
    items = supply.get("items") or []
    if items:
        signed = [r for r in items if r["stage"] in ("contract", "accepted")]
        accepted = [r for r in signed if r["stage"] == "accepted"]
        if accepted:
            text = (
                "Заказчики приняли поставки по сопоставимым договорам. "
                "Сверьте исполнителя и комплектацию перед сравнением цен."
            )
        elif signed:
            text = (
                "Заказчики заключали договоры на сходные работы. "
                "Приёмку по ним подтвердить не удалось. Выручку проекта эти договоры не доказывают."
            )
        else:
            text = (
                "Заказчики изучали условия поставки. "
                "По этим материалам нельзя установить исполнителя или подтвердить оплату."
            )
        return dict(
            text=text,
            sources=[
                dict(url=r["url"], place=r.get("buyer_name") or "Заказчик")
                for r in (accepted or signed or items)[:3]
            ],
        )
    groups = report.get("eis_summary") or []
    if groups:
        return dict(
            text="В ЕИС есть договоры по смежным задачам. "
            "Их полная стоимость не показывает объём продаж продукта.",
            sources=[
                dict(url=g["records"][0]["url"], place=g["title"])
                for g in groups
                if g.get("records")
            ],
        )
    return None


def assemble(report, answer):
    m = report.get("investment") or {}
    analysis = m.get("analysis") or {}
    by_id = {s["id"]: s for s in analysis.get("sections", [])}
    from . import investment_case, market_lens

    auto = investment_case.valid(report)
    if report.get("finance_only") or (report.get("comparison") and not auto):
        return None
    check = report.get("company_check") or {}
    data = {} if auto else report.get("editorial") or {}
    if any(f.get("note") for s in report.get("sections", []) for f in s["fields"]):
        data = {}
    notes = data.get("chapters", {})
    chapters = [chapter(k, by_id.get(k, {}), answer, notes.get(k, {})) for k in CHAPTERS]
    factors, total = grading(chapters)
    companies = [
        dict(e, people=(report.get("officers") or {}).get(e["inn"], [])) for e in entities(check)
    ]
    role = report.get("recipient") or {}
    warnings = []
    if companies and companies[0].get("active") is False:
        warnings.append(
            dict(
                title="Статус компании",
                text=companies[0]["status"] or "Проверьте статус юрлица.",
                level="high",
                action="До переговоров установите, "
                "кому принадлежат разработки и договоры с клиентами.",
                sources=[dict(place="Чеко", url=companies[0]["url"])],
            )
        )
    if role.get("state") != "named":
        warnings.append(
            dict(
                title="Сторона сделки",
                text=role.get("text") or "Получатель денег не установлен.",
                level="high",
                action="Запросите условия раунда с названием компании и ИНН.",
                sources=role.get("sources") or [],
            )
        )
    conflicts = [
        x for x in (analysis.get("cross") or {}).get("items", []) if x.get("status") == "conflict"
    ]
    for x in conflicts:
        warnings.append(dict(x, title="Расхождение в документах", level="high"))
    existing = m.get("risks") or []
    risks = warnings + [r for r in existing if not data.get("risks") or r.get("level") == "high"]
    risks.extend(data.get("risks") or [])
    gates = [
        dict(
            title=r["title"],
            status="Проверить до решения" if r.get("level") == "high" else "Уточнить",
            text=r.get("action") or r["text"],
            sources=r.get("sources") or [],
        )
        for r in risks
    ]
    complete = role.get("state") == "named" and not warnings
    if complete:
        gates.insert(
            0,
            dict(
                title="Получатель средств",
                status="Указан в документах",
                text=role["text"],
                sources=role.get("sources", []),
            ),
        )
    questions = data.get("questions") or list(m.get("questions") or [])
    if not data.get("questions"):
        asked = {q["text"] for q in questions}
        for c in chapters:
            if c["gap"] and c["question"] not in asked:
                questions.append(dict(title=c["title"], text=c["question"], sources=[]))
                asked.add(c["question"])
    memo = dict(
        companies=companies,
        accounts=accounts(check),
        factors=factors,
        total=total,
        chapters=chapters,
        corrections=[t for t in m.get("topics", []) if t.get("field")],
        lead=data.get("lead") or dict(text=m.get("thesis") or "", sources=m.get("sources") or []),
        decision=data.get("decision")
        or ("Отложить решение до проверки документов" if warnings else m.get("decision")),
        metrics=data.get("metrics") or m.get("metrics", []),
        strengths=data.get("strengths") or m.get("strengths", []),
        weaknesses=data.get("weaknesses") or m.get("weaknesses", []),
        risks=risks,
        gates=gates,
        questions=questions,
        demand=demand(report),
        method=(
            "Оцениваем полноту обоснования по пяти критериям. За ответ с цитатой даём "
            "два балла, за частичный ответ при разборе источника один. Без данных по теме "
            "балл не ставим. Итог учитывает веса шести факторов и не предсказывает доходность."
        ),
    )
    if auto:
        from . import chapter_research

        memo = market_lens.attach(report, investment_case.shape(report, memo))
        memo = chapter_research.attach(report, memo)
        if report.get("field_review"):
            from . import publication
            return publication.project(report, memo)
        return memo
    if report.get("underwriting_unavailable") or report.get("underwriting"):
        memo["decision"] = (
            "Нет актуального заключения Qwen4. Показана полнота материалов. "
            "Для оценки сделки обновите отчёт."
        )
    return market_lens.attach(report, memo)
