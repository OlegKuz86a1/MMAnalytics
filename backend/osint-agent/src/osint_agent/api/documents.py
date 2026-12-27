"""Private project workspaces, accessible through the original analysis UUID."""

import asyncio
import json
import os
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from osint_agent import analysis_profile as profile
from osint_agent import event_log

from ..pitchdeck import (
    checkpoints,
    company_knowledge,
    identity_review,
    investment,
    investment_sections,
    orchestrator,
    workflow,
)
from ..pitchdeck import documents as d
from ..pitchdeck import project as p
from ..pitchdeck.ingest import DeckReadError
from ..pitchdeck.llm import LocalLLMError
from ..pitchdeck.project_export import export
from ..pitchdeck.project_form import QUESTIONS
from ..research import search_routes
from . import pitchdeck as api

router = APIRouter(prefix="/api/v1/pitchdeck/projects", tags=["documents"])
busy = {}
_upload = asyncio.Semaphore(1)
_model = asyncio.Semaphore(1)
Files = Annotated[list[UploadFile], File(...)]


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=1500)


class Note(BaseModel):
    text: str = Field(max_length=2500)
    version: int = Field(ge=1)


def local():
    if (
        not api.workspace_inference()
        and not os.environ.get("PITCHDECK_LOCAL_API")
        and api.settings.pitchdeck_allow_remote_llm
    ):
        raise HTTPException(503, "Для документов нужна локальная модель.")
    return api.build_client()


@contextmanager
def lock(aid, msg):
    if aid in busy or api.checking(aid):
        raise HTTPException(409, "В этом чате уже идёт обработка.")
    busy[aid] = msg
    try:
        yield
    finally:
        busy.pop(aid, None)


async def context(key):
    rec = await api.get_analysis(key)
    if not rec.get("result") or rec["status"] != "done":
        raise HTTPException(409, "Дождитесь разбора основного документа.")
    repo = api.get_repository()
    return rec, repo.folder(rec["id"]), await asyncio.to_thread(d.documents, repo, rec)


async def incoming(files, existing):
    if not files or len(existing) + len(files) > d.MAX_FILES:
        raise HTTPException(413, "Допускается до 6 документов в одном чате.")
    data = []
    size = sum(x["size"] for x in existing)
    for f in files:
        name = d.clean(Path((f.filename or "").replace(chr(92), "/")).name)
        if len(name) > 200 or Path(name).suffix.lower() not in (*d.EXTS, ".pdf"):
            raise HTTPException(415, "Выберите PDF, PPTX, DOCX или XLSX с именем до 200 символов.")
        data_bytes = await f.read(d.MAX_FILE + 1)
        size += len(data_bytes)
        if len(data_bytes) > d.MAX_FILE or size > d.MAX_BYTES:
            raise HTTPException(413, "До 25 МБ на файл и до 60 МБ на чат.")
        data.append((name, data_bytes))
    try:
        docs, raw = await asyncio.to_thread(d.prepare, existing, data)
    except DeckReadError as exc:
        raise HTTPException(422, str(exc)) from exc
    return docs, data, raw


