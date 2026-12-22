"""Financial evidence in the versioned report. Never use benchmark text as model input."""

import asyncio
import hashlib
import logging
import re
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from . import documents as d
from . import finance_math as calc
from . import finance_reader as reader
from .finance_controls import (
    combine,
    compare_periods,
    compare_plans,
    controls,
    direct_checks,
    historical_inputs,
    order_threshold,
)
from .finance_literals import extract_literals
from .finance_scenarios import refs, scenarios
from .finance_tables import extract_tables

log = logging.getLogger(__name__)
TITLES = {
    "finance": "Финансовый результат и план",
    "unit": "Экономика продукта и выгода покупателя",
    "investment": "Условия вложения и возврат денег",
}
GAPS = {
    "finance": (
        "Исполнение плана",
        "Для сравнения нужны выручка и расходы за один период по этому продукту.",
        "Какие продажи уже оплачены? Пришлите отчёт по продукту и реестр оплат за те же периоды.",
    ),
    "unit": (
        "Заработок на одной продаже",
        "Для расчёта нужны цена после скидок и прямые затраты на ту же поставку.",
        (
            "Сколько осталось от оплаты после производства, внедрения и поддержки по "
            "последним поставкам?"
        ),
    ),
    "investment": (
        "Возврат фонду",
        "Нужны условия сделки, сроки, доля на выходе или график платежей по займу.",
        "Какой результат откроет следующий транш? Пришлите бюджет этапов и проект условий сделки.",
    ),
}
EXTRA = {
    "pre_money": ("investment", "Оценка до вложения"),
    "payback": ("unit", "Окупаемость"),
    "interest": ("investment", "Ставка по займу"),
    "margin": ("finance", "Заявленная маржа"),
}
LABELS = calc.LABELS | EXTRA


def tables(paths, docs):
    out = []
    for path, doc in zip(paths, docs, strict=True):
        if not path or not Path(path).exists():
            continue
        path = Path(path)
        if (
            path.suffix.lower() != ".pdf"
            or hashlib.sha256(path.read_bytes()).hexdigest() != doc["sha"]
        ):
            continue
        out.extend(dict(r, table=True) for r in extract_tables(path, doc))
    return out


def _render_inputs(rows):
    # Keep every data point. Compact compatible annual rows into one timeline.
    groups = defaultdict(list)
    for r in rows:
        metric = r["metric"]
        if metric not in LABELS:
            continue
        groups[metric, r["status"], r["scope"], r["currency"], r.get("detail", "")].append(r)
    for (metric, status, scope, _, detail), data in groups.items():
        key, title = LABELS[metric]
        if metric == "revenue" and "первый год" in detail:
            title = "Доход первого года"
        context = " · ".join(filter(None, [scope, detail]))
        if (
            len(data) > 1
            and all(re.fullmatch(r"\d{4}", r["period"]) for r in data)
            and len({r["period"] for r in data}) == len(data)
        ):
            value = " · ".join(
                r["period"] + " — " + r["value"] for r in sorted(data, key=lambda d: d["period"])
            )
            yield (
                key,
                dict(label=title, value=value, status=status, detail=context, sources=refs(data)),
            )
        else:
            for r in data:
                desc = " · ".join(filter(None, [r["period"], context]))
                yield (
                    key,
                    dict(
                        label=title,
                        value=r["value"],
                        status=status,
                        detail=desc,
                        sources=r["sources"],
                    ),
                )


def _unit(refs_in):
    # A decision question depends on which cost drivers actually appear in the documents.
    for rule in reader.RULES["economics"]:
        for ref in refs_in:
            if all(re.search(pattern, reader.flat(ref["quote"])) for pattern in rule["anchors"]):
                return rule["conclusion"], rule["question"], [ref]
    return "", "", []


