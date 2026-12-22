"""Local index of approved public excerpts. One server process and directory per fund.

The JSON snapshot remains authoritative. Never attach a quote from a different
version to a memo, even if a URL is identical. No database access for the model.
"""

import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from .grounding import digest
from .memo_sources import PROCUREMENT, SECTIONS, make_sources
from .selection import select


def _time(report):
    dt = datetime.fromisoformat(report["created_at"].replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Укажите часовой пояс версии")
    return dt.astimezone(timezone.utc).isoformat()


def _topic(report):
    if report.get("deep"):
        return digest([report["deep"]["domain"],report["deep"]["company"],report["ru"], report["en"]])
    return digest([report["ru"], report["en"]])


def _schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS versions (
            id TEXT PRIMARY KEY, topic TEXT NOT NULL, created TEXT NOT NULL,
            cutoff TEXT NOT NULL, proof TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS by_topic ON versions(topic, created);
        CREATE TABLE IF NOT EXISTS cards (
            hash TEXT PRIMARY KEY, url TEXT NOT NULL, card TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cited (
            version TEXT NOT NULL REFERENCES versions(id),
            section TEXT NOT NULL, ref TEXT NOT NULL, hash TEXT NOT NULL REFERENCES cards(hash),
            PRIMARY KEY (version, section, ref)
        );
    """)


def index(path, report):
    """Deduplicate identical cards across versions, retaining every citation."""
    groups = make_sources(report, archive=True)
    created = _time(report)
    proof = digest(groups)
    meta = (report["id"], _topic(report), created, report["cutoff"], proof)
    if not path.exists():
        path.touch(mode=0o600, exist_ok=True)
    with closing(sqlite3.connect(path)) as db, db:
        _schema(db)
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT * FROM versions WHERE id=?", (report["id"],)).fetchone()
        if old:
            if old != meta:
                raise ValueError("Материалы версии изменились. Сохраните новую версию.")
            return False
        db.execute("INSERT INTO versions VALUES (?,?,?,?,?)", meta)
        for section, rows in groups.items():
            for ref, card in rows.items():
                key = digest(card)
                db.execute(
                    "INSERT OR IGNORE INTO cards VALUES (?,?,?)",
                    (key, card["url"], json.dumps(card, ensure_ascii=False)),
                )
                db.execute(
                    "INSERT INTO cited VALUES (?,?,?,?)",
                    (report["id"], section, ref, key),
                )
        return True


def _read(db, report, selected, archive):
    meta = db.execute(
        "SELECT topic,created,cutoff,proof FROM versions WHERE id=?", (report["id"],)
    ).fetchone()
    if not meta or meta[:3] != (_topic(report), _time(report), report["cutoff"]):
        raise ValueError("Нет записи об этой версии")
    groups = {s: {} for s in SECTIONS}
    for section, ref, raw in db.execute(
        """
        SELECT section,ref,card FROM cited JOIN cards USING(hash) WHERE version=?
    """,
        (report["id"],),
    ):
        groups[section][ref] = json.loads(raw)
    if digest(groups) != meta[3] or digest(archive) != meta[3]:
        raise ValueError("Повреждён индекс")
    # Match the exact subset selected from this snapshot before allowing model use.
    packet = {s: {k: groups[s][k] for k in rows} for s, rows in selected.items()}
    if digest(packet) != digest(selected):
        raise ValueError("Выдержки изменились")
    previous = db.execute(
        """
        SELECT id FROM versions WHERE topic=? AND created<? AND cutoff<=?
        ORDER BY created DESC,id DESC LIMIT 1
    """,
        meta[:3],
    ).fetchone()
    prior = {}
    if previous:
        older = {s: {} for s in SECTIONS}
        for section, ref, raw in db.execute(
            "SELECT section,ref,card FROM cited JOIN cards USING(hash) WHERE version=?",
            previous,
        ):
            older[section][ref] = json.loads(raw)
        if (
            digest(older)
            != db.execute("SELECT proof FROM versions WHERE id=?", previous).fetchone()[0]
        ):
            raise ValueError("Повреждена предыдущая версия")
        for section, rows in older.items():
            for card in rows.values():
                prior[(section, card["url"])] = digest(card)
    counts = dict(new=0, changed=0, repeated=0)
    updates = []
    if previous:
        for section, rows in groups.items():
            for ref, card in rows.items():
                old = prior.pop((section, card["url"]), None)
                change = "new" if not old else "repeated" if old == digest(card) else "changed"
                counts[change] += 1
                if change != "repeated":
                    updates.append(dict(section=section, ref=ref, change=change, card=card))
    return packet, dict(
        indexed=True,
        total=sum(map(len, groups.values())),
        selected=sum(map(len, packet.values())),
        previous=previous[0] if previous else None,
        missing=len(prior),
        updates=updates,
        **counts,
    )


def load(path, report):
    """Offline read. Unavailable index falls back only to the same public snapshot."""
    archive = make_sources(report, archive=True)
    selected, issues = select(archive, int(report["cutoff"][:4]), PROCUREMENT)
    if path.is_file() and report.get("created_at") and report.get("en"):
        try:
            with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                packet, stats = _read(db, report, selected, archive)
                return packet, dict(stats, issues=issues)
        except (sqlite3.Error, OSError, ValueError, KeyError, TypeError):
            pass
    return selected, dict(indexed=False, issues=issues)