@router.post("", status_code=202)
async def create(
    files: Files,
    request: Request,
    analysis_model: Annotated[str, Form()] = profile.LOCAL,
    cloud_consent: Annotated[str, Form()] = "",
    search_provider: Annotated[str, Form()] = "",
):
    if search_provider:
        if search_provider not in search_routes.PROVIDERS:
            raise HTTPException(422, "Выберите поисковый сервис из списка.")
        if not api.v.configured_search()[search_provider]:
            raise HTTPException(503, "Поиск не настроен. Выберите другой сервис.")
    if analysis_model not in (profile.LOCAL, profile.CLOUD):
        raise HTTPException(422, "Выберите доступную модель.")
    if analysis_model == profile.CLOUD:
        if cloud_consent != "yes":
            raise HTTPException(422, "Подтвердите передачу обезличенных признаков в GigaChat.")
        if (
            api.workspace_inference()
            or getattr(request.app.state, "standalone_registry", False)
            or not await profile.available()
        ):
            raise HTTPException(503, "GigaChat недоступна для этого проекта.")
    async with _upload:
        if not api.workspace_inference() and api._gate.locked():
            raise HTTPException(409, "Дождитесь окончания разбора предыдущего документа.")
        docs, data, raw = await incoming(files, [])
        client = local()
        repo = api.get_repository()
        name, content = data[0]
        aid = None
        try:
            if not (await client.health()).get("model_installed"):
                raise HTTPException(503, "Модель недоступна на сервере.")
            if analysis_model == profile.CLOUD and not isinstance(client, api.LocalTextClient):
                raise HTTPException(503, "Для предварительной проверки нужна локальная Qwen4.")
            aid = repo.create(name, Path(name).suffix.lower(), content)
            if search_provider:
                d.store(repo.folder(aid) / search_routes.FILE, search_provider)
            if analysis_model == profile.CLOUD:
                profile.approve(repo.folder(aid))
            if len(data) > 1:
                d.save_extras(repo.folder(aid), docs, data[1:])
            if not getattr(request.app.state, "standalone_registry", False):
                workflow.request_report(repo.folder(aid))
            event_log.bind_project(aid)
            if repo.jobs:
                await client.aclose()
                repo.jobs.submit(aid, "analysis")
            else:
                task = asyncio.create_task(api.run_analysis(aid, repo, client, raw))
                api._tasks.add(task)
                task.add_done_callback(api._tasks.discard)
        except Exception as exc:
            await client.aclose()
            if aid:
                repo.delete(aid)
            if isinstance(exc, LocalLLMError):
                raise HTTPException(503, exc.message) from exc
            raise
        log_uploads(docs)
        return dict(id=aid, status="queued")


def log_uploads(docs):
    for doc in docs:
        event_log.document("document.upload", "project.attach", sha=doc.get("sha"),
                           size=doc.get("size"), name=doc.get("name"))


def analyst_report(report):
    """Keep the internal editorial review and old system prompts out of all analyst exports."""
    if not report:
        return report
    sections = [
        {**section, "note": ""}
        if any(field["id"] == "focus" for field in section["fields"])
        else section
        for section in report.get("sections", [])
    ]
    def public_section(value):
        return {k: v for k, v in value.items() if k != "benchmark"}

    view = {**public_section(report), "sections": sections}
    view.pop("slide_reading", None)
    view.pop("editorial", None)
    view.pop("underwriting", None)
    view.pop("agent_review", None)
    view.pop("chapter_research", None)
    view.pop("market_lens", None)
    view.pop("field_review", None)
    view.pop("chart_totals", None)
    view.pop("team_cards", None)
    view.pop("final_audit", None)
    view.pop("depth_review", None)
    view.pop("supplier_sources", None)
    view.pop("team_sources", None)
    if isinstance(view.get("intelligence"), dict):
        view["intelligence"] = {k:v for k,v in view["intelligence"].items() if k != "review_sources"}
    if isinstance(view.get("finance"), dict):
        view["finance"] = public_section(view["finance"])
    if isinstance(view.get("investment"), dict):
        investment_view = public_section(view["investment"])
        for field in ("analysis", "finance"):
            if isinstance(investment_view.get(field), dict):
                investment_view[field] = public_section(investment_view[field])
        view["investment"] = investment_view
    return view


@router.get("/{key}")
async def session(key: str):
    key = api._valid_id(key)
    rec, folder, docs = await context(key)
    report = d.load(folder / "summary.json", None)
    stale = bool(report and not p.matches_snapshot(report, docs, rec.get("verification")))
    if report and not stale and "source_notes" not in report:
        report["source_notes"] = p.source_notes(rec.get("verification"))
    from ..pitchdeck import eis_index, eis_summary

    if report and not stale and not report.get("finance_only") and rec.get("verification"):
        check = rec["verification"]
        report["company_check"] = {
            k: check.get(k) for k in ("company", "registry", "profile", "slides", "binding",
                "binding_url", "ogrn", "years", "checked", "registry_record",
                "related_entities", "rows", "product_owner", "maker")
        }
    if report and not stale and report.get("intelligence"):
        report["eis_summary"] = eis_summary.summarize(report["intelligence"], report.get("date"))
    # Only the portal seeds a saved, explicitly fictional edition. A new
    # document or a regenerated report goes through the usual analysis.
    sample = bool(report and report.get("sample") and os.getenv("MMA_DEMO_SPACE") == "1")
    if report and not stale and not sample and not report.get("finance_only") and (
        not report.get("comparison") or report.get("underwriting")
    ):
        report["investment"] = investment.compose(
            report, rec["result"], docs, folder,
            archived=report.get("methodology") == p.methodology().before_editor,
        )
        if report.get("comparison") and not (
            ((report["investment"] or {}).get("memo") or {}).get("automatic")
        ):
            report.pop("investment", None)
        if report.get("investment") and report.get("finance"):
            report["investment"]["finance"] = report["finance"]

    if report and not stale:
        from ..pitchdeck import visual_evidence
        reading = visual_evidence.load(folder, report, docs)
        if reading:
            visual_evidence.add_to_report(report, reading)
    if report and not stale and not report.get("finance_only"):
        identity_review.view(folder, rec["result"], rec.get("verification"), report)
    if report and not stale and (folder / company_knowledge.FILE).is_file():
        report["knowledge_id"] = key
    return dict(
        archive_batches=await asyncio.to_thread(eis_index.coverage) if report else None,
        files=d.manifest(docs),
        messages=d.load(folder / "messages.json", []),
        report=analyst_report(report),
        state=busy.get(key, "") or ("Сверяем сведения" if api.checking(key) else ""),
        building=key in busy and (folder / "report-pending.json").is_file(),
        error=d.load(folder / "project-error.json", ""),
        stale=stale,
    )


