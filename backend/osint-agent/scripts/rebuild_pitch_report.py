"""Rebuild selected reports in a staging folder, then atomically publish reviewed records."""

import argparse
import asyncio
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from uuid import UUID

from osint_agent.pitchdeck.llm import LocalTextClient
from osint_agent.pitchdeck.models import DeckAnalysis, Insight
from osint_agent.pitchdeck.report import build_report


def read_legacy(raw):
    deck = DeckAnalysis.model_validate_json(raw)
    for note in deck.limitations:
        if note.startswith("Автоматически распознан текст на страницах"):
            numbers = set(map(int, re.findall(r"\d+", note.split(".")[0])))
            for s in deck.slides:
                s.ocr_used |= s.number in numbers
    return deck


async def run(args):
    db_path = args.root / "pitchdeck.db"
    if not db_path.is_file():
        raise FileNotFoundError(db_path)
    args.stage.mkdir(mode=0o700, parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as db:
        for deck_id in map(str, args.ids):
            raw = db.execute(
                "select result_json from analyses where id=? and status='done'", (deck_id,)
            ).fetchone()[0]
            digest = hashlib.sha256(raw.encode()).hexdigest()
            target = args.stage / (deck_id + ".review")
            if args.publish:
                saved = json.loads(target.read_text())
                if saved["digest"] != digest:
                    raise RuntimeError("Документ изменён после подготовки")
                deck = DeckAnalysis.model_validate(saved["result"])
                if not deck.insights or deck.report_version != 2:
                    raise ValueError("Нет проверенного обзора")
                count = db.execute(
                    "update analyses set result_json=? where id=? and status='done' and result_json=?",
                    (deck.model_dump_json(), deck_id, raw),
                ).rowcount
                if count != 1:
                    raise RuntimeError("Конфликт версий")
                print("Published", deck.filename)
                continue
            deck = read_legacy(raw)
            path = next((args.root / deck_id).glob("deck.*"))
            reading = None
            if args.resume:
                cached = json.loads((args.stage / (deck_id + ".json")).read_text())
                if cached["digest"] != digest:
                    raise RuntimeError("Обзор для другой версии")
                reading = ([Insight.model_validate(i) for i in cached["items"]], cached["notes"])
            client = LocalTextClient("http://127.0.0.1:8090/v1", "qwen4")
            try:
                await build_report(deck, path, client, reading=reading)
            finally:
                await client.aclose()
            print(deck.filename, deck.summary.text)
            print("Sections", [(i.section, i.slide) for i in deck.insights])
            print(
                "Metrics",
                [
                    (f.metric.value, f.label, f.value_raw, f.unit_raw, f.period_raw, f.status.value)
                    for f in deck.facts
                    if f.id in deck.highlights
                ],
            )
            print("Flags", [f.rule for f in deck.red_flags])
            print(
                "Names",
                [(e.text, e.role) for e in deck.entities if e.kind in ("organization", "person")],
            )
            target.write_text(
                json.dumps(
                    dict(digest=digest, result=deck.model_dump(mode="json")), ensure_ascii=False
                )
            )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("stage", type=Path)
    p.add_argument("ids", nargs="+", type=UUID)
    group = p.add_mutually_exclusive_group()
    group.add_argument("--resume", action="store_true")
    group.add_argument("--publish", action="store_true")
    asyncio.run(run(p.parse_args()))
