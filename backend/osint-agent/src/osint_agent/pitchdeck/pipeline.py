"""End-to-end analysis of one deck."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from pathlib import Path

from osint_agent.pitchdeck.entities import extract_entities
from osint_agent.pitchdeck.extract import assess_fact, extract_slide, should_analyze, verify_fact
from osint_agent.pitchdeck.ingest import RawSlide, read_deck
from osint_agent.pitchdeck.llm import LocalLLMError, OllamaClient
from osint_agent.pitchdeck.models import DeckAnalysis, DeckFact, Slide
from osint_agent.pitchdeck.red_flags import detect_red_flags
from osint_agent.pitchdeck.report import build_report
from osint_agent.pitchdeck.summary import build_summary

ProgressCallback = Callable[[int, int], Awaitable[None]]


async def analyze_slide(
    client: OllamaClient,
    raw: RawSlide,
    *,
    input_mode: str = "text+image",
    verify: bool = True,
) -> list[DeckFact]:
    facts = await extract_slide(client, raw.number, raw.text, raw.image_png, input_mode)
    from . import report_schedule
    from .extract import verify_group

    grouped = verify and input_mode == "text" and len(facts) > 1 and report_schedule.enabled()
    votes = await verify_group(client, facts, raw.text) if grouped else []
    for i, fact in enumerate(facts):
        if grouped:
            fact.verdict = votes[i]
        elif verify:
            fact.verdict = await verify_fact(client, fact, raw.text, raw.image_png, input_mode)
        assess_fact(fact, raw.text)
        if raw.ocr_used:
            fact.needs_review = True
    return facts


async def analyze_deck(
    path: Path,
    client: OllamaClient,
    *,
    filename: str = "",
    input_mode: str = "text+image",
    progress: ProgressCallback | None = None,
    raw_slides: list[RawSlide] | None = None,
) -> DeckAnalysis:
    raws = raw_slides if raw_slides is not None else read_deck(path)
    if input_mode == "text" and not any(r.text.strip() for r in raws):
        raise LocalLLMError("no_text", "Не удалось прочитать текст. Проверьте качество скана.")
    slides: list[Slide] = []
    facts: list[DeckFact] = []
    failed = 0
    from . import report_schedule, review_parallel

    completed = 0

    async def read(raw):
        nonlocal completed
        rows = []
        slide = Slide(
            number=raw.number,
            text=raw.text,
            ocr_used=raw.ocr_used,
            has_image=raw.image_png is not None,
        )
        if should_analyze(raw.text, input_mode != "text" and raw.image_png is not None):
            try:
                rows = await analyze_slide(client, raw, input_mode=input_mode)
            except LocalLLMError as exc:
                if exc.code == "llm_unavailable":
                    raise
                slide.error = exc.code
        else:
            slide.skipped = True
        completed += 1
        if progress:
            await progress(completed, len(raws))
        return slide, rows

    if report_schedule.enabled() and input_mode == "text":
        results = await review_parallel.ordered(raws, read)
    else:
        results = [await read(raw) for raw in raws]
    for slide, rows in results:
        failed += int(bool(slide.error))
        slides.append(slide)
        facts.extend(rows)
    if raws and failed == len(raws):
        raise LocalLLMError("llm_bad_json", "Модель не смогла обработать ни один слайд")

    limitations = []
    if input_mode == "text":
        limitations.append(
            "Модель получила текст. Графики без подписанных значений требуют ручной проверки."
        )
        empty = [str(r.number) for r in raws if not r.text.strip()]
        if empty:
            limitations.append("Нет текста на страницах " + ", ".join(empty))
    ocr = [str(r.number) for r in raws if r.ocr_used]
    if ocr:
        limitations.append(
            "Автоматически распознан текст на страницах "
            + ", ".join(ocr)
            + ". Сверьте цифры с оригиналом."
        )
    if failed:
        limitations.append(f"Не обработано слайдов: {failed}.")
    without_image = sum(1 for raw in raws if raw.image_png is None)
    if without_image and input_mode != "text":
        limitations.append(
            "Для PPTX слайды не отрисовываются: анализ идёт по тексту, таблицам и данным диаграмм. "
            "Экспортируйте файл в PDF, чтобы модель видела изображения."
        )
    if slides and not any(s.text.strip() for s in slides):
        limitations.append("В файле нет текстового слоя: организации и люди не извлекались.")
    if input_mode == "text":
        deck = DeckAnalysis(
            filename=filename or path.name,
            slide_count=len(raws),
            slides=slides,
            facts=facts,
            model=client.model,
            input_mode=input_mode,
            limitations=limitations,
        )
        return await build_report(deck, path, client)
    entities = await asyncio.to_thread(extract_entities, slides)
    flags = detect_red_flags(facts, slides)
    summary = await build_summary(client, slides, facts, flags)
    return DeckAnalysis(
        filename=filename or path.name,
        slide_count=len(raws),
        slides=slides,
        facts=facts,
        entities=entities,
        red_flags=flags,
        summary=summary,
        model=client.model,
        input_mode=input_mode,
        limitations=limitations,
    )