class IdentitySelection(BaseModel):
    revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    inn: str = Field(pattern=r"^(?:[0-9]{10})?$")


@router.post("/{key}/recipient")
async def select_recipient(key: str, choice: IdentitySelection):
    import httpx

    key = api._valid_id(key)
    with lock(key, "Сверяем реквизиты"):
        rec, folder, docs = await context(key)
        summary = d.load(folder / "summary.json", {})
        if (not summary or summary.get("finance_only")
                or not p.matches_snapshot(summary, docs, rec.get("verification"))):
            raise HTTPException(409, "Изменились материалы проекта. Обновите отчёт.")
        event_log.bind_project(key)
        try:
            with event_log.observe("stage.check", "company.recipient"):
                return await identity_review.decide(
                    folder, rec["result"], rec.get("verification"), summary,
                    choice.revision, choice.inn, api.v.credentials()["CHECKO_API_KEY"],
                )
        except (ValueError, KeyError, httpx.HTTPError):
            raise HTTPException(
                409, "Выбор не сохранён. Обновите отчёт и проверьте реквизиты в Чеко."
            ) from None


def attachment(docs, number, sha):
    if not 1 <= number <= len(docs):
        raise HTTPException(404, "Документ не найден.")
    doc = docs[number - 1]
    if sha is not None and doc["sha"] != sha:
        raise HTTPException(409, "Список документов изменился. Откройте чат заново.")
    return doc


def original_path(folder, doc, number):
    name = "deck" if number == 1 else doc["sha"]
    return folder / (name + Path(doc["name"]).suffix.lower())


@router.get("/{key}/files/{number}")
async def original(key: str, number: int, sha: str | None = None):
    _, folder, docs = await context(key)
    doc = attachment(docs, number, sha)
    event_log.bind_project(key)
    event_log.document("document.read", "project.original", sha=doc.get("sha"),
                       size=doc.get("size"), name=doc.get("name"))
    return FileResponse(
        original_path(folder, doc, number),
        filename=doc["name"],
        media_type="application/octet-stream",
    )


def text_preview(doc):
    return dict(
        pages=[
            dict(label=d.locator(doc["name"], p["number"], p["text"]), text=p["text"])
            for p in doc["pages"]
        ]
    )


@router.post("/preview")
async def preview_upload(files: Files):
    """Office preview uses temporary files only. No chat, LLM or external requests."""
    if len(files) != 1 or Path(files[0].filename or "").suffix.lower() not in d.EXTS:
        raise HTTPException(415, "Выберите один файл Word, Excel или PowerPoint.")
    async with _upload:
        docs, _, _ = await incoming(files, [])
        doc = docs[0]
        event_log.document(
            "document.upload", "project.preview.temporary", sha=doc["sha"],
            size=doc["size"], name=doc["name"],
        )
        return text_preview(doc)


@router.get("/{key}/files/{number}/preview")
async def preview_saved(key: str, number: int, sha: str):
    _, _, docs = await context(key)
    doc = attachment(docs, number, sha)
    event_log.bind_project(key)
    event_log.document(
        "document.read", "project.preview", sha=doc["sha"],
        size=doc["size"], name=doc["name"],
    )
    return text_preview(doc)


