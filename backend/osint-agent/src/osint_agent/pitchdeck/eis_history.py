"""Resumable public EIS archive sweep. Each committed batch is independently restartable."""

import asyncio
import json
import os
import shutil
from contextlib import closing
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

from . import eis_client as e
from . import eis_index as idx

REGIONS = tuple(f"{r:02}" for r in range(1, 96) if r not in {80, 81, 82, 84, 85, 88})
START = date(2024, 1, 1)


def calendar(end):
    # Cover all months early, interleaving years. Include weekends and leap days.
    for offset in range(31):
        for month in range(12, 0, -1):
            for year in range(end.year, START.year - 1, -1):
                day = date(year, month, 1) + timedelta(days=(offset + 13) % 31)
                if day.month == month and day <= end:
                    yield day


def remaining(db, end):
    done = set(db.execute("SELECT region,law,day FROM batches"))
    # Reserve part of each run for current publications, even during backfill.
    for region in REGIONS:
        for law in idx.TYPES:
            if (region, law, end.isoformat()) not in done:
                yield region, law, end

    def pending(law):
        for day in calendar(end):
            if day == end:
                continue
            for region in REGIONS:
                if (region, law, day.isoformat()) not in done:
                    yield region, law, day

    # Give three of every four historical requests to 223-FZ. Keep both feeds current.
    streams = {law: pending(law) for law in idx.TYPES}
    while streams:
        for law in ("223", "223", "223", "44"):
            if law in streams:
                job = next(streams[law], None)
                if job:
                    yield job
                else:
                    del streams[law]


async def run(db, end, max_jobs=480):
    path = idx.database()
    token = (os.getenv("MMA_DECK_EIS_TOKEN") or os.getenv("EIS_TOKEN") or "").strip()
    if not token:
        raise ValueError("Missing EIS token")
    db.execute(
        "CREATE TABLE IF NOT EXISTS retries(region TEXT,law TEXT,day TEXT,"
        "failures INTEGER,next_time INTEGER, PRIMARY KEY(region,law,day))"
    )
    delayed = set(db.execute("SELECT region,law,day FROM retries WHERE next_time>unixepoch()"))
    jobs = asyncio.Queue()
    for r, law, d in remaining(db, end):
        if (r, law, d.isoformat()) in delayed:
            continue
        jobs.put_nowait((r, law, d))
        if jobs.qsize() >= max_jobs:
            break
    stats = dict(success=0, failed=0, bytes=0, stop="")
    lock = asyncio.Lock()
    async with httpx.AsyncClient(verify=e.russian_tls(), trust_env=False, timeout=40) as client:

        async def worker():
            while True:
                async with lock:
                    if stats["stop"] or jobs.empty():
                        return
                    if shutil.disk_usage(path.parent).free < 80 * 1024**3:
                        stats["stop"] = "low_space"
                        return
                    if stats["bytes"] >= 1_500_000_000:
                        stats["stop"] = "batch_limit"
                        return
                    r, law, d = jobs.get_nowait()
                    await asyncio.sleep(1)
                key = (r, law, d.isoformat())
                try:
                    chunks, n = await idx.collect(client, token, r, law, d, 140_000_000)
                    stats["bytes"] += n
                    await asyncio.to_thread(idx.persist, path, r, law, d, chunks)
                    with db:
                        db.execute("DELETE FROM retries WHERE region=? AND law=? AND day=?", key)
                    stats["success"] += 1
                except Exception as exc:
                    stats["failed"] += 1
                    status = (
                        exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
                    )
                    if status in {401, 403, 429} or stats["failed"] >= 12:
                        stats["stop"] = "provider_pause"
                    with db:
                        db.execute(
                            """INSERT INTO retries VALUES(?,?,?,1,unixepoch()+3600)
                            ON CONFLICT(region,law,day) DO UPDATE SET failures=failures+1,
                            next_time=unixepoch()+3600*min(24,failures*2)""",
                            key,
                        )
                    print(*key, type(exc).__name__, status, flush=True)

        await asyncio.gather(*(worker() for _ in range(3)))
    print(json.dumps(stats))
    if stats["stop"] in {"provider_pause", "low_space"}:
        raise SystemExit(1)


if __name__ == "__main__":
    import fcntl

    path = idx.database()
    with closing(idx.connect(path)) as db, path.with_suffix(".lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        asyncio.run(run(db, datetime.now(ZoneInfo("Europe/Moscow")).date() - timedelta(days=1)))
        from . import eis_links

        print("Contracts indexed by product", eis_links.scan(path))
