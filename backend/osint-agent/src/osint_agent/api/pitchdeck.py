"""Pitch deck analysis API (prefix /api/v1/pitchdeck). Local Ollama or the home text model."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from osint_agent import analysis_profile, fund_scope
from osint_agent import event_log
from osint_agent.config import settings
from osint_agent.pitchdeck import automatic as auto
from osint_agent.pitchdeck import discovery, identity_probe, identity_review, workflow
from osint_agent.pitchdeck import verification as v
from osint_agent.pitchdeck.documents import load, read_office
from osint_agent.pitchdeck.documents import read_original as read_deck
from osint_agent.pitchdeck.ingest import DeckReadError, sniff_kind
from osint_agent.pitchdeck.llm import LocalLLMError, LocalTextClient, OllamaClient
from osint_agent.pitchdeck.pipeline import analyze_deck
from osint_agent.pitchdeck.private import workspace_inference
from osint_agent.pitchdeck.references import attach_references
from osint_agent.pitchdeck.repository import PitchDeckRepository
from osint_agent.utils import get_logger

logger = get_logger(__name__)

router = APIRouter(prefix="/api/v1/pitchdeck", tags=["pitchdeck"])

_tasks: set[asyncio.Task] = set()
_gate = asyncio.Semaphore(1)
_repository: PitchDeckRepository | None = None


def get_repository() -> PitchDeckRepository:
    global _repository
    if scope := fund_scope.current.get():
        return scope.repository
    if _repository is None:
        _repository = PitchDeckRepository(Path(settings.pitchdeck_data_dir))
        _repository.fail_interrupted()
    return _repository


def build_client() -> OllamaClient:
    if endpoint := workspace_inference():
        return LocalTextClient(endpoint, "qwen4")
    if endpoint := os.environ.get("PITCHDECK_LOCAL_API"):
        return LocalTextClient(endpoint, settings.pitchdeck_model)
    return OllamaClient(
        settings.pitchdeck_ollama_url,
        settings.pitchdeck_model,
        allow_remote=settings.pitchdeck_allow_remote_llm,
    )


@event_log.tracked("stage.check", "deck.extract")
async def run_analysis(
    analysis_id: str, repository: PitchDeckRepository, client: OllamaClient, raws=None
) -> None:
    with analysis_profile.scope(repository.folder(analysis_id)):
        await _extract(analysis_id, repository, client, raws)


async def _extract(analysis_id, repository, client, raws):
    async with _gate:
        path = repository.deck_path(analysis_id)
        record = repository.get(analysis_id)
        if path is None or record is None:
            event_log.cancelled()
            await client.aclose()
            return
        from ..pitchdeck import identity_roles, report_schedule

        early = names = None
        try:
            if raws is None:
                reader = read_office if path.suffix in (".xlsx", ".docx") else read_deck
                raws = await asyncio.to_thread(reader, path)
            for raw in raws:
                if raw.image_png:
                    repository.slide_path(analysis_id, raw.number).write_bytes(raw.image_png)
            repository.set_progress(analysis_id, 0, len(raws))
            if isinstance(client, LocalTextClient) and auto_enabled():
                early = asyncio.create_task(discovery.limited(
                    identity_probe.prime, repository.folder(analysis_id), raws, client,
                    v.credentials()["CHECKO_API_KEY"], seconds=38,
                ))

                if report_schedule.unified():
                    names = identity_roles.start_names(raws)
                    # Give the first registry/cover request priority over bulk generation.
                    # Network waits continue in the background after the head start.
                    if report_schedule.compact():
                        # Bounded by prime's timeout. Registry search gets the first model slot.
                        await early
                    else:
                        await asyncio.wait({early}, timeout=3)

            async def progress(done: int, total: int) -> None:
                repository.set_progress(analysis_id, done, total)

            result = await analyze_deck(
                path,
                client,
                filename=record["filename"],
                progress=progress,
                raw_slides=raws,
                input_mode="text" if isinstance(client, LocalTextClient) else "text+image",
            )
            enabled = auto_enabled() and result.report_version >= 2
            if early:
                await early
            # Verify the inputs after the last asynchronous lookup, just before publication.
            if repository.jobs and not await asyncio.to_thread(
                repository.jobs.unchanged, analysis_id
            ):
                raise DeckReadError("Изменились материалы проекта. Загрузите документы ещё раз.")
            repository.set_done(analysis_id, result, verify=enabled)
            if enabled:
                schedule_check(repository, analysis_id)
            else:
                from .documents import continue_report

                continue_report(repository, analysis_id)
        except DeckReadError as exc:
            event_log.failed("unreadable_deck")
            repository.set_failed(analysis_id, "unreadable_deck", str(exc))
        except LocalLLMError as exc:
            event_log.failed(exc.code)
            if repository.jobs and exc.code == "llm_unavailable":
                raise
            repository.set_failed(analysis_id, exc.code, exc.message)
        except Exception as exc:  # noqa: BLE001 - a job must always reach a final status
            logger.error("pitchdeck_failed", analysis_id=analysis_id, error=type(exc).__name__)
            event_log.failed(exc)
            repository.set_failed(analysis_id, "internal_error", "Внутренняя ошибка обработки")
        finally:
            if names is not None:
                await identity_roles.finish_names(names)
            if early and not early.done():
                early.cancel()
                await asyncio.gather(early, return_exceptions=True)
            await client.aclose()


def _valid_id(analysis_id: str) -> str:
    try:
        return str(UUID(analysis_id))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Анализ не найден") from exc


@router.get("/status")
async def model_status() -> dict[str, Any]:
    try:
        client = build_client()
    except LocalLLMError as exc:
        return {"available": False, "code": exc.code, "message": exc.message}
    try:
        status = await client.health()
        if (
            isinstance(client, LocalTextClient)
            and not workspace_inference()
            and status.get("model_installed")
            and analysis_profile.enabled()
        ):
            status["gigachat_available"] = await analysis_profile.available()
            if analysis_profile.relay_path():
                status["gigachat_relay"] = True
        return status
    except LocalLLMError as exc:
        return {"available": False, "code": exc.code, "message": exc.message, "model": client.model}
    finally:
        await client.aclose()


@router.post("/analyses", status_code=202)
async def create_analysis(file: UploadFile = File(...)) -> dict[str, Any]:
    limit = settings.pitchdeck_max_upload_mb * 1024 * 1024
    content = await file.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(
            status_code=413, detail=f"Файл больше {settings.pitchdeck_max_upload_mb} МБ"
        )
    suffix = sniff_kind(content[:8])
    if suffix is None or Path(file.filename or "").suffix.lower() != suffix:
        raise HTTPException(status_code=415, detail="Поддерживаются только файлы PDF и PPTX")
    try:
        client = build_client()
    except LocalLLMError as exc:
        raise HTTPException(
            status_code=503, detail={"code": exc.code, "message": exc.message}
        ) from exc
    try:
        health = await client.health()
    except LocalLLMError as exc:
        await client.aclose()
        raise HTTPException(
            status_code=503, detail={"code": exc.code, "message": exc.message}
        ) from exc
    if not health["model_installed"]:
        await client.aclose()
        raise HTTPException(
            status_code=503,
            detail={
                "code": "model_missing",
                "message": f"Модель {client.model} недоступна на сервере",
            },
        )
    repository = get_repository()
    filename = Path(file.filename or "deck").name[:200]
    analysis_id = repository.create(filename, suffix, content)
    event_log.bind_project(analysis_id)
    event_log.document("document.upload", "deck.create", content=content, name=filename)
    if repository.jobs:
        await client.aclose()
        try:
            repository.jobs.submit(analysis_id, "analysis")
        except Exception:
            repository.delete(analysis_id)
            raise
    else:
        task = asyncio.create_task(run_analysis(analysis_id, repository, client))
        _tasks.add(task)
        task.add_done_callback(_tasks.discard)
    return {"id": analysis_id, "status": "queued"}


@router.get("/analyses")
async def list_analyses(limit: int = Query(50, ge=1, le=200)) -> list[dict[str, Any]]:
    return get_repository().list(limit)


@router.get("/analyses/{analysis_id}")
async def get_analysis(analysis_id: str) -> dict[str, Any]:
    repo = get_repository()
    record = repo.get(_valid_id(analysis_id))
    if record is None:
        raise HTTPException(status_code=404, detail="Анализ не найден")
    summary = None
    if record.get("result"):
        v.clean_legacy(record["result"])
        record["auto_enabled"] = auto_enabled()
        record["verification_enabled"] = bool(v.credentials()["CHECKO_API_KEY"])
        record["verification"] = (
            v.read_bound(repo.folder(record["id"]), record["result"])
            if usable_verification(record)
            else None
        )
        # Do not replace the original assertions used to bind Checko's verification.
        summary = load(repo.folder(record["id"]) / "summary.json", {})
        if "brief" in summary:
            record["reviewed_brief"] = summary["brief"]
            record["brief_version"] = summary["version"]
        attach_references(record["result"].get("entities", []), repo.root / "ogrn_sources.json")
    from .documents import busy

    aid = record["id"]
    record["analysis_model"] = analysis_profile.selected(repo.folder(aid))
    record["search_provider"] = v.search_routes.selected(repo.folder(aid))
    record["workflow"] = workflow.status(
        record, repo.folder(aid), busy.get(aid), checking(aid), summary
    )
    if repo.jobs:
        record["jobs"] = repo.jobs.history(aid)
    return record


_verifying: set[str] = set()


_check_gate = asyncio.Semaphore(1)


def checking(aid):
    return aid in _verifying


def usable_verification(record):
    # A rejected company must not reappear after a retry, even if the network fails.
    return record.get("verification_state") in (None, "complete", "partial")


def auto_enabled():
    return os.getenv("MMA_DECK_AUTO", "1") == "1" and bool(v.credentials()["CHECKO_API_KEY"])


def schedule_check(repo, aid):
    if aid in _verifying:
        return
    event_log.bind_project(aid)
    if repo.jobs:
        repo.jobs.submit(aid, "check")
        _verifying.add(aid)
        return
    _verifying.add(aid)
    task = asyncio.create_task(run_check(repo, aid))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def resume_checks():
    repo = get_repository()
    for aid in repo.pending():
        if auto_enabled():
            schedule_check(repo, _valid_id(aid))
        else:
            repo.job(aid, "failed", "Внешняя сверка отключена. Проверьте настройки сервера.")


def resume_reports():
    from .documents import continue_report

    repo = get_repository()
    for path in repo.root.glob("*/report-pending.json"):
        try:
            continue_report(repo, _valid_id(path.parent.name))
        except (ValueError, KeyError, HTTPException, OSError):
            logger.warning("report_resume_failed")


@event_log.tracked("stage.check", "company.verify", project_arg=1)
async def run_check(repo, aid):
    with analysis_profile.scope(repo.folder(aid)):
        await _check(repo, aid)


async def _check(repo, aid):
    client = None
    try:
        async with _check_gate:
            rec = repo.get(aid)
            if not rec or not rec["result"]:
                event_log.cancelled()
                return
            repo.job(aid, "checking", "Сверяем юрлицо, сайт, рынок и финансовые показатели.")
            report = rec["result"]
            folder = repo.folder(aid)
            v.clean_legacy(report)
            attach_references(report["entities"], repo.root / "ogrn_sources.json")
            review = v.read_bound(folder, report, "verification-review.json")
            old = v.read_bound(folder, report)
            client = build_client()
            from ..pitchdeck.ocr import recognize

            if not old and isinstance(client, LocalTextClient):
                if load(folder / "report-pending.json", {}).get("after_check"):
                    await discovery.limited(
                        identity_probe.precheck, folder, report, client,
                        v.credentials()["CHECKO_API_KEY"], seconds=38,
                    )
                if hint := identity_probe.cached(folder):
                    report = dict(report, _identity_hint=hint)
            cover = repo.slide_path(aid, 1)
            if cover.is_file() and not (report.get("slides") or [{}])[0].get("ocr_used"):
                report = dict(
                    report, _cover_ocr=await asyncio.to_thread(recognize, cover.read_bytes())
                )
            from ..pitchdeck import orchestrator
            result = await orchestrator.identify(
                folder, report, v.credentials(), client, review, auto.automatic
            )
            current = repo.get(aid)
            if not current or current["updated_at"] != rec["updated_at"]:
                event_log.cancelled()
                return
            if repo.jobs and not await asyncio.to_thread(repo.jobs.unchanged, aid):
                workflow.finish(folder)
                raise ValueError("inputs_changed")
            evidence = result.pop("identity_review", None)
            v.retain_sources(old, result)
            if old and (
                old["profile"]["inn"] != result["profile"]["inn"]
                or v.lost_sources(old, result)
                or any(old.get(k) and not result.get(k) for k in ("years", "reviewed"))
            ):
                event_log.failed("manual_review_required")
                repo.job(
                    aid,
                    "review",
                    "Новая сверка неполная или юрлицо изменилось. Сохранена прежняя версия.",
                )
                return
            v.write_bound(folder, result)
            identity_review.save(folder, evidence)
            (folder / "comparison-error.json").unlink(missing_ok=True)
            repo.job(aid, "partial" if result["alerts"] else "complete")
            if result["alerts"]:
                event_log.emit("stage.check", "company.partial", "success")
    except auto.UnresolvedError as exc:
        current = repo.get(aid)
        if current and current["updated_at"] == rec["updated_at"]:
            event_log.failed(exc)
            if not old:
                identity_review.save(folder, getattr(exc, "evidence", None))
            repo.job(aid, "review", str(exc))
        else:
            event_log.cancelled()
    except Exception as exc:
        event_log.failed(exc)
        logger.warning("auto_check_failed", reason=type(exc).__name__)
        repo.job(aid, "failed", "Внешняя сверка прервана. Отчёт по слайдам сохранён.")
    finally:
        if client:
            await client.aclose()
        _verifying.discard(aid)
        (repo.folder(aid) / identity_probe.FILE).unlink(missing_ok=True)
        from .documents import continue_report

        if (repo.get(aid) or {}).get("verification_state") not in ("pending", "checking"):
            continue_report(repo, aid)


@router.post("/analyses/{analysis_id}/auto", status_code=202)
async def retry_check(analysis_id: str, request: Request):
    from .documents import busy

    aid = _valid_id(analysis_id)
    repo = get_repository()
    rec = repo.get(aid)
    if not rec:
        raise HTTPException(404, "Презентация не найдена")
    if not auto_enabled():
        raise HTTPException(503, "Автоматическая проверка выключена")
    if rec["status"] != "done" or aid in _verifying or aid in busy:
        raise HTTPException(409, "Проверка уже идёт")
    if not getattr(request.app.state, "standalone_registry", False):
        workflow.request_report(repo.folder(aid), after_check=True)
    repo.job(aid, "pending")
    schedule_check(repo, aid)
    return {"id": aid, "verification_state": "pending"}


@router.post("/analyses/{analysis_id}/verify")
async def verify_analysis(analysis_id: str, profile: v.PublicProfile, request: Request):
    from .documents import busy, continue_report

    aid = _valid_id(analysis_id)
    repo = get_repository()
    event_log.bind_project(aid)
    record = await get_analysis(aid)
    report = record["result"]
    if not report or record["status"] != "done":
        raise HTTPException(409, "Сначала завершите разбор документа.")
    if not record["verification_enabled"]:
        raise HTTPException(503, "На сервере не настроен доступ к Чеко.")
    if aid in busy or aid in _verifying or len(_verifying) >= 2:
        raise HTTPException(409, "Сверка уже идёт. Откройте отчёт через несколько минут.")
    folder = repo.folder(aid)
    review = v.read_bound(folder, report, "verification-review.json")
    _verifying.add(aid)
    try:
        try:
            local = workspace_inference() or os.environ.get("PITCHDECK_LOCAL_API")
            client = build_client() if local else None
            try:
                with analysis_profile.scope(folder):
                    checked = await asyncio.wait_for(
                        v.verify(report, profile, v.credentials(), review, model=client), 475
                    )
            finally:
                if client:
                    await client.aclose()
        except (ValueError, httpx.HTTPError, asyncio.TimeoutError, KeyError, TypeError):
            raise HTTPException(
                502,
                "Сверка не завершена. Проверьте ИНН, сайт, связь с презентацией и доступ к Чеко.",
            ) from None
        current = repo.get(aid)
        if (
            not current
            or current["updated_at"] != record["updated_at"]
            or current["status"] != "done"
        ):
            raise HTTPException(409, "Документ изменился. Откройте его заново.")
        previous = v.read_bound(folder, report)
        if previous and previous["profile"]["inn"] != checked["profile"]["inn"]:
            raise HTTPException(
                409, "У проекта другой ИНН. Для проверки другого юрлица создайте отдельный проект."
            )
        v.retain_sources(previous, checked)
        if (
            previous
            and checked["alerts"]
            and (
                v.lost_sources(previous, checked)
                or (previous.get("years") and not checked.get("years"))
            )
        ):
            raise HTTPException(502, "Источники ответили частично. Сохранена предыдущая сверка.")
        v.write_bound(folder, checked)
        (folder / "comparison-error.json").unlink(missing_ok=True)
        repo.job(aid, "partial" if checked["alerts"] else "complete")
        if not getattr(request.app.state, "standalone_registry", False):
            workflow.request_report(folder)
        return checked
    finally:
        _verifying.discard(aid)
        continue_report(repo, aid)


@router.get("/analyses/{analysis_id}/slides/{number}/image")
async def get_slide_image(analysis_id: str, number: int) -> FileResponse:
    path = get_repository().slide_path(_valid_id(analysis_id), number)
    if number < 1 or not path.exists():
        raise HTTPException(status_code=404, detail="Изображение слайда недоступно")
    return FileResponse(path, media_type="image/png")


@router.delete("/analyses/{analysis_id}", status_code=204)
async def delete_analysis(analysis_id: str) -> None:
    from .documents import busy

    aid = _valid_id(analysis_id)
    repo = get_repository()
    if aid in busy or checking(aid) or (repo.get(aid) or {}).get("status") in ("queued", "running"):
        raise HTTPException(409, "Дождитесь окончания работы с чатом.")
    if not repo.delete(aid):
        raise HTTPException(status_code=404, detail="Анализ не найден")
