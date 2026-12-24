"""Build a local, offline quality worksheet from verified runs. Never publish project data."""

import argparse
import base64
import hashlib
import json
import os
import re
from collections import Counter
from html import escape
from pathlib import Path
from statistics import median
from urllib.parse import urlsplit

TOPICS = {
    "market": "Рынок",
    "competitors": "Конкуренты",
    "technology": "Технология",
    "team": "Команда",
    "scenarios": "Сценарий сделки",
}
LABEL = {
    "overstatement": "Преувеличение",
    "ambiguous": "Показатели",
    "compared": "Сверка",
    "documents": "Документ",
    "invalid": "Отклонён",
    "unclear": "Неясно",
    "conflict": "Расхождение",
    "unavailable": "Нет ответа",
    "missing": "Нет данных",
    "unselected": "Нет опоры",
}
NOTES = {
    "overstatement": "Вывод выходит за пределы того, что можно установить по источникам.",
    "ambiguous": "Фраза объединяет разные проценты или не указывает год суммы из ряда за несколько лет.",
    "compared": "Сопоставлены документ проекта и внешний материал.",
    "documents": "Основание только в документах проекта.",
    "invalid": "Текст, числа, цитаты или ссылки не прошли проверку. Вывод исключён.",
    "unclear": "Проверяющая модель сочла обоснование недостаточным.",
    "conflict": "Модель нашла расхождение между черновиком и материалами. Это не опровержение заявления компании.",
    "unavailable": "Проверка не получила пригодный ответ в отведённое время.",
    "missing": "В доступном тексте не нашлось материала по теме.",
    "unselected": "Модель не смогла выбрать слайд для проверки.",
}
CSS = """
*{box-sizing:border-box}body{margin:0 auto;padding:var(--space-xl) var(--space-lg);max-width:1120px;
background:var(--color-paper);color:var(--color-ink);font:500 16px/1.6 var(--font-body)}
header,section{border-bottom:1px solid var(--color-rule);padding:24px 0}
h1,h2{line-height:1.2;letter-spacing:-.03em;margin:12px 0}h1{font-size:clamp(28px,4vw,40px)}
h2{font-size:26px}p{margin:6px 0;max-width:84ch}a{color:inherit;text-underline-offset:3px}
a:focus-visible{outline:2px solid var(--color-ink);outline-offset:3px}p a{margin-right:12px}
small,.hint,footer{font-size:14px;color:var(--color-muted)}.scroll{overflow:auto}
table{width:100%;border-collapse:collapse;font-size:14px;font-variant-numeric:tabular-nums}
th{text-align:left}td,th{border-bottom:1px solid var(--color-rule);padding:10px 8px;white-space:nowrap}
tfoot{background:var(--color-paper-2)}.numbers{display:flex;flex-wrap:wrap;gap:14px 36px;margin:20px 0}
.numbers b{display:block;font-size:26px}article{display:grid;grid-template-columns:186px 1fr;gap:8px;
border-top:1px solid var(--color-rule);padding:14px 0;break-inside:avoid}
article:target{background:var(--color-paper-2)}.gap{color:var(--color-muted)}.outside{font-weight:800}
.warning{color:var(--risk-ink)}article p:first-child{margin:0}footer{margin-top:24px}
@media(max-width:640px){article{display:block}body{padding:16px}article p{overflow-wrap:anywhere}}
@media print{body{font-size:11pt;padding:0}.scroll{overflow:visible}table{font-size:8pt}
td,th{padding:4px}section{break-before:page}.back{display:none}article{grid-template-columns:136px 1fr}}
"""


def styles():
    proto = Path(__file__).resolve().parents[1] / "prototype"
    css = (proto / "tokens.css").read_text()
    css = css.replace(
        ':root[data-mode="dark"]', "@media screen and (prefers-color-scheme:dark){:root"
    )
    css = css.replace("@font-face", "}\n@font-face", 1)
    for name in ("cyrillic", "latin"):
        raw = (proto / "assets" / f"manrope-var-{name}.woff2").read_bytes()
        css = css.replace(
            f"@{name}@", "data:font/woff2;base64," + base64.b64encode(raw).decode()
        )
    return css + CSS


def link(ref, file, count):
    if ref.get("url"):
        url = ref["url"]
        info = urlsplit(url)
        if info.scheme not in ("http", "https") or not info.hostname or info.username:
            raise ValueError("Invalid source URL")
        return f'<a href="{escape(url)}" target="_blank" rel="noopener noreferrer">{escape(info.hostname)}</a>'
    n = ref["part"]
    if type(n) is not int or not 1 <= n <= count:
        raise ValueError("Invalid page")
    return f'<a href="{file.as_uri()}#page={n}" target="_blank" rel="noopener">Слайд {n}</a>'


def state(code):
    return {"compared": "outside", "documents": "", "conflict": "warning"}.get(
        code, "gap"
    )


