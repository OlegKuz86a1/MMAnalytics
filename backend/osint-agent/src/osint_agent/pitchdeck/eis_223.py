"""Independent 223-FZ pass for product codes and buyer terminology."""

import asyncio
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from datetime import date

from . import eis_history, eis_index, eis_makers
from . import eis_market as market

LIMIT = 16


def probes(base):
    for group in eis_makers.extract(base)[: eis_makers.LIMIT]:
        code = group["code"]
        atoms = re.findall(r"[а-яёa-z]+|\d+", code.casefold())
        if not atoms:
            continue
        variants = {
            tuple(atoms),
            (eis_makers.key(code),),
            tuple(re.findall(r"\w+", code.casefold())),
        }
        if len(atoms) > 2:
            variants.add((atoms[0], "".join(atoms[1:])))
        yield code, " OR ".join('"' + " ".join(v) + '"' for v in sorted(variants)), True
    q = [p["phrase"] for p in (base.get("reverse") or {}).get("queries", []) if p.get("anchor")]
    q.extend(base["phrases"][:8])
    seen = set()
    for phrase in q:
        group = market.stems(phrase)
        if not group or group in seen or len(group) > 4:
            continue
        seen.add(group)
        yield (
            phrase,
            " AND ".join('"' + s + '"' + ("*" if len(s) > 3 else "") for s in group),
            False,
        )


def lookup(path, base, today, after_id=0):
    omit = {r["reg"] for r in base["entries"]} | set(base.get("reviewed_regs", []))
    omit.update((base.get("reverse") or {}).get("reviewed_regs", []))
    candidates = {}
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=8)) as db:
        db.execute("BEGIN")
        batches = db.execute("select count(*) from batches where law='223'").fetchone()[0]
        if not batches:
            raise ValueError("no 223 imports")
        years = dict(
            db.execute(
                """select substr(signed,1,4),count(*) from contracts
              where excluded=0 and signed between ? and ? and json_extract(data,'$.law')='223'
              group by 1""",
                (eis_history.START.isoformat(), today.isoformat()),
            )
        )
        indexed = db.execute("select 1 from sqlite_master where name='product_codes'").fetchone()
        for text, expr, is_code in probes(base):
            group = market.stems(text) if not is_code else ()
            sql = """select data from terms join contracts on terms.rowid=contracts.id
            where terms match ? and contracts.id>? and excluded=0 and signed between ? and ?
            and json_extract(data,'$.law')='223'
            order by bm25(terms,5,3,0),signed desc,reg limit 80"""
            blobs = list(
                db.execute(
                    sql,
                    (
                        "{title lines} : (" + expr + ")",
                        after_id,
                        eis_history.START.isoformat(),
                        today.isoformat(),
                    ),
                )
            )
            if is_code and indexed:
                blobs.extend(
                    db.execute(
                        """
                 SELECT c.data FROM product_codes p JOIN contracts c
                 ON p.reg=c.reg AND p.version=c.version
                 WHERE p.code=? AND c.id>? AND c.excluded=0 AND c.signed BETWEEN ? AND ?
                 AND json_extract(c.data,'$.law')='223'
                 ORDER BY c.signed DESC,c.reg LIMIT 80""",
                        (
                            eis_makers.key(text),
                            after_id,
                            eis_history.START.isoformat(),
                            today.isoformat(),
                        ),
                    )
                )
            for (blob,) in dict.fromkeys(blobs):
                row = json.loads(blob)
                if row["reg"] in omit:
                    continue
                lines = [row["subject"], *row.pop("positions")]
                row.pop("codes")
                for line in lines:
                    if not line:
                        continue
                    if not (
                        eis_makers.occurrence(text, line)
                        if is_code
                        else market.matches(line, [group])
                    ):
                        continue
                    item = candidates.setdefault(
                        row["reg"], dict(row, lines=[], sector=[], explicit=True, reasons={})
                    )
                    rank = (is_code, len(group), bool(row["inn"]))
                    if line not in item["reasons"] or rank > item["reasons"][line][0]:
                        item["reasons"][line] = (rank, text)
    rows = list(candidates.values())
    for item in rows:
        item["lines"] = sorted(item["reasons"], key=lambda s: item["reasons"][s][0], reverse=True)[
            :4
        ]

    def rank(row):
        return row["reasons"][row["lines"][0]][0], row["date"], row["reg"]

    rows.sort(key=rank, reverse=True)
    by_query = Counter()

    def priority(row):
        score, text = row["reasons"][row["lines"][0]]
        by_query[text] += 1
        return not score[0], by_query[text], -score[1]

    rows.sort(key=priority)
    return dict(
        years=years,
        batches=batches,
        date=today.isoformat(),
        hits=len(rows),
        selected=min(LIMIT, len(rows)),
    ), rows[:LIMIT]


