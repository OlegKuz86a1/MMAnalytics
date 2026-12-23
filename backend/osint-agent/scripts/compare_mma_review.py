"""Apply one common publication veto to paired benchmark memos. No live project writes."""

import argparse
import asyncio
import json
import os
import time
from collections import Counter
from copy import deepcopy
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from bench_mma_review import Meter, metrics

from osint_agent.pitchdeck import (
    agent_review,
    chapter_research,
    documents,
    project_export,
    proof_tools,
    publication,
    verification,
)
from osint_agent.pitchdeck.project_form import fingerprint
from osint_agent.pitchdeck.repository import PitchDeckRepository


def assess(memo, data, docs):
    _, _, _, refused = publication.packet(data, memo, docs)
    if refused or {c["id"] for c in memo["chapters"]} != set(chapter_research.TOPICS):
        raise ValueError("Broken reference or chapter set")
    summary = metrics(memo)
    summary.update(
        uncited=summary["lines"] + summary["checks"] - summary["cited"],
        missing=sum(bool(r.get("missing")) for c in memo["chapters"] for r in c["checks"]),
        coverage=sum(
            any(r.get("sources") for r in c["lines"] + c["checks"] if not r.get("missing"))
            for c in memo["chapters"]
        ),
        external=sum(
            any(s.get("url") for s in r.get("sources", []))
            for c in memo["chapters"]
            for r in c["lines"] + c["checks"]
            if not r.get("missing")
        ),
    )
    return summary


def document(memo, data):
    # Test the normal nine-chapter export, not the legacy 18-section form.
    final = dict(data, investment=dict(memo=memo))
    buf = project_export.export(final)
    with ZipFile(BytesIO(buf)) as doc:
        if doc.testzip() or not doc.read("word/document.xml"):
            raise ValueError("Broken export")
    return buf


async def assess_pair(root, repo, rec, output, dry, arms):
    uid = rec["id"]
    folder = repo.folder(uid)
    report = documents.load(folder / "summary.json", {})
    check = rec["verification"] = verification.read_bound(folder, rec["result"])
    docs = documents.documents(repo, rec)
    data = agent_review.scope(report, check)
    prior = chapter_research.current(data)
    rows = proof_tools.collect(docs, check, report)
    frozen = {k: prior[k] for k in ("chapters", "search", "digest", "peers") if k in prior}
    inputs = fingerprint([report["revision"], frozen, rows])
    for key in ("final_audit", "depth_review", "agent_review", "chapter_research"):
        data.pop(key, None)
    data.setdefault("field_review", {})
    for arm in arms:
        path = root / arm / (uid + ".json")
        if dry and not path.is_file():
            continue
        payload = documents.load(path, {})
        memo = payload["memo"]
        result = payload["result"]
        if result["inputs"] != inputs or fingerprint(memo) != result["digest"]:
            raise ValueError("Different source snapshots or changed memo")
        if dry:
            print(
                "DRY", uid[:8], arm, assess(memo, data, docs)["coverage"], len(document(memo, data))
            )
            continue
        target = output / (uid + "-" + arm)
        if target.with_suffix(".json").exists():
            raise ValueError("Use a fresh destination")
        client = Meter()
        started = time.monotonic()
        try:
            audit = await publication.audit_memo(client, data, memo, docs, lambda _: None)
            if not audit or audit["digest"] != fingerprint(publication.indexed(memo)):
                raise ValueError("Unverified report")
            elapsed = round(time.monotonic() - started, 2)
        finally:
            await client.aclose()
        visible = publication.filter_rows(deepcopy(memo), audit["rejected"])
        if fingerprint(publication.indexed(visible)) != audit["published"]:
            raise ValueError("Publication mismatch")
        after = assess(visible, data, docs)
        buf = document(visible, data)
        target.with_suffix(".docx").write_bytes(buf)
        stats = dict(
            seconds=round(result["seconds"] + elapsed, 2),
            calls=result["requests"] + client.requests,
            veto=elapsed,
            reviewed=audit["checked"],
            removed=Counter(audit["rejected"].values()),
            **after,
        )
        documents.store(
            target.with_suffix(".json"), dict(stats=stats, before=result, audit=audit, memo=visible)
        )
        print(
            "FINAL",
            uid[:8],
            arm,
            json.dumps({k: v for k, v in stats.items() if k != "digest"}),
            flush=True,
        )


async def main(args):
    os.umask(0o077)
    root = args.root.resolve(strict=True)
    if not (root / "original" / "pitchdeck.db").is_file():
        raise ValueError("Benchmark snapshots only")
    output = root / "final"
    if not args.dry_run:
        output.mkdir(mode=0o700, exist_ok=True)
    repo = PitchDeckRepository(root / "original")
    for rec in repo.list(with_result=True):
        if not args.prefix or rec["id"][:8] in args.prefix:
            await assess_pair(root, repo, rec, output, args.dry_run, args.arms)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--prefix", nargs="+")
    parser.add_argument(
        "--arms",
        nargs="+",
        choices=["control", "candidate", "repeat"],
        default=["control", "candidate"],
    )
    asyncio.run(main(parser.parse_args()))
