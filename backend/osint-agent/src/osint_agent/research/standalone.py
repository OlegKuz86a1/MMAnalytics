"""Offline tools for the current fund's public research. Never inspect project files."""

import json
from datetime import date, datetime
from urllib.parse import urlsplit

from .grounding import usable
from .independent import SECTIONS, Tool
from .memo_sources import make_sources, source_url
from .patents import BASE, publication

Section = Tool


def _patents(report):
    for family in report["sections"].get("patents", []):
        for item in family["publications"]:
            url = source_url(item.get("url", ""))
            number = item.get("number")
            if not number or not url.startswith(BASE) or publication({"url": url}) != number:
                continue
            if item.get("published") and item["published"] > report["cutoff"]:
                continue
            yield {
                "number": number,
                "registry_url": source_url(item.get("registry_url", "")),
                "url": url,
                "title": item.get("title"),
                "date": item.get("published"),
                "family": item.get("family"),
                "applicants": item.get("applicants", []),
                "classes": item.get("classes", []),
                "claims": [
                    {"number": c["number"], "excerpt": c["excerpt"]}
                    for c in item.get("claims", [])
                    if item.get("status") == "claim_candidates" and c.get("excerpt")
                ],
            }


def _signals(report):
    # Use the same evidence filters as the public memo, including procurement screening.
    groups = make_sources(report)
    seen = set()
    for category in ("technology", "demand", "patents"):
        for item in groups[category].values():
            seen.add(item["url"])
            yield {
                "category": category,
                "title": item["kind"],
                "url": item["url"],
                "quote": item["quote"],
                "date": item.get("date"),
            }

    # A new lead is visible as a lead, never as an independent validation of a trial.
    if (report.get("public_search") or {}).get("tool") == "radar":
        for row in _findings(report, "technology"):
            if row["url"] not in seen and row["label"] == "Упоминание испытаний":
                yield row
        for row in _patents(report):
            if row["url"] not in seen:
                yield {
                    "category": "patents",
                    "url": row["url"],
                    "title": row["number"],
                    "quote": row["title"],
                    "date": row["date"],
                    "label": "Публикация",
                }


def _findings(report, section):
    """Keep title and supporting text together. Never infer territory from query language."""
    cutoff = date.fromisoformat(report["cutoff"])
    for category in SECTIONS[section]:
        for row in report["sections"].get(category, []):
            url = source_url(row.get("url", ""))
            if not url or not usable(row, cutoff) or not row.get("excerpt") or not row.get("title"):
                continue
            yield {
                "category": category,
                "url": url,
                "host": urlsplit(url).hostname,
                "title": row["title"],
                "quote": row["excerpt"],
                "date": row.get("date"),
                "label": row.get("label"),
                "level": row.get("level"),
                "source": row.get("source"),
                "language": row.get("language"),
            }


def _cards(section, report):
    if section == "patents":
        return _patents(report)
    if section == "radar":
        return _signals(report)
    return _findings(report, section)


def archive(section: Section, by_topic, version=None):
    """Deduplicate publications or compare two selections from the exact same topic."""
    rows = {}
    history = []
    journal = []
    count = skipped = 0
    latest = ""
    for paths in by_topic:
        snapshots = []
        for path in paths:
            try:
                if path.is_symlink() or path.parent.is_symlink():
                    raise ValueError
                report = json.loads(path.read_text(encoding="utf-8"))
                if report["id"] != path.stem:
                    raise ValueError
                created = datetime.fromisoformat(report["created_at"].replace("Z", "+00:00"))
                if created.tzinfo is None:
                    raise ValueError
                cutoff = date.fromisoformat(report["cutoff"]).isoformat()
                focus = (report.get("public_search") or {}).get("tool")
                if focus and focus != section:
                    continue
                cards = list(_cards(section, report))
                attempts = report.get("attempts", []) if focus else []
                failures = sum(
                    item.get("status") not in {"ok", "empty", "enough_recent_hosts"}
                    for item in attempts
                )
                if focus and path.stem == version:
                    queries = report["public_search"].get("queries", [])
                    journal = [
                        dict(
                            provider=queries[attempt["id"]]["provider"],
                            text=queries[attempt["id"]]["text"],
                            status=attempt.get("status"),
                            received=attempt.get("received"),
                        )
                        for attempt in attempts
                        if 0 <= attempt["id"] < len(queries)
                    ]
                meta = {
                    "version": path.stem,
                    "topic": report["ru"],
                    "en": report["en"],
                    "company": (report.get("deep") or {}).get("company", ""),
                    "cutoff": cutoff,
                }
            except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
                skipped += 1
                continue
            count += 1
            latest = max(latest, cutoff)
            snapshots.append((created, meta, cards))
            if cards or focus:
                history.append(
                    meta
                    | {
                        "created": created.isoformat(),
                        "count": len(cards),
                        "failed": failures,
                        "attempts": len(attempts),
                    }
                )
        snapshots.sort(key=lambda snap: snap[0], reverse=True)
        for i, (_, meta, cards) in enumerate(snapshots):
            if version and version != meta["version"]:
                continue
            if section in ("technology", "competitors", "market"):
                for card in cards:
                    rows[meta["version"], card["category"], card["url"]] = meta | card
                break
            if section == "patents":
                for card in cards:
                    code = card["number"]
                    rank = (bool(card["claims"]), meta["cutoff"])
                    if code not in rows or rank > (
                        bool(rows[code]["claims"]),
                        rows[code]["cutoff"],
                    ):
                        rows[code] = meta | card
                continue
            previous = next(
                (
                    snap
                    for snap in snapshots[i + 1 :]
                    if all(snap[1][k] == meta[k] for k in ("topic", "company", "en"))
                ),
                None,
            )
            previous_links = {(c["category"], c["url"]) for c in previous[2]} if previous else set()
            for card in cards:
                marker = (card["category"], card["url"])
                rows[meta["version"], marker] = (
                    meta
                    | card
                    | {
                        "baseline": previous[1]["version"] if previous else None,
                        "added": bool(previous and marker not in previous_links),
                    }
                )
            break  # Radar represents the latest selection per topic, not a union of versions.
    return {
        "snapshots": count,
        "skipped": skipped,
        "journal": journal,
        "history": sorted(history, key=lambda x: x["created"], reverse=True),
        "cutoff": latest,
        "rows": sorted(rows.values(), key=lambda row: row["date"] or "", reverse=True),
    }
