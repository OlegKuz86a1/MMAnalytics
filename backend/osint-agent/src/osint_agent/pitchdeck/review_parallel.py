"""Small bounded batches. Never leave in-flight tasks after a timeout or superseded job."""

import asyncio
import os


async def ordered(items, worker):
    values = list(items)
    from . import report_schedule

    width = 2 if os.getenv("MMA_REPORT_PARALLELISM") == "2" else report_schedule.slots()
    if width == 1 or len(values) < 2:
        return [await worker(item) for item in values]
    gate = asyncio.Semaphore(width)

    async def one(value):
        async with gate:
            return await worker(value)

    tasks = [asyncio.create_task(one(value)) for value in values]
    try:
        return await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


async def independent(items, worker):
    """Only overlap additional independent batches in the private continuity trial."""
    from . import report_schedule

    if report_schedule.continuity():
        return await ordered(items, worker)
    return [await worker(item) for item in items]
