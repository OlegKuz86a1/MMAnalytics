"""Compare completed report copies offline. Usage: python -m scripts.report_comparison DIR1 DIR2.

Pass two project folders under separate workspaces. No model or provider calls, writes or
client text in the output. This detects omissions, not whether an assertion is true.
"""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from osint_agent.pitchdeck import (
    agent_review,
    documents,
    investment,
    project,
    publication,
    verification,
)
from osint_agent.pitchdeck.project_form import fingerprint
from osint_agent.pitchdeck.repository import PitchDeckRepository
from scripts.report_timing import timings


def filled(memo):
    return {
        f"{chapter['id']}.checks.{i}"
        for chapter in memo["chapters"]
        for i, row in enumerate(chapter["checks"])
        if not row.get("missing")
    }


def stages(draft, reviewed, published):
    def criteria(memo):
        return {
            chapter["id"]: [row["label"] for row in chapter["checks"]]
            for chapter in memo["chapters"]
        }

    labels = criteria(published)
    if not labels or labels != criteria(draft) or labels != criteria(reviewed):
        raise ValueError("Разные критерии внутри отчёта")
    return dict(
        rubric=fingerprint(labels),
        draft=filled(draft),
        reviewed=filled(reviewed),
        published=filled(published),
    )


def compare(before, after):
    if before["input"] != after["input"] or before["rubric"] != after["rubric"]:
        raise ValueError("Изменились документы, сверка компании или критерии")
    lost = before["published"] - after["published"]
    return dict(
        before=before["summary"],
        after=after["summary"],
        added=sorted(after["published"] - before["published"]),
        absent_from_draft=sorted(lost - after["draft"] - after["reviewed"]),
        removed_by_review=sorted(lost & (after["draft"] - after["reviewed"])),
        removed_at_publication=sorted(lost & after["reviewed"]),
    )


class ReadOnlyFolder:
    # Reuse the normal file locators without creating or migrating any database.
    folder = PitchDeckRepository.folder
    deck_path = PitchDeckRepository.deck_path

    def __init__(self, path):
        self.root = path


def readonly(path):
    return closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True))


def inspect(folder):
    folder = folder.resolve()
    with readonly(folder.parent / "pitchdeck.db") as db:
        result, filename = db.execute(
            "SELECT result_json,filename FROM analyses WHERE id=? AND status='done'",
            (folder.name,),
        ).fetchone() or (None, None)
    if not result:
        raise ValueError("Нет готового разбора документа")
    result = json.loads(result)
    rec = dict(id=folder.name, filename=filename, result=result)
    docs = documents.documents(ReadOnlyFolder(folder.parent), rec)
    check = verification.read_bound(folder, result)
    report = documents.load(folder / "summary.json", {})
    audit = report.get("final_audit")
    if not audit or not project.matches_snapshot(report, docs, check):
        raise ValueError("Нет актуального проверенного отчёта")
    with readonly(folder / "research.sqlite3") as db:
        run = db.execute(
            "SELECT run FROM active WHERE state='done' AND edition=?", (report["version"],)
        ).fetchone()
        if not run:
            raise ValueError("Журнал относится к другой версии или ещё не закрыт")
        time = timings(db, run[0])
    data = agent_review.scope(report, check)

    def render(*drop):
        snapshot = {k: v for k, v in data.items() if k not in drop}
        memo = (investment.compose(snapshot, result, docs, folder) or {}).get("memo") or {}
        if not memo.get("automatic"):
            raise ValueError("Нужен автоматически подготовленный отчёт")
        return memo

    published = render()
    reviewed = render("final_audit")
    if (
        fingerprint(publication.indexed(published)) != audit["published"]
        or fingerprint(publication.indexed(reviewed)) != audit["digest"]
    ):
        raise ValueError("Текст отчёта изменился после проверки")
    status = stages(render("final_audit", "depth_review"), reviewed, published)
    rows, _, _, invalid = publication.packet(data, published, docs)
    return dict(
        **status,
        input=fingerprint([docs, check, verification.digest(result)]),
        summary=dict(
            seconds=time["full_seconds"],
            events=time["records"],
            repeated=time["identical_repeats"],
            checks=len(status["published"]),
            rows=len(rows),
            cited=sum(bool(refs) for _, refs in rows.values()),
            invalid_references=len(invalid),
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    print(json.dumps(compare(inspect(args.before), inspect(args.after)), ensure_ascii=False))
