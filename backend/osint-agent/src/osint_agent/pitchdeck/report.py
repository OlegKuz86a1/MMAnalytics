"""Construct a cited investment brief from independent readings and numeric checks."""

from __future__ import annotations

import asyncio
import re
from collections import defaultdict
from datetime import date

from .brief import SECTIONS, brief_key, read_brief
from .entities import extract_entities
from .layout import column_flags, read_columns
from .models import (
    DeckEntity,
    DeckSummary,
    FactStatus,
    FlagKind,
    Metric,
    RedFlag,
    Severity,
    Verdict,
)
from .normalize import value_in_text
from .project_form import methodology
from .red_flags import detect_red_flags

_PRIORITY = [
    Metric.investment_ask,
    Metric.equity,
    Metric.valuation,
    Metric.signed_contracts,
    Metric.pipeline,
    Metric.revenue,
    Metric.ebitda,
    Metric.net_profit,
    Metric.commission,
    Metric.growth_rate,
    Metric.headcount,
    Metric.market_tam,
    Metric.market_size,
]


def classify(f, slide):
    if f.verdict in {Verdict.wrong, Verdict.unsure}:
        f.review_note = "Повторная проверка не подтвердила соответствие слайду"
    elif f.verdict != Verdict.correct:
        f.review_note = "Нет повторной проверки"
    elif not value_in_text(f.value_raw, slide.text):
        f.review_note = "Число не найдено в тексте"
    elif f.years and not all(str(y) in slide.text for y in (f.years[0], f.years[-1])):
        f.review_note = "Период не найден"
    elif f.unit_kind == "percent" and "%" not in slide.text and "процент" not in slide.text.lower():
        f.review_note = "Единица измерения не подтверждена"
    if f.review_note or slide.ocr_used:
        f.needs_review = True
    if slide.ocr_used and not f.review_note:
        f.review_note = "Распознано с изображения. Сверьте с оригиналом"


def highlights(facts, slides, checks):
    by_number = {s.number: s for s in slides}
    seen, chosen = set(), []
    for metric in _PRIORITY:
        rows = [f for f in facts if f.metric == metric and f.verdict == Verdict.correct]
        rows.sort(
            key=lambda f: (f.needs_review, f.status != FactStatus.fact, -max(f.years, default=0))
        )
        for f in rows:
            if f.needs_review and not f.review_note.startswith("Распознано"):
                continue
            if f.slide in {c["slide"] for c in checks} and metric in {
                Metric.signed_contracts,
                Metric.pipeline,
            }:
                continue
            if metric in {Metric.revenue, Metric.ebitda, Metric.net_profit} and not f.years:
                continue
            if metric == Metric.growth_rate and not f.years:
                continue
            if metric == Metric.market_size and (
                not f.label or f.unit_kind not in {"USD", "EUR", "RUB"}
            ):
                continue
            if metric == Metric.valuation:
                key = f.label.casefold()
            elif metric == Metric.revenue:
                key = f.status
            else:
                key = ""
            if (metric, key) in seen:
                continue
            if by_number[f.slide].ocr_used and metric not in {
                Metric.market_size,
                Metric.growth_rate,
                Metric.headcount,
                Metric.commission,
                Metric.revenue,
            }:
                continue
            seen.add((metric, key))
            chosen.append(f.id)
    return chosen[:7]


def _roles(entities, checks, slides):
    by_name = defaultdict(list)
    for c in checks:
        role = "Подписан договор" if re.search("подписан|заключ", c["title"], re.I) else c["title"]
        for row in c["rows"]:
            by_name[(c["slide"], row["name"].casefold())].append(role)
            if not any(
                c["slide"] in e.slides
                and e.kind == "organization"
                and re.sub(r"^(?:ООО|АО|ПАО)\s+", "", e.text).strip('«»"').casefold()
                == row["name"].casefold()
                for e in entities
            ):
                entities.append(
                    DeckEntity(
                        kind="organization", text=row["name"], slides=[c["slide"]], mentions=1
                    )
                )
    for e in entities:
        if e.kind != "organization":
            continue
        name = re.sub(r"^(?:ООО|АО|ПАО)\s+", "", e.text).strip('«»"').casefold()
        for n in e.slides:
            if (n, name) in by_name:
                e.role = " · ".join(dict.fromkeys(by_name[n, name]))
                break
        if not e.role:
            for s in slides:
                if s.number not in e.slides:
                    continue
                m = re.search(
                    r"(заявитель проекта|инвестор(?:\s+\d+)?|юридического консультанта|"
                    r"соинвестор)[\s:–-]*" + re.escape(e.text),
                    s.text,
                    re.I,
                )
                if m:
                    e.role = {"юридического консультанта": "Юридический консультант"}.get(
                        m[1].lower(), m[1].capitalize()
                    )
                    break


