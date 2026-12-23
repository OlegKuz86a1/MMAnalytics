"""Re-verify nine chapter drafts from isolated, frozen evidence. Never publish to the live app."""

import argparse
import asyncio
import json
import os
import shutil
import sqlite3
import time
import traceback
from contextlib import asynccontextmanager, closing
from pathlib import Path

from osint_agent.pitchdeck import agent_review as agents
from osint_agent.pitchdeck import chapter_research as chapters
from osint_agent.pitchdeck import (
    checkpoints,
    documents,
    investment,
    orchestrator,
    project,
    proof_tools,
    verification,
)
from osint_agent.pitchdeck.llm import LocalTextClient
from osint_agent.pitchdeck.project_form import fingerprint
from osint_agent.pitchdeck.repository import PitchDeckRepository


class Meter(LocalTextClient):
    def __init__(self):
        super().__init__("http://127.0.0.1:8090/v1", "qwen4")
        self.elapsed = 0.0
        self.requests = 0

    async def chat_json(self, *args, **kwargs):
        self.requests += 1
        start = time.monotonic()
        try:
            return await super().chat_json(*args, **kwargs)
        finally:
            self.elapsed += time.monotonic() - start


def metrics(memo):
    chapters = memo["chapters"]
    lines = [r for c in chapters for r in c["lines"]]
    checks = [r for c in chapters for r in c["checks"] if not r.get("missing")]
    sources = [s for r in lines + checks for s in r.get("sources", [])]
    return dict(
        chapters=len(chapters),
        lines=len(lines),
        checks=len(checks),
        cited=sum(bool(r.get("sources")) for r in lines + checks),
        urls=len({s["url"] for s in sources if s.get("url")}),
        slides=len({(s["file"], s["part"]) for s in sources if s.get("file") and s.get("part")}),
        digest=fingerprint(memo),
    )


@asynccontextmanager
async def session(folder, rec, docs, client, status, reuse_from, inputs):
    if not reuse_from:
        async with orchestrator.session(folder, rec, docs, client, status) as handle:
            yield handle
        return
    # A repeat is a new edition, never an interruption of the previous run.
    source = reuse_from / "projects" / rec["id"] / checkpoints.DB
    previous = documents.load(reuse_from / (rec["id"] + ".json"), {})
    if not source.is_file() or previous.get("result", {}).get("inputs") != inputs:
        raise ValueError("Incompatible previous benchmark")
    target = folder / checkpoints.DB
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
    old = checkpoints.status(folder)
    if not old or old["state"] != "done":
        raise ValueError("Previous benchmark incomplete")
    job = checkpoints.Journal(
        folder, old["version"] + 1, orchestrator.revision(rec, docs), client.model
    )
    with job.activate():
        yield job, status


async def measure(repo, rec, out, reuse_from):
    key = rec["id"]
    folder = repo.folder(key)
    report = documents.load(folder / "summary.json", {})
    check = rec["verification"] = verification.read_bound(folder, rec["result"])
    docs = documents.documents(repo, rec)
    data = agents.scope(report, check)
    prior = chapters.current(data)
    rows = proof_tools.collect(docs, check, report)
    if not (
        project.matches_snapshot(report, docs, check)
        and prior
        and prior["digest"] == fingerprint(rows)
        and set(prior["chapters"]) == set(chapters.TOPICS)
    ):
        raise ValueError("Invalid snapshot")
    # Keep identical first-pass inputs in both arms. Never promote this draft as a final audit.
    frozen = {k: prior[k] for k in ("chapters", "search", "digest", "peers") if k in prior}
    inputs = fingerprint([report["revision"], frozen, rows])
    for k in ("final_audit", "depth_review", "agent_review", "chapter_research"):
        report.pop(k, None)
    all_rows = rows + chapters.extra_rows(frozen["search"], rows)
    client = Meter()

    def status(msg):
        print(key[:8], round(time.monotonic() - start), client.requests, msg, flush=True)

    try:
        start = time.monotonic()
        async with session(folder, rec, docs, client, status, reuse_from, inputs) as (
            job,
            progress,
        ):
            start = time.monotonic()
            packet = await agents.run(client, docs, check, report, folder / "deck.pdf", progress)
            if not packet or packet["rows"] != rows:
                raise ValueError("Changed evidence")
            data = agents.scope(report, check)
            study = dict(frozen, binding=chapters.binding(data), policy=prior["policy"])
            await chapters.finish(client, data, all_rows, study, progress)
            if not study.get("cross"):
                raise ValueError("Missing consistency check")
            chapters.seal(data, study, rows)
            data["chapter_research"] = study
            memo = investment.compose(data, rec["result"], docs, folder)["memo"]
            result = dict(
                seconds=round(time.monotonic() - start, 2),
                requests=client.requests,
                model_seconds=round(client.elapsed, 2),
                inputs=inputs,
                reused=getattr(job, "reused", 0),
                approved=len(study["approved"]),
                **metrics(memo),
            )
            if not memo.get("automatic") or result["chapters"] != 9:
                raise ValueError("Incomplete report")
            job.update("Benchmark", "done")
            documents.store(
                out / (key + ".json"),
                dict(result=result, memo=memo, study=study, review=report["agent_review"]),
            )
            print("RESULT", key[:8], json.dumps(result), flush=True)
    finally:
        await client.aclose()


async def bench(args):
    os.umask(0o077)
    original = args.snapshot.resolve(strict=True)
    out = args.output.resolve()
    if original in out.parents or not (original / "pitchdeck.db").is_file():
        raise ValueError("Use a separate output directory and a private snapshot")
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    projects = out / "projects"
    projects.mkdir()
    shutil.copyfile(original / "pitchdeck.db", projects / "pitchdeck.db")
    repo = PitchDeckRepository(projects)
    failed = []
    selected = set()
    for rec in repo.list(with_result=True):
        key = rec["id"]
        if args.prefix and key[:8] not in args.prefix:
            continue
        selected.add(key[:8])
        shutil.copytree(
            original / key,
            projects / key,
            ignore=shutil.ignore_patterns(
                "research.sqlite3*", "company-knowledge.sqlite3*", "report-pending.json"
            ),
        )
        try:
            await measure(repo, rec, out, args.reuse_from)
        except Exception as exc:
            failed.append(key[:8])
            print(
                "FAILED",
                key[:8],
                type(exc).__name__,
                [(x.name, x.lineno) for x in traceback.extract_tb(exc.__traceback__)[-5:]],
                flush=True,
            )
    if not selected or (args.prefix and set(args.prefix) != selected):
        raise ValueError("Missing benchmark project")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--prefix", nargs="+")
    parser.add_argument("--reuse-from", type=Path)
    asyncio.run(bench(parser.parse_args()))
