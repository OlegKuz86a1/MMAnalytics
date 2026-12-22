"""Server contracts for independent fund drafts. No saved answers or external clients."""

import re
from datetime import date
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..pitchdeck import fund_documents
from . import documents

Title = Annotated[str, Field(min_length=1, max_length=160)]
Text = Annotated[str, Field(max_length=4000)]
Amount = Annotated[Decimal, Field(max_digits=21, decimal_places=6, allow_inf_nan=False)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Evidence(Input):
    id: UUID
    version: int = Field(strict=True, ge=1)
    sections: list[Annotated[int, Field(strict=True, ge=0)]] = Field(min_length=1, max_length=100)


class Metric(Input):
    name: str = Field(min_length=1, max_length=180)
    indicator: str = Field(min_length=1, max_length=180)
    unit: str = Field(min_length=1, max_length=180)
    plan: Amount | None = None
    actual: Amount | None = None
    source: str = Field(max_length=500)
    note: str = Field(max_length=1500, default="")

    @model_validator(mode="after")
    def check_origin(self):
        if not self.source and (self.plan is not None or self.actual is not None):
            raise ValueError("Укажите источник показателей.")
        return self


class ExtraField(Input):
    title: Title
    value: Text


class Draft(Input):
    kind: Title
    subject: Title
    fund: str = Field(default="", max_length=160)
    period: str = Field(default="", max_length=80)
    fields: dict[Title, Text] = Field(default_factory=dict, max_length=20)
    extra: list[ExtraField] = Field(default_factory=list, max_length=10)
    reference: Evidence | None = None
    metrics: list[Metric] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def validate_kind(self):
        form = fund_documents.FORMS.get(self.kind)
        if not form or self.fields.keys() - form[2].keys():
            raise ValueError("Проверьте вид документа и его поля.")
        if self.reference and self.kind not in fund_documents.ATTACHABLE:
            raise ValueError("Этот документ не использует резюме проекта.")
        if self.kind in fund_documents.MEETINGS or (
            self.period and self.kind not in ("lp", "bulletin")
        ):
            date.fromisoformat(self.period)
        if self.kind in fund_documents.MEETINGS:
            if not self.fields.get("agenda"):
                raise ValueError("Укажите повестку заседания.")
            if self.kind == "ballot" and not self.fields.get("person"):
                raise ValueError("Укажите члена комитета.")
        if self.kind in ("lp", "bulletin") and not self.period:
            raise ValueError("Укажите отчётный период.")
        if self.kind == "lp":
            if not re.fullmatch(r"20[0-9]{2}-Q[1-4]", self.period):
                raise ValueError("Укажите квартал в формате 2026-Q3.")
            if not self.metrics:
                raise ValueError("Добавьте хотя бы одну компанию.")
            pairs = {
                (m.name.casefold(), m.indicator.casefold(), m.unit.casefold()) for m in self.metrics
            }
            if len(pairs) != len(self.metrics):
                raise ValueError("Проверьте повторы показателей одной компании.")
        elif self.metrics:
            raise ValueError("Эта форма не использует показатели портфеля.")
        if not (
            self.metrics
            or self.reference
            or any(self.fields.values())
            or any(f.value for f in self.extra)
        ):
            raise ValueError("Заполните документ или выберите раздел резюме.")
        return self


async def snapshot(body: Draft):
    ref = body.reference
    if not ref:
        return None
    session = await documents.session(str(ref.id))
    report = session["report"]
    if (
        not report
        or ref.version != report["version"]
        or session["state"]
        or session["stale"]
        or session["error"]
        or report.get("finance_only")
        or report.get("comparison")
    ):
        raise HTTPException(409, "Выберите актуальную версию резюме и проверьте разделы.")
    if len(set(ref.sections)) != len(ref.sections) or max(ref.sections) >= len(report["sections"]):
        raise HTTPException(422, "Проверьте выбранные разделы.")
    return report


def render(body: Draft, report):
    try:
        data = fund_documents.export(body, report)
    except (TypeError, ValueError, OverflowError) as exc:
        raise HTTPException(422, "Сократите текст или выберите меньше разделов.") from exc
    ext, mime = (
        ("pptx", "presentationml.presentation")
        if body.kind == "presentation"
        else ("docx", "wordprocessingml.document")
    )
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument." + mime,
        headers={
            "Content-Disposition": f'attachment; filename="MMA-{body.kind}.{ext}"',
            "Cache-Control": "no-store",
        },
    )
