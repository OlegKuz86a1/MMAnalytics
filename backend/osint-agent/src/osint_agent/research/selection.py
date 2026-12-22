"""Small, auditable evidence packets. Never change archived excerpts in place."""

import re
from collections import Counter

from .signals import period_issue

PURCHASE_ID = re.compile(
    r"\b(?:тендер(?:а)?|извещение|закупк[аиу]|tender|solicitation)"
    r"\s*(?:№|#|no\.?|id)?\s*(\d{7,22})\b",
    re.I,
)

# Separate installed base, output, dispatches and new installations. These
# hints describe the excerpt and do not establish geography or comparability.
MEASURES = {
    "stock": r"operational stock|\bпарк(?:а|е)?\s+(?:промышленных\s+)?робот",
    "shipments": r"\bshipments?\b|\bотгрузк",
    "installations": r"\b(?:installed|installations?)\b|\bустановлено\b",
    "output": r"\bвыпустил[аи]?\b|\bпроизводство\b|\bproduction of\b",
}
LABELS = {
    "stock": "действующий парк",
    "shipments": "отгрузки",
    "installations": "установки",
    "output": "выпуск",
    "multiple": "несколько видов учёта",
}


def measure(card):
    if card.get("usd_m"):
        return None
    tags = [key for key, pattern in MEASURES.items() if re.search(pattern, card["quote"], re.I)]
    if not tags:
        return None
    return tags[0] if len(tags) == 1 else "multiple"


MODEL_CODE = re.compile(r"\b([A-Z]{2,6})-?(\d{1,5})([A-Za-z]{0,2})\b")


def _demand_issue(text, procurement):
    if not procurement.search(text):
        return "no_procurement"
    if re.search(r"\b(?:AI[- ](?:generated )?summary|AI[- ]generated overview)\b", text, re.I):
        return "machine_summary"
    title, separator, excerpt = text.partition(" — ")
    if separator:
        # Only flag conflicting numbers in the same model family. Two models
        # listed together in a heading do not imply a discrepancy.
        left = MODEL_CODE.findall(title)
        right = MODEL_CODE.findall(excerpt)
        for prefix, number, suffix in left:
            variants = {n for p, n, s in right if (p, s) == (prefix, suffix)}
            if variants and number not in variants:
                return "model_mismatch"
    return None


def _identity(section, card):
    if section == "demand":
        number = PURCHASE_ID.search(card["quote"])
        if number:
            return ("tender", number[1])
    return ("text", " ".join(card["quote"].casefold().split()).strip(" .…"))


def _select(rows, section, limit):
    """Prefer breadth, then original rank. Never infer independence from domains."""
    pool = list(rows)
    hosts = Counter()
    measures = Counter()
    chosen = {}

    def rank(entry):
        _, card = entry
        host = card["host"].removeprefix("www.")
        if section == "market":
            tag = measure(card)
            # Prefer dated figures and an explicit accounting basis. Do not mix
            # shares or equipment specifications into market-size comparisons.
            year = re.search(r"\b20\d{2}\b", card["quote"])
            return (
                not bool(card.get("usd_m") or year),
                tag == "multiple",
                tag is None and not card.get("usd_m"),
                measures[tag],
                hosts[host],
                not bool(card.get("date")),
            )
        return (hosts[host],)

    while pool and len(chosen) < limit:
        ref, card = min(pool, key=rank)
        pool.remove((ref, card))
        hosts[card["host"].removeprefix("www.")] += 1
        measures[measure(card)] += 1
        chosen[ref] = card
    return chosen


def select(groups, cutoff_year, procurement):
    """Keep the original archive references even if the first candidate is rejected."""
    selected, issues = {}, []
    for section, cards in groups.items():
        seen = {}
        usable = []
        for ref, card in cards.items():
            issue = None
            if section == "market":
                issue = period_issue(card["quote"], card.get("date"), cutoff_year)
            elif section == "demand":
                issue = _demand_issue(card["quote"], procurement)
            identity = _identity(section, card)
            if not issue and identity in seen:
                issue = "duplicate"
            if issue:
                issues.append(
                    dict(
                        section=section,
                        ref=ref,
                        reason=issue,
                        card=card,
                        original=seen.get(identity),
                    )
                )
                continue
            seen[identity] = ref
            usable.append((ref, card))
        limit = 3 if section in ("market", "patents") else 2
        if section == "competitors":
            tables = [row for row in usable if row[1]["kind"] == "В одной строке таблицы подбора"]
            limit = max(limit, min(3, len(tables)))
        if section in ("market", "demand"):
            selected[section] = _select(usable, section, limit)
        else:
            selected[section] = dict(usable[:limit])
    return selected, issues


# Each expression binds a physical quantity to a particular measurement.
# Do not choose the first number on a page or infer territory from language.
_NUMBER = r"(?P<count>\d{1,3}(?:[ ,]\d{3})+|\d+)"
_PATTERNS = {
    "shipments": r"\bshipments?\b[^.]{0,100}?\b(?:reaching|reached) (?:a record level of )?"
    + _NUMBER
    + r" units/year\b",
    "output": r"\bпредприятия выпустили " + _NUMBER + r" промышленных робот(?:а|ов)\b",
    "stock": r"\bпарк промышленных роботов (?:г\.|[^.;]){0,115}?составил " + _NUMBER + r" шт\.",
}


def physical_indicators(market):
    """Auditable one-quote readings. Never sum counts across scopes."""
    out = []
    for ref, card in market.items():
        if card.get("status") != "matched":
            continue
        tag = measure(card)
        if tag not in _PATTERNS:
            continue
        text = card["quote"].replace("\u00a0", " ").replace("\u202f", " ")
        years = set(re.findall(r"\b20\d{2}\b", text))
        if len(years) != 1 or re.search(
            r"\b(?:прогноз\w*|ожида\w*|планиру\w*|forecast\w*|expected|projected)\b", text, re.I
        ):
            continue
        hits = list(re.finditer(_PATTERNS[tag], text, re.I))
        if len(hits) != 1:
            continue
        raw = hits[0]["count"]
        if "," in raw and tag != "shipments":
            continue
        count = int(raw.replace(" ", "").replace(",", ""))
        if count > 10**12:
            continue
        out.append(
            dict(
                ref=ref,
                measure=LABELS[tag],
                year=years.pop(),
                count=f"{count:,}".replace(",", " "),
                unit="шт. в год" if tag == "shipments" else "шт.",
            )
        )
    return out
