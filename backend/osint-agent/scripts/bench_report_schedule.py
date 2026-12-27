"""Measure fresh local uploads against first editions. Never import an answer into a test."""

import argparse
import asyncio
import hashlib
import json
import os
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from uuid import UUID

import httpx

from osint_agent.api import pitchdeck as api
from osint_agent.pitchdeck import (
    agent_review,
    documents,
    investment,
    project,
    publication,
    verification,
    workflow,
)
from osint_agent.pitchdeck.llm import LocalTextClient
from osint_agent.pitchdeck.project_form import fingerprint
from osint_agent.pitchdeck.repository import PitchDeckRepository
from osint_agent.research import industry_knowledge, search_routes


def original(root, key):
    with closing(sqlite3.connect((root / "pitchdeck.db").as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        return dict(db.execute("SELECT * FROM analyses WHERE id=?", (key,)).fetchone())


def score(folder, rec, *, evidence=None):
    report = documents.load(folder / "summary-v1.json", {})
    deck = json.loads(rec["result_json"])
    check = verification.read_bound(folder, deck)
    inputs = documents.documents(PitchDeckRepositoryView(folder), dict(rec, result=deck))
    if not project.matches_snapshot(report, inputs, check):
        if not project.matches_snapshot(report, inputs, None):
            raise ValueError("unmatched historical report")
        check = None
    data = agent_review.scope(report, check)
    view = investment.compose(data, deck, inputs, folder)
    memo = view["memo"]
    chapters = memo["chapters"]
    lines = [r for ch in chapters for r in ch["lines"]]
    checks = [r for ch in chapters for r in ch["checks"] if not r.get("missing")]
    sources = [s for row in lines + checks for s in row.get("sources", [])]
    if evidence is not None:
        evidence.update(
            registry_id=(check or {}).get("profile", {}).get("inn"),
            fields={
                f["id"]
                for section in report.get("sections", [])
                for f in section["fields"]
                if f["answers"]
            },
            answered={
                (ch["id"], r["label"])
                for ch in chapters
                for r in ch["checks"]
                if not r.get("missing")
            },
        )
    audit = report["final_audit"]
    peers = ((report.get("depth_review") or {}).get("peers") or {}).get("items", [])
    supply = report["intelligence"].get("supply") or {}
    return dict(
        seconds=round(
            datetime.fromisoformat(report["published_at"]).timestamp()
            - datetime.fromisoformat(rec["created_at"]).timestamp(),
            1,
        ),
        slides=len(deck["slides"]),
        identity=bool((check or {}).get("profile", {}).get("inn")),
        recipient=(report.get("recipient") or {}).get("state", "unknown"),
        direct_peers=sum(x.get("category") == "direct" for x in peers),
        direct_rivals=sum(
            x.get("category") == "direct" for x in report["intelligence"].get("rivals", [])
        ),
        supplies=supply.get("accepted", 0),
        supply_partial=bool(supply.get("partial")),
        fields=workflow.coverage(report)["answered"],
        audited=bool(
            memo.get("automatic") and audit["published"] == fingerprint(publication.indexed(memo))
        ),
        cross=bool(report["chapter_research"].get("cross")),
        chapters=len(chapters),
        lines=len(lines),
        criteria=len(checks),
        facts=len(deck.get("facts", [])),
        reviewed_facts=sum(not x["needs_review"] for x in deck.get("facts", [])),
        successful_research=not (report.get("research_status") or {}).get("issue", True),
        publications=(report.get("research_status") or {}).get("publications", 0),
        slide_errors=sum(bool(s.get("error")) for s in deck["slides"]),
        claims=len((report.get("claim_check") or {}).get("items", [])),
        direct=sum(
            x.get("status") == "direct"
            for x in (report["intelligence"].get("commercial") or {}).get("items", [])
        ),
        suppliers=len((report["intelligence"].get("commercial") or {}).get("items", [])),
        crossed=((view.get("analysis") or {}).get("cross") or {}).get("checked", 0),
        uncited=sum(not r.get("sources") for r in lines + checks),
        urls=len({s["url"] for s in sources if s.get("url")}),
        pages=len({(s["file"], s["part"]) for s in sources if s.get("file") and s.get("part")}),
        approved=len(report["chapter_research"].get("approved", [])),
        by_section={ch["id"]: sum(not r.get("missing") for r in ch["checks"]) for ch in chapters},
        conflicts=sum(
            r.get("status") == "conflict"
            for r in ((view.get("analysis") or {}).get("cross") or {}).get("items", [])
        ),
        rejected=len(audit["rejected"]),
    )


class PitchDeckRepositoryView:
    def __init__(self, path):
        self.path = path

    def folder(self, key):
        return self.path

    def deck_path(self, key):
        return self.path / "deck.pdf"


def compare(first, second):
    old, new = first["answered"], second["answered"]
    return dict(
        same_identity=(
            first["registry_id"] == second["registry_id"] if first["registry_id"] else None
        ),
        retained=len(old & new),
        gained=len(new - old),
        lost=len(old - new),
        lost_fields=len(first.get("fields", set()) - second.get("fields", set())),
        gained_fields=len(second.get("fields", set()) - first.get("fields", set())),
        loss_by_section=dict(Counter(topic for topic, _ in old - new)),
    )


def intervals_seconds(spans):
    """Overlapping requests only count once towards total wall time."""
    seconds = 0.0
    last = 0.0
    for start, end in sorted(spans):
        seconds += max(0, end - max(last, start))
        last = max(last, end)
    return round(seconds, 1)


def journal_stats(folder):
    """Count checkpoint attempts separately from model requests. Never read payloads."""
    path = folder / "research.sqlite3"
    if not path.is_file():
        return {}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            """SELECT name,inputs,steps.state,steps.started,steps.ended
               FROM steps JOIN active USING(run) WHERE steps.ended IS NOT NULL
               AND coalesce(reason,'') <> 'reused' ORDER BY steps.started"""
        ).fetchall()
    seen = set()
    repeats = Counter()
    windows = []
    for name, inputs, state, start, end in rows:
        if (name, inputs) in seen:
            repeats[name] += 1
        if state == "done":
            seen.add((name, inputs))
        windows.append((start, end))
    return dict(
        finished=len(rows),
        repeated_after_success=dict(repeats),
        recorded_seconds=intervals_seconds(windows),
        longest=sorted(
            ((name, round(end - start, 1)) for name, _, _, start, end in rows),
            key=lambda row: row[1],
            reverse=True,
        )[:10],
    )


def gates(pair):
    old, new = pair["before"], pair["after"]
    change = pair["coverage"]
    return dict(
        target_met=max(new["seconds"], pair["elapsed"]) <= 1080,
        identified=new["identity"] and change["same_identity"] is not False,
        complete=new["chapters"] == 9 and new["audited"] and new["cross"],
        sources=new["uncited"] == 0 and new["successful_research"],
        comparable=not change["lost"]
        and not change.get("lost_fields")
        and new["slide_errors"] <= old["slide_errors"]
        and not (new["supply_partial"] and not old["supply_partial"])
        and not (old["recipient"] == "named" and new["recipient"] != "named")
        and all(
            new[k] >= old[k]
            for k in (
                "reviewed_facts",
                "fields",
                "direct",
                "suppliers",
                "direct_peers",
                "direct_rivals",
                "supplies",
            )
        ),
    )


async def bench(root, out, ids, socket, *, public_archive=False):
    from contextlib import asynccontextmanager

    from osint_agent.pitchdeck import identity_roles, orchestrator, report_schedule, verification
    from osint_agent.research import public_index

    identity_roles.revision()  # Fail before consuming model time if prompt files are missing.
    keys = verification.credentials()
    if not (
        os.environ.get("MMA_DECK_AUTO") == "1"
        and keys.get("CHECKO_API_KEY")
        and search_routes.web(keys)
    ):
        raise ValueError("Full local research requires registry and search configuration")
    if out == root or out.is_relative_to(root) or not ids:
        raise ValueError("Separate private directory required")
    os.umask(0o077)
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    if api.workspace_inference() or api._repository is not None:
        raise ValueError("Run as a standalone process on the local stand only")
    industry_knowledge.save_public = lambda *a, **k: 0
    repo = api._repository = PitchDeckRepository(out)
    usage = Counter()
    spans = []
    bodies = Counter()
    costs = Counter()

    import sys
    from contextvars import ContextVar

    phases = {}
    tag = ContextVar("meter_tag", default="other")

    class ProfiledClient(LocalTextClient):
        async def chat_json(self, *args, **kwargs):
            frame = sys._getframe(1)
            key = "other"
            while frame:
                mod = frame.f_globals.get("__name__", "")
                if ".pitchdeck." in mod:
                    key = mod.rsplit(".", 1)[-1]
                    if (key, frame.f_code.co_name) not in {
                        ("investment_sections", "query"),
                        ("underwriting", "safe"),
                        ("discovery", "limited"),
                        ("checkpoints", "step"),
                        ("checkpoints", "checkpoint"),
                    }:
                        key += "." + frame.f_code.co_name
                        break
                frame = frame.f_back
            del frame
            token = tag.set(key)
            try:
                return await super().chat_json(*args, **kwargs)
            finally:
                tag.reset(token)

    class Meter(httpx.AsyncHTTPTransport):
        async def handle_async_request(self, request):
            if request.url.host != "127.0.0.1" or request.url.path not in {
                "/v1/models",
                "/v1/chat/completions",
            }:
                raise ValueError("Unexpected endpoint")
            if request.method == "POST":
                bodies[hashlib.sha256(request.content).digest()] += 1
            start = time.monotonic()
            try:
                response = await super().handle_async_request(request)
                if request.method == "POST":
                    usage[str(response.status_code)] += 1
                    stage = phases.setdefault(tag.get(), Counter())
                    stage["calls"] += 1
                    if response.is_success and not response.headers.get("content-encoding"):
                        # HTTPX will reuse the buffered response. Only count performance data.
                        await response.aread()
                        try:
                            metrics = response.json().get("timings") or {}
                        except (ValueError, AttributeError):
                            metrics = {}
                        for label in ("prompt_n", "prompt_ms", "predicted_n", "predicted_ms"):
                            if type(metrics.get(label)) in (int, float):
                                costs[label] += metrics[label]
                                stage[label] += metrics[label]
                return response
            finally:
                if request.method == "POST":
                    spans.append((start, time.monotonic()))

    def client():
        return ProfiledClient(
            "http://127.0.0.1:8090/v1",
            "qwen4",
            transport=Meter(uds=str(socket) if socket else None, trust_env=False),
        )

    api.build_client = client
    index = None
    if public_archive:
        if search_routes.mode() != "auto":
            raise ValueError("A single-provider comparison cannot use the shared archive")
        index = public_index.Index([root / key / "research.sqlite3" for key in ids])
        if not index.count:
            raise ValueError("No public source material")
        print("Public snapshots", index.count, flush=True)
        session = orchestrator.session

        @asynccontextmanager
        async def isolated(*args, **kwargs):
            # The registry and identity stages have already finished by this point.
            with public_index.scope(index):
                async with session(*args, **kwargs) as result:
                    yield result

        orchestrator.session = isolated
    failed = []
    for i, key in enumerate(ids, 1):
        row = original(root, key)
        source = root / key
        if (source / "extra.json").exists() or (source / "analysis-profile.json").exists():
            raise ValueError("Expected standalone local PDF")
        left, right = {}, {}
        before = score(source, row, evidence=left)
        print(i, "before", json.dumps(before), flush=True)
        usage.clear()
        spans.clear()
        bodies.clear()
        costs.clear()
        phases.clear()
        if index:
            index.stats.clear()
        started = time.monotonic()
        aid = repo.create(row["filename"], ".pdf", (source / "deck.pdf").read_bytes())
        dest = repo.folder(aid)
        workflow.request_report(dest)
        await api.run_analysis(aid, repo, client())
        while api._tasks:
            await asyncio.gather(*list(api._tasks))
        elapsed = round(time.monotonic() - started, 1)
        if (repo.get(aid) or {}).get("verification_state") not in {"complete", "partial", "review"}:
            failed.append(i)
            print(i, "verification incomplete", elapsed, flush=True)
            continue
        if not (dest / "summary-v1.json").is_file():
            failed.append(i)
            print(i, "failed", elapsed, dict(usage), flush=True)
            continue
        try:
            after = score(dest, original(out, aid), evidence=right)
        except Exception as exc:
            failed.append(i)
            print(i, "scoring failed", type(exc).__name__, elapsed, flush=True)
            continue
        pair = dict(before=before, after=after, elapsed=elapsed, requests=dict(usage))
        pair["coverage"] = compare(left, right)
        pair["gates"] = gates(pair)
        pair["model_wait_seconds"] = intervals_seconds(spans)
        pair["identical_requests"] = sum(bodies.values()) - len(bodies)
        pair["journal"] = journal_stats(dest)
        pair["tokens"] = dict(costs)
        pair["model_groups"] = {k: dict(v) for k, v in phases.items()}
        report = documents.load(dest / "summary-v1.json", {})
        src = report.get("source_map") or {}
        collection = (report.get("intelligence") or {}).get("collection") or {}
        pair["mapper"] = dict(
            mode=src.get("mode"),
            priorities=[x["route"] for x in src.get("targets", [])],
            results=[
                {k: row[k] for k in ("route", "hits", "retained", "additional", "status")}
                for row in collection.get("routes", [])
            ],
        )
        if index:
            pair["public_archive"] = dict(index.stats, documents=index.count)
        pair["search_provider"] = "archive" if index else search_routes.mode()
        pair["overlap_sources"] = report_schedule.overlap_sources()
        pair["schedule"] = os.getenv("MMA_REPORT_SCHEDULE", "default")
        pair["continuity"] = report_schedule.continuity()
        pair["stable"] = report_schedule.stable()
        pair["focused"] = report_schedule.focused()
        pair["ledger"] = report_schedule.ledger()
        ledger = (report.get("final_audit") or {}).get("ledger", {}).get("facts", {})
        review = (report.get("chapter_research") or {}).get("verification") or {}
        pair["eligible_verified"] = len(ledger)
        pair["retained_verified"] = len(ledger.keys() & review.get("carried", {}).keys())
        documents.store(out / f"case-{i}.json", pair)
        print(i, "after", json.dumps(after), elapsed, dict(usage), flush=True)

    if index:
        orchestrator.session = session
        index.close()
    if failed:
        raise RuntimeError(f"Incomplete tests at positions {failed}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("ids", nargs="+", type=UUID)
    parser.add_argument("--socket", type=Path)
    parser.add_argument("--public-archive", action="store_true")
    args = parser.parse_args()
    asyncio.run(
        bench(
            args.root.resolve(),
            args.out.resolve(),
            list(map(str, args.ids)),
            args.socket,
            public_archive=args.public_archive,
        )
    )