def specific(row):
    """A bare acronym and a generic wrapper cannot establish the use case."""
    tokens = re.findall(r"[a-zа-яё0-9]+", row["quote"].casefold())
    keep = [t for t in tokens if t not in {"система", "платформа", "по", "решение", "программа"}]
    if len(keep) == 1 and len(keep[0]) <= 4 and len(keep) < len(tokens):
        return dict(row, kind="related")
    return row


async def search(rec, intel, model, progress, path=None, after_id=0):
    base = intel["market_contracts"]
    progress("Проверяю дополнительные договоры по 223-ФЗ и маркировку изделий")
    stats, rows = await asyncio.to_thread(
        lookup, (path or eis_index.database()).absolute(), base, date.today(), after_id
    )
    description = market.context(rec, intel)
    checked, accepted = await market.review(model, description, rows)
    await market.validate_kind(rec, model, description, accepted)
    own = ((rec.get("verification") or {}).get("profile") or {}).get("inn")
    extra = []
    for row in accepted:
        if row.get("kind_unverified"):
            continue
        reasons = row.pop("reasons")
        score, reason = reasons[row["quote"]]
        row.update(own=bool(own and own == row["inn"]), via=reason, code=score[0])
        extra.append(specific(row))
    stats.update(
        checked=checked,
        entries=extra,
        complete=checked == len(rows) and len(accepted) == len(extra),
    )
    return stats


def extended(base, more):
    # Keep the original ranking and evidence in the main report. The addendum is disjoint.
    seen = {e["reg"] for e in base["entries"]}
    return dict(
        base, entries=base["entries"] + [e for e in more.get("entries", []) if e["reg"] not in seen]
    )


def summary(base, more):
    combined = extended(base, more)
    before = [r for r in base["entries"] if r["kind"] == "product"]
    after = [r for r in combined["entries"] if r["kind"] == "product"]
    return dict(
        more,
        prior=len(before),
        combined=len(after),
        buyers_before=len({r["buyer"] for r in before}),
        buyers=len({r["buyer"] for r in after}),
        related=sum(r["kind"] == "related" for r in more.get("entries", [])),
    )


async def enrich(rec, intel, model, progress):
    from . import discovery

    base = intel["market_contracts"]
    more = await discovery.limited(search, rec, intel, model, progress, seconds=210)
    if more is None:
        more = dict(error="Дополнительная проверка договоров по 223-ФЗ не завершена.", entries=[])
    inventory = extended(base, more)
    inventory["mentions"] = market.mentions(inventory, intel)
    web = {}
    makers = await discovery.limited(
        eis_makers.research,
        dict(intel, market_contracts=inventory),
        model,
        progress,
        web,
        seconds=330,
    )
    if makers is None:
        makers = dict(
            error="Не удалось завершить поиск изготовителей. Проверьте доступ к поиску и модели."
        )
    return await with_comparison(
        dict(intel, eis_223=summary(base, more), eis_makers=makers), model, progress, web
    )


async def with_comparison(result, model, progress, web):
    from . import competitor_matrix, discovery, product_compare

    result["product_comparison"] = await discovery.limited(
        product_compare.compare,
        result,
        model,
        progress,
        web,
        seconds=185,
        default={"error": "Не удалось завершить сравнение изделий."},
    )
    result["competitor_matrix"] = await discovery.limited(
        competitor_matrix.enrich, result, model, progress, seconds=250,
        default={"error": "Не удалось построить матрицу. Сохранены исходные сопоставления."},
    )
    return result