def _question(row):
    # Narrative output cannot introduce company facts, numerical or otherwise.
    question = row.get("question", "").strip()
    if not 16 <= len(question) <= 185 or re.search(
        r"\d|[«»]|млн|миллион|миллиард|тысяч|\\|https|@|[<>{}]", question, re.I
    ):
        return ""
    if not re.match(
        r"^(запроси(?:те|ть)|предоставьте|пришлите|покажите|како\w+|есть ли|можете ли) ",
        question,
        re.I,
    ):
        return ""
    if not row.get("sources") or len(question.rstrip("?.").split(". ")) > 1:
        return ""
    if any(
        w.lower() not in row["sources"][0]["quote"].lower()
        for w in re.findall(r"\b[А-ЯЁA-Z]\w+", question[1:])
    ):
        return ""
    return (
        question.replace("Запросить ", "Пришлите ")
        .replace("Запросите ", "Пришлите ")
        .replace("реестр пайплайна", "список потенциальных сделок")
    )


def _make_block(key, items, comment, all_refs):
    title, gap, question = GAPS[key]
    model_question = _question(comment)
    sources = []
    conclusion = ""
    if key == "unit":
        conclusion, question0, sources = _unit(all_refs)
    else:
        question0 = ""
    if question0:
        question = question0
    elif model_question:
        question = model_question
        sources = comment["sources"]
    supported = [
        x for x in items if x["status"] in ("calculated", "reported", "forecast", "assumption")
    ]
    computed = [x for x in supported if x["status"] == "calculated"]
    problems = [x for x in items if x["status"] in ("conflict", "review", "missing")]
    if not conclusion:
        if problems:
            conclusion = problems[0]["detail"]
            sources = refs([problems[0]]) + sources
        elif computed:
            conclusion = (
                f"{computed[0]['label']} — {computed[0]['value']}. Основание и формула "
                "приведены ниже."
            )
            sources = refs([computed[0]]) + sources
        elif supported:
            item = supported[0]
            conclusion = (
                f"{calc.STATUS[item['status']]} · {item['label'].lower()} — {item['value']}".rstrip(
                    "."
                )
                + "."
            )
            if item["label"].startswith("Продажи "):
                conclusion = "Суммы относятся ко всему периоду. Каналы сбыта показаны отдельно."
            if item["label"] == "Вложено ранее":
                conclusion = "Отделите затраты прошлых лет от текущей потребности в деньгах."
            sources = refs([item]) + sources
        else:
            conclusion = gap
    if key == "finance" and any("Приведённый результат" in r["label"] for r in items):
        conclusion = (
            "План и результат за один год показаны отдельно. Сверьте дату среза и границы "
            "проекта перед сравнением."
        )
    if key == "unit" and any(x["label"].endswith("· 1 км") for x in items):
        conclusion = (
            "Затраты покупателя зависят от вида работ. Сравнение цен за километр не "
            "раскрывает прибыль поставщика."
        )
        sources = refs(items)
    missing = (
        not supported
        or (key == "unit" and not any("маржа" in x["label"].lower() for x in computed))
        or (key == "investment" and not any("Возврат" in x["label"] for x in computed))
        or (key == "finance" and not any("результат к плану" in x["label"] for x in computed))
    )
    if missing and not any(x["status"] == "missing" for x in items) and items:
        items.append(dict(label=title, value="", status="missing", detail=gap, sources=[]))
    return dict(
        id=key,
        title=TITLES[key],
        conclusion=conclusion,
        question=question,
        items=items,
        sources=refs([dict(sources=sources)]),
    )


