"""Generate analyst materials from the current, already verified report snapshot."""

import asyncio
import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from ..pitchdeck import materials
from ..pitchdeck.fund_documents import forms as available_forms
from . import documents, fund_documents

router = APIRouter(prefix="/api/v1/pitchdeck/projects", tags=["documents"])
_exports = asyncio.Semaphore(1)
Index = Annotated[int, Field(strict=True, ge=0)]
MeetingText = Annotated[str, Field(max_length=4000)]


class Minutes(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    date: datetime.date | None = None
    participants: MeetingText = ""
    decisions: MeetingText = ""
    tasks: MeetingText = ""


class Material(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(strict=True, ge=1)
    kind: Literal["minutes", "presentation", "bulletin"]
    sections: list[Index] = Field(default_factory=list, max_length=100)
    minutes: Minutes | None = None


@router.post("/{key}/materials")
async def create(key: str, body: Material):
    async with _exports:
        session = await documents.session(key)
        report = session["report"]
        if (
            not report
            or body.version != report["version"]
            or session["state"]
            or session["stale"]
            or session["error"]
        ):
            raise HTTPException(409, "Обновите резюме проекта и выберите разделы заново.")
        chosen = set(body.sections)
        if body.kind == "minutes":
            if chosen or not body.minutes:
                raise HTTPException(422, "Заполните поля встречи отдельно от резюме.")
        elif (
            not chosen
            or len(chosen) != len(body.sections)
            or max(chosen) >= len(report["sections"])
            or body.minutes is not None
        ):
            raise HTTPException(422, "Проверьте выбранные разделы.")
        try:
            content = await asyncio.to_thread(
                materials.export,
                report,
                body.kind,
                chosen,
                body.minutes.model_dump() if body.minutes else None,
            )
        except ValueError as exc:
            raise HTTPException(422, "Проверьте текст или выберите меньше разделов.") from exc
    ext, mime = {
        "presentation": ("pptx", "presentationml.presentation"),
        "bulletin": ("docx", "wordprocessingml.document"),
        "minutes": ("docx", "wordprocessingml.document"),
    }[body.kind]
    filename = f"MMA-{body.kind}-v{body.version}.{ext}"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument." + mime,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/fund/forms")
def forms():
    return available_forms()


@router.post("/fund/export")
async def export_draft(body: fund_documents.Draft):
    async with _exports:
        source = await fund_documents.snapshot(body)
        return await asyncio.to_thread(fund_documents.render, body, source)