def table(before, after, decks):
    head = "".join(f"<th>{t}</th>" for t in TOPICS.values())
    body = []
    sections = []
    for n, (old, item, file) in enumerate(zip(before, after, decks, strict=True), 1):
        digest = hashlib.sha256(file.read_bytes()).hexdigest()
        if old["sha"] != digest or item["sha"] != digest:
            raise ValueError(f"Different input {n}")
        name = escape(
            re.sub(r"^(?:Вопрос[ _])?\d+[_. ]+", "", file.stem).replace("_", " ")
        )
        topic = (
            escape(item["category"])
            if item["category"]
            else "Категория не определена. Поиск не запускался."
        )
        sources = sum(item["sources"].values())
        cells = []
        detail = [
            (
                f'<section id="p{n}"><h2>{name}</h2><p class="hint"><a href="{file.as_uri()}">Презентация</a>'
                f"Слайдов {item['pages']}. Внешних материалов {sources}. Время первого прогона {old['seconds']:.0f} с.</p>"
                f"<p>Поиск по продукту. {topic}</p>"
            )
        ]
        for k, title in TOPICS.items():
            code = item["outcomes"][k]
            cls = state(code)
            cells.append(
                f'<td class="{cls}"><a href="#p{n}-{k}">{LABEL[code]}</a></td>'
            )
            block = f'<article id="p{n}-{k}"><div><strong>{title}</strong></div><div>'
            if k in item["lines"]:
                out = item["lines"][k]
                links = " ".join(link(s, file, item["pages"]) for s in out["refs"])
                block += f'<p>{escape(out["text"])}</p><p class="hint">{NOTES[code]}</p><p>{links}</p>'
            else:
                cause = item.get("withheld", {}).get(k)
                warning = {
                    "multiple_rates": "Фраза объединяет несколько процентов. Их связь не установлена.",
                    "missing_period": "На слайде указано несколько лет. В выводе не указан год суммы.",
                    "consequence": "Автор вывода представил возможное следствие как неизбежное.",
                    "absence": "По выдержкам нельзя заключить, что документа или события вообще нет.",
                    "attribution": "Система не смогла надёжно установить, кому принадлежит утверждение.",
                }
                block += f'<p class="{cls}">{warning.get(cause, NOTES[code])}</p>'
            prev = old["outcomes"][k]
            if prev != code:
                block += f"<small>В первом прогоне — {LABEL[prev].lower()}.</small>"
            detail.append(block + "</div></article>")
        sections.extend(
            detail
            + [
                '<a class="back" href="#index">К результатам всех проектов</a></section>'
            ]
        )
        body.append(
            f'<tr><th><a href="#p{n}">{name}</a></th>'
            + "".join(cells)
            + f"<td>{len(old['lines'])} → {len(item['lines'])}</td></tr>"
        )
    totals = [sum(k in x["lines"] for x in after) for k in TOPICS]
    foot = "".join(f"<td>{value} из {len(after)}</td>" for value in totals)
    return (
        '<div class="scroll"><table><thead><tr><th>Проект</th>'
        + head
        + "<th>Было → стало</th></tr></thead><tbody>"
        + "".join(body)
        + "</tbody><tfoot><tr><th>Принято</th>"
        + foot
        + f"<td>{sum(totals)}</td></tr></tfoot></table></div>"
        + "".join(sections)
    )


def render(before, after, decks):
    counts = Counter(c for x in after for c in x["outcomes"].values())
    old = sum(len(x["lines"]) for x in before)
    new = sum(len(x["lines"]) for x in after)
    total = len(after) * len(TOPICS)
    if len({x["sha"] for x in before}) != len(before):
        raise ValueError("Repeated PDF")
    outside = sum(x["outcomes"][k] == "compared" for x in before for k in TOPICS)
    elapsed = median(x["seconds"] for x in before)
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; font-src data:; style-src 'unsafe-inline'">
<title>Проверка выводов MMA</title><style>{styles()}</style>
<main id="index"><header><small>MacroMind Analytics · Qwen4 · Внутренняя проверка</small>
<h1>На чём основаны выводы по проектам</h1>
<p>Проверили пять дополнительных вопросов по каждой презентации. Модель работала без правок аналитика.</p>
<div class="numbers"><div><b>{new} из {total}</b>Принято системой</div>
<div><b>{counts["compared"]}</b>С внешним источником</div>
<div><b>{counts["documents"]}</b>Только по презентации</div>
<div><b>{total - new}</b>Без вывода</div></div>
<p>Первый прогон дал {old} выводов. В {outside} случаях система использовала внешний источник.
Для повторной проверки рынка и конкурентов мы изменили способ отбора цитат.
Сравнение опирается на те же страницы и документы. Первые ответы сохранены. Система отдельно проверила проценты, периоды и необоснованно категоричные выводы.</p>
<p>Для половины проектов первый прогон занял до {elapsed:.0f} с. Сюда не входит поиск материалов.</p>
<p class="hint">Число принятых выводов показывает полноту ответов. Точность требует отдельной экспертной оценки.
Сверка означает сопоставление материалов. Она сама по себе не подтверждает заявление компании.</p></header>
<h2>Результаты по проектам</h2>
<p class="hint">Выберите ячейку, чтобы прочитать вывод или причину пропуска. Ссылки на слайды открывают исходные файлы на рабочей станции.</p>
{table(before, after, decks)}
</main><footer><p>Здесь проверены пять тем. Полный инвестиционный отчёт в тест не входил. Использованы текст презентаций и открытые материалы по категории продукта.
Чеко, закупки, финансовые модели и изображения в этот тест не входили.</p>
<p>Тексты принятых выводов приведены дословно. Пропуск означает, что система не смогла обосновать вывод.</p></footer></html>"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("decks", type=Path, nargs="+")
    args = parser.parse_args()
    os.umask(0o077)
    args.target.write_text(
        render(
            json.loads(args.before.read_text()),
            json.loads(args.after.read_text()),
            [d.resolve() for d in args.decks],
        ),
        encoding="utf-8",
    )
    args.target.chmod(0o600)
