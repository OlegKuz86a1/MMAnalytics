"""Public patent publications. Do not fetch arbitrary URLs or infer legal status."""

import asyncio
import hashlib
import re
from datetime import date
from urllib.parse import urlsplit

import httpx
from lxml import html

from osint_agent.research.terms import affinity, stems

NUMBER = r"[A-Z]{2}[0-9]{4,14}[A-Z][0-9]?"
BASE = "https://patents.google.com/patent/"
LIMIT = 5500000


def publication(doc):
    parts = urlsplit(doc["url"])
    if parts.hostname == "patents.google.com":
        m = re.fullmatch(r"/patent/(" + NUMBER + r")(?:/[a-z]{2})?/?", parts.path)
        if m:
            return m[1]
    if parts.hostname == "ops.epo.org":
        number = doc["matches"][0]["record"].get("publication", "").replace(".", "")
        if re.fullmatch(NUMBER, number):
            return number
    return None


def parse(data, expected, cutoff, topics=None):
    if len(data) > LIMIT:
        raise ValueError("size")
    tree = html.fromstring(data, parser=html.HTMLParser(no_network=True, encoding="utf-8"))

    def get(name):
        return [" ".join(x.text_content().split()) for x in tree.xpath("//*[@itemprop=$n]", n=name)]

    number = next(iter(get("publicationNumber")), None)
    if number != expected:
        raise ValueError("wrong publication")
    published = next(iter(get("publicationDate")), "")
    if date.fromisoformat(published) > cutoff:
        return {"status": "after_cutoff", "number": number}
    family = tree.xpath('string(//*[@itemprop="family"]/h2[1])')
    match = re.fullmatch(r"ID=(\d+)", family.strip())
    claims = []
    for node in tree.xpath('//*[@itemprop="claims"]//*[@class="claim" and @num]'):
        text = " ".join(node.text_content().split())
        if not text or not node.get("num").isdigit():
            continue
        if node.xpath('.//claim-ref|ancestor::*[@class="claim-dependent"]') or re.search(
            r"\bclaims?\s*\d|according to|по п\.|по любому из|cancel+ed|отменен", text, re.I
        ):
            continue
        claims.append(
            dict(
                number=int(node.get("num")),
                excerpt=text[:340],
                length=len(text),
                full_overlap=round(affinity(text, topics), 3) if topics else None,
                digest=hashlib.sha256(text.encode()).hexdigest(),
            )
        )
    return dict(
        number=number,
        status="claim_candidates" if claims else "bibliography",
        published=published,
        priority=next(iter(get("priorityDate")), None),
        title=next(iter(get("title")), "")[:250],
        applicants=get("assigneeOriginal")[:4],
        family="google:" + match[1] if match else None,
        claims=claims[:12],
        classes=list(dict.fromkeys(x for x in get("Code") if "/" in x))[:8],
        digest=hashlib.sha256(data).hexdigest(),
    )


async def read_publications(data, client, budget, limit=8):
    cutoff = date.fromisoformat(data["cutoff"])
    candidates = {}
    for doc in data["leads"]:
        number = publication(doc)
        if number:
            candidates.setdefault(number, doc)
    # Prioritize the product itself before provider rank. Reserve room for RU publications.
    topics = (stems(data["ru"]), stems(data["en"]))

    def order(n):
        matches = candidates[n]["matches"]
        relevance = max(affinity(m["record"].get("title") or "", topics) for m in matches)
        return (-relevance, min(m["record"].get("rank", 99) for m in matches), n)

    queue = sorted(candidates, key=order)
    if limit >= 3:
        for i, prefix in enumerate((True, False)):
            candidate = next(
                (n for n in queue if n.startswith("RU") == prefix and -order(n)[0] >= 0.49), None
            )
            if candidate and candidate not in queue[:limit]:
                queue.remove(candidate)
                queue.insert(limit - 1 - i, candidate)
    results = {}

    async def read(n):
        info = {"number": n, "status": "budget_exhausted"}
        results[n] = info
        if not budget.consume_reads(label="patent"):
            return
        try:
            async with client.stream(
                "GET",
                BASE + n + ("/ru" if n.startswith("RU") else "/en"),
                follow_redirects=False,
                timeout=10,
            ) as response:
                if response.status_code != 200:
                    info.update(status="http_" + str(response.status_code))
                    return
                buf = bytearray()
                async for block in response.aiter_bytes():
                    if len(buf) + len(block) > LIMIT:
                        raise ValueError("size")
                    buf.extend(block)
            results[n] = parse(bytes(buf), n, cutoff, topics)
        except (ValueError, httpx.HTTPError, html.etree.LxmlError):
            info.update(status="unreadable")

    for pos in range(0, min(limit, len(queue)), 2):
        try:
            await asyncio.wait_for(
                asyncio.gather(*(read(n) for n in queue[pos : min(pos + 2, limit)])),
                timeout=min(16, budget.remaining_seconds()),
            )
        except asyncio.TimeoutError:
            for n in queue[pos : min(pos + 2, limit)]:
                results.setdefault(n, {"number": n, "status": "timeout"})
                if results[n]["status"] == "budget_exhausted":
                    results[n]["status"] = "timeout"
    return results
