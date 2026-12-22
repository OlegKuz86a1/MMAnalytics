"""Replay only the changed second check. Keep the first attempt and untouched topics frozen."""

import argparse
import asyncio
import copy
import os
import time
from pathlib import Path

from cross_review_batch import api, ar, cr, d, validate


async def replay(model, original, data):
    trial = copy.deepcopy(original)
    audit = trial["audit"]
    start = time.monotonic()
    scope = ar.Researcher([data["document"]], None, data["report"])
    audit["original_policy"] = audit.get("policy")
    audit["policy"] = cr.VERSION
    pairs = {}
    if len(audit["attempts"]) == 2:
        first, retry = audit["attempts"]
        again = {
            k: v
            for k, v in audit["tasks"].items()
            if first["audit"][k]["result"] not in ("supported", "conflict")
        }
        pairs = cr.narrow_tasks(scope.tools, again)
        if pairs:
            first["selected"] = dict(audit["tasks"])
            accepted, packet = await asyncio.wait_for(
                cr.write_and_verify(model, scope.tools, pairs, paired=True), 120
            )
            audit["tasks"].update(pairs)
            for k in pairs:
                trial["lines"].pop(k, None)
                retry["drafts"].pop(k, None)
                audit["outcomes"][k] = packet["audit"][k]["result"]
                if k in accepted:
                    audit["outcomes"][k] = accepted[k]["basis"]
            for field in ("drafts", "audit"):
                retry[field].update(packet[field])
            trial["lines"].update(accepted)
    trial["control_trace"] = trial.pop("trace")
    trial["trace"] = scope.tools.calls
    trial["paired"] = list(pairs)
    trial["elapsed"] = round(time.monotonic() - start, 1)
    cr.screen(trial["lines"], audit, scope.tools)
    start = time.monotonic()
    await cr.check_scope(model, scope.tools, trial["lines"], audit)
    trial["scope_seconds"] = round(time.monotonic() - start, 1)
    validate(data, trial)
    return trial


async def main(folder):
    os.umask(0o077)
    if not (folder / "decks").is_dir():
        raise ValueError("Missing linked input directory")
    model = api.build_client()
    if not isinstance(model, ar.u.LocalTextClient) or model.model != "qwen4":
        await model.aclose()
        raise ValueError("This benchmark requires local qwen4")
    try:
        for i, _ in enumerate(sorted((folder / "decks").glob("*.pdf")), 1):
            target = folder / f"audit-{i}.json"
            if target.is_file():
                continue
            data = d.load(folder / f"input-{i}.json", None)
            old = d.load(folder.parent / target.name, None)
            if not old or old["sha"] != data["document"]["sha"]:
                raise ValueError("No matching baseline for project " + str(i))
            trial = await replay(model, old, data)
            d.store(target, trial)
            print(
                i,
                trial["paired"],
                trial["elapsed"],
                trial["audit"]["outcomes"],
                flush=True,
            )
    finally:
        await model.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    if not __debug__:
        raise RuntimeError("Run without -O so validation is enabled")
    asyncio.run(main(parser.parse_args().folder))
