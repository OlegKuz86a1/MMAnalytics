"""Slide fact extraction and independent verification through the local model."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from osint_agent.pitchdeck.llm import LocalLLMError, OllamaClient
from osint_agent.pitchdeck.models import DeckFact, FactStatus, Metric, Verdict
from osint_agent.pitchdeck.normalize import parse_value, parse_years, value_in_text

from .project_form import methodology

NO_TEXT = "(текстовый слой отсутствует, смотри изображение слайда)"
TEXT_ONLY_NOTE = "Изображение слайда недоступно, опирайся только на текст."

EXTRACT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "metric": {"type": "string", "enum": [m.value for m in Metric]},
                    "label": {"type": "string"},
                    "value": {"type": "string"},
                    "unit": {"type": "string"},
                    "period": {"type": "string"},
                    "entity": {"type": "string"},
                    "status": {"type": "string", "enum": [s.value for s in FactStatus]},
                    "quote": {"type": "string"},
                },
                "required": [
                    "metric",
                    "label",
                    "value",
                    "unit",
                    "period",
                    "entity",
                    "status",
                    "quote",
                ],
            },
        }
    },
    "required": ["facts"],
}

VERIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"verdict": {"type": "string", "enum": ["верно", "неверно", "неясно"]}},
    "required": ["verdict"],
}


_STATUS_RU = {
    FactStatus.fact: "достигнутое значение",
    FactStatus.forecast: "план или прогноз",
    FactStatus.target: "цель",
    FactStatus.unknown: "статус не указан",
}
_VERDICTS = {"верно": Verdict.correct, "неверно": Verdict.wrong, "неясно": Verdict.unsure}


def slide_text_for_prompt(text: str, input_mode: str) -> str:
    if input_mode == "image":
        return NO_TEXT
    return text.strip()[:6000] or NO_TEXT


def should_analyze(text: str, has_image: bool) -> bool:
    """Skip slides that cannot hold numbers: text without digits and no way to see an image."""
    return has_image or bool(re.search(r"\d", text))


_GENERIC_ENTITIES = {"компания", "компании", "стартап", "проект", "рынок", "нет", "-"}


def _clean(value: Any, limit: int = 300) -> str:
    return str(value or "").strip()[:limit]


def build_fact(raw: dict[str, Any], slide: int, index: int, slide_text: str) -> DeckFact | None:
    value = _clean(raw.get("value"), 60)
    if not re.search(r"\d", value):
        return None
    try:
        metric = Metric(raw.get("metric"))
    except ValueError:
        metric = Metric.other
    if metric == Metric.other:
        return None
    try:
        status = FactStatus(raw.get("status"))
    except ValueError:
        status = FactStatus.unknown
    unit = _clean(raw.get("unit"), 40)
    if unit and value.endswith(unit):
        unit = ""
    period = _clean(raw.get("period"), 40)
    parsed = parse_value(value, unit)
    return DeckFact(
        id=f"s{slide}-f{index}",
        slide=slide,
        metric=metric,
        label=_clean(raw.get("label"), 120),
        value_raw=value,
        unit_raw=unit,
        period_raw=period,
        entity=""
        if _clean(raw.get("entity"), 80).lower() in _GENERIC_ENTITIES
        else _clean(raw.get("entity"), 80),
        status=status,
        quote=_clean(raw.get("quote")),
        amount=parsed.amount,
        amount_high=parsed.amount_high,
        unit_kind=parsed.unit_kind,
        years=parse_years(period),
        value_in_text=value_in_text(value, slide_text),
    )


MIN_TEXT_LAYER = 40
RUNAWAY_MIN_FACTS = 10
RUNAWAY_MIN_GROUNDED = 0.2
RUNAWAY_MIN_REPEATS = 5
_LABELLED_MARKET = {Metric.market_tam: "TAM", Metric.market_sam: "SAM", Metric.market_som: "SOM"}


def _fix_metric(fact: DeckFact, slide_text: str) -> None:
    """Correct metric mix-ups the slide itself disproves."""
    label = _LABELLED_MARKET.get(fact.metric)
    if label and slide_text.strip() and label not in slide_text.upper():
        fact.metric = Metric.market_size
    if fact.metric == Metric.market_size and fact.unit_kind == "percent":
        fact.metric = Metric.market_share


def _split_rows(facts: list[DeckFact]) -> None:
    """Rows of one table share a metric and year; their labels tell them apart."""
    groups: dict[tuple, list[DeckFact]] = {}
    for fact in facts:
        if fact.years and not fact.entity:
            groups.setdefault((fact.metric, tuple(fact.years)), []).append(fact)
    for items in groups.values():
        if (
            len({f.label.strip().lower() for f in items}) > 1
            and len({f.value_raw for f in items}) > 1
        ):
            for fact in items:
                fact.entity = fact.label


def has_text_layer(slide_text: str) -> bool:
    return len(slide_text.strip()) >= MIN_TEXT_LAYER


def is_runaway(facts: list[DeckFact], slide_text: str) -> bool:
    """The model sometimes loops and invents a long list that the slide text does not contain."""
    if len(facts) < RUNAWAY_MIN_FACTS:
        return False
    repeats = Counter(f.value_raw for f in facts if not f.value_in_text)
    if repeats and max(repeats.values()) >= RUNAWAY_MIN_REPEATS:
        return True
    return (
        has_text_layer(slide_text)
        and sum(f.value_in_text for f in facts) / len(facts) < RUNAWAY_MIN_GROUNDED
    )


def assess_fact(fact: DeckFact, slide_text: str) -> None:
    """A number absent from a readable text layer needs review. Scans rely on the model check."""
    if fact.verdict in {Verdict.wrong, Verdict.unsure}:
        fact.needs_review = True
    elif has_text_layer(slide_text):
        fact.needs_review = not fact.value_in_text
    else:
        fact.needs_review = fact.verdict != Verdict.correct


def postprocess(facts: list[DeckFact], slide_text: str) -> list[DeckFact]:
    for fact in facts:
        _fix_metric(fact, slide_text)
    seen: dict[tuple, DeckFact] = {}
    unique = []
    for fact in facts:
        # A conflicting label on the same row is not a second observation.
        key = (
            fact.metric,
            fact.quote if fact.quote and fact.quote in slide_text else None,
            fact.unit_raw,
            fact.value_raw,
            tuple(fact.years) or fact.period_raw,
            fact.entity.lower(),
            fact.label.lower(),
        )
        if key not in seen:
            seen[key] = fact
            unique.append(fact)
        elif seen[key].status != fact.status:
            seen[key].status = FactStatus.unknown
            seen[key].review_note = "Модель дала разные статусы одному значению"
    _split_rows(unique)
    return unique


async def extract_slide(
    client: OllamaClient,
    slide: int,
    text: str,
    image: bytes | None,
    input_mode: str = "text+image",
) -> list[DeckFact]:
    use_image = image if input_mode != "text" else None
    note = "" if use_image else TEXT_ONLY_NOTE
    prompt = (
        methodology()
        .prompts["extract"]
        .format(text=slide_text_for_prompt(text, input_mode), note=note)
    )
    data = await client.chat_json(prompt, schema=EXTRACT_SCHEMA, image=use_image, max_tokens=6000)
    raw_facts = data.get("facts")
    if not isinstance(raw_facts, list):
        return []
    facts = [build_fact(r, slide, i, text) for i, r in enumerate(raw_facts) if isinstance(r, dict)]
    cleaned = [f for f in facts if f is not None]
    if is_runaway(cleaned, text):
        raise LocalLLMError("llm_runaway", "Модель выдала список чисел, которых нет на слайде")
    return postprocess(cleaned, text)


def describe_fact(fact: DeckFact) -> str:
    parts = [fact.label or fact.metric.value, f"{fact.value_raw} {fact.unit_raw}".strip()]
    if fact.period_raw:
        parts.append(f"период: {fact.period_raw}")
    if fact.entity:
        parts.append(f"относится к: {fact.entity}")
    parts.append(_STATUS_RU[fact.status])
    return "; ".join(parts)


async def verify_group(client, facts, text):
    """Check each observation against its own slide, falling back on missing verdicts."""
    import json

    from .discovery import fields

    result = []
    for start in range(0, len(facts), 8):
        batch = facts[start : start + 8]
        claims = {str(n): describe_fact(f) for n, f in enumerate(batch, 1)}
        votes = {}
        if len(batch) > 1:
            prompt = methodology().prompts["verify"].format(
                text=slide_text_for_prompt(text, "text"),
                fact=json.dumps(claims, ensure_ascii=False),
            )
            prompt += (
                "\nПроверь каждое утверждение независимо. Для каждого номера верни "
                "отдельное поле verdict по тексту слайда. Сохрани номера."
            )
            try:
                votes = await client.chat_json(
                    prompt, schema=fields(**dict.fromkeys(claims, VERIFY_SCHEMA)), max_tokens=210,
                )
            except LocalLLMError as exc:
                if exc.code != "llm_bad_json":
                    raise
        for n, fact in enumerate(batch, 1):
            row = votes.get(str(n))
            vote = _VERDICTS.get(str(row.get("verdict"))) if isinstance(row, dict) else None
            if vote is None:
                vote = await verify_fact(client, fact, text, None, "text")
            result.append(vote)
    return result


async def verify_fact(
    client: OllamaClient,
    fact: DeckFact,
    text: str,
    image: bytes | None,
    input_mode: str = "text+image",
) -> Verdict:
    use_image = image if input_mode != "text" else None
    prompt = (
        methodology()
        .prompts["verify"]
        .format(text=slide_text_for_prompt(text, input_mode), fact=describe_fact(fact))
    )
    data = await client.chat_json(prompt, schema=VERIFY_SCHEMA, image=use_image, max_tokens=30)
    return _VERDICTS.get(str(data.get("verdict", "")).strip().lower(), Verdict.unsure)
