"""Collect leads, never promote them to verified facts. No network without an explicit decision."""

from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from hashlib import sha256
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from osint_agent.market.providers.base import BaseProvider, SourceStatus
from osint_agent.market.research_budget import ResearchBudget


@dataclass(frozen=True)
class Request:
    section: str
    lang: str
    channel: str
    text: str
    second_pass: bool = False


def plan(ru: str, en: str, cutoff: date) -> list[Request]:
    """One public product or mechanism at a time. Include both languages."""
    ru, en = (" ".join(v.split()) for v in (ru, en))
    if not ru or not en or max(len(ru), len(en)) > 130:
        raise ValueError("Нужны два коротких названия направления")
    year = cutoff.year
    patent_terms = " ".join(re.findall(r"[a-zA-Z0-9]+", en))
    if not patent_terms or not re.search("[a-zA-Z]", en):
        raise ValueError("Для международного поиска нужно английское название")
    rows = [
        Request(
            "market", "ru", "web", f"{ru} Россия объём продаж статистика методика {year - 1} {year}"
        ),
        Request(
            "market",
            "en",
            "web",
            f"{en} global sales annual statistics units industry association {year - 1} {year}",
        ),
        Request("competitors", "ru", "web", f"{ru} производители аналоги Россия каталог продукции"),
        Request(
            "competitors",
            "en",
            "web",
            f"{en} manufacturer official product range specifications datasheet",
        ),
        Request("technology", "en", "science", en),
        Request("technology", "ru", "web", f"{ru} испытания протокол внедрение ограничения"),
        Request("patents", "en", "ops", f'ta="{patent_terms}"'),
        Request(
            "patents", "ru", "web", f"site:patents.google.com/patent/RU {ru} формула изобретения"
        ),
        Request("demand", "ru", "web", f"{ru} договор поставки заказчик исполнение закупка"),
        Request("demand", "en", "web", f"{en} purchase order industrial pilot procurement"),
        Request("technology", "en", "web", f"{en} field trial performance limitations failure"),
        Request("patents", "en", "web", f"site:patents.google.com/patent {en} patent claims"),
    ]
    extra = [
        (
            "market",
            "предприятия потребление объём производства",
            "consumption industry association annual report",
        ),
        (
            "competitors",
            "сравнение поставщиков замена заказчик",
            "alternatives customer replacement case study",
        ),
        (
            "technology",
            "результаты независимых испытаний",
            "pilot demonstration technical constraints",
        ),
        (
            "patents",
            "патент способ устройство изобретение Роспатент",
            "site:patents.google.com independent claims",
        ),
        (
            "demand",
            "заказчик повторная поставка отмена закупки",
            "buyer repeat purchase failed pilot",
        ),
    ]
    for section, suffix_ru, suffix_en in extra:
        rows.extend(
            [
                Request(section, "ru", "web", f"{ru} {suffix_ru}", True),
                Request(section, "en", "web", f"{en} {suffix_en}", True),
            ]
        )
    return rows


def canonical(url):
    try:
        parts = urlsplit(url)
        if (
            parts.scheme not in ("http", "https")
            or not parts.hostname
            or parts.username is not None
        ):
            return ""
        args = [
            (k, v)
            for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if not k.lower().startswith("utm_") and k.lower() not in ("gclid", "fbclid")
        ]
        return urlunsplit(
            (parts.scheme, parts.netloc.lower(), parts.path or "/", urlencode(args), "")
        )
    except (ValueError, TypeError):
        return ""


def dated(item, cutoff):
    raw = item.get("publication_date") or item.get("published_date")
    try:
        published = date.fromisoformat(str(raw)[:10])
    except ValueError:
        return "undated"
    if published > cutoff:
        return "after_cutoff"
    return "recent" if (cutoff - published).days <= 730 else "historical"


