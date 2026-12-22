"""FastAPI-обвязка приватного шлюза для тестового приложения Б.

В боевом приложении А подключает маршруты после проверки:
``mount(container, context)`` + ``unmount(container)``. Актёр строится
сервером через ``context.resolve_actor`` из сессии/токена — тело запроса
не может назначить роль (P2.1). Публичные маршруты согласуются отдельно,
поэтому здесь все пути под ``/api/v2/privacy``.

Без ``from __future__ import annotations``: модели запросов определяются
внутри mount(), и FastAPI должен видеть их как объекты, а не строки.
"""

from dataclasses import dataclass
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from osint_agent.privacy.gateway import AuthorizationDenied, PrivacyGateway
from osint_agent.privacy.journal import AuditJournal
from osint_agent.privacy.masking import MaskMapStore
from osint_agent.privacy.models import Actor, Attachment, Inputs, ResourceVersion
from osint_agent.privacy.policy import Policy

_PREFIX = "/api/v2/privacy"


@dataclass
class MountContext:
    """Серверный контекст: как из запроса получить актёра и ресурсы."""

    gateway: PrivacyGateway
    resolve_actor: Callable[[Request], Actor]
    resolve_resource: Callable[[str], ResourceVersion] | None = None
    version: str = "b0"


def mount(container: dict[str, Any], context: MountContext) -> None:
    """Подключить маршруты приватности в тестовое приложение Б."""
    router = APIRouter(prefix=_PREFIX, tags=["privacy-b"])

    class AuthorizeIn(BaseModel):
        action: str
        resource_version: dict[str, Any]

    class AttachmentIn(BaseModel):
        name: str
        mime_type: str
        verified: bool
        channels: dict[str, str] = Field(default_factory=dict)

    class PrepareIn(BaseModel):
        purpose: str
        provider_id: str
        resource_version: dict[str, Any]
        question: str = ""
        history: list[tuple[str, str]] = Field(default_factory=list)
        citations: list[str] = Field(default_factory=list)
        system_instructions: str = ""
        tool_results: list[str] = Field(default_factory=list)
        attachments: list[AttachmentIn] = Field(default_factory=list)
        minimal_fields: dict[str, str] | None = None
        task_id: str = ""

    class RestoreIn(BaseModel):
        masked_text: str
        mask_map_ref: str
        resource_version: dict[str, Any]

    def _resource(data: dict[str, Any]) -> ResourceVersion:
        if context.resolve_resource is not None:
            known = context.resolve_resource(str(data.get("version_id", "")))
            if known is not None:
                # Клиентские поля — только селекторы; классификация берётся сервером.
                return known
        return ResourceVersion(
            workspace_id=str(data.get("workspace_id", "")),
            version_id=str(data.get("version_id", "")),
            classification=str(data.get("classification", "restricted")),
            deal_id=data.get("deal_id"),
            snapshot_id=data.get("snapshot_id"),
        )

    @router.post("/authorize")
    async def authorize(body: AuthorizeIn, request: Request) -> dict[str, Any]:
        actor = context.resolve_actor(request)
        try:
            scope = context.gateway.authorize(actor, body.action, _resource(body.resource_version))
        except AuthorizationDenied as exc:
            raise HTTPException(403, detail=exc.reason)
        return {"scope": scope.__dict__ | {"actions": sorted(scope.actions)}}

    @router.post("/prepare")
    async def prepare(body: PrepareIn, request: Request) -> dict[str, Any]:
        actor = context.resolve_actor(request)
        inputs = Inputs(
            question=body.question,
            history=tuple(body.history),
            citations=tuple(body.citations),
            system_instructions=body.system_instructions,
            tool_results=tuple(body.tool_results),
            attachments=tuple(
                Attachment(name=a.name, mime_type=a.mime_type, verified=a.verified, channels=a.channels)
                for a in body.attachments
            ),
            minimal_fields=body.minimal_fields,
        )
        prepared = context.gateway.prepare_payload(
            actor,
            body.purpose,
            body.provider_id,
            inputs,
            _resource(body.resource_version),
            task_id=body.task_id,
        )
        d = prepared.decision
        return {
            "outcome": d.outcome,
            "reason": d.reason,
            "policy": d.policy.version,
            "provider_id": d.provider_id,
            "field_counts": d.field_counts,
            "mask_map_ref": prepared.mask_map_ref,
            "payload_preview": (prepared.payload or {}).get("question") if prepared.payload else None,
            "payload_full": prepared.payload if d.allowed else None,
        }

    @router.post("/restore")
    async def restore(body: RestoreIn, request: Request) -> dict[str, Any]:
        actor = context.resolve_actor(request)
        try:
            text = context.gateway.restore_for_viewer(actor, body.masked_text, body.mask_map_ref, _resource(body.resource_version))
        except AuthorizationDenied as exc:
            raise HTTPException(403, detail=exc.reason)
        return {"text": text}

    @router.get("/journal")
    async def journal(request: Request) -> list[dict[str, Any]]:
        actor = context.resolve_actor(request)
        # Журнал показывает только ответственный; обычный пользователь получает отказ.
        if actor.clearance < 3:
            raise HTTPException(403, detail="journal_requires_restricted_clearance")
        return [e.to_dict() for e in context.gateway.journal().all()]

    app = container.get("app")
    if app is None:
        raise RuntimeError("container['app'] must be a FastAPI application")
    # Плоское подключение: unmount() убирает маршруты по префиксу пути.
    app.router.routes.extend(router.routes)
    container["privacy.unmount"] = lambda: unmount(container)


def unmount(container: dict[str, Any]) -> None:
    """Функция очистки: убрать маршруты и ссылки из контейнера."""
    app = container.get("app")
    if app is None:
        return
    app.router.routes = [
        r for r in app.router.routes
        if not (getattr(r, "path", "").startswith(_PREFIX))
    ]
    container.pop("privacy.unmount", None)
