"""Audit one completed report without opening its payloads or exposing project data."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path


def seconds(intervals):
    """Union, not the sum of durations of parents and their concurrent children."""
    end = total = 0.0
    for start, stop in sorted(intervals):
        total += max(0, stop - max(start, end))
        end = max(stop, end)
    return total


def phase(name):
    # Some step names include supplier domains and procurement IDs.
    return name.split(".", 1)[0]


def timings(db, run):
    rows = db.execute(
        "SELECT name,inputs,started,ended,state,checksum,reason FROM steps WHERE run=?",
        (run,),
    ).fetchall()
    if not rows:
        raise ValueError("Нет записей для этой версии")
    groups = defaultdict(list)
    inputs, outputs, repeat = defaultdict(set), defaultdict(list), Counter()
    coverage = []
    reused = 0
    for name, argument, start, end, state, checksum, reason in rows:
        if reason == "reused":
            reused += 1
            continue
        if end is None:
            continue
        span = start, end
        coverage.append(span)
        repeat[name, argument] += 1
        inputs[argument].add(name)
        if checksum:
            outputs[checksum].append(state)
        groups[phase(name)].append(span)
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='durations'").fetchone():
        for name, start, end in db.execute(
            "SELECT phase,started,ended FROM durations WHERE run=?", (run,)
        ):
            groups[phase(name)].append((start, end))
            coverage.append((start, end))
    if not coverage:
        raise ValueError("Нет завершённых интервалов")
    observed = max(t[1] for t in coverage) - min(t[0] for t in coverage)
    active = db.execute("SELECT started,updated,state FROM active WHERE run=?", (run,)).fetchone()
    wall = active[1] - active[0] if active and active[2] == "done" else None
    return dict(
        run=run[:12],
        records=len(rows),
        states=dict(Counter(x[4] for x in rows)),
        reused=reused,
        identical_repeats=sum(n - 1 for n in repeat.values()),
        shared_inputs=sum(len(x) > 1 for x in inputs.values()),
        identical_outputs=[dict(Counter(group)) for group in outputs.values() if len(group) > 1],
        full_seconds=round(wall, 2) if wall is not None else None,
        observed_seconds=round(observed, 2),
        covered_seconds=round(seconds(coverage), 2),
        untracked_seconds=round(observed - seconds(coverage), 2),
        inclusive_seconds={k: round(seconds(t), 2) for k, t in groups.items()},
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    args = parser.parse_args()
    with closing(sqlite3.connect(args.journal.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for (run,) in db.execute("SELECT DISTINCT run FROM steps WHERE name='documents'"):
            print(json.dumps(timings(db, run), ensure_ascii=False))


if __name__ == "__main__":
    main()
