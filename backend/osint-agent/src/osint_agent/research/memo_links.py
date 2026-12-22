"""Bounded public HTTPS probes. Never send text, user cookies or credentials to sources."""

import asyncio
import ipaddress
import re
import socket
from urllib.parse import urljoin, urlsplit

import httpx
from lxml import html

from .memo_sources import source_url


def normalized(text):
    # Retain signs, percentages and decimal separators. A word-only match
    # would certify +11.2% against -11.2%, or 2.5 against 2,5.
    return " ".join(text.casefold().replace("−", "-").split())


def matches(quote, plain):
    # Compare contiguous text with numerical boundaries, not partial words.
    value = normalized(quote).removesuffix("…").removeprefix("- ").strip()
    if len(value) <= 38:
        return False
    return bool(re.search(r"(?<![\w+.,-])" + re.escape(value) + r"(?!\w|[.,]\d|%)", plain))


async def pinned(url):
    host = urlsplit(url).hostname
    records = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    ips = [ipaddress.ip_address(x[4][0]) for x in records]
    if not ips or any(
        not x.is_global or x.is_multicast or getattr(x, "ipv4_mapped", None) for x in ips
    ):
        raise ValueError("Non-public address")
    ip = min(ips, key=lambda x: x.version)
    return httpx.URL(url).copy_with(host=str(ip)), host


async def probe(item, *, select_quote=None):
    url = item["url"]
    for _ in range(3):
        url = source_url(url)
        if not url:
            return "blocked"
        endpoint, host = await pinned(url)
        # One client per hop. Never reuse connections, Host headers or cookies between domains.
        async with httpx.AsyncClient(trust_env=False, timeout=5, follow_redirects=False) as client:
            async with client.stream(
                "GET",
                endpoint,
                headers={
                    "Host": host,
                    "User-Agent": "MacroMind-Research/1.0",
                    "Accept-Encoding": "identity",
                },
                extensions={"sni_hostname": host},
            ) as resp:
                if resp.is_redirect and resp.headers.get("location"):
                    url = urljoin(url, resp.headers["location"])
                    continue
                if resp.status_code in (404, 410):
                    return "gone"
                if not resp.is_success:
                    return "restricted" if resp.status_code in (401, 403, 429) else "unavailable"
                if (
                    "text/html" not in resp.headers.get("content-type", "").lower()
                    or resp.headers.get("content-encoding", "identity") != "identity"
                ):
                    return "reachable"
                data = bytearray()
                async for chunk in resp.aiter_raw(chunk_size=32768):
                    data.extend(chunk)
                    if len(data) >= 1_500_000:
                        break
                if not data:
                    return "unavailable"
                try:
                    page = html.fromstring(
                        bytes(data), parser=html.HTMLParser(no_network=True, encoding="utf-8")
                    )
                    for el in page.xpath("//script|//style|//noscript"):
                        el.drop_tree()
                    plain = normalized(" ".join(page.itertext()))
                    if select_quote is not None:
                        selected=select_quote(plain)
                        if selected and matches(selected,plain):
                            item["quote"]=selected
                            return "matched"
                    if matches(item["quote"], plain):
                        return "matched"
                except (ValueError, TypeError):
                    pass
                return "reachable"
    return "unavailable"


async def inspect_links(sources):
    gate = asyncio.Semaphore(5)

    async def one(k, item):
        async with gate:
            try:
                result = await asyncio.wait_for(probe(item), timeout=7)
            except Exception:
                # A failed optional probe never certifies a page or destroys the snapshot.
                result = "unavailable"
            return k, result

    return dict(
        await asyncio.gather(*(one(k, v) for group in sources.values() for k, v in group.items()))
    )
