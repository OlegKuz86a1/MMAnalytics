"""Private project catalogue and references to existing public research versions."""
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

from ..pitchdeck import company_knowledge, documents, workflow
from ..pitchdeck import project_form as form
from ..research import search_routes
from ..research.service import root, topics
from . import pitchdeck
from .documents import busy

router = APIRouter(prefix="/api/v1/pitchdeck/projects", tags=["workspace"])


@router.get("/settings")
def profile():
    keys = pitchdeck.v.credentials()
    search = pitchdeck.v.configured_search()
    return dict(
        methodology=form.methodology().version,
        sections=len(form.FORM),
        questions=len(form.QUESTIONS),
        auto=pitchdeck.auto_enabled(),
        providers={
            "CHECKO": bool(keys["CHECKO_API_KEY"]), **{k.upper(): v for k, v in search.items()}
        },
        search_default=search_routes.mode(),
    )


def project(repo, key):
    record = repo.get(key)
    if not record:
        raise HTTPException(404, "Проект не найден.")
    return record


def compact(repo, record, version):
    result = record.pop("result", None)
    key = record["id"]
    folder = repo.folder(key)
    summary = documents.load(folder / "summary.json", {})
    finance_only = summary.get("finance_only") is True
    bound = {}
    if result and pitchdeck.usable_verification(record):
        bound = pitchdeck.v.read_bound(folder, result) or {}
    stage = workflow.status(record, folder, busy.get(key), pitchdeck.checking(key), summary)
    if stage["stage"] == "done" and summary.get("methodology") not in (
        version, form.methodology().before_editor,
    ):
        stage = {"stage": "review", "message": "Изменилась методология фонда. Обновите отчёт."}
    return dict(
        **record,
        workflow=stage,
        finance_only=finance_only,
        investment_title=(summary.get("investment") or {}).get("title", "") if finance_only else "",
        comparison_label=(summary.get("comparison") or {}).get("title", ""),
        company=bound.get("company", ""),
        inn=bound.get("profile", {}).get("inn", ""),
        product=bound.get("profile", {}).get("ru", ""),
        brief_version=summary.get("version"),
        has_knowledge=(folder / company_knowledge.FILE).is_file(),
        knowledge_title=summary.get("knowledge_title", ""),
        report_date=summary.get("date"),
        coverage=workflow.coverage(summary),
        file_count=1 + len(documents.load(folder / "extra.json", [])),
    )


@router.get("")
def catalogue(limit: int = Query(200, ge=1, le=500)):
    repo = pitchdeck.get_repository()
    version = form.methodology().version
    return [compact(repo, row, version) for row in repo.list(limit, with_result=True)]


@router.get("/{key}/progress")
def progress(key: UUID):
    repo = pitchdeck.get_repository()
    return compact(repo, project(repo, str(key)), form.methodology().version)


@router.get("/{key}/knowledge")
def knowledge(key: UUID, version: int | None = Query(None, ge=1)):
    repo = pitchdeck.get_repository()
    record = project(repo, str(key))
    if not record.get("result") or record["status"] != "done":
        raise HTTPException(409, "Дождитесь разбора документов.")
    docs = documents.documents(repo, record)
    result = company_knowledge.read(repo.folder(str(key)), docs, version)
    if result is None:
        raise HTTPException(404, "Материалы этой версии недоступны.")
    if version is not None:
        result.update(
            name=docs[0]["name"], files=documents.manifest(docs),
            page_images=[x["number"] for x in record["result"]["slides"] if x.get("has_image")],
        )
    return result


def research_path(key):
    repo = pitchdeck.get_repository()
    if project(repo, str(key))["status"] != "done":
        raise HTTPException(409, "Дождитесь разбора документов.")
    return repo.folder(str(key)) / "selected-research.json"


@router.get("/{key}/research")
def selected(key: UUID):
    return documents.load(research_path(key), [])


@router.put("/{key}/research/{version}")
async def attach(key: UUID, version: UUID):
    # The caller selects an immutable snapshot. No client-supplied facts or external URLs.
    path = research_path(key)
    rows = documents.load(path, [])
    if not any(row["version"] == version.hex for row in rows):
        for topic_key, topic in topics().items():
            file = root() / topic_key / (version.hex + ".json")
            if file.is_file() and not file.is_symlink():
                title = " · ".join(filter(None, (topic.company, topic.ru)))
                rows.append(dict(version=version.hex, title=title))
                documents.store(path, rows)
                break
        else:
            raise HTTPException(404, "Исследование не найдено в архиве фонда.")
    return rows


@router.delete("/{key}/research/{version}")
async def detach(key: UUID, version: UUID):
    path = research_path(key)
    rows = [r for r in documents.load(path, []) if r["version"] != version.hex]
    documents.store(path, rows)
    return rows
