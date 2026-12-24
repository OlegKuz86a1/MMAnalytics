"""Print the same company review and criteria as the analyst sees on screen."""


def write(doc, report):
    from .project_export import (
        _investment_sources,
        commercial_block,
        investment_block,
        procurement_totals,
        supply_block,
    )

    m = report["investment"]
    memo = m["memo"]
    intel = report.get("intelligence") or {}

    def heading(text, level=1):
        doc.add_heading(text, level)

    def score(number):
        return str(number).replace(".", ",") + " из 10" if number is not None else "Нет оценки"

    def entry(item):
        if item.get("title"):
            heading(item["title"], 3)
        _investment_sources(doc.add_paragraph(item.get("text") or ""), item.get("sources") or [])
        if item.get("action"):
            doc.add_paragraph(item["action"])

    def grid(columns, rows):
        if not rows:
            return
        t = doc.add_table(rows=1, cols=len(columns))
        t.style = "Table Grid"
        for cell, text in zip(t.rows[0].cells, columns, strict=True):
            cell.paragraphs[0].add_run(text).bold = True
        for line, refs in rows:
            cells = t.add_row().cells
            for cell, text in zip(cells, line, strict=True):
                cell.text = str(text)
            _investment_sources(cells[0].paragraphs[0], refs)

    heading("Сведения о компании")
    check = report.get("company_check") or {}
    if foreign := (report.get("identity_review") or {}).get("foreign"):
        entry(dict(foreign, title=foreign["company"]))
    elif review := report.get("identity_review"):
        for note in review.get("notes", []):
            entry(dict(note, title=note["company"]))
        if review.get("bound") or review.get("candidates"):
            stamp = ".".join(reversed(review["checked"].split("-")))
            doc.add_paragraph("Сверка с Чеко · " + stamp)
        if review.get("active") is False:
            status = review.get("status") or "Проверьте статус юрлица в Чеко."
            stamp = ".".join(reversed((review.get("status_date") or "").split("-")))
            entry(dict(text=status + (f" · запись от {stamp}" if stamp else ""),
                       sources=review.get("sources") or []))
        if review.get("incomplete"):
            doc.add_paragraph("Список совпадений неполный.")
        if review.get("candidates") and not report.get("group_finance"):
            doc.add_paragraph("Финансовые показатели найденных компаний в расчёт не вошли.")
        for candidate in review.get("candidates", []):
            evidence = list(candidate["reasons"])
            if candidate["members"]:
                evidence.insert(1, ", ".join(x["company"] for x in candidate["members"]) + ".")
            entry(dict(
                title=f'{candidate["company"]} · ИНН {candidate["inn"]}',
                text=" ".join(evidence), sources=candidate["sources"],
            ))
    if maker := check.get("maker"):
        entry(
            dict(
                title="Связь с продуктом",
                text=check.get("binding"),
                sources=[dict(url=maker["source"], place="Сайт производителя")],
            )
        )
    if owner := check.get("product_owner"):
        entry(
            dict(
                title="Правообладатель продукта",
                text=check.get("binding"),
                sources=[
                    dict(url=owner["source"], place="Лицензия"),
                    dict(url=owner["details"], place="Реквизиты"),
                ],
            )
        )
    for e in memo["companies"]:
        entry(
            dict(
                text=f"{e['company']} · ИНН {e['inn']} · {e.get('status') or ''}",
                sources=[dict(url=e.get("url"), place="Чеко")],
            )
        )
        for person in e["people"]:
            doc.add_paragraph(person["name"] + " · " + person["role"])
    role = report.get("recipient") or {}
    heading("Получатель инвестиций", 2)
    if role:
        entry(role)
    if c := role.get("candidate"):
        entry(dict(c, title=f"Кандидат для проверки · {c['company']} · ИНН {c['inn']}"))
    if group := report.get("group_finance"):
        heading("Финансы и структура группы", 2)
        doc.add_paragraph("Сверка с Чеко · " + ".".join(reversed(group["checked"].split("-"))))
        for insight in group["insights"]:
            entry(insight)
        for confirmed, label in ((True, "Связи по учредителям"), (False, "Другие совпадения")):
            firms = [c for c in group["companies"] if c["connected"] == confirmed]
            if not firms:
                continue
            heading(label, 3)
            for firm in firms:
                entry(dict(
                    text=f'{firm["company"]} · ИНН {firm["inn"]}\n{firm["basis"]}',
                    sources=firm["sources"],
                ))
                if firm["note"]:
                    doc.add_paragraph(firm["note"])
                grid(
                    ["Год", "Выручка", "Изменение выручки", "Чистая прибыль"],
                    [([a["year"], a["revenue"], a["change"], a["profit"]], a["sources"])
                     for a in firm["years"]],
                )
        if group["changes"]:
            heading("Изменения состава учредителей", 3)
            for event in group["changes"]:
                entry(event)
    if memo["accounts"]:
        heading("Финансовые показатели · " + memo["companies"][0]["company"], 2)
        grid(
            ["Год", "Выручка", "За год", "Чистая прибыль"],
            [
                ([a["year"], a["revenue"], a["change"], a["profit"]], a["sources"])
                for a in memo["accounts"]
            ],
        )
    heading("Инвестиционная позиция")
    doc.add_paragraph(memo["decision"])
    entry(memo["lead"])
    for correction in memo.get("corrections", []):
        entry(correction)
    heading("Ключевые показатели")
    grid(
        ["Показатель", "Значение", "Ориентир", "Вывод"],
        [
            (
                [a["label"], a["value"], a.get("reference") or "Нет ориентира", a["context"]],
                a["sources"],
            )
            for a in memo["metrics"]
        ],
    )
    for key, label in (("strengths", "Сильные стороны"), ("weaknesses", "Слабые стороны")):
        heading(label, 2)
        for e in memo[key]:
            entry(e)
    heading("Подробный разбор")
    if memo.get("automatic"):
        doc.add_paragraph(memo["review"])
    doc.add_paragraph(memo["method"])
    pos = 0
    for ch in memo["chapters"]:
        sub = ch["id"] == "finance"
        if not sub:
            pos += 1
        heading(
            ("" if sub else f"{pos}. ") + ch["title"] + " · " + score(ch["score"]), 3 if sub else 2
        )
        if ch.get("research_method"):
            doc.add_paragraph(ch["research_method"])
        if ch.get("why"):
            doc.add_paragraph(ch["why"])
        for e in ch["lines"]:
            if e.get("topic") != "players":
                entry(e)
            else:
                heading(e["title"], 3)
                for comparison in ch.get("tables", []):
                    _investment_sources(
                        doc.add_paragraph(comparison["note"]), comparison["sources"]
                    )
                    for text in comparison["insights"]:
                        doc.add_paragraph(text)
                    for block in comparison["blocks"]:
                        grid(
                            block["columns"],
                            [([x["name"], *x["values"]], x["sources"]) for x in block["rows"]],
                        )
        if ch["id"] == "market":
            sector = report.get("sector") or {}
            if topic := (intel.get("topic") or (sector.get("profile") or {}).get("ru")):
                anchor = intel.get("anchor") or sector.get("anchor")
                entry(dict(title="Сегмент рынка", text=topic, sources=[anchor] if anchor else []))
            if issue := (report.get("research_status") or {}).get("issue"):
                doc.add_paragraph(issue)
            for metric in intel.get("metrics") or []:
                if metric.get("sources"):
                    entry(dict(metric, text=metric.get("context") or metric.get("label")))
            if "alternatives" in ch:
                from .commercial import AXES

                heading("Замена продукта и условия поставки", 3)
                for hit in ch["alternatives"]:
                    entry(
                        dict(
                            title=hit["name"] + " · " + hit["label"],
                            text=hit["text"],
                            sources=hit["pairs"]["product"]
                            + ([hit["identity"]] if hit.get("identity") else []),
                        )
                    )
                    if hit["gaps"]:
                        doc.add_paragraph("Требуют проверки (" + ", ".join(hit["gaps"]) + ").")
                    for axis, pair in hit["pairs"].items():
                        if axis != "product":
                            entry(
                                dict(
                                    text=AXES[axis] + ". " + pair[1]["quote"],
                                    sources=[s for s in pair if s],
                                )
                            )
                if not ch["alternatives"]:
                    doc.add_paragraph(
                        "Пока нет сопоставимых предложений с подтверждением из двух источников."
                    )
            else:
                commercial_block(doc, intel)
        if ch["id"] == "traction" and memo["demand"]:
            entry(memo["demand"])
        grid(
            ["Критерий", "Статус", "Основание"],
            [
                (
                    [
                        x["label"],
                        x.get("status") or ("Есть данные" if x["text"] else "Нет данных"),
                        x["text"],
                    ],
                    x["sources"],
                )
                for x in ch["checks"]
            ],
        )
        if ch["gap"]:
            doc.add_paragraph("Пробелы в материалах. " + ch["gap"])
        if ch["verdict"]:
            doc.add_paragraph(ch["verdict"])
        if ch["question"]:
            doc.add_paragraph(ch["question"])
        if sub and m.get("finance"):
            investment_block(doc, {"finance": m["finance"]}, finance_only=True)
    heading("Сводная оценка проекта · " + score(memo["total"]))
    if memo.get("automatic"):
        heading("Оценка бизнеса · " + score(memo["business"]), 2)
        doc.add_paragraph(memo["business_basis"])
        grid(
            ["Фактор", "Балл", "Вес", "Основание"],
            [
                ([x["title"], score(x["score"]), str(x["weight"]) + "%", x["why"]], x["sources"])
                for x in memo["factors"]
            ],
        )
        doc.add_paragraph(memo["outcome"])
    else:
        grid(
            ["Фактор", "Балл", "Вес"],
            [
                ([x["title"], score(x["score"]), str(x["weight"]) + "%"], [])
                for x in memo["factors"]
            ],
        )
    heading("Риски и рекомендации")
    for e in memo["risks"]:
        entry(
            dict(
                e,
                title=("Высокий риск · " if e.get("level") == "high" else "К проверке · ")
                + e["title"],
            )
        )
    heading("Условия для продолжения сделки")
    doc.add_paragraph(memo["decision"])
    grid(
        ["Критерий", "Статус", "Следующий шаг"],
        [([x["title"], x["status"], x["text"]], x["sources"]) for x in memo["gates"]],
    )
    heading("Вопросы для встречи")
    for e in memo["questions"]:
        entry(e)
    procurement_totals(doc, report.get("eis_summary"))
    supply_block(doc, intel)
