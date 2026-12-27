"""One project's public searches. Share only identical successful calls within this run."""

import asyncio
from collections import Counter, OrderedDict
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from hashlib import sha256

_current = ContextVar("project_search", default=None)


class SearchSession:
    def __init__(self):
        self.cache = OrderedDict()
        self.locks = {}
        self.probes = {}
        self.blocked = {}
        self.counts = Counter()
        self.pages = OrderedDict()

    async def read_page(self, url, domain, fetch):
        """Share successful parses only inside this project, preserving the domain restriction."""
        identity = ("page", url, domain)
        async with self.locks.setdefault(identity, asyncio.Lock()):
            if identity in self.pages:
                self.counts["page_reuse"] += 1
                self.pages.move_to_end(identity)
                return deepcopy(self.pages[identity])
            page = await fetch()
            self.counts["downloads"] += 1
            if (page.get("status") == "read" and page.get("pages")
                    and sum(map(len, page["pages"])) <= 640_000):
                self.pages[identity] = deepcopy(page)
                if len(self.pages) > 24:
                    self.pages.popitem(last=False)
            return page

    async def lookup(self, provider, key, text, search):
        # Never put credentials, search terms or result bodies in metrics.
        account = (provider, sha256(key.encode()).digest())
        identity = (account, text.strip())
        async with self.locks.setdefault(identity, asyncio.Lock()):
            if identity in self.cache:
                self.counts["reused"] += 1
                return deepcopy(self.cache[identity])

            async def submit():
                if account in self.blocked:
                    self.counts["skipped"] += 1
                    return dict(self.blocked[account], items=[])
                self.counts[provider] += 1
                page = await search()
                if page.get("error_code") in {
                    "credits_exhausted",
                    "payment_required",
                    "auth_error",
                }:
                    self.blocked[account] = page
                if page["status"] in {"ok", "empty"}:
                    self.cache[identity] = deepcopy(page)
                    if len(self.cache) > 48:
                        self.cache.popitem(last=False)
                return page

            # Avoid a burst of failed requests on the first contact with a spent key.
            if account not in self.probes:
                self.probes[account] = asyncio.Lock()
            gate = self.probes[account]
            if gate is None:
                return await submit()
            async with gate:
                if self.probes[account] is not None:
                    result = await submit()
                    self.probes[account] = None
                    return result
            return await submit()


def current():
    return _current.get()


@contextmanager
def session():
    state = SearchSession()
    token = _current.set(state)
    try:
        yield state
    finally:
        _current.reset(token)