def _needs_deck_analysis(rec, folder):
    """Only imported financial previews have a text-only placeholder in place of a deck."""
    return (
        (rec.get("result") or {}).get("report_version", 1) < 2
        and d.load(folder / "summary.json", {}).get("finance_only") is True
    )


async def _complete_deck(key, rec, client):
    """Keep the saved preview readable until the normal analysis succeeds."""
    repo = api.get_repository()
    busy[key] = "Готовлю исходный документ для полного анализа"

    async def progress(done, total):
        busy[key] = f"Проверяю основной документ · {done} из {total}"

    async with api._gate:
        path = repo.deck_path(key)
        if not path:
            raise DeckReadError("Не найден основной документ.")
        reader = d.read_office if path.suffix in (".xlsx", ".docx") else d.read_original
        raw = await asyncio.to_thread(reader, path)
        for slide in raw:
            if slide.image_png:
                repo.slide_path(key, slide.number).write_bytes(slide.image_png)
        result = await api.analyze_deck(
            path, client, filename=rec["filename"], raw_slides=raw,
            input_mode="text", progress=progress,
        )
        if result.report_version < 2:
            raise DeckReadError("Не завершён полный анализ документа.")
        verify = api.auto_enabled()
        # The result and the check intent commit together. The report intent stays on
        # disk until run_check calls continue_report, including after a service restart.
        repo.set_done(key, result, verify=verify)
        if verify:
            api.schedule_check(repo, key)
        return verify


async def _add_finance(key, folder, report, docs, client):
    try:
        from ..pitchdeck import finance

        busy[key] = "Проверяю финансовые показатели и сценарии"
        paths = [original_path(folder, doc, i) for i, doc in enumerate(docs, 1)]
        block = await finance.prepare(
            folder, docs, client, [path if path.is_file() else None for path in paths]
        )
        if isinstance(block, dict) and block:
            # A malformed optional result must not prevent the main snapshot from saving.
            json.dumps(block, allow_nan=False)
            report["finance"] = block
    except Exception as exc:
        event_log.emit("stage.check", "project.finance", "failure", error_code=type(exc).__name__)
        api.logger.warning("project_finance_failed", reason=type(exc).__name__)


