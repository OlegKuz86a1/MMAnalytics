"""Report workflow. All model roles share the one local client supplied by the caller."""

import asyncio
import os
from contextlib import AsyncExitStack, asynccontextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from .. import analysis_profile
from ..research import search_session
from . import checkpoints as cp
from . import discovery, documents, project


class IncompleteResearch(RuntimeError):  # noqa: N818 - public exception used by API and workers
    """The analytical chapters did not pass the shared review."""


async def prepare_product(rec, client, progress):
    progress("Определяем продукт, задачу покупателя и отрасль")
    return await discovery.limited(
        discovery.prepare_sector,
        rec,
        client,
        seconds=130,
        default=dict(profile=None, route="unavailable", attempts=["model_unavailable"]),
    )


async def core(rec, folder, docs, client, progress):
    inputs = [
        revision(rec, docs),
        cp.digest(rec.get("result")),
        cp.digest(documents.load(folder / "summary.json", {})),
    ]
    if os.getenv("MMA_DECK_AUTO") == "1" and rec.get("result"):
        rec["_sector"] = rec.pop("_prepared_sector", None) or await prepare_product(
            rec, client, progress
        )
        inputs.append(rec["_sector"])
        from . import report_schedule

        profile = rec["_sector"].get("profile")
        report_schedule.prefetch(profile)
        if report_schedule.mapped() and profile:
            from . import source_mapper

            progress("Выбираем источники для проверки рынка и поставщиков")
            rec["_mapper"] = await source_mapper.prepare(profile, client)
            inputs.append(rec["_mapper"])
    progress("Проверяем факты и ищем отраслевые материалы")
    async def build():
        async with discovery.early_public_material(rec):
            from . import product_tracks, report_schedule, verification

            profile = (rec.get("_sector") or {}).get("profile")
            if report_schedule.products() and profile:
                keys = verification.credentials()
                if discovery.search_routes.web(keys):
                    report, tracks = await report_schedule.joined(
                        project.build(folder, rec, docs, client, progress),
                        discovery.limited(product_tracks.research, rec, client, profile, keys,
                                          seconds=290, default=[]),
                    )
                    if tracks:
                        report["product_research"] = tracks
                    return report
            return await project.build(folder, rec, docs, client, progress)

    report = await cp.checkpoint("documents", inputs, build)
    if rec.get("_sector"):
        report["sector"] = rec["_sector"]
    if rec.get("_mapper"):
        report["source_map"] = rec["_mapper"]
    return report


def revision(rec, docs):
    if all("sha" in doc for doc in docs):
        return project.revision(docs, rec.get("verification"))
    return cp.digest(docs)


@asynccontextmanager
async def session(folder, rec, docs, client, notify):
    old = documents.load(folder / "summary.json", {})
    version = old.get("version", 0) + 1
    model = getattr(client, "model", "")
    if analysis_profile.selected(folder) == analysis_profile.CLOUD:
        model = "qwen4+gigachat-708b.v1"
    from . import report_schedule

    if report_schedule.enabled() and model == "qwen4":
        model += "+" + os.environ["MMA_REPORT_SCHEDULE"]
        if report_schedule.overlap_sources():
            model += "+overlap-v2"
        if report_schedule.mapped():
            model += "+source-map-v2"
        if report_schedule.continuity():
            model += "+continuity-v1"
        if report_schedule.stable():
            model += "+stable-v1"
        if report_schedule.focused():
            model += "+focused-v2"
        if report_schedule.ledger():
            model += "+ledger-v1"
        if report_schedule.products():
            model += "+products-v2"
    job = cp.Journal(folder, version, revision(rec, docs), model if isinstance(model, str) else "")

    def progress(label):
        job.update(label)
        notify(label)

    async with AsyncExitStack() as stack:
        stack.enter_context(analysis_profile.scope(folder))
        stack.enter_context(job.activate())
        if report_schedule.ledger():
            from . import fact_ledger

            stack.enter_context(fact_ledger.history(folder, old))
        stack.enter_context(search_session.session())
        if report_schedule.unified():
            from .proof_tools import evidence_session

            stack.enter_context(evidence_session())
            await stack.enter_async_context(report_schedule.search_window())
            report_schedule.prepare_deck(folder, docs)
        task = asyncio.create_task(job.pulse())
        try:
            await stack.enter_async_context(early_slides(folder, docs, client))
            if (
                report_schedule.focused() and "_prior_study" not in rec
                and os.getenv("MMA_DECK_AUTO") == "1" and rec.get("result")
            ):
                # The short product decision must not expire in the queue behind the
                # nine chapter drafts. Reuse it once, even if the category is unavailable.
                rec["_prepared_sector"] = await prepare_product(rec, client, progress)
            await stack.enter_async_context(report_schedule.shared_documents(client, docs, rec))
            yield job, progress
        except cp.Superseded:
            raise
        except BaseException:
            job.update("Обработка прервана. Сохранены результаты готовых этапов.", "failed")
            raise
        finally:
            rec.pop("_prepared_sector", None)
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


_slides = ContextVar("slide_prefetch", default=None)


