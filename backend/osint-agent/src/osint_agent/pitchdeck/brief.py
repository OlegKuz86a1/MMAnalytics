"""Use the same evidence protocol for the brief, report and chat."""

from __future__ import annotations

from .llm import LocalLLMError
from .models import Insight
from .project_form import FORM_CONFIG, fingerprint, methodology
from .reader import accepted, audit, uncertain_order, verified_text, windows
from .reader import passages as document_passages

SECTIONS = FORM_CONFIG["brief"]


def passages(slides):
    pages = [
        dict(number=s.number, ocr=s.ocr_used, text=" ".join(s.text.replace("", " ").split()))
        for s in slides
    ]
    return list(document_passages(dict(name="", pages=pages)))


async def read_brief(client, slides, *, policy=None):
    policy = policy or methodology()
    found = {}
    issues = []
    scans = {s.number for s in slides if s.ocr_used}
    for batch in windows(passages(slides)):
        try:
            rows = await accepted(client, policy.prompts["brief"], batch, SECTIONS, policy=policy)
        except LocalLLMError:
            issues.append("Не удалось проверить часть обзора. Непроверенные выводы пропущены.")
            continue
        for key, row in rows:
            found.setdefault(
                key,
                Insight(
                    section=key,
                    slide=row["part"],
                    evidence=row["quote"],
                    text=row["text"],
                    ocr=row["part"] in scans,
                ),
            )
    try:
        return await approve(client, [found[k] for k in SECTIONS if k in found], policy), issues
    except LocalLLMError:
        return [], [*issues, "Не удалось проверить сводку. Непроверенные выводы пропущены."]


def brief_key(slides, client, policy):

    return fingerprint(
        [
            getattr(client, "model", "default"),
            passages(slides),
            SECTIONS,
            FORM_CONFIG["brief_criteria"],
            *[policy.prompts[k] for k in ("brief", "read", "judge", "brief_review")],
        ]
    )


async def approve(client, candidates, policy):
    if not candidates:
        return []
    rows = [(x.section, dict(quote=x.evidence, text=x.text, insight=x)) for x in candidates]
    approved = await audit(client, rows, SECTIONS, policy, "", prompt="brief_review")
    return [r["insight"] for _, r in approved if not uncertain_order(r["text"], r["quote"])]


async def report_brief(client, result, folder, grouped, policy, progress):
    from .documents import load, store
    from .models import Slide

    slides = [Slide.model_validate(s) for s in result["slides"]]
    key = brief_key(slides, client, policy)
    path = folder / ("brief-" + key + ".json")
    if result.get("brief_key") == key:
        rows = result["insights"]
    else:
        rows = load(path, None)
        if rows is None:
            progress("Проверяю краткую сводку")
            insights, issues = await read_brief(client, slides, policy=policy)
            if issues:
                raise LocalLLMError("llm_bad_json", "Не удалось проверить сводку.")
            rows = [i.model_dump() for i in insights]
            store(path, rows)
    # Backfill only with audited evidence from the primary file, never web snippets.
    sources = {(p["part"], p["quote"]) for p in passages(slides)}
    found = {
        row["section"]: row
        for row in rows
        if (row["slide"], row["evidence"]) in sources
        and not uncertain_order(row["text"], row["evidence"])
        and verified_text(row["text"], row["evidence"])
    }
    scans = {s.number for s in slides if s.ocr_used}
    for topic, keys in FORM_CONFIG["brief_fallback"].items():
        if topic in found:
            continue
        match = next(
            (row for k in keys for row in grouped.get(k, []) if not row.get("public")), None
        )
        if match:
            found[topic] = Insight(
                section=topic,
                slide=match["part"],
                evidence=match["quote"],
                text=match["text"],
                ocr=match["part"] in scans,
            ).model_dump()
    return [found[k] for k in SECTIONS if k in found]