@event_log.tracked("report.generate", "project.summary")
async def generate(key, rec, folder, docs):
    client = None
    try:
        if rec is None:
            rec, folder, docs = await context(key)
        async with _model:
            client = local()
            if _needs_deck_analysis(rec, folder):
                with profile.scope(folder):
                    cancelled = await _complete_deck(key, rec, client)
                if cancelled:
                    event_log.cancelled()
                    return
                rec, folder, docs = await context(key)
            def notify(label):
                busy[key] = label

            for doc in docs:
                event_log.document("document.read", "project.summary.input", sha=doc.get("sha"),
                                   size=doc.get("size"), name=doc.get("name"))
            async with orchestrator.session(folder, rec, docs, client, notify) as (job, progress):
                from ..pitchdeck import report_schedule

                async def core():
                    return await orchestrator.core(rec, folder, docs, client, progress)

                async def assess(target):
                    async def theses():
                        progress("Проверяем инвестиционные тезисы по документам")
                        with checkpoints.measure("sections"):
                            await investment_sections.prepare(folder, target, docs, client, progress)

                    async def finances():
                        progress("Проверяем финансовые показатели и сценарии")
                        with checkpoints.measure("finance"):
                            await _add_finance(key, folder, target, docs, client)

                    if report_schedule.slots() > 1:
                        await report_schedule.joined(theses(), finances())
                    else:
                        await theses()
                        await finances()
                    return target

                if report_schedule.sharing(client, docs) and report_schedule.slots() > 1:
                    report, extras = await report_schedule.collect(core, lambda: assess({}))
                    report.update(extras)
                else:
                    report = await core()
                    if folder.exists():
                        await assess(report)
                if not folder.exists():
                    event_log.cancelled()
                    return
                knowledge = None
                if report.get("finance_only") or report.get("comparison"):
                    await orchestrator.visual_stage(folder, report, docs, rec, client, progress)
                if not report.get("finance_only") and not report.get("comparison"):
                    paths = [original_path(folder, doc, i) for i, doc in enumerate(docs, 1)]
                    packet = await orchestrator.investigate(client, rec, docs, report, paths, progress)
                    if report.get("revision") and rec.get("result") and folder.exists():
                        progress("Сохраняем источники и выводы по компании")
                        knowledge = await asyncio.to_thread(
                            company_knowledge.prepare, folder, rec, docs, report, packet
                        )
                if folder.exists():
                    with checkpoints.measure("summary"):
                        await investment.prepare_fallback(
                            folder, report, docs, client, rec.get("verification")
                        )
                    progress("Публикуем отчёт")
                    def unchanged():
                        if api.workspace_inference() and not api.get_repository().jobs.unchanged(key):
                            return False
                        if not rec.get("result") or not report.get("revision"):
                            return True
                        repo = api.get_repository()
                        latest = repo.get(key)
                        if not latest or not latest.get("result"):
                            return False
                        current = api.v.read_bound(folder, latest["result"]) if api.usable_verification(latest) else None
                        return p.matches_snapshot(report, d.documents(repo,latest), current)

                    await asyncio.to_thread(orchestrator.publish, job, folder, report, knowledge,
                                            check=unchanged)
                    workflow.finish(folder)
                else:
                    event_log.cancelled()
    except orchestrator.IncompleteResearch:
        event_log.failed("incomplete_research")
        if folder.exists():
            d.store(folder / "project-error.json",
                    "Сверка разделов прервалась. Запустите подготовку отчёта ещё раз. "
                    "Готовые этапы сохранены.")
            workflow.finish(folder)
    except checkpoints.Superseded:
        event_log.cancelled()
        api.logger.warning("report_inputs_changed")
    except Exception as exc:
        event_log.failed(exc)
        if (
            api.workspace_inference()
            and isinstance(exc, LocalLLMError)
            and exc.code == "llm_unavailable"
        ):
            raise
        api.logger.warning("project_form_failed", reason=type(exc).__name__)
        if folder.exists():
            d.store(
                folder / "project-error.json",
                "Не удалось завершить проверку. Повторите подготовку отчёта. Данные сохранены.",
            )
            workflow.finish(folder)
    finally:
        busy.pop(key, None)
        if client:
            await client.aclose()


def start(key, rec, folder, docs):
    if key in busy or api.checking(key):
        raise HTTPException(409, "Дождитесь окончания обработки проекта.")
    workflow.request_report(folder)
    event_log.bind_project(key)
    if api.workspace_inference():
        api.get_repository().jobs.submit(key, "report", workflow.pending(folder)["version"])
    busy[key] = "Отчёт в очереди"
    event_log.emit("report.generate", "project.summary", "queued")
    if api.workspace_inference():
        return
    task = asyncio.create_task(generate(key, rec, folder, docs))
    api._tasks.add(task)
    task.add_done_callback(api._tasks.discard)


def continue_report(repo, key):
    """Called after reading, after registry checks, and on service restart."""
    folder = repo.folder(key)
    if key in busy or api.checking(key):
        return
    intent = workflow.pending(folder)
    if not intent:
        return
    rec = repo.get(key)
    if repo.jobs and rec and rec["status"] in ("queued", "running"):
        return
    if not rec or rec["status"] != "done":
        workflow.finish(folder)
        return
    if (
        intent.get("after_check") and rec.get("verification_state") in ("failed", "review")
        and (folder / "summary.json").exists()
        and not _needs_deck_analysis(rec, folder)
    ):
        # Keep the last complete report while the analyst resolves identity or a failed check.
        workflow.finish(folder)
        return
    start(key, None, folder, None)


@router.post("/{key}/files")
async def attach(key: str, files: Files):
    key = api._valid_id(key)
    async with _upload:
        with lock(key, "Читаю вложения"):
            rec, folder, existing = await context(key)
            docs, data, _ = await incoming(files, existing)
            d.save_extras(folder, docs, data)
            event_log.bind_project(key)
            log_uploads(docs[len(existing):])
        refresh = (folder / "summary.json").exists()
        if refresh:
            start(key, rec, folder, docs)
        return dict(files=d.manifest(docs), refresh=refresh)


