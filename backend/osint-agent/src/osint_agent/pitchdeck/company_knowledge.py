"""Versioned private evidence and conclusions. Never publish to the industry corpus."""

import json
import re
import sqlite3
from contextlib import closing

from ..connectors.egrul import validate_inn
from . import agent_review, investment, project, proof_tools
from .documents import load
from .project_form import fingerprint

FILE = "company-knowledge.sqlite3"


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def published_rows(rows, memo):
    """Keep stable reference ids. Only reviewed offer excerpts carry the final category."""
    market = next((ch for ch in memo.get("chapters", []) if ch.get("id") == "market"), {})
    if "alternatives" not in market:
        return rows
    from .peer_review import knowledge_rows

    # Compare complete rows, including status and exact excerpt. A shared URL is insufficient.
    verified = {row["digest"] for row in knowledge_rows({"items": market["alternatives"]}, 0)}
    result = []
    for row in rows:
        if row["kind"] == "competitor":
            fields = {k: row[k] for k in ("kind", "status", "text", "sources")}
            if fingerprint(fields) not in verified:
                fields.update(kind="web", status="excerpt")
                row = dict(fields, id=row["id"], digest=fingerprint(fields))
        result.append(row)
    return result


def prepare(folder, record, docs, report, packet=None):
    """Freeze the rendered decision. Model drafts are private audit records only."""
    bound = record.get("verification") or {}
    if not project.matches_snapshot(report, docs, record.get("verification")):
        raise ValueError("stale project snapshot")
    data = agent_review.scope(report, bound)
    review = agent_review.current(data)
    if packet and not review:
        raise ValueError("unbound review")
    rows = packet["rows"] if packet else proof_tools.collect(docs, bound, report)
    if review and (
        fingerprint(rows) != review["digest"] or rows != proof_tools.collect(docs, bound, report)
    ):
        raise ValueError("evidence changed")
    reading = (
        investment.compose(
            data,
            record["result"],
            docs,
            folder,
            archived=report.get("methodology") == project.methodology().before_editor,
        )
        or {}
    )
    if report.get("slide_reading"):
        from . import visual_evidence

        extra = visual_evidence.load(folder, report, docs)
        if extra:
            visual_evidence.add_to_report({"investment": reading}, extra)
    memo = reading.get("memo") or {}
    if review and not memo.get("automatic"):
        raise ValueError("missing reviewed memo")
    inn = str((bound.get("profile") or {}).get("inn", ""))
    company = bound.get("company", "")
    if not company or not re.fullmatch(r"[0-9]{10}", inn) or not validate_inn(inn):
        inn = ""
    head = dict(
        version=report["version"],
        date=report.get("date"),
        company=company,
        project=reading.get("title", ""),
        inn=inn,
        revision=report["revision"],
        files=[doc["sha"] for doc in docs],
        decision=memo.get("decision", ""),
        lead=(memo.get("lead") or {}).get("text", ""),
        business=memo.get("business"),
        count=len(rows),
        checked=len(review.get("lines", {})),
    )
    # Retain derived claims, ratings and decision separately from the evidence index.
    audit = {k: v for k, v in (packet or {}).items() if k != "rows"}
    # Retain registry history even if a future verification replaces verification.json.
    # A provider's original HTTP response, credentials and headers are never copied.
    registry = {
        k: bound[k]
        for k in (
            "company",
            "ogrn",
            "registry",
            "registry_record",
            "checked",
            "years",
            "related_entities",
            "binding_url",
            "binding",
            "product_owner",
            "maker",
            "slides",
            "rows",
            "market",
            "competitor",
            "library",
            "product",
            "alerts",
        )
        if k in bound
    }
    audit.update(
        review=review,
        model=(report.get("underwriting") or {}).get("model"),
        registry=registry,
        summary_file=f"summary-v{head['version']}.json",
    )
    if report.get("sector"):
        audit["sector"] = report["sector"]
    if report.get("final_audit"):
        audit["final_audit"] = report["final_audit"]
    if report.get("research_status"):
        audit["research_status"] = report["research_status"]
    if report.get("market_lens"):
        audit["market_lens"] = report["market_lens"]
    if review:
        by_id = {x["id"]: x for x in rows}
        for key, line in review["lines"].items():
            if key not in {*agent_review.TYPES, *agent_review.cross_review.TOPICS} or any(
                i not in by_id for i in line["refs"]
            ):
                raise ValueError("unlinked finding")
            approved = agent_review.checked(proof_tools.Tools(rows), key, line, line["refs"])
            if approved != line:
                raise ValueError("citation mismatch")
    if report.get("chapter_research"):
        from . import chapter_research

        studies = chapter_research.current(data)
        if not studies or studies["digest"] != fingerprint(rows):
            raise ValueError("unbound chapter research")
        extra = chapter_research.extra_rows(studies["search"], rows)
        audit["chapter_research"] = studies
        rows = [*rows, *extra]
        if studies.get("verification"):
            from .peer_review import knowledge_rows

            market = next(ch for ch in memo["chapters"] if ch["id"] == "market")
            rows.extend(knowledge_rows({"items": market.get("alternatives", [])}, len(rows)))
            rows = published_rows(rows, memo)
            # Brand pages may describe an offering without proving substitutability.
            seen = {(s.get("url"), s.get("quote")) for r in rows for s in r["sources"]}
            for note in market.get("lines", []):
                if not note.get("deck_candidate"):
                    continue
                for ref in note.get("sources", []):
                    pair = (ref.get("url"), ref.get("quote"))
                    if all(pair) and pair not in seen:
                        seen.add(pair)
                        row = dict(kind="web", status="excerpt", text=pair[1], sources=[ref])
                        rows.append(dict(row, id=len(rows) + 1, digest=fingerprint(row)))
        head["count"] = len(rows)
        head["chapter_findings"] = len(studies["approved"])
    if extra_review := report.get("depth_review"):
        from . import publication
        audit_record = report.get("final_audit") or {}
        content = {k: v for k, v in extra_review.items() if k != "seal"}
        if extra_review.get("seal") != fingerprint(content):
            raise ValueError("unbound depth review")
        if not memo.get("automatic") or (
            fingerprint(publication.indexed(memo)) != audit_record.get("published")
        ):
            raise ValueError("unreviewed edition")
        audit["depth_review"] = {k: extra_review[k] for k in ("method", "stats", "seal", "base")}
        seen = {(s.get("url"), s.get("quote")) for r in rows for s in r["sources"]}
        rows = list(rows)
        for _, item in publication.rows(memo):
            for src in item.get("sources") or []:
                key = (src.get("url"), src.get("quote"))
                if not all(key) or key in seen:
                    continue
                seen.add(key)
                row = dict(kind="web", status="excerpt", text=key[1], sources=[src])
                rows.append(dict(row, id=len(rows) + 1, digest=fingerprint(row)))
        head["count"] = len(rows)
    if report.get("team_cards"):
        audit["team_cards"] = report["team_cards"]
        rows = list(rows)
        for card in report["team_cards"]:
            row = dict(
                kind="deck",
                status="declared",
                text=card["source"]["quote"],
                sources=[card["source"]],
            )
            rows.append(dict(row, id=len(rows) + 1, digest=fingerprint(row)))
        head["count"] = len(rows)
    if report.get("chart_totals"):
        from .chart_totals import describe

        audit["chart_totals"] = report["chart_totals"]
        rows = list(rows)
        for total in report["chart_totals"]:
            verified = describe(total)
            row = dict(
                kind="deck", status="declared", text=verified["text"], sources=verified["sources"]
            )
            rows.append(dict(row, id=len(rows) + 1, digest=fingerprint(row)))
        head["count"] = len(rows)
    return dict(head=head, memo=memo, evidence=rows, audit=audit)