def assemble(docs, table_rows, checked, comments):
    selected = reader.relevant(docs)
    extra, issues = controls(selected)
    literals = extract_literals(docs)
    rows = combine([*literals, *extra, *direct_checks(selected, issues), *table_rows], checked)

    historical_inputs(selected, issues)
    order_threshold(rows, issues)
    compare_plans(rows, selected, issues)
    # Do not equate products from different attachments merely because the model
    # called both "project" or "company". Each sheet has its own table scope.
    if len(docs) > 1:
        rows = [
            dict(r, scope=r["scope"] + " · " + r["sources"][0]["file"]) if not r.get("table") else r
            for r in rows
        ]
    compare_periods(rows, issues)
    calculated = calc.derive(rows)
    items = defaultdict(list)
    for k, item in _render_inputs(rows):
        items[k].append(item)
    # Keep first and last growth and spending comparisons per series. All inputs remain visible.
    grouped = defaultdict(list)
    for c in calculated:
        context = re.sub(r" · \d{4}$", "", c["detail"].split(". ")[0])
        grouped[c["label"], context].append(c)
    for group in grouped.values():
        for c in (
            group if len(group) <= 3 or group[0]["status"] == "conflict" else [group[0], group[-1]]
        ):
            items[c["block"]].append(c)
    blocks = [_make_block(k, issues[k] + items[k], comments.get(k) or {}, selected) for k in TITLES]
    cases = scenarios(rows, calculated, blocks)
    summary, evidence = lead(blocks)
    return dict(
        blocks=blocks,
        scenarios=cases,
        summary=summary,
        sources=evidence,
        method="Основа — отобранные фрагменты документов и таблицы с читаемыми подписями. "
        "Сведения команды требуют внешней сверки. Графики без подписей и "
        "распознанные со сканов числа исключены. "
        "Расчёты выполнены по исходным суммам. Сценарии показывают влияние "
        "допущений. Вероятность сценариев не оценивали.",
    )


def lead(blocks):
    all_items = [x for b in blocks for x in b["items"]]
    result = []
    cited = []
    for candidates in [
        (
            "Период финансовых целей",
            "Привязка выручки к периоду",
            "Доход первого года",
            "Маржа EBITDA",
            "Приведённый результат к плану",
            "Оценка после вложения",
            "Сопоставимость выручки",
            "Окупаемость",
            "Выручка",
            "Продажи ",
        ),
        ("Цена и себестоимость", "Размер вложения", "Сумма вложения", "Цена"),
    ]:
        for label in candidates:
            item = next(
                (x for x in all_items if x["label"].startswith(label) and x["sources"]), None
            )
            if label == "Окупаемость" and not item:
                item = next(
                    (x for x in all_items if x["status"] == "conflict" and "· 1 км" in x["label"]),
                    None,
                )
            if not item:
                continue
            if item["status"] in ("missing", "review", "conflict"):
                text = item["detail"]
                if item["label"] == "Период финансовых целей":
                    text = (
                        "Период финансовых целей требует сверки. В документе указаны "
                        f"{item['value']}."
                    )
                if item["label"].endswith("· 1 км"):
                    text = (
                        f"{item['label']}. {item['value']} по сравнению с затратами "
                        "покупателя на собственные работы. Сверьте методику."
                    )

            else:
                status = calc.STATUS.get(item["status"], "Расчёт")
                if item["label"] == "Выручка проекта без периода":
                    status = "По данным команды"
                if item["label"] == "Сумма вложения":
                    status = "Предложение команды"
                text = f"{status} · {item['label'].lower()} — {item['value']}".rstrip(".") + "."
                if item["label"].startswith("Продажи "):
                    text = f"Прогноз · {item['label']} — {item['value']}".rstrip(".") + "."
                    text += " " + item["detail"].split(". ")[0] + "."
                if item["label"] == "Оценка после вложения":
                    text += " Расчёт верен при прямом вложении всей суммы в компанию."
                if item["label"] == "Окупаемость":
                    text += (
                        " Это цель для одной единицы техники. Возврат фонду считаем отдельно."
                        if "единица парка" in item["detail"]
                        else " Окупаемость проекта и возврат денег фонду нужно оценивать отдельно."
                    )
                if item["label"] == "Выручка" and item["status"] == "forecast":
                    text += (
                        f" Период по документу — {item['detail'].split(' · ')[0]}."
                        if "—" not in item["value"]
                        and re.search(r"\d", item["detail"].split(" · ")[0])
                        else ""
                    )
                if item["label"] == "Доход первого года":
                    text += f" Ориентир на {item['detail'].split(' · ')[0]} год."
                    text += " Исполнение плана и прибыль требуют проверки."
                if item["label"] == "Маржа EBITDA":
                    text = text.replace("ebitda", "EBITDA")
                    text += (
                        " Оценка по прогнозу при указанной загрузке."
                        if "Прогноз" in item["detail"]
                        else ""
                    )
                if item["label"].startswith("Приведённый результат"):
                    text += " Уточните дату среза."
            result.append(text)
            cited.append(item)
            break
    if not result:
        return blocks[0]["conclusion"], blocks[0]["sources"]
    return " ".join(result), refs(cited)


