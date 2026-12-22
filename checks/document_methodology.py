"""Offline comparison of two saved reports against the original private project.

Run with PYTHONPATH=osint-agent/src. Only aggregate counts go to stdout.
"""

import argparse
import json
from pathlib import Path
from uuid import UUID

from osint_agent.pitchdeck import documents, project
from osint_agent.pitchdeck.reader import normalize_quote, uncertain_order, verified_text
from osint_agent.pitchdeck.repository import PitchDeckRepository


def metric(report):
    fields = [f for sec in report["sections"] for f in sec["fields"]]
    return {
        "questions": len(fields),
        "answered": sum(bool(f["answers"]) for f in fields),
        "document_fields": sum(
            any(not a.get("public") for a in f["answers"]) for f in fields
        ),
        "document_answers": sum(
            not a.get("public") for f in fields for a in f["answers"]
        ),
        "external_answers": sum(
            bool(a.get("public")) for f in fields for a in f["answers"]
        ),
        "verbatim": sum(bool(a.get("literal")) for f in fields for a in f["answers"]),
        "manual": sum(bool(f.get("review")) for f in fields),
    }


def verify(report, docs, verification):
    def require(ok, label):
        if not ok:
            raise ValueError(f"Evidence check failed for {label}")

    raw = {
        (d["name"], p["number"]): normalize_quote(p["text"])
        for d in docs
        for p in d["pages"]
    }
    external = list(project.public_rows(verification))
    fields = [f for sec in report["sections"] for f in sec["fields"]]
    require([f["id"] for f in fields] == list(project.QUESTIONS), "form")
    require(report["revision"] == project.revision(docs, verification), "revision")
    for f in fields:
        key = f["id"]
        for item in f["answers"]:
            if item.get("public"):
                require((key, item) in external, key)
                continue
            original = raw[item["file"], item["part"]]
            quote = normalize_quote(item["quote"])
            require(quote and quote in original, key)
            require(verified_text(item["text"], item["quote"]), key)
            require(not uncertain_order(item["text"], item["quote"]), key)
            if item.get("literal"):
                require(normalize_quote(item["text"]) in quote, key)
        for ref in f.get("review", []):
            require("text" not in ref, key)
            require(normalize_quote(ref["quote"]) in raw[ref["file"], ref["part"]], key)
    for row in report.get("brief", []):
        require(
            normalize_quote(row["evidence"]) in raw[docs[0]["name"], row["slide"]],
            "brief",
        )
        require(verified_text(row["text"], row["evidence"]), "brief numbers")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("data", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    rec = json.loads(args.snapshot.read_text())
    UUID(rec["id"])
    if not (args.data / "pitchdeck.db").is_file():
        raise FileNotFoundError(args.data)
    repo = PitchDeckRepository(args.data)
    docs = documents.documents(repo, rec)
    old = json.loads(args.before.read_text())
    new = json.loads(args.after.read_text())
    verify(new, docs, rec.get("verification"))
    print(json.dumps({"before": metric(old), "after": metric(new)}))