@asynccontextmanager
async def early_slides(folder, docs, client):
    """The local image reader can scan the immutable PDF while Qwen4 reads text."""
    from . import slide_vision

    if not (
        os.getenv("MMA_PARALLEL_VISION", "1") == "1"
        and slide_vision.enabled()
        and getattr(client, "model", None) == "qwen4"
        and docs
        and docs[0].get("name", "").lower().endswith(".pdf")
        and docs[0].get("pages")
        and docs[0].get("sha")
    ):
        yield
        return
    task = asyncio.create_task(
        discovery.limited(slide_vision.scan, folder, docs[0], lambda _: None, seconds=720)
    )
    token = _slides.set((folder, docs[0]["sha"], task))
    try:
        yield
    finally:
        _slides.reset(token)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def read_slides(folder, doc, progress):
    from . import slide_vision

    prior = _slides.get()
    if prior and prior[:2] == (folder, doc.get("sha")):
        if not prior[2].done():
            progress("Проверяем изображения и таблицы презентации")
        result = await prior[2]
        if result is not None:
            return result
    return await slide_vision.scan(folder, doc, progress)


async def visual_stage(folder, report, docs, rec, client, progress):
    from . import slide_vision, visual_evidence

    if slide_vision.enabled() and getattr(client, "model", None) == "qwen4":
        await discovery.limited(
            visual_evidence.prepare, folder, report, docs, rec, client, progress, seconds=1000
        )


async def investigate(client, rec, docs, report, paths, progress, *, reuse_lens=False):
    from . import agent_review, chapter_research, market_lens

    check = rec.get("verification")
    if docs and paths and paths[0]:
        with cp.measure("visual"):
            await visual_stage(paths[0].parent, report, docs, rec, client, progress)
    if os.getenv("MMA_DECK_AUTO") == "1" and docs and paths and not rec.get("_evidence_only"):
        from . import field_review

        progress("Сверяем подписи графиков, таблицы и названия в презентации")
        details = await cp.checkpoint(
            "document.visual",
            ["visual-v1", revision(rec, docs)],
            lambda: field_review.read(docs, paths),
            usable=lambda result: not result["skipped"],
        )
        report["field_review"] = details
        report["deck_rivals"] = field_review.peers(
            docs, report.get("deck_rivals") or [], details.get("brand") or ""
        )
    progress("Сравниваем предложения, риски ИИ и условия выхода инвестора")

    async def lens():
        await market_lens.prepare(client, docs, check, report, paths)
        return report.get("market_lens")

    if not reuse_lens:
        fresh = await discovery.limited(
            cp.checkpoint, "market_lens", market_lens.binding(report), lens, seconds=355
        )
        if fresh:
            report["market_lens"] = fresh

    async def agents():
        packet = await agent_review.run(client, docs, check, report, paths[0], progress)
        return {k: report[k] for k in ("underwriting", "agent_review") if k in report}, packet

    async def perform_review():
        return await cp.checkpoint("agents", report, agents, usable=lambda result: bool(result[1]))

    work = await discovery.limited(perform_review, seconds=715)
    packet = None
    if work:
        fields, packet = work
        report.update(fields)
    if not report.get("underwriting"):
        report["underwriting_unavailable"] = True
    else:
        await discovery.limited(
            chapter_research.run, client, docs, check, report, progress, rec, seconds=1760
        )
    if rec.get("_sector"):
        add_category(report, rec)
    report["research_status"] = quality(report)
    if getattr(client, "model", None) == "qwen4" and rec.get("result"):
        # A partial model response may be retried, but cannot replace the last reviewed report.
        if not packet or not report.get("chapter_research", {}).get("cross"):
            raise IncompleteResearch("Research incomplete")
        if report.get("field_review") and paths and paths[0]:
            from . import publication

            report["final_audit"] = await publication.run(
                client, rec, report, docs, paths[0].parent, progress
            )
            if not report["final_audit"]:
                raise IncompleteResearch("Publication review incomplete")
    return packet


def add_category(report, rec):
    sector = dict(rec["_sector"])
    profile = sector.get("profile") or {}
    if profile.get("slide") and profile.get("quote"):
        sector["anchor"] = dict(
            file=rec["filename"],
            part=profile["slide"],
            place=f"Страница {profile['slide']}",
            quote=profile["quote"],
        )
    report["sector"] = sector


def quality(report):
    intel = report.get("intelligence") or {}
    studies = report.get("chapter_research") or {}
    searches = studies.get("search") or {}
    attempts = [a for group in searches.values() for a in group.get("attempts", [])]
    urls = {r["url"] for group in searches.values() for r in group.get("refs", []) if r.get("url")}
    issue = ""
    if not studies.get("cross"):
        issue = "Общая сверка разделов не завершена. Проверьте выводы по источникам."
    if not urls and not intel.get("review_sources"):
        if (report.get("sector") or {}).get("route") == "unresolved":
            issue = "Не удалось выделить категорию продукта для поиска. Рынок требует проверки."
        elif attempts and not any(a["status"] == "ok" for a in attempts):
            issue = "Поисковые сервисы не ответили. Сравнение по открытым источникам не завершено."
        elif attempts:
            issue = "Поиск выполнен. Подходящих отраслевых публикаций для сравнения нет."
        else:
            issue = "Нет результатов внешней проверки рынка. Сведения из документов требуют сверки."
    return dict(
        issue=issue,
        publications=len(urls),
        requests=len(attempts),
        chapters=len(studies.get("chapters", {})),
    )