def _scan_flags(slides):
    scanned = [s for s in slides if s.ocr_used]
    if not scanned:
        return []
    flags = []
    tables = [
        s.number
        for s in scanned
        if re.search(
            r"\b(?:dcf|ebitda?|gmv|financial cf|project cf|cash flow)\b|"
            r"финансов\w+ модел|денежн\w+ поток",
            s.text,
            re.I,
        )
        and len(re.findall(r"\d+", s.text)) >= 12
    ]
    if tables:
        flags.append(
            RedFlag(
                rule="scan_table",
                kind=FlagKind.coverage,
                severity=Severity.medium,
                title="Проверьте финансовые данные со сканов",
                detail="Сверьте периоды, единицы и знаки сумм с исходной таблицей.",
                slides=tables,
            )
        )
    past = [
        s.number
        for s in scanned
        if re.search("динамика роста|динамика выручки", s.text, re.I)
        and (years := re.findall(r"\b20\d\d\b", s.text))
        and max(map(int, years)) < date.today().year - 1
    ]
    if past:
        flags.append(
            RedFlag(
                rule="historical_growth",
                kind=FlagKind.coverage,
                severity=Severity.medium,
                title="Динамика относится к прошлым периодам",
                detail="Сверьте свежую помесячную выручку с планом.",
                slides=past,
            )
        )
    return flags


async def build_report(deck, path, client, *, reading=None):
    slides = deck.slides
    by_number = {s.number: s for s in slides}
    for f in deck.facts:
        classify(f, by_number[f.slide])
    checks, notes = await asyncio.to_thread(read_columns, path, slides)
    deck.checks = checks
    from . import identity_roles, report_schedule

    deck.entities = (
        await identity_roles.names_for(slides)
        if report_schedule.unified() else await asyncio.to_thread(extract_entities, slides)
    )
    _roles(deck.entities, checks, slides)
    deck.highlights = highlights(deck.facts, slides, checks)
    deck.red_flags = (
        detect_red_flags(deck.facts, slides) + column_flags(checks) + _scan_flags(slides)
    )
    deck.red_flags.sort(
        key=lambda f: [Severity.high, Severity.medium, Severity.low].index(f.severity)
    )
    policy = methodology()
    insights, issues = (
        reading if reading is not None else await read_brief(client, slides, policy=policy)
    )
    if not issues and reading is None:
        deck.brief_key = brief_key(slides, client, policy)
    deck.insights = [
        i
        for i in insights
        if i.slide in by_number
        and i.evidence
        and i.evidence in " ".join(by_number[i.slide].text.replace("", " ").split())
    ]
    deck.limitations = list(dict.fromkeys(deck.limitations + notes + issues))
    return refresh_brief(deck)


def refresh_brief(deck):
    """Rebuild the cited brief without re-running OCR or changing reviewed financial facts."""
    by_number = {s.number: s for s in deck.slides}
    deck.topics = {SECTIONS[i.section]: [i.slide] for i in deck.insights if i.section in SECTIONS}
    for i in deck.insights:
        i.ocr = by_number[i.slide].ocr_used
    primary = [
        i
        for i in deck.insights
        if i.section in ("description", "product", "buyers", "business", "demand")
    ]
    if not primary:
        primary = deck.insights[:2]
    if primary:
        deck.summary = DeckSummary(
            generated_by="llm", text=" ".join(i.text.rstrip(".") + "." for i in primary)
        )
    else:
        deck.summary = DeckSummary(
            generated_by="template",
            text="Недостаточно данных для подтверждённой сводки.",
        )
    deck.report_version = 2
    return deck
