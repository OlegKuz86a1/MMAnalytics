"""Small bounded batches. Never leave in-flight tasks after a timeout or superseded job."""

import asyncio
import os


async def ordered(items, worker):
    values = list(items)
    if os.getenv("MMA_REPORT_PARALLELISM", "1") != "2" or len(values) < 2:
        return [await worker(item) for item in values]
    gate = asyncio.Semaphore(2)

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
