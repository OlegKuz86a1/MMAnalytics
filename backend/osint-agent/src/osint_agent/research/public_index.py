"""Private full-text search of public source snapshots. No project facts or conclusions."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing, contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from .memo_sources import source_url

_active = ContextVar("public_reference_index", default=None)
SITE = re.compile(r"(?<!\S)(-?)site:([a-z0-9.-]+)", re.I)
MAX_AGE = 90 * 86400


def keywords(query):
    words = re.findall(r"[a-zа-яё0-9]{3,48}", query.casefold().replace("ё", "е"))
    return list(dict.fromkeys(
        w[:6] if len(w) > 6 and w.isalpha() else w for w in words
        if w not in {"для", "the", "или", "and", "как", "его", "при", "for", "was"}
        and not w.isdigit()
    ))[:20]


def raw_pages(path, now):
    """Allow only successful, recent provider responses with a public URL."""
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        records = db.execute(
            """SELECT name,payload,ended FROM steps
               WHERE state='done' AND payload IS NOT NULL AND ended BETWEEN ? AND ?
               AND (name LIKE 'study.search.%' OR name LIKE 'search.%'
               OR name LIKE 'peers.search.%' OR name LIKE 'peers.follow.%'
               OR name IN ('depth.discovery','depth.buyers','depth.brands'))
               ORDER BY ended""", (now - MAX_AGE, now)
        )
        for name, payload, ended in records:
            value = json.loads(payload)
            if name.startswith("depth."):
                pages = [row[1] for row in value if isinstance(row, list) and len(row) == 2]
            else:
                pages = [value]
            for page in pages:
                if not isinstance(page, dict) or page.get("status") != "ok":
                    continue
                if page.get("provider") not in {"exa_search", "tavily_search"}:
                    continue
                for item in page.get("items") or []:
                    if not isinstance(item, dict):
                        continue
                    url = source_url(item.get("url") or "")
                    body = item.get("document_text") or item.get("passage")
                    if not url or not isinstance(body, str) or len(body.strip()) < 120:
                        continue
                    yield url, str(item.get("title") or "")[:450], body[:14000], (
                        item.get("published_date") or ""
                    ), ended


class Index:
    """One explicit set of source snapshots, used only inside a single trusted test process."""

    def __init__(self, journals):
        self.db = sqlite3.connect(":memory:")
        self.stats = Counter()
        self.db.execute("""CREATE VIRTUAL TABLE pages USING fts5(
            title, body, url UNINDEXED, published UNINDEXED, collected UNINDEXED)""")
        latest = {}
        now = time.time()
        for path in journals:
            if path.is_file():
                for url, title, body, published, ended in raw_pages(path, now):
                    if url not in latest or latest[url][-1] < ended:
                        latest[url] = (title, body, url, published, ended)
        self.count = len(latest)
        self.db.executemany("INSERT INTO pages VALUES(?,?,?,?,?)", latest.values())

    def close(self):
        self.db.close()

    def find(self, query):
        self.stats["queries"] += 1
        sites = SITE.findall(query.lower())
        words = keywords(SITE.sub("", query))
        if not words:
            return []
        expression = " OR ".join('"' + w + '"*' for w in words)
        result = []
        matches = self.db.execute(
            """SELECT title,body,url,published,collected FROM pages WHERE pages MATCH ?
               ORDER BY bm25(pages,4,1), url LIMIT 120""", (expression,)
        )
        for title, body, url, published, collected in matches:
            host = urlsplit(url).hostname or ""
            if any((host == domain or host.endswith("." + domain)) == bool(neg)
                   for neg, domain in sites):
                continue
            raw = (title + " " + body).casefold().replace("ё", "е")
            if sum(w in raw for w in words) < min(3, len(words)):
                continue
            result.append(dict(
                url=url, title=title, document_text=body, passage=body[:750],
                published_date=published or None, retrieved_at=collected,
            ))
            if len(result) == 9:
                break
        if result:
            self.stats["matches"] += 1
        return result


@contextmanager
def scope(index):
    token = _active.set(index)
    try:
        yield
    finally:
        _active.reset(token)


def current():
    return _active.get()
