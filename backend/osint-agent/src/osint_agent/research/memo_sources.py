"""Build the only admissible quotes, links and numerical comparisons for a public memo."""

import re
from datetime import date
from decimal import Decimal
from itertools import combinations
from urllib.parse import urlsplit

from .evidence import public_url
from .grounding import catalog, line, usable
from .selection import select
from .signals import market_signals
from .terms import affinity, stems

SECTIONS = ("market", "demand", "competitors", "technology", "patents")


def source_url(url):
    try:
        cleaned = public_url(url)
        u = urlsplit(cleaned)
        host = u.hostname or ""
        if (
            u.scheme != "https"
            or u.port not in (None, 443)
            or not re.fullmatch(r"[a-z0-9][a-z0-9.-]*\.[a-z]{2,}", host)
            or host.endswith((".local", ".internal", ".localhost"))
            or len(cleaned) > 1500
            or re.search(r'[%]0[ad]|[<>"@]', cleaned, re.I)
        ):
            return ""
        return cleaned
    except (ValueError, TypeError):
        return ""


def money(text):
    return format(Decimal(text).normalize(), "f").replace(".", ",")


def scope(quote):
    # Compare explicit product phrases only. A matching phrase is not proof of matching methods.
    m = re.search(
        r"\b(?:global|worldwide)\s+(?:market for\s+)?(.{2,85}?)\s+(?:market\b|was valued\b)",
        quote,
        re.I,
    )
    if not m:
        return ""
    return " ".join(re.sub(r"\([^)]*\)", "", m[1].casefold()).split()).strip(" -")


def make_sources(report, *, archive=False):
    groups = archive_sources(report)
    if archive:
        return groups
    return select(groups, date.fromisoformat(report["cutoff"]).year, PROCUREMENT)[0]


def archive_sources(report):
    cutoff = date.fromisoformat(report["cutoff"])
    rows = report.get("sections", {})
    out = {s: {} for s in SECTIONS}
    topics = tuple(stems(report.get(k, "")) for k in ("ru", "en"))

    def add(s, kind, url, quote, dt=None, **extra):
        url = source_url(url)
        quote = line(quote.lstrip("> "), 350)
        if not url or len(quote) < 9:
            return
        if any(c["url"] == url or c["quote"] == quote for c in out[s].values()):
            return
        key = s[0].upper() + str(len(out[s]) + 1)
        out[s][key] = dict(
            kind=kind,
            url=url,
            host=urlsplit(url).hostname,
            quote=quote,
            date=dt,
            **extra,
        )

    def valid(s):
        return [
            r
            for r in rows.get(s, [])
            if source_url(r.get("url", ""))
            and usable(r, cutoff)
            and r.get("title")
            and r.get("excerpt")
            and r.get("label")
            and r.get("level")
        ]

    if report.get("deep", {}).get("version") == "deep-1":
        # A combined title and snippet would create a quote which never existed on the page.
        for r in report["deep"]["sources"]:
            if r.get("status") != "matched" or not usable(r, cutoff):
                continue
            if r["kind"] == "market" and r.get("estimate"):
                add("market", "Оценка автора", r["url"], r["quote"], r.get("date"))
            elif r["kind"] == "competitor" and r.get("role") in ("product", "mention"):
                add("competitors", "Продукт для сравнения", r["url"], r["quote"], r.get("date"))
            elif r["kind"] == "demand":
                add("demand", "Упоминание закупки", r["url"], r["quote"], r.get("date"))
        return out

    market = [
        dict(x, host=urlsplit(x["url"]).hostname.removeprefix("www.")) for x in valid("market")
    ]
    market = list({r["url"]: r for r in reversed(market)}.values())[::-1]
    for signal in market_signals(market, cutoff.year, archive=True):
        for obs in signal["observations"]:
            original = next(
                r for r in market if r["url"] == obs["url"] and r["title"] == obs["title"]
            )
            quote = original["excerpt"]
            if len(quote) > 350 or re.search(
                r"forecast|projected|expected|will reach|cagr|predict", quote, re.I
            ):
                continue
            add(
                "market",
                "Оценка автора",
                obs["url"],
                quote,
                original.get("date"),
                usd_m=money(obs["million_usd"]),
                period=signal["period"],
                scope=scope(quote),
            )
    if not out["market"]:
        for item in market:
            if item["label"] == "Показатель для сверки" and not re.search(
                r"прогноз|ожида|forecast|projected|expected|will reach|cagr|predict",
                item["excerpt"],
                re.I,
            ):
                add(
                    "market",
                    "Показатель из обзора",
                    item["url"],
                    item["excerpt"].replace("**", ""),
                    item.get("date"),
                )

    basic = catalog(report)
    for k in ("competitors", "patents"):
        for ev in basic[k].values():
            if k == "competitors" and ev["kind"].startswith("Заголовок"):
                continue
            add(k, ev["kind"], ev["sources"][0]["url"], ev["text"])
    for s in ("competitors", "technology", "demand"):
        candidates = valid(s)
        if s == "technology":
            candidates = [x for x in candidates if x["level"] == "Аннотация"]
        if s == "demand":
            candidates = [x for x in candidates if x["label"] == "Упоминание закупки"]
        if s == "competitors":
            candidates = [x for x in candidates if x["label"] != "Подборка"]
        candidates.sort(
            key=lambda x: affinity(x["title"] + " " + x["excerpt"], topics),
            reverse=True,
        )
        for x in candidates:
            if affinity(x["title"] + " " + x["excerpt"], topics) < 0.3:
                continue
            title = line(x["title"], 110)
            excerpt = line(x["excerpt"], 205)
            if not title or not excerpt:
                continue
            text = (
                title
                if title in excerpt and len(title) == len(excerpt)
                else title + " — " + excerpt
            )
            add(s, x["level"], x["url"], text, x.get("date"))
    return out


PROCUREMENT = re.compile(
    r"\b(?:тендер\w*|закупк[аиу]\s+(?:№|на\b|для\b|по\b)|извещение о закупке|"
    r"поставка\b.{1,80}\bдля нужд|tender(?:s|ed)?\b|procurement of\b|solicitation\b|"
    r"purchase (?:of|order)\b|invitation to bid\b|request for (?:quotes?|proposals?)\b)",
    re.I,
)


def comparisons(sources):
    results = []
    for (a, x), (b, y) in combinations(sources["market"].items(), 2):
        if (
            not x.get("period")
            or x["period"] != y.get("period")
            or x["host"].removeprefix("www.") == y["host"].removeprefix("www.")
        ):
            continue
        diff = abs(Decimal(x["usd_m"].replace(",", ".")) - Decimal(y["usd_m"].replace(",", ".")))
        left, right = x["scope"], y["scope"]
        if not left or not right:
            kind = "unknown"
        elif left != right:
            kind = "scope"
        elif diff:
            kind = "conflict"
        else:
            kind = "same"
        results.append(
            dict(
                refs=[a, b],
                kind=kind,
                difference=money(diff) if kind == "conflict" else None,
            )
        )
    return results
