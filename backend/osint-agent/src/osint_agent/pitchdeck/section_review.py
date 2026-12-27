"""Group independent reviewer decisions. Never share a verdict between claims."""

import re
from decimal import Decimal

from . import review_parallel
from . import underwriting as u
from .checkpoints import checkpoint
from .discovery import fields

REVIEW = """
Проверь каждое утверждение независимо. Код до точки обозначает раздел.
Для оценки используй только указанные для этой строки номера из таблицы выдержек.
Соседние строки и общий контекст не служат доказательством. Если оснований мало, верни false.
"""
AMOUNT = re.compile(
    r"(?<![\d.,−+-])([−+-]?\d+(?:[.,]\d+)?)\s*"
    r"(тыс|миллион\w*|миллиард\w*|млн|млрд|%)(?!\w)", re.I
)


def amounts(text):
    text = re.sub(r"(?<=\d)[ \u00a0\u202f](?=\d{3}(?:\b|[.,]))", "", text)
    for n, unit in AMOUNT.findall(text):
        n = Decimal(n.replace(",", ".").replace("−", "-"))
        unit = unit.lower()
        if unit.startswith("миллиард"):
            unit = "млрд"
        elif unit.startswith("миллион"):
            unit = "млн"
        yield n, unit


def supported(text, sources):
    """Check quantities inside each cited excerpt. A figure cannot borrow another unit."""
    from .reader import market_consistent

    required = set(amounts(text))
    if required and not required <= {pair for s in sources for pair in amounts(s)}:
        return False
    return all(
        any(market_consistent(fragment, s) for s in sources)
        for fragment in re.split(r"[;\n]", text)
        if re.search(r"\b(?:TAM|SAM|SOM)\b", fragment, re.I)
    )


def batches(claims, limit=21000):
    """A claim retains all citations, even when it needs a dedicated batch."""
    block, origins = {}, {}
    size = 0
    for code, claim in claims.items():
        new = list(dict.fromkeys(s for s in claim["sources"] if s not in origins))
        size += len(claim["question"]) + len(claim["text"]) + sum(len(u.pack(s)) for s in new)
        if block and (len(block) >= 16 or size > limit):
            yield block, origins
            block, origins = {}, {}
            size = len(u.pack(claim))
        refs = [origins.setdefault(s, len(origins) + 1) for s in claim["sources"]]
        block[code] = dict(question=claim["question"], text=claim["text"], refs=refs)
    if block:
        yield block, origins


async def assess(client, rule, tasks, claims, context):
    async def judge(batch):
        block, origins = batch
        topics = dict.fromkeys(k.split(".")[0] for k in block)
        prompt = rule + REVIEW + u.pack(dict(
            tasks={k: tasks[k] for k in topics}, claims=block, context=context,
            sources={i: text for text, i in origins.items()},
        ))
        schema = fields(**dict.fromkeys(block, {"type": "boolean"}))

        def valid(result):
            return (isinstance(result, dict) and result.keys() == block.keys()
                    and all(type(v) is bool for v in result.values()))

        async def generate():
            return await u.safe(u.query, client, prompt, schema, 500)

        result = await checkpoint("review.sections." + next(iter(block)),
                                  [prompt, schema], generate, usable=valid)
        if valid(result):
            return result
        # Retry failed groups only. A partial response cannot approve any row.
        if len(topics) == 1:
            return dict.fromkeys(block, False)
        out = {}
        for topic in topics:
            subset = {k: claims[k] for k in block if k.startswith(topic + ".")}
            for small in batches(subset):
                out.update(await judge(small))
        return out

    responses = await review_parallel.ordered(batches(claims), judge)
    return {k: v for r in responses for k, v in r.items()}


async def research(client, data, all_rows, studies, progress):
    from . import chapter_research as ch

    pools = {k: ch.sources(k, data, all_rows, studies["search"]) for k in ch.TOPICS}

    async def draft(key):
        progress("Проверяю выводы раздела «" + ch.u.cm.CHAPTERS[key][0] + "»")
        pool = pools[key]

        async def write():
            return await u.safe(ch.study, client, key, data, pool, None, True)

        return await checkpoint("study." + key, [ch.POLICY, pool, studies["binding"]],
                                write, usable=lambda r: bool(r and r.get("draft")))

    initial = await review_parallel.ordered(ch.TOPICS, draft)
    chapters = dict(zip(ch.TOPICS, initial, strict=True))
    context = {k: v["fact"] for k, v in data["underwriting"]["sections"].items() if v.get("fact")}
    claims = {}
    for key, chapter in chapters.items():
        for code, item in chapter.pop("submitted", {}).items():
            claims[f"{key}.{code}"] = dict(item, sources=list(map(tuple, item["sources"])))
    tasks = {k: v["task"] for k, v in ch.TOPICS.items()}
    votes = await assess(client, ch.RULES["critic"], tasks, claims, context)
    for key, chapter in chapters.items():
        chapter["accepted"] = {k.split(".")[1]: v for k, v in votes.items()
                               if k.startswith(key + ".")}

    async def recover(key):
        result = chapters[key]

        async def retry():
            await ch.recover(client, key, data, pools[key], result)
            return result

        return await checkpoint("study.recheck." + key, [ch.POLICY, pools[key], result],
                                retry, usable=bool)

    done = await review_parallel.ordered(ch.TOPICS, recover)
    return dict(zip(ch.TOPICS, done, strict=True))
