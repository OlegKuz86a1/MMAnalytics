"""Read-only local ablation. No previous answers in prompts, no writes to project versions."""

import argparse
import asyncio
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

import httpx

from osint_agent.pitchdeck import chapter_research as chapters
from osint_agent.pitchdeck import criterion_review as review
from osint_agent.pitchdeck import depth_chapters as depth
from osint_agent.pitchdeck import (
    proof_tools,
    publication,
    report_schedule,
)
from scripts import bench_report_schedule as bench
from scripts.compare_report_trials import cases


def snapshot(folder):
    record = bench.original(folder.parent, folder.name)
    report = bench.documents.load(folder / "summary-v1.json", {})
    deck = json.loads(record["result_json"])
    check = bench.verification.read_bound(folder, deck)
    docs = bench.documents.documents(
        bench.PitchDeckRepositoryView(folder), dict(record, result=deck)
    )
    if not bench.project.matches_snapshot(report, docs, check):
        if not bench.project.matches_snapshot(report, docs, None):
            raise ValueError("Unbound input")
        check = None
    data = bench.agent_review.scope(report, check)

    def compose(active):
        return bench.investment.compose(active, deck, docs, folder)["memo"]

    if data["final_audit"]["published"] != bench.fingerprint(publication.indexed(compose(data))):
        raise ValueError("Invalid published version")
    return data, docs, check, compose


def rows(memo):
    return {
        f"{chapter['id']}.c{n}": row
        for chapter in memo["chapters"]
        for n, row in enumerate(chapter["checks"])
    }


def blocked(code, rejected):
    key, n = code.split(".c")
    return f"{key}.checks.{n}" in rejected


async def replay(client, folder):
    data, docs, check, compose = snapshot(folder)
    current = rows(compose(data))
    original = chapters.current(data)
    primary = proof_tools.collect(docs, check, data)
    if not original or original["digest"] != bench.fingerprint(primary):
        raise ValueError("Evidence changed")
    all_rows = primary + chapters.extra_rows(original["search"], primary)
    deck = {r["id"]: review.clean(r["text"]) for r in all_rows if r["kind"] == "deck"}
    draft = deepcopy(original)
    prior = draft["verification"]
    excluded = (
        set(prior["decisions"]) | set(prior["accepted"]) | set(chapters.calculated_checks(data))
    )
    if (data.get("recipient") or {}).get("state") != "named":
        excluded.add("deal.c0")
    groups = []
    for group in (
        ("deal", "market", "finance"),
        ("problem", "solution", "product"),
        ("traction", "business", "team"),
    ):
        pending = {
            k: review.question(chapters, k)
            for k, row in current.items()
            if k.split(".")[0] in group and k not in excluded and row["missing"]
        }
        groups.append((group, pending))

    proposed, batch, trace = {}, {}, {}
    await review.fill_gaps(client, groups, deck, {}, proposed, batch, trace)
    votes = await review.audit(client, batch, "passages")
    prior["candidates"].update(proposed)
    prior["accepted"].update(votes)
    prior["lookup"] = trace
    old_cross = draft.pop("cross")
    await chapters.reconcile(client, data, draft, all_rows)
    if not draft.get("cross"):
        raise ValueError("No consistency verdict")
    for kind in ("conflicts", "duplicates"):
        draft["cross"][kind] = sorted(set(draft["cross"][kind]) | set(old_cross[kind]))
    chapters.seal(data, draft, primary)
    revised = dict(data, chapter_research=draft)
    revised.pop("depth_review", None)
    veto = revised.pop("final_audit")["rejected"]
    candidates = compose(revised)
    material = rows(candidates)
    protected = set()
    for ch in candidates["chapters"]:
        for n in depth.resolved(ch, revised, include_partial=True):
            code = f"{ch['id']}.c{n - 1}"
            if code in original["approved"] and ["check", n - 1] in data["depth_review"][
                "chapters"
            ].get(ch["id"], {}).get("remove", []):
                protected.add(code)

    # Evaluate additions against a copy of the complete original. A historical veto always wins.
    isolated = deepcopy(compose(data))
    projected = rows(isolated)
    restored = set()
    for code in protected | set(proposed):
        if (
            current[code]["missing"]
            and not blocked(code, veto)
            and not material[code]["missing"]
            and material[code].get("sources")
            and code in draft["approved"]
            and code not in draft["cross"]["conflicts"]
        ):
            projected[code].update(deepcopy(material[code]))
            restored.add(code)
    audit = await publication.audit_memo(client, revised, isolated, docs, lambda _: None)
    if not audit:
        raise ValueError("No final verdict")
    visible = rows(publication.filter_rows(isolated, audit["rejected"]))
    return dict(
        protected=sorted(protected),
        lookup=trace,
        verdicts=votes,
        projected=sorted(restored),
        retained=sorted(k for k in restored if not visible[k]["missing"]),
        other_vetoes=sorted(
            k for k, v in current.items() if not v["missing"] and visible[k]["missing"]
        ),
        total_visible=sum(not row["missing"] for row in visible.values()),
        veto_counts=dict(Counter(audit["rejected"].values())),
    )


async def main(root, socket):
    if not report_schedule.continuity() or not socket.is_socket():
        raise ValueError("Use a private continuity profile and local Qwen4 socket")
    client = bench.LocalTextClient(
        "http://127.0.0.1:8090/v1",
        "qwen4",
        transport=httpx.AsyncHTTPTransport(uds=str(socket), trust_env=False),
    )
    try:
        for i, folder in cases(root).values():
            print(json.dumps(dict(index=i, **await replay(client, folder))), flush=True)
    finally:
        await client.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("socket", type=Path)
    options = parser.parse_args()
    asyncio.run(main(options.root, options.socket))