def save_update(folder, record, docs, report):
    """Archive manual corrections and refreshed comparisons without copying the old audit."""
    report.pop("depth_review", None)
    report.pop("final_audit", None)
    report.pop("agent_review", None)
    report.pop("chapter_research", None)
    entry = None
    if (folder / FILE).exists() and project.matches_snapshot(
        report, docs, record.get("verification")
    ):
        entry = prepare(folder, record, docs, report)
    project.save_report(folder, report, knowledge=entry)


def store_version(folder, entry):
    path = folder / FILE
    path.touch(mode=0o600, exist_ok=True)
    head = entry["head"]
    version = head["version"]
    checksum = fingerprint(entry)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS editions (
            version INTEGER PRIMARY KEY, digest TEXT NOT NULL, head TEXT NOT NULL,
            conclusion TEXT NOT NULL, audit TEXT NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS evidence (
            version INTEGER NOT NULL, id INTEGER NOT NULL, kind TEXT NOT NULL, status TEXT NOT NULL,
            digest TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(version,id))""")
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT digest FROM editions WHERE version=?", (version,)).fetchone()
        if old:
            if old[0] == checksum:
                return
            if load(folder / "summary.json", {}).get("version", 0) >= version:
                raise ValueError("immutable knowledge version")
            # Interrupted before publication. This version was never visible.
            db.execute("DELETE FROM editions WHERE version=?", (version,))
            db.execute("DELETE FROM evidence WHERE version=?", (version,))
        db.execute(
            "INSERT INTO editions VALUES (?,?,?,?,?)",
            (version, checksum, dump(head), dump(entry["memo"]), dump(entry["audit"])),
        )
        db.executemany(
            "INSERT INTO evidence VALUES (?,?,?,?,?,?)",
            [
                (version, r["id"], r["kind"], r["status"], r["digest"], dump(r))
                for r in entry["evidence"]
            ],
        )


def read(folder, docs, version=None):
    """Only editions published for this project and still attached files."""
    path = folder / FILE
    if not path.is_file():
        return None if version else []
    latest = load(folder / "summary.json", {}).get("version", 0)
    active = {d["sha"] for d in docs}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        versions = []
        for (encoded,) in db.execute(
            "SELECT head FROM editions WHERE version<=? ORDER BY version DESC", (latest,)
        ):
            head = json.loads(encoded)
            if set(head["files"]) <= active:
                versions.append({k: v for k, v in head.items() if k not in ("files", "revision")})
        if version is None:
            return versions
        if not any(h["version"] == version for h in versions):
            return None
        row = db.execute("SELECT conclusion FROM editions WHERE version=?", (version,)).fetchone()
        memo = json.loads(row[0])
        entries = [
            json.loads(r[0])
            for r in db.execute(
                "SELECT payload FROM evidence WHERE version=? ORDER BY id", (version,)
            )
        ]
        findings = [
            dict(
                title=c["title"],
                text=c.get("verdict", ""),
                lines=[
                    dict(
                        text=x["text"],
                        title=x.get("title", ""),
                        basis=x.get("basis", ""),
                        sources=x.get("sources", []),
                        refs=x.get("refs", []),
                    )
                    for x in c["lines"]
                ],
            )
            for c in memo.get("chapters", [])
        ]
        # Published editions are immutable. Apply the same rule to the first reviewed editions.
        return dict(version=version, findings=findings, evidence=published_rows(entries, memo))
