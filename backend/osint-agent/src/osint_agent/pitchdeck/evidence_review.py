"""A short, sourced reading list. Never score readiness or infer risk from missing data."""

from ..research.memo_sources import source_url
from .documents import locator
from .project_form import QUESTIONS
from .reader import normalize_quote, passages, verified_text

# Each line points to an answer in the fund form. The headings come from that form.
# Keep separate places for readiness, actual testing and reported risks.
GROUPS = (
    ("technology", ("tests", "near", "acts")),
    ("technology", ("prototype", "ready", "cert", "methods", "process", "more")),
    ("risk", ("techrisk", "unknowns", "industrial")),
    ("risk", ("cases", "competition", "money", "prices", "law", "otherRisk")),
)


def _answers(grouped, docs):
    fragments = {
        (p["file"], p["part"], p["place"], p["quote"]): p for doc in docs for p in passages(doc)
    }
    answers = {}
    for _, keys in GROUPS:
        for key in keys:
            for a in grouped.get(key, []):
                if a.get("public") or a.get("url"):
                    continue
                source = fragments.get(tuple(a.get(k) for k in ("file", "part", "place", "quote")))
                if source and verified_text(a.get("text"), source["quote"]):
                    answers.setdefault(key, []).append((a["text"], source))
    return answers


def _comparisons(primary, verification):
    pages = {p["number"]: p for p in primary["pages"]}
    for row in verification.get("rows", []):
        if row.get("kind") not in {"review", "plan", "scope"}:
            continue
        if not all(row.get(k) for k in ("title", "slides", "links", "deck", "external")):
            continue
        if any(type(n) is not int or n not in pages for n in row["slides"]):
            continue
        links = {}
        for link in row["links"]:
            url = source_url(link.get("url") or "")
            if not url:
                break
            links[url] = dict(
                url=url, label=link.get("label") or url, place=verification.get("checked", "")
            )
        else:
            local = [
                dict(
                    file=primary["name"],
                    part=n,
                    place=locator(primary["name"], n, pages[n]["text"]),
                )
                for n in dict.fromkeys(row["slides"])
            ]
            yield dict(
                kind="comparison",
                title=row["title"],
                text=f"Документ — {row['deck']}\nВнешние сведения — {row['external']}",
                note=row.get("note", ""),
                sources=[*local, *links.values()],
            )


def highlights(grouped, docs, verification):
    """Use only the current documents and the verification already bound to this project."""
    answers = _answers(grouped, docs)
    items = []
    seen = set()
    for kind, keys in GROUPS:
        for key in keys:
            candidates = answers.get(key, [])
            text = next((t for t, _ in candidates if normalize_quote(t) not in seen), None)
            if not text:
                continue
            seen.add(normalize_quote(text))
            sources = [source for t, source in candidates if t == text]
            note = ""
            if key in {"tests", "near"} and "acts" not in answers:
                note = "Сверьте результат с протоколом испытаний и критериями приёмки."
            elif kind == "risk" and not grouped.get("mitigation"):
                note = "Уточните, как команда снижает этот риск и кто за это отвечает."
            items.append(
                dict(kind=kind, title=QUESTIONS[key], text=text, note=note, sources=sources)
            )
            break
    if docs and verification:
        for item in _comparisons(docs[0], verification):
            if item["text"] not in seen:
                items.append(item)
                seen.add(item["text"])
    return items
