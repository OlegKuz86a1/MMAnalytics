"""Re-extract names and registration flags for one saved deck, without rerunning the LLM."""

import argparse
import json
import sqlite3
from pathlib import Path
from uuid import UUID

from osint_agent.pitchdeck.entities import extract_entities, registration_flags
from osint_agent.pitchdeck.models import Slide


def refresh(db_path: Path, deck_id: str, apply: bool = False) -> None:
    if not db_path.is_file():
        raise FileNotFoundError(db_path)
    with sqlite3.connect(db_path) as db:
        row = db.execute(
            "SELECT result_json FROM analyses WHERE id=? AND status='done'", (deck_id,)
        ).fetchone()
        if not row:
            raise ValueError("Нет готового анализа с этим идентификатором")
        result = json.loads(row[0])
        slides = [Slide.model_validate(s) for s in result["slides"]]
        if not any(s.text.strip() for s in slides):
            raise ValueError("Нет сохранённого текста слайдов")
        entities = extract_entities(slides)
        flags = registration_flags(slides)
        print(
            f"Slides {len(slides)}, names and IDs {len(entities)}, registration flags {len(flags)}"
        )
        if not apply:
            return
        result["entities"] = [e.model_dump(mode="json") for e in entities]
        result["red_flags"] = [f.model_dump(mode="json") for f in flags] + [
            f for f in result["red_flags"] if f["rule"] not in {"ogrn_conflict", "ogrn_invalid"}
        ]
        cursor = db.execute(
            "UPDATE analyses SET result_json=? WHERE id=? AND result_json=? AND status='done'",
            (json.dumps(result, ensure_ascii=False), deck_id, row[0]),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Анализ изменился во время проверки")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("deck_id", type=UUID)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    refresh(args.database, str(args.deck_id), args.apply)
