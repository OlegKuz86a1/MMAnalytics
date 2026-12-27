"""Audit actual visible answers and simulate omissions in memory. No model or DB writes."""

import argparse
import json
from collections import Counter
from pathlib import Path

from osint_agent.pitchdeck import fact_ledger as ledger
from scripts.compare_report_trials import cases
from scripts.replay_report_continuity import proof_tools, rows, snapshot


def inspect(folder):
    data, docs, check, compose = snapshot(folder)
    memo = compose(data)
    proof = proof_tools.collect(docs, check, data)
    audit = data["final_audit"]
    record = audit.get("ledger")
    if record is None:
        # Legacy editions did not ship with the comparison index. Reconstruct only
        # for diagnostics. Never backfill the index into the product or its DB.
        with ledger.history(folder, {}):
            record = ledger.publish(data, memo, proof, audit["published"])
    prior = dict(final_audit=dict(audit, ledger=record))
    with ledger.history(folder, prior):
        carry = ledger.recover(data, proof, {})
        if (ledger.recover(data, [], {}) or ledger.recover(data, proof, carry)
                or ledger.recover(dict(data, revision="changed"), proof, {})):
            raise ValueError("Invalid history binding")
    shown = {k: v for k, v in rows(memo).items() if not v.get("missing")}
    facts = record.get("facts", {})
    if not facts.keys() <= shown.keys():
        raise ValueError("Hidden answer in published facts")
    market = next(c for c in memo["chapters"] if c["id"] == "market")
    commercial = Counter(r.get("category", "missing") for r in market.get("alternatives", []))
    leads = [r for r in market["lines"] if r.get("lead_only")]
    checks = data["chapter_research"]["verification"]
    return dict(
        saved="ledger" in audit, eligible=len(facts), recovered=len(carry),
        same_after_review=len(facts.keys() & checks.get("carried", {}).keys()),
        leads=len(leads), linked=sum(bool(r.get("sources")) for r in leads),
        commercial=commercial,
    ), shown, facts


def delta(before, after):
    """Report changed wording separately. No document text, URLs or IDs in output."""
    first, _, old = before
    second, shown, new = after
    states = Counter()
    for code, saved in old.items():
        fresh = new.get(code)
        if code not in shown:
            states["missing"] += 1
        elif not fresh:
            states["other_answer"] += 1
        elif set(fresh["bindings"]) != set(saved["bindings"]):
            states["changed_evidence"] += 1
        elif any(fresh["item"][k] != saved["item"][k] for k in ("text", "status", "sources")):
            states["changed_answer"] += 1
        else:
            states["identical"] += 1
    return dict(before=first, after=second, verified=states,
                new_verified=len(new.keys() - old.keys()))


def compare(left, right):
    old, new = cases(left), cases(right)
    if not old or old.keys() != new.keys():
        raise ValueError("Different PDF sets")
    for digest, (i, folder) in new.items():
        yield dict(index=i, **delta(inspect(old[digest][1]), inspect(folder)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    for result in compare(args.before, args.after):
        print(json.dumps(result, ensure_ascii=False))