async def collect(
    ru: str,
    en: str,
    cutoff: date,
    providers: dict[str, BaseProvider],
    budget: ResearchBudget,
    *,
    allow: Callable[[str, Request], bool] | None = None,
    per_query=8,
    min_publishers=2,
    recent_science=False,
    approved_requests: tuple[Request, ...] | None = None,
):
    """Client lifetime belongs to caller. Supply one approved endpoint per channel."""
    requests = plan(ru, en, cutoff) if approved_requests is None else approved_requests
    groups = defaultdict(set)
    leads, events = {}, []
    if not 1 <= per_query <= 25 or min_publishers < 1:
        raise ValueError("Недопустимый размер выдачи")

    async def lookup(pos, req):
        group = (req.section, req.lang)
        provider = providers.get((req.channel, req.lang)) or providers.get(req.channel)
        event = dict(
            id=pos,
            section=req.section,
            lang=req.lang,
            channel=req.channel,
            second_pass=req.second_pass,
            received=0,
            after_cutoff=0,
            invalid=0,
        )
        events.append(event)
        if req.second_pass and len(groups[group]) >= min_publishers:
            event["status"] = "enough_recent_hosts"
            return
        if not provider:
            event["status"] = "not_configured"
            return
        event["provider"] = provider.name
        # A wrapper with implicit fallback could send data to a second, unapproved host.
        if hasattr(provider, "backup") or allow is None or allow(provider.name, req) is not True:
            event["status"] = "blocked"
            return
        if not budget.consume_search(label=req.section):
            event["status"] = "budget_exhausted"
            return
        filters = (
            {"to_publication_date": cutoff.isoformat()}
            if req.channel == "science"
            else {"research_text": True}
        )
        if req.channel == "science":
            if recent_science:
                filters["from_publication_date"] = f"{cutoff.year - 4}-01-01"
        try:
            page = await asyncio.wait_for(
                provider.search(req.text, filters=filters, budget=per_query),
                timeout=min(budget.remaining_seconds(), 30),
            )
        except (TimeoutError, asyncio.TimeoutError):
            event["status"] = "timeout"
            return
        except Exception:
            # Provider errors sometimes contain tokens or query text.
            event["status"] = "provider_error"
            return
        event.update(status=page.status.value, received=len(page.items), coverage=page.coverage)
        if page.status not in (SourceStatus.ok, SourceStatus.partial):
            return
        for item in page.items[:per_query]:
            if not isinstance(item, dict):
                event["invalid"] += 1
                continue
            doi = str(item.get("doi") or "").strip().lower().removeprefix("https://doi.org/")
            url = canonical(
                ("https://doi.org/" + doi) if doi else str(item.get("url") or item.get("id") or "")
            )
            if not url:
                event["invalid"] += 1
                continue
            age = dated(item, cutoff)
            if age == "after_cutoff":
                event["after_cutoff"] += 1
                continue
            rank = ("undated", "historical", "recent").index(age)
            doc = leads.setdefault(
                url,
                dict(
                    id=sha256(url.encode()).hexdigest(),
                    url=url,
                    status="candidate",
                    matches=[],
                    freshness=age,
                ),
            )
            doc["matches"].append(dict(request_id=pos, date_status=age, record=item))
            if rank > ("undated", "historical", "recent").index(doc["freshness"]):
                doc["freshness"] = age
            if age == "recent":
                groups[group].add(urlsplit(url).hostname.removeprefix("www."))

    # Bounded batches. Finish first pass before deciding which groups need more evidence.
    for phase in (False, True):
        batch = [(i, r) for i, r in enumerate(requests) if r.second_pass == phase]
        for offset in range(0, len(batch), 3):
            await asyncio.gather(*(lookup(i, r) for i, r in batch[offset : offset + 3]))
    return dict(
        cutoff=cutoff.isoformat(),
        leads=list(leads.values()),
        attempts=events,
        budget=budget.snapshot(),
        needs_verification=True,
    )
