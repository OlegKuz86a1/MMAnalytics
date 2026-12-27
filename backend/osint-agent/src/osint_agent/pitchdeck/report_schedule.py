"""One private report. Overlap independent work and keep model calls bounded."""

import asyncio
import os
from contextlib import asynccontextmanager
from contextvars import ContextVar
from copy import deepcopy

from .. import analysis_profile
from . import checkpoints

_drafts = ContextVar("report_drafts", default=None)
_materials = ContextVar("report_materials", default=None)
_searches = ContextVar("report_searches", default=None)


@asynccontextmanager
async def search_window():
    pending = {}
    token = _searches.set(pending)
    try:
        yield
    finally:
        _searches.reset(token)
        for task in pending.values():
            task.cancel()
        await asyncio.gather(*pending.values(), return_exceptions=True)


def prefetch(profile):
    from . import chapter_research, discovery

    pending = _searches.get()
    if pending is None or not profile:
        return
    key = checkpoints.digest(profile)
    if key not in pending:
        pending[key] = asyncio.create_task(discovery.limited(
            chapter_research.public_sources, deepcopy(profile), discovery.v.credentials(),
            seconds=50, default={}
        ))


async def chapter_sources(profile):
    from . import chapter_research, discovery

    task = (_searches.get() or {}).get(checkpoints.digest(profile))
    if task:
        result = await task
        if result:
            return result
    return await discovery.limited(
        chapter_research.public_sources, profile, discovery.v.credentials(), seconds=50, default={}
    )


def overlap_sources():
    return compact() and os.getenv("MMA_REPORT_OVERLAP_SOURCES") == "1"


def prepare_deck(folder, docs):
    pending = _searches.get()
    if pending is None or not overlap_sources() or not docs:
        return
    from . import chart_totals, discovery, team_cards

    for key, read in (("team_cards", team_cards.read), ("chart_totals", chart_totals.check)):
        pending[(key, checkpoints.digest([str(folder), docs[0]]))] = asyncio.create_task(
            discovery.limited(asyncio.to_thread, read, folder / "deck.pdf",
                              deepcopy(docs[0]), seconds=28)
        )


def prepare_sources(rec, topic, docs, client):
    """Start independent source reads only after registry resolution and market selection."""
    pending = _searches.get()
    if pending is None or not overlap_sources() or not topic or not docs:
        return
    from . import claim_sources, discovery, supply, technical_sources

    verification = rec.get("verification") or {}
    identity = {k: rec.get(k) for k in ("verification", "_sector", "result")}

    def start(kind, inputs, fn, *args, seconds):
        key = (kind, checkpoints.digest([topic, inputs]))
        if key not in pending:
            pending[key] = asyncio.create_task(discovery.limited(fn, *args, seconds=seconds))

    start("catalog", verification, technical_sources.collect, deepcopy(verification), topic,
          seconds=42)
    start("claims", identity, claim_sources.collect, deepcopy(identity), {"topic": topic},
          lambda _: None, seconds=100)
    if stable() and slots() > 1 and rec.get("result"):
        from . import eis_market

        profile = (rec.get("_sector") or {}).get("profile") or {}
        hints = dict(topic=topic)
        if profile.get("slide"):
            hints["anchor"] = dict(part=profile["slide"])
        start("eis.initial", eis_market.context(rec, hints), eis_market.preselect,
              rec, hints, client, seconds=250)
    if slots() > 1:
        start("orders", docs, supply.prepare_sources, topic, deepcopy(docs), client, seconds=170)


async def source_task(kind, topic, inputs):
    pending = _searches.get()
    if not pending or not overlap_sources():
        return None
    key = (kind, checkpoints.digest([topic, inputs]))
    task = pending.pop(key, None)
    if task is None:
        return None
    try:
        return await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


def depth_key(rec, report):
    from . import depth_search

    return ("depth", checkpoints.digest([
        depth_search.plan(rec, report),
        report.get("deck_rivals"),
        (report.get("chapter_research") or {}).get("peers"),
    ]))


async def depth_pages(rec, report, progress):
    from . import depth_search, discovery

    bundle = await discovery.limited(
        depth_search.gather, rec, report, progress, seconds=140, default={}
    )
    if bundle:
        bundle = await discovery.limited(
            depth_search.expand, bundle, progress, seconds=105, default=bundle
        )
    return bundle