@router.delete("/{key}/files/{number}")
async def detach(key: str, number: int, sha: str):
    key = api._valid_id(key)
    with lock(key, "Убираю вложение"):
        rec, folder, docs = await context(key)
        doc = attachment(docs, number, sha)
        if number == 1:
            raise HTTPException(409, "Основной документ связан с проверкой стартапа и чатом.")
        remaining = [*docs[: number - 1], *docs[number:]]
        d.store(folder / "extra.json", remaining[1:])
        try:
            original_path(folder, doc, number).unlink(missing_ok=True)
        except OSError as exc:
            d.store(folder / "extra.json", docs[1:])
            raise HTTPException(500, "Файл не удалось удалить.") from exc
        refresh = (folder / "summary.json").exists()
    if refresh:
        start(key, rec, folder, remaining)
    return dict(files=d.manifest(remaining), refresh=refresh)


@router.post("/{key}/report", status_code=202)
async def report(key: str):
    key = api._valid_id(key)
    with lock(key, "Готовлю материалы"):
        rec, folder, docs = await context(key)
    start(key, rec, folder, docs)
    return dict(state=busy[key])


@event_log.tracked("stage.check", "competitors.compare")
async def compare_again(key, repo, folder, version, original):
    with profile.scope(folder):
        await _compare_again(key, repo, folder, version, original)


async def _compare_again(key, repo, folder, version, original):
    client = None
    try:
        async with _model:
            client = local()
            updated = await api.v.retry_rival_fit(original, client)
        current = await api.get_analysis(key)
        if (
            current["verification"] != original
            or d.load(folder / "summary.json", {}).get("version") != version
            or updated.get("digest") != api.v.digest(current["result"])
            or updated["profile"] != original["profile"]
        ):
            raise ValueError("project changed")
        if updated == original:
            raise ValueError("no new evidence")
        workflow.request_report(folder)
        api.v.write_bound(folder, updated)
        repo.job(key, "partial" if updated["alerts"] else "complete")
    except Exception as exc:
        event_log.failed(exc)
        api.logger.warning("comparison_retry_failed", reason=type(exc).__name__)
        if folder.is_dir():
            d.store(
                folder / "comparison-error.json",
                "Новых результатов сравнения нет. Предыдущий отчёт сохранён.",
            )
        return
    finally:
        try:
            if client:
                await client.aclose()
        finally:
            busy.pop(key, None)
    continue_report(repo, key)


@router.post("/{key}/comparison", status_code=202)
async def comparison(key: str, version: int):
    """Revisit existing public product pages. Never send slides or user input to the reader."""
    key = api._valid_id(key)
    repo = api.get_repository()
    folder = repo.folder(key)
    with lock(key, workflow.COMPARING):
        record = await api.get_analysis(key)
        v = record.get("verification")
        if (
            not v or v.get("from_cache") or not v.get("competitor") or not v.get("rival_stats")
            or d.load(folder / "summary.json", {}).get("version") != version
        ):
            raise HTTPException(409, "Нужны текущая версия отчёта и найденные предложения.")
        (folder / "comparison-error.json").unlink(missing_ok=True)
    busy[key] = workflow.COMPARING
    task = asyncio.create_task(compare_again(key, repo, folder, version, v))
    api._tasks.add(task)
    task.add_done_callback(api._tasks.discard)
    return dict(id=key, state=busy[key])


@event_log.tracked("stage.check", "suppliers.review")
async def review_suppliers(key, rec, folder, original, docs=None):
    with profile.scope(folder):
        await _review_suppliers(key, rec, folder, original, docs)


async def _review_suppliers(key, rec, folder, original, docs=None):
    client = None
    try:
        def progress(msg):
            busy[key] = "Конкуренты · " + msg

        previous = d.load(folder / f"summary-v{original['version'] - 1}.json", {})
        prior = (
            previous.get("intelligence")
            if previous.get("revision") == original["revision"]
            else None
        )
        async with _model:
            client = local()
            base = p.independent.baseline(original["intelligence"])
            updated = await asyncio.wait_for(
                p.diligence.enrich(rec, base, client, progress, prior), 600
            )
            updated = await p.independent.enrich(rec, updated, client, progress)
            if original["intelligence"].get("outside") and not updated.get("outside"):
                raise ValueError("Outside search incomplete")
            if (original["intelligence"].get("outside", {}).get("added")
                    and not updated["outside"]["added"]
                    and not updated["outside"]["examined"]):
                raise ValueError("No current supplier sites to compare")
            if updated is not base:
                updated = await p.rival_categories.enrich(rec, updated, client, progress, docs=docs)
        current, _, docs = await context(key)
        if (not (updated.get("diligence") or updated.get("outside")) or updated is base
                or original != d.load(folder / "summary.json", {})
                or not p.matches_snapshot(original, docs, current.get("verification"))):
            raise ValueError("Report changed or no new comparison")
        await asyncio.to_thread(company_knowledge.save_update, folder, current, docs, p.diligence.refresh(original, updated))
        (folder / "comparison-error.json").unlink(missing_ok=True)
    except Exception as exc:
        event_log.failed(exc)
        api.logger.warning("supplier_review_failed", reason=type(exc).__name__)
        if folder.is_dir():
            d.store(folder / "comparison-error.json",
                    "Не удалось обновить сведения о поставщиках. Предыдущий отчёт сохранён.")
    finally:
        busy.pop(key, None)
        if client:
            await client.aclose()


