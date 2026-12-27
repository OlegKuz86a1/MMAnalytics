"""Re-read procurement indexes using the same project's query plans in a disposable journal."""

import argparse
import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from osint_agent.pitchdeck import (
    checkpoints,
    discovery,
    eis_index,
    eis_market,
    eis_reverse,
    report_schedule,
    source_mapper,
    supply_search,
    verification,
)
from scripts import bench_report_schedule as bench
from scripts.compare_report_trials import cases, overlap

PROFILE = "qwen4+shared-v3+overlap-v2+source-map-v2+continuity-v1+stable-v1"


class Offline:
    model = "qwen4"

    def __init__(self):
        self.misses = 0

    async def chat_json(self, *args, **kwargs):
        self.misses += 1
        raise RuntimeError("Missing or expired local plan")


def repeat_reverse(market, intel):
    reverse = market.get("reverse") or {}
    plan = reverse.get("queries")
    if not plan or not intel.get("technical_profile"):
        return {"same": None}
    omit = set(market["reviewed_regs"]) | {
        r["reg"] for r in market["entries"] if not r.get("probe")
    }
    _, leads = eis_reverse.lookup(
        eis_index.database().absolute(),
        plan,
        eis_reverse.cards(intel["technical_profile"]),
        omit,
        date.fromisoformat(market["as_of"]),
    )
    return overlap(reverse.get("reviewed_regs"), [r["reg"] for r in leads])


def copy_journal(folder, tmp):
    target = tmp / folder.name
    target.mkdir(mode=0o700)
    path = folder / checkpoints.DB
    if path.is_symlink():
        raise ValueError("Unexpected link")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(target / checkpoints.DB)) as dst:
            src.backup(dst)
    return target


async def replay(folder, tmp):
    report = json.loads((folder / "summary-v1.json").read_text())
    row = bench.original(folder.parent, folder.name)
    deck = json.loads(row["result_json"])
    rec = dict(row, result=deck, verification=verification.read_bound(folder, deck))
    intel = report["intelligence"]
    market = intel.get("market_contracts") or {}
    target = copy_journal(folder, tmp)
    model = Offline()
    result = {}
    binding = PROFILE + ("+focused-v2" if report_schedule.focused() else "")
    if report_schedule.ledger():
        binding += "+ledger-v1"
    if report_schedule.products():
        binding += "+products-v2"
    with checkpoints.Journal(target, 2, report["revision"], binding).activate() as job:
        sector = await discovery.prepare_sector(rec, model)
        profile = sector.get("profile")
        if profile:
            result["category"] = profile["ru"] == intel.get("topic")
            mapping = await source_mapper.prepare(profile, model)
            goals = (mapping or {}).get("targets")
            result["routing"] = bool(goals) and goals == (report.get("source_map") or {}).get(
                "targets"
            )
            offers = intel.get("review_sources", [])
            forward = discovery.shortlist(discovery.ordered_offers(offers, profile), profile)
            back = discovery.shortlist(discovery.ordered_offers(reversed(offers), profile), profile)
            result.update(offers=len(forward), same_order=forward == back if forward else None)
        if market.get("reviewed_regs"):
            before = job.reused
            _, _, _, catalog = await eis_market.prepare_search(rec, intel, model)
            result["query_hit"] = job.reused > before
            result["phrases"] = catalog[0].get("phrases") == market.get("phrases")
            for key in ("total", "batches", "as_of"):
                result[key] = [market.get(key), catalog[0].get(key)]
            _, _, _, again = await eis_market.prepare_search(rec, intel, model)
            result["consecutive"] = overlap(
                [r["reg"] for r in catalog[1]], [r["reg"] for r in again[1]]
            )
            result["same_order_contracts"] = (
                [r["reg"] for r in catalog[1]] == [r["reg"] for r in again[1]]
                if catalog[1]
                else None
            )
            result["same_size"] = all(
                catalog[0].get(k) == again[0].get(k) for k in ("batches", "total", "as_of")
            )
            result["initial"] = overlap(market["reviewed_regs"], [r["reg"] for r in catalog[1]])
            result["reverse"] = repeat_reverse(market, intel)
        if intel.get("topic"):
            before = job.reused
            await supply_search.phrases(model, intel["topic"])
            result["supply_hit"] = job.reused > before
        result.update(reused=job.reused, misses=model.misses)
    return result


async def audit(root, *, partial=False):
    if (
        not report_schedule.stable()
        or not report_schedule.mapped()
        or not report_schedule.overlap_sources()
    ):
        raise ValueError("Use the original stable private search profile")
    results = []
    for index, folder in cases(root).values():
        if partial and not (root / f"case-{index}.json").exists():
            continue
        with TemporaryDirectory() as tmp:
            results.append(dict(index=index, **await replay(folder, Path(tmp))))
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trial", type=Path)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    print(json.dumps(asyncio.run(audit(args.trial.resolve(), partial=args.partial))))