async def prepare(folder, docs, client, paths):
    grid = await asyncio.to_thread(tables, paths, docs)
    if not reader.relevant(docs):
        return assemble(docs, grid, [], {})
    checked = []
    comments = {}
    try:
        checked = await reader.facts(folder, docs, client)
    except Exception as exc:
        log.warning("finance_inputs_unavailable %s", type(exc).__name__)
    try:
        comments = await reader.comments(folder, docs, client)
    except Exception as exc:
        log.warning("finance_comments_unavailable %s", type(exc).__name__)
    return assemble(docs, grid, checked, comments)


def comparison(report, docs, material):
    """Human comparison for a single verified input, kept outside the production prompts."""
    if len(docs) != 1 or material.get("source_sha256") != docs[0]["sha"]:
        raise ValueError("Different presentation")
    pages = {s["part"]: s for s in reader.passages(docs[0])}
    report["benchmark"] = dict(
        title=material["title"],
        note=material["note"],
        items=[
            dict(
                label=x["label"],
                reference=x["reference"],
                ours=x["ours"],
                sources=[pages[n] for n in x["slides"]],
            )
            for x in material["items"]
        ],
    )


def preview(rec, docs, finance):
    """Focused report from original files. Full company verification remains a separate action."""
    from . import project as p

    blocks = {b["id"]: b for b in finance["blocks"]}
    sections = []
    for title, questions in p.FORM.items():
        fields = []
        for key, q in questions.items():
            if key not in {"actual", "plan", "business", "deal", "uses"}:
                continue
            group = {"business": "unit", "deal": "investment", "uses": "investment"}.get(
                key, "finance"
            )
            answers = []
            for row in blocks[group]["items"]:
                if not row["sources"] or row["status"] not in calc.STATUS:
                    continue
                if key == "actual" and row["status"] != "reported":
                    continue
                if key == "plan" and row["status"] != "forecast":
                    continue
                if key in {"uses", "deal"} and (key == "uses") != (
                    row["label"] in ("Капитальные затраты", "Потребность в оборотных средствах")
                ):
                    continue
                answers.append(
                    dict(
                        text=(
                            f"{calc.STATUS[row['status']]} · {row['label']} — "
                            f"{row['value']}. {row['detail']}"
                        ),
                        **row["sources"][0],
                    )
                )
            fields.append(
                dict(id=key, question=q, answers=answers, review=[], note="", changed=False)
            )
        if fields:
            sections.append(dict(title=title, fields=fields, note=""))
    return dict(
        name=rec["filename"],
        date=datetime.now(timezone.utc).isoformat(),
        version=1,
        finance_only=True,
        investment=dict(
            title=Path(rec["filename"]).stem,
            finance=finance,
            sources=finance["sources"],
            decision=(
                "Проверить предпосылки расчёта по первичным документам. Данные реестров и "
                "рынка в эту версию не входят."
            ),
        ),
        methodology=p.methodology().version,
        revision=p.revision(docs, None),
        sections=sections,
        page_images=[s["number"] for s in rec["result"]["slides"] if s.get("has_image")],
        files=d.manifest(docs),
        sales=[],
        appendix=[],
        highlights=[],
        source_notes=[],
        intelligence={},
    )