@router.post("/{key}/rivals", status_code=202)
async def review_rivals(key: str, version: int):
    key = api._valid_id(key)
    with lock(key, workflow.COMPARING):
        rec, folder, docs = await context(key)
        snapshot = d.load(folder / "summary.json", {})
        intel = snapshot.get("intelligence") or {}
        if (os.getenv("MMA_DECK_AUTO") != "1" or not intel.get("topic")
                or not (p.diligence.seeds(rec, intel) or p.independent.queries(intel))
                or snapshot.get("version") != version
                or not p.matches_snapshot(snapshot, docs, rec.get("verification"))):
            raise HTTPException(409, "Нужны актуальный отчёт и категория продукта.")
    busy[key] = "Конкуренты · В очереди"
    task = asyncio.create_task(review_suppliers(key, rec, folder, snapshot, docs))
    api._tasks.add(task)
    task.add_done_callback(api._tasks.discard)
    return dict(id=key, state=busy[key])


@router.post("/{key}/ask")
async def ask(key: str, body: Question):
    key = api._valid_id(key)
    with lock(key, "Ищу ответ по материалам проекта"):
        rec, folder, docs = await context(key)
        history = d.load(folder / "messages.json", [])
        if not body.question.strip():
            raise HTTPException(422, "Введите вопрос.")
        async with _model:
            client = local()
            try:
                active = [doc["sha"] for doc in docs]
                binding = p.digest(rec.get("verification"))
                # Prior answers may cite an attachment which is no longer in this chat.
                recent = [
                    item
                    for item in history
                    if item.get("sources") and set(item["sources"]).issubset(active)
                    and item.get("binding") == binding
                ]
                reply = await p.ask(client, docs, body.question, recent, rec.get("verification"))
                reply["sources"] = active
                reply["binding"] = binding
            except (LocalLLMError, ValueError, TypeError, KeyError) as exc:
                raise HTTPException(503, "Модель не завершила ответ. Повторите вопрос.") from exc
            finally:
                await client.aclose()
            d.store(folder / "messages.json", [*history, reply])
            return reply


@router.put("/{key}/report/{field}")
async def edit(key: str, field: str, body: Note):
    key = api._valid_id(key)
    with lock(key, "Сохраняю уточнение"):
        rec, folder, docs = await context(key)
        prev = d.load(folder / "summary.json", None)
        if not prev or field not in QUESTIONS:
            raise HTTPException(404, "Пункт отчёта не найден.")
        if body.version != prev["version"]:
            raise HTTPException(409, "Версия изменилась. Откройте свежий отчёт.")
        for section in prev["sections"]:
            for f in section["fields"]:
                if f["id"] == field:
                    f["note"] = body.text.strip()
        prev["version"] += 1
        prev["date"] = p.datetime.now(p.timezone.utc).isoformat()
        await asyncio.to_thread(company_knowledge.save_update, folder, rec, docs, prev)
        return analyst_report(prev)


@router.get("/{key}/docx")
async def download(key: str, version: int):
    session_data = await session(key)
    report = session_data["report"]
    if (
        not report or report["version"] != version or session_data["stale"]
        or session_data["state"] or session_data["error"]
    ):
        raise HTTPException(409, "Обновите отчёт.")
    return Response(
        content=await asyncio.to_thread(export, report),
        headers={"Content-Disposition": f'attachment; filename="MMA-project-v{version}.docx"'},
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