def publish(job, folder, report, knowledge, *, check=None):
    """Fence before replacing the visible version. The history becomes visible last."""

    def commit():
        live = documents.load(folder / "summary.json", {})
        if report["version"] != live.get("version", 0) + 1 or (check and not check()):
            raise cp.Superseded()
        report["published_at"] = datetime.now(timezone.utc).isoformat()
        project.save_report(folder, report, knowledge=knowledge)

    job.publish(commit)


async def identify(folder, report, keys, client, review, automatic):
    """Retain the role separately. An unresolved registry search never cancels market research."""
    from .automatic import UnresolvedError
    from .verification import digest

    edition = documents.load(folder / "summary.json", {}).get("version", 0) + 1
    from . import deck_images

    pictures = await discovery.limited(
        asyncio.to_thread, deck_images.read, folder, seconds=122, default={}
    )
    from . import slide_vision

    if slide_vision.enabled() and (folder / "deck.pdf").is_file():
        marks = await discovery.limited(
            slide_vision.cover_marks, folder, {"sha": digest(report)}, seconds=30, default=[]
        )
        if marks:
            # Search cue only. Existing registry matching still requires corroboration.
            logo = " ".join(x["value"] for x in marks)
            report = dict(report, _cover_ocr=(report.get("_cover_ocr", "") + "\n" + logo).strip())
    report = dict(report, _images=pictures or {})
    from . import identity_roles

    inputs = [
        digest(report),
        report.get("_cover_ocr", ""),
        review,
        pictures,
        identity_roles.revision(),
    ]
    job = cp.Journal(folder, edition, cp.digest(inputs), "qwen4")
    pulse = asyncio.create_task(job.pulse())
    try:
        with job.activate(), search_session.session():
            job.update("Ищем юрлицо по реквизитам, продукту и сайту")
            try:
                result = await asyncio.wait_for(
                    cp.checkpoint(
                        "verification",
                        inputs,
                        lambda: automatic(report, keys, client, review),
                        ttl=900,
                    ),
                    585,
                )
            except UnresolvedError:
                job.update(
                    "Связь с юрлицом требует подтверждения. Продолжаем исследование продукта.",
                    "partial",
                )
                raise
            job.update("Сведения о компании сохранены", "verified")
            return result
    except cp.Superseded:
        raise
    except UnresolvedError:
        raise
    except BaseException:
        job.update("Проверка компании прервана", "failed")
        raise
    finally:
        pulse.cancel()
        await asyncio.gather(pulse, return_exceptions=True)


async def refresh(rec, folder, docs, client, paths, notify, unchanged, *, evidence_only=False):
    """Recheck a published, unedited analytical snapshot without replacing its source documents."""
    from copy import deepcopy

    from . import agent_review, company_knowledge, market_lens

    prev = documents.load(folder / "summary.json", {})
    check = rec.get("verification")
    prior = agent_review.scope(prev, check)
    if not (
        project.matches_snapshot(prev, docs, check) and agent_review.investment_case.valid(prior)
    ):
        raise ValueError("Requires fresh document analysis")
    rec = dict(rec, _prior_study=prior, _evidence_only=evidence_only)
    async with session(folder, rec, docs, client, notify) as (job, progress):
        report = deepcopy(prev)
        for key in (
            "knowledge_title",
            "published_at",
            "agent_review",
            "chapter_research",
            "final_audit",
            "depth_review",
            "research_status",
        ):
            report.pop(key, None)
        report["version"] += 1

        async def started():
            return datetime.now(timezone.utc).isoformat()

        report["date"] = await cp.checkpoint("edition.date", prev["version"], started)
        progress("Сверяем отрасль и документы с прошлой версией")
        rec["_sector"] = (
            deepcopy(prev["sector"])
            if evidence_only and prev.get("sector")
            else await discovery.prepare_sector(rec, client)
        )
        add_category(report, rec)
        profile = rec["_sector"].get("profile") or {}
        intel = report.setdefault("intelligence", {})
        if profile and not intel.get("topic"):
            intel.update(topic=profile["ru"], topic_en=profile["en"])
            if report["sector"].get("anchor"):
                intel["anchor"] = report["sector"]["anchor"]
        old_lens = report.get("market_lens") or {}
        reuse = old_lens.get("policy") == market_lens.VERSION and old_lens.get(
            "binding"
        ) == market_lens.binding(report)
        packet = await investigate(client, rec, docs, report, paths, progress, reuse_lens=reuse)
        if not packet or not report.get("chapter_research", {}).get("cross"):
            raise ValueError("Research incomplete")
        progress("Сохраняем источники и выводы по компании")
        entry = await asyncio.to_thread(
            company_knowledge.prepare, folder, rec, docs, report, packet
        )
        await asyncio.to_thread(publish, job, folder, report, entry, check=unchanged)
        return report