def prepare_depth(rec, report, studies, progress):
    pending = _searches.get()
    if not compact() or pending is None or not rec:
        return
    inputs = deepcopy({
        "sector": report.get("sector"),
        "deck_rivals": report.get("deck_rivals", []),
        "chapter_research": {"peers": studies.get("peers")},
    })
    key = depth_key(rec, inputs)
    if key not in pending:
        pending[key] = asyncio.create_task(depth_pages(rec, inputs, progress))


async def consume_depth(rec, report, progress):
    pending = _searches.get()
    if compact() and pending:
        task = pending.get(depth_key(rec, report))
        if task:
            result = await task
            if result and result.get("pages"):
                return result
    return await depth_pages(rec, report, progress)


def materials_ready():
    gate = _materials.get()
    if gate is not None:
        gate.set()


async def collect(core, early):
    """The core can be resumed from disk, in which case it never signals readiness."""
    event = asyncio.Event()
    token = _materials.set(event)

    async def research():
        result = await core()
        event.set()
        return result

    async def document_only():
        await event.wait()
        return await early()

    try:
        report, extras = await joined(research(), document_only())
        return report, extras
    finally:
        _materials.reset(token)


def enabled():
    return (
        os.getenv("MMA_REPORT_SCHEDULE") in {"shared-v1", "shared-v2", "shared-v3"}
        and not any(os.getenv(k, "").lower() in {"1", "true", "yes", "on"}
                    for k in ("MMA_WORKSPACE_ENABLED", "MMA_DEMO_SPACE"))
        and not analysis_profile.cloud()
    )


def unified():
    return enabled() and os.getenv("MMA_REPORT_SCHEDULE") in {"shared-v2", "shared-v3"}


def compact():
    return enabled() and os.getenv("MMA_REPORT_SCHEDULE") == "shared-v3"


def continuity():
    """Private evaluation only. Never change portal, demo or cloud reports."""
    return compact() and os.getenv("MMA_REPORT_CONTINUITY") == "1"


def stable():
    """Private, source-bound query and evidence scheduling experiment."""
    return continuity() and os.getenv("MMA_REPORT_STABLE") == "1"


def focused():
    """Only the isolated local evidence trial may change the critical path."""
    return stable() and os.getenv("MMA_REPORT_FOCUSED") == "1"


def ledger():
    """Private benchmark only, requiring all upstream validation gates."""
    return focused() and os.getenv("MMA_REPORT_LEDGER") == "1"


def products():
    """Product-specific evidence, verified against separate sets of offers."""
    return ledger() and os.getenv("MMA_REPORT_PRODUCTS") == "1"


def portfolio_category():
    """Isolate broad catalogue routing from the main fact-retention experiment."""
    return ledger() and os.getenv("MMA_REPORT_PORTFOLIO_CATEGORY") == "1"


def mapped():
    return compact() and os.getenv("MMA_SOURCE_MAPPER") == "1"


def slots():
    if not enabled():
        return 1
    return {"2": 2, "3": 3}.get(os.getenv("MMA_REPORT_PARALLELISM"), 1)


@asynccontextmanager
async def background(*coroutines):
    tasks = [asyncio.create_task(coro) for coro in coroutines]
    try:
        yield tasks
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def joined(*coroutines):
    async with background(*coroutines) as tasks:
        return await asyncio.gather(*tasks)


def sharing(client, docs):
    shared = _drafts.get()
    return shared is not None and shared[0] is client and shared[1] is docs


async def document_findings(client, docs, progress):
    from . import underwriting as u

    shared = _drafts.get()
    if not shared or shared[0] is not client or shared[1] is not docs:
        return await u.write(client, docs, progress)
    return deepcopy(await shared[2])


@asynccontextmanager
async def shared_documents(client, docs, rec):
    from . import underwriting as u

    if not (enabled() and isinstance(client, u.LocalTextClient) and docs and rec.get("result")):
        yield
        return

    async def draft():
        return await checkpoints.checkpoint(
            "document.theses",
            [u.corpus(docs), u.VERSION, u.RULES, u.SCHEMA, u.AUDIT,
             os.getenv("MMA_REPORT_SCHEDULE")],
            lambda: u.write(client, docs, lambda _: None),
            usable=bool,
        )

    async with background(draft()) as tasks:
        token = _drafts.set((client, docs, tasks[0]))
        try:
            yield
        finally:
            _drafts.reset(token)
