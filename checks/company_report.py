"""Build a self-contained HTML overview from the public profiles and their latest versions. No network."""

import argparse
import json
import subprocess
from collections import Counter
from html import escape
from pathlib import Path

from osint_agent.research.deep import present
from osint_agent.research.industry import include
from osint_agent.research.review import read_memo
from osint_agent.research.service import root, topics

BASE = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--inn-list", type=Path)
    parser.add_argument("--industry", action="store_true")
    args = parser.parse_args()
    ids = set(args.inn_list.read_text().split()) if args.inn_list else set()
    name = "companies-ru" if ids else "companies"
    if args.industry:
        if not ids:
            parser.error("Нужен список ИНН")
        name = "industry-ru"
    report_dir = BASE / "reports"
    report_dir.mkdir(exist_ok=True)
    stats = Counter()
    records = []
    parts = []
    for key, topic in topics().items():
        if not topic.company or (topic.inn not in ids if ids else bool(topic.inn)):
            continue
        file = max((root() / key).glob("*.json"), key=lambda f: f.stat().st_mtime_ns, default=None)
        if file is None:
            continue
        d = present(json.loads(file.read_text()))
        m = read_memo(d)
        deep = d["deep"]
        rows = [x for x in deep["sources"] if x["status"] == "matched"]
        rivals = [x for x in rows if x.get("role") in ("product", "mention")]
        confirmed = [x for x in rivals if x.get("corroboration", {}).get("status") == "matched"]
        markets = [x for x in rows if x["estimate"]]
        closed = len(deep["closed"])
        stats.update(
            dict(
                companies=1,
                hits=d["leads"],
                quotes=len(rows),
                added=sum(x["round"] > 1 for x in rows),
                pages=d["budget"]["used_reads"],
                queries=d["budget"]["used_search"],
                candidates=len(rivals),
                corroborated=len(confirmed),
                estimates=len(markets),
                companies_with_estimates=int(bool(markets)),
                domestic=int(any(x.get("scope") == "RU" for x in markets)),
                closed=closed,
                improved=int(closed > 0),
                claims=m["checked"],
                drafts=int(bool(m["rows"])),
                companies_with_profile=int(any(x["kind"] == "profile" for x in rows)),
            )
        )
        stats.update(m["rows"].keys())
        info = {}
        if ids:
            orders = deep["contracts"]
            info = dict(
                inn=topic.inn,
                product=d["ru"],
                directions=len(deep["products"]),
                phrases=sum(x["status"] == "matched" for x in deep["products"]),
                named=len(deep["named"]),
                second=sum(bool(n.get("second")) for n in deep["named"]),
                checked_orders=sum(x or 0 for x in orders["checked"].values()),
                recent_orders=orders["recent"],
                purchasers=orders["buyers"],
                repeat=orders["repeat"],
                market_indicators=sum(bool(x.get("indicator")) for x in rows),
                purchase_mentions=sum(x["kind"] == "demand" for x in rows),
            )
            stats.update({k: v for k, v in info.items() if isinstance(v, int)})
        if args.industry:
            a = include(json.loads(file.read_text()))["industry"]
            info.update(
                site_reads=a["own"],
                pdf=a["pdf"],
                industry_candidates=len(a["candidates"]),
                industry_second=sum("second" in x for x in a["candidates"]),
                tables=len(a["knowledge"].get("stats", [])),
                analysis=sum(x["kind"] == "analysis" for x in a["cards"]),
            )
            stats.update(
                {
                    k: info[k]
                    for k in (
                        "site_reads",
                        "pdf",
                        "industry_candidates",
                        "industry_second",
                        "tables",
                        "analysis",
                    )
                }
            )
        names = {"market": "рынок", "competitors": "аналоги", "demand": "спрос"}
        status = ", ".join(names[k] for k in m["rows"]) or "воздержание"
        records.append(
            dict(
                name=deep["company"],
                industry=deep["industry"],
                snapshot=d["id"],
                quotes=len(rows),
                estimates=len(markets),
                candidates=len(rivals),
                corroborated=len(confirmed),
                closed=closed,
                draft=status,
                **info,
            )
        )
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "page.html"
            subprocess.run(
                ["node", str(BASE / "checks/export_research.mjs"), str(file), str(out), "--review"],
                check=True,
            )
            page = out.read_text()
        body = (
            page.split("<body><main>", 1)[1]
            .split("</main>", 1)[0]
            .replace('id="deep-', f'id="{key}-deep-')
            .replace('href="#deep-', f'href="#{key}-deep-')
        )
        parts.append(f'<div id="{key}"><a href="#overview">↑ Все компании</a>{body}</div>')
        records[-1]["anchor"] = key
    if not records:
        raise SystemExit("Нет версий компаний")
    title = "Исследования рынка и конкурентов"
    rows = "".join(
        f'<tr><td><a href="#{escape(r["anchor"])}">{escape(r["name"])}</a><br><small>{escape(r["industry"])}</small></td>'
        f"<td>{r['quotes']}</td><td>{r['estimates']}</td><td>{r['candidates']}</td><td>{r['corroborated']}</td><td>{r['closed']}</td><td>{escape(r['draft'])}</td></tr>"
        for r in records
    )
    intro = f"""<section id="overview" class="rs"><small>MACROMIND ANALYTICS · ПУБЛИЧНАЯ ВЫБОРКА</small><h1>{title}</h1>
    <p>Откройте компанию, чтобы сверить выводы с источниками. Для каждого бренда задан один продукт.</p>
    <p>В подборке {stats["quotes"]} фрагментов, найденных на страницах. Дополнительные запросы дали {stats["added"]} из них.
    Сайт для сравнения означает кандидата. Упоминание на другом сайте не доказывает прямую конкуренцию.</p>
    <div style="overflow:auto"><table><thead><tr><th>Компания</th><th>Цитаты</th><th>Оценки рынка</th><th>Сайты для сравнения</th><th>С упоминанием на втором сайте</th><th>Закрытые пробелы</th><th>Выводы Qwen4</th></tr></thead><tbody>{rows}</tbody></table></div>
    <p>Последняя колонка показывает разделы, в которых сохранились выводы модели после сверки.
    Закрытые пробелы — критерии поиска, которые удалось выполнить после первого этапа. Это не оценка качества исследования.</p></section>"""
    if ids:
        if ids != {r["inn"] for r in records}:
            raise ValueError("Нет всех запрошенных исследований")
        rows = "".join(
            f'<tr><td><a href="#{escape(r["anchor"])}">{escape(r["name"])}</a><br><small>{r["inn"]}</small></td>'
            f"<td>{escape(r['product'])}</td><td>{r['directions']}</td><td>{r['quotes']}</td><td>{r['named']}</td><td>{r['second']}</td><td>{r['checked_orders']}</td><td>{r['recent_orders']}</td></tr>"
            for r in records
        )
        intro = f"""<section class="rs" id="overview"><small>MACROMIND ANALYTICS · ИССЛЕДОВАНИЕ ПО ИНН</small>
        <h1>Российские компании · {len(records)}</h1>
        <p>Откройте название компании, чтобы проверить продукт, конкурентов, спрос и ссылки. Поиск начинался с ИНН. Для каждого юрлица исследовали одно направление.</p>
        <p>Найдено направлений — {stats["directions"]}. Точное совпадение фразы на странице — у {stats["phrases"]}. Остальные опираются на поисковые фрагменты.</p>
        <p>В двух источниках встречаются {stats["second"]} названий вместе с продуктом. Это кандидаты на проверку. Сопоставьте назначение и покупателей.</p>
        <div style="overflow:auto"><table><thead><tr><th>Организация</th><th>Выбранная категория</th><th>Направления</th><th>Цитаты</th><th>Названия кандидатов</th><th>На двух сайтах</th><th>Договоры в выборке</th><th>По продукту за 730 дней</th></tr></thead><tbody>{rows}</tbody></table></div>
        <p>Выборка охватывает до 50 последних записей по каждому закону. Ноль означает отсутствие совпадений в этой выборке. Оплата и частные сделки требуют отдельных документов.</p></section>"""
    if args.industry:
        table = "".join(
            f'<tr><td><a href="#{escape(x["anchor"])}">{escape(x["name"])}</a></td><td>{escape(x["product"])}</td>'
            + "".join(
                f"<td>{x[k]}</td>"
                for k in (
                    "site_reads",
                    "pdf",
                    "industry_candidates",
                    "industry_second",
                    "tables",
                    "analysis",
                )
            )
            + "</tr>"
            for x in records
        )
        intro = f"""<section class="rs" id="overview"><small>MACROMIND ANALYTICS · ОТРАСЛЕВЫЕ ИСТОЧНИКИ</small>
        <h1>Проверка по ИНН · {len(records)} компаний</h1>
        <p>Выберите компанию, чтобы открыть цитаты и ссылки. Для каждой компании изучили одно направление.</p>
        <p>Столбец «Сайт» показывает число прочитанных материалов компании. PDF учитываются со всех сайтов. Названия требуют проверки. Два сайта могут ссылаться на одного автора.</p>
        <div style="overflow:auto"><table><thead><tr><th>Компания</th><th>Продукт</th><th>Сайт</th><th>PDF</th><th>Кандидаты из обзоров</th><th>Из них на двух сайтах</th><th>Ряды Росстата</th><th>Цитаты из аналитики</th></tr></thead><tbody>{table}</tbody></table></div>
        <p>Отраслевые источники собраны отдельно. Прежние выводы модели сохранены. Количество кандидатов в двух блоках складывать нельзя.</p></section>"""
    header = page.split("<body>", 1)[0].replace(
        "</style>",
        "table{font-size:14px;border-collapse:collapse;width:100%}td,th{text-align:left;vertical-align:top;padding:10px;border-bottom:1px solid #ccc}main>div{max-width:1060px;margin:40px auto;break-before:page}</style>",
    )
    (report_dir / (name + ".html")).write_text(
        header + "<body><main>" + intro + "".join(parts) + "</main></body></html>"
    )
    (report_dir / (name + ".json")).write_text(
        json.dumps(dict(summary=stats, companies=records), ensure_ascii=False, indent=2)
    )
    print(dict(stats))


if __name__ == "__main__":
    main()
