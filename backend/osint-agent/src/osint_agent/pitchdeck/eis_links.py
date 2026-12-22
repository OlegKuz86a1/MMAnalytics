"""Public catalogue. Project profiles, decisions and document text never enter these tables."""

import json
import sqlite3
from contextlib import closing
from datetime import date

from . import eis_index
from . import eis_makers as mk


def setup(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS product_scan(
          reg TEXT PRIMARY KEY, version INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS product_codes(
          reg TEXT, version INTEGER, code TEXT, label TEXT, position INTEGER,
          PRIMARY KEY(reg, version, code));
        CREATE INDEX IF NOT EXISTS product_lookup ON product_codes(code);
        CREATE TABLE IF NOT EXISTS product_origins(
          reg TEXT, version INTEGER, code TEXT, name TEXT, role TEXT,
          basis TEXT, source TEXT, evidence TEXT, checked TEXT,
          PRIMARY KEY(reg,version,code,name,role,source));
        CREATE INDEX IF NOT EXISTS origin_lookup ON product_origins(code);
    """)


def scan(path=None):
    """Incrementally index new contract editions. Always join to the live edition on read."""
    with closing(sqlite3.connect(path or eis_index.database(), timeout=12)) as db:
        setup(db)
        last = 0
        count = 0
        while True:
            rows = db.execute(
                """SELECT id,c.reg,c.version,c.data FROM contracts c
                LEFT JOIN product_scan s ON c.reg=s.reg AND c.version=s.version
                WHERE id>? AND c.excluded=0 AND s.reg IS NULL ORDER BY id LIMIT 750""",
                (last,),
            ).fetchall()
            if not rows:
                break
            links = []
            for last, reg, version, raw in rows:
                row = json.loads(raw)
                for pos, line in enumerate([row["subject"], *row["positions"]]):
                    for label in mk.find_codes(line):
                        links.append((reg, version, mk.key(label), label, pos))
            with db:
                db.executemany("INSERT OR IGNORE INTO product_codes VALUES(?,?,?,?,?)", links)
                db.executemany(
                    "INSERT OR REPLACE INTO product_scan VALUES(?,?)",
                    [(r, v) for _, r, v, _ in rows],
                )
            count += len(rows)
        return count


def catalogue(intel, path=None):
    """Record verified public links. A code is a search key, never a unique legal identity."""
    path = path or eis_index.database()
    items = intel.get("eis_makers", {}).get("items", [])
    if not items or not path.is_file():
        return []
    orders = {
        e["reg"]: e
        for section in ("market_contracts", "eis_223")
        for e in intel.get(section, {}).get("entries", [])
    }
    result = []
    with closing(sqlite3.connect(path, timeout=12)) as db:
        setup(db)
        with db:
            for g in items:
                code = mk.key(g["code"])
                for ref in g["refs"]:
                    order = orders.get(ref["reg"])
                    if not order or not mk.occurrence(g["code"], ref["quote"]):
                        continue
                    key = (order["reg"], order["version"], code)
                    current = db.execute(
                        "SELECT data FROM contracts WHERE reg=? AND version=? AND excluded=0",
                        key[:2],
                    ).fetchone()
                    if not current:
                        continue
                    current = json.loads(current[0])
                    lines = [current["subject"], *current["positions"]]
                    if (
                        ref["card"] != current["url"]
                        or ref["url"] == ref["card"]
                        and ref["quote"] not in lines
                    ):
                        continue
                    # -1 is an attachment. Use the original reference in the private report.
                    pos = lines.index(ref["quote"]) if ref["quote"] in lines else -1
                    db.execute(
                        "INSERT OR IGNORE INTO product_codes VALUES(?,?,?,?,?)",
                        (*key, g["code"], pos),
                    )
                    db.execute(
                        "DELETE FROM product_origins WHERE reg=? AND version=? AND code=?", key
                    )
                    if ref["equivalent"]:
                        continue
                    for a in g["makers"]:
                        explicit = ref["reg"] in a["registration"]
                        if a["status"] == "conflict" or not (
                            explicit or a["status"] == "corroborated"
                        ):
                            continue
                        for src in a["proof"]:
                            if not mk.supports(src, src["name"], src["kind"]) or not mk.occurrence(
                                g["code"], src["quote"]
                            ):
                                continue
                            db.execute(
                                "INSERT OR REPLACE INTO product_origins VALUES(?,?,?,?,?,?,?,?,?)",
                                (
                                    *key,
                                    a["name"],
                                    a["role"],
                                    "order" if explicit else "catalogue",
                                    src["url"],
                                    json.dumps([src["quote"], src["role"]], ensure_ascii=False),
                                    date.today().isoformat(),
                                ),
                            )
                rows = db.execute(
                    """SELECT p.position,c.data FROM product_codes p JOIN contracts c
                        ON c.reg=p.reg AND c.version=p.version
                        WHERE p.code=? AND c.excluded=0 ORDER BY c.signed DESC,c.reg""",
                    (code,),
                ).fetchall()
                buyers = set()
                sellers = set()
                examples = []
                for pos, raw in rows:
                    r = json.loads(raw)
                    buyers.add(r["buyer"])
                    if r["inn"]:
                        sellers.add(r["inn"])
                    if pos < 0:
                        continue
                    line = ([r["subject"]] + r["positions"])[pos]
                    if len(examples) < 3 and mk.occurrence(g["code"], line):
                        examples.append(
                            dict(
                                reg=r["reg"],
                                url=r["url"],
                                quote=line,
                                date=r["date"],
                                buyer=r["buyer_name"] or r["buyer"],
                                seller=r["supplier"],
                                inn=r["inn"],
                                multiple=r["multiple"],
                            )
                        )
                names = db.execute(
                    """SELECT DISTINCT a.name,a.basis,a.source,a.reg FROM product_origins a
                        JOIN contracts c ON c.reg=a.reg AND c.version=a.version
                        WHERE a.code=? AND c.excluded=0
                        ORDER BY a.basis DESC,a.name,a.reg,a.source LIMIT 10""",
                    (code,),
                ).fetchall()
                result.append(
                    dict(
                        code=g["code"],
                        contracts=len(rows),
                        buyers=len(buyers),
                        suppliers=len(sellers),
                        examples=examples,
                        origins=[dict(name=n, basis=b, url=u, reg=r) for n, b, u, r in names],
                    )
                )
    return result


if __name__ == "__main__":
    print(scan())
