"""Read two isolated runs. Pair by PDF bytes and compare first published reports locally."""

import argparse
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from uuid import UUID

from scripts import bench_report_schedule as bench


def cases(root):
    root = root.resolve()
    db = (root / "pitchdeck.db").as_uri() + "?mode=ro"
    result = {}
    with closing(sqlite3.connect(db, uri=True)) as con:
        for i, (key,) in enumerate(con.execute("select id from analyses order by created_at"), 1):
            folder = root / str(UUID(key))
            path = folder / "deck.pdf"
            if folder.is_symlink() or path.is_symlink():
                raise ValueError("Unexpected link in trial")
            digest = hashlib.sha256(path.read_bytes()).digest()
            if digest in result:
                raise ValueError("Ambiguous PDF in one trial")
            result[digest] = (i, folder)
    return result


def view(folder):
    record = bench.original(folder.parent, folder.name)
    evidence = {}
    metrics = bench.score(folder, record, evidence=evidence)
    return metrics, evidence


def samples(folder):
    report = json.loads((folder / "summary-v1.json").read_text())
    market = (report.get("intelligence") or {}).get("market_contracts") or {}
    return {
        "initial": market.get("reviewed_regs"),
        "reverse": (market.get("reverse") or {}).get("reviewed_regs"),
        "product": [x.get("reg") for x in market.get("entries", []) if x.get("kind") == "product"]
        if "entries" in market else None,
    }


def overlap(old, new):
    """Report only counts. Missing identifiers and empty sets cannot prove reproducibility."""
    def ids(values):
        if not isinstance(values, list) or not all(
            isinstance(v, str) and v.strip() for v in values
        ):
            return None
        return {v.strip() for v in values}

    left, right = ids(old), ids(new)
    if left is None or right is None:
        return {"same": None}
    return dict(
        before=len(left), after=len(right), common=len(left & right),
        same=(left == right) if left or right else None,
    )


def difference(first, second, observed):
    before, old = first
    after, new = second
    pair = dict(before=before, after=after, elapsed=observed, coverage=bench.compare(old, new))
    pair["gates"] = bench.gates(pair)
    pair["lost"] = sorted(old["answered"] - new["answered"])
    pair["gained"] = sorted(new["answered"] - old["answered"])
    pair["lost_fields"] = sorted(old["fields"] - new["fields"])
    pair["gained_fields"] = sorted(new["fields"] - old["fields"])
    return pair


def compare_runs(left, right, *, partial=False):
    a, b = cases(left), cases(right)
    if not b or (not partial and a.keys() != b.keys()) or not b.keys() <= a.keys():
        raise ValueError("Different PDF sets")
    for digest, (i, folder) in b.items():
        j, old_folder = a[digest]
        if partial and not (folder.parent / f"case-{i}.json").exists():
            continue
        tests = [
            json.loads((path.parent / f"case-{n}.json").read_text())
            for n, path in ((j, old_folder), (i, folder))
        ]
        archives = []
        for record in tests:
            pages = record.get("public_archive", {}).get("documents")
            # Early runs recorded the archive size before the provider field was added.
            provider = record.get("search_provider") or ("archive" if pages else None)
            archives.append((provider, pages))
        if not archives[0][0] or archives[0] != archives[1]:
            raise ValueError("Incompatible source settings")
        old, fresh = view(old_folder), view(folder)
        match = difference(old, fresh, tests[1]["elapsed"])
        previous, current = samples(old_folder), samples(folder)
        match["procurement"] = {
            k: overlap(previous[k], current[k]) for k in previous
        }
        match.update(
            index=i,
            previous_index=j,
            previous_elapsed=tests[0]["elapsed"],
            unchanged_scoring=[old[0] == tests[0]["after"], fresh[0] == tests[1]["after"]],
        )
        yield match


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    for change in compare_runs(args.before, args.after, partial=args.partial):
        print(json.dumps(change, ensure_ascii=False))
