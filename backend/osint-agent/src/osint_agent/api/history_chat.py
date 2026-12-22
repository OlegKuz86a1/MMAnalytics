"""Чат с историей и карточки версий (задание Б B3, K5).

Маршруты проекта 06_ACCEPTANCE: POST /api/v2/chat/turns (разговор,
вопрос, область, дата) — ответ содержит текст, ссылки на фрагменты,
ограничения и статус достаточности. Актёр строится сервером; переданный
фонд или ID документа сами по себе доступ не дают. В боевом приложении
подключается через mount(container, context) после приёмки; модель SQL
напрямую не открывает.
"""

from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from osint_agent.knowledge.history_chat import HistoryChatService
from osint_agent.knowledge.pg_repository import KnowledgePgRepository
from osint_agent.knowledge.retrieval import EvidenceRetriever
from osint_agent.knowledge.rights import SqlRights, effective_rights, is_service_role

_PREFIX = "/api/v2"
_MAX_SELECTED_DOCUMENTS = 50


def _service(repo: KnowledgePgRepository) -> HistoryChatService:
    return HistoryChatService(repo, EvidenceRetriever(repo))


def mount(
    container: dict[str, Any],
    context: Any,
    *,
    repo: Callable[[], KnowledgePgRepository],
) -> None:
    """Подключить маршруты чата в тестовое приложение Б.

    context.resolve_actor(request) -> актёр с полями allowed_workspaces
    (см. osint_agent.knowledge.access.Principal).
    """
    chat = _service(repo())
    router = APIRouter(tags=["chat-b"])

    # Пустая область и пустой вопрос не отсекаются схемой: их обрабатывает
    # сервис и маршрут (403 workspace_required / ответ без материалов), как в
    # прежних попытках. Ограничены только длины — защита от чрезмерного ввода.
    class TurnIn(BaseModel):
        conversation_id: str = Field(max_length=200)
        question: str = Field(max_length=4000)
        workspace_id: str = Field(max_length=200)
        deal_id: str | None = Field(default=None, max_length=200)
        # дата среза: поздние публикации исключаются
        as_of: str | None = Field(default=None, max_length=10)
        # продукт версии исследования (Б B7): русское или английское название
        product: str | None = Field(default=None, max_length=110)

    class SelectIn(BaseModel):
        conversation_id: str = Field(max_length=200)
        workspace_id: str = Field(max_length=200)
        # выбор относится к тому же диапазону сделки, что и вопрос
        deal_id: str | None = Field(default=None, max_length=200)
        document_ids: list[str] = Field(default_factory=list, max_length=_MAX_SELECTED_DOCUMENTS)

    def _rights(request: Request) -> tuple[Any, bool, SqlRights]:
        """Актёр, признак служебной роли и права для SQL.

        Отсутствие актёра, отключённая учётная запись, отсутствующее имя или
        пустые права блокируют запрос (замечания Astra B3 попыток 1–3): доступ
        по умолчанию не выдаётся. Неограниченный доступ — только для явной
        служебной роли. У обычного пользователя отсутствующие права на
        сделки и этапы (нет поля или None) — пустой набор, а не «без
        ограничения» (замечание Astra, попытка 4)."""
        actor = context.resolve_actor(request)
        if actor is None:
            raise HTTPException(403, detail="actor_required")
        if getattr(actor, "disabled", False):
            raise HTTPException(403, detail="actor_disabled")
        is_service = is_service_role(getattr(actor, "is_service", None))
        if not is_service:
            name = getattr(actor, "name", None)
            # устойчивый идентификатор пользователя обязателен
            if not isinstance(name, str) or not name.strip():
                raise HTTPException(403, detail="actor_identity_required")
        rights = effective_rights(
            is_service=is_service,
            allowed_workspaces=getattr(actor, "allowed_workspaces", None),
            allowed_deals=getattr(actor, "allowed_deals", None),
            allowed_stages=getattr(actor, "allowed_stages", None),
        )
        if rights[0] is not None and not rights[0]:
            # права на пространство не выданы (нет поля, None, пусто, пробелы)
            raise HTTPException(403, detail="workspace_access_denied")
        return actor, is_service, rights

    @router.post("/api/v2/chat/turns")
    async def post_turn(body: TurnIn, request: Request) -> dict[str, Any]:
        actor, is_service, rights = _rights(request)
        try:
            answer = chat.ask(
                body.conversation_id,
                body.question,
                workspace_id=body.workspace_id,
                deal_id=body.deal_id,
                allowed_workspaces=rights[0],
                allowed_deals=rights[1],
                allowed_stages=rights[2],
                actor=getattr(actor, "name", "anonymous"),
                as_of=body.as_of,
                is_service=is_service,
                product=body.product,
            )
        except Exception as exc:  # noqa: BLE001
            # Тексты исключений поставщиков наружу не возвращаются (06_ACCEPTANCE).
            raise HTTPException(503, detail="chat_service_unavailable") from exc
        return asdict(answer)

    @router.post("/api/v2/chat/selection")
    async def select_documents(body: SelectIn, request: Request) -> dict[str, Any]:
        # Права на сделки/этапы применяются и при выборе, и на каждом вопросе.
        actor, is_service, rights = _rights(request)
        try:
            result = chat.select_documents(
                body.conversation_id,
                body.document_ids,
                workspace_id=body.workspace_id,
                deal_id=body.deal_id,
                allowed_workspaces=rights[0],
                allowed_deals=rights[1],
                allowed_stages=rights[2],
                actor=getattr(actor, "name", "anonymous"),
                is_service=is_service,
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(503, detail="chat_service_unavailable") from exc
        if result.get("error"):
            raise HTTPException(403, detail=result["error"])
        return result

    app = container.get("app")
    if app is None:
        raise RuntimeError("container['app'] must be a FastAPI application")
    app.router.routes.extend(router.routes)
    container["history_chat.unmount"] = lambda: unmount(container)


def unmount(container: dict[str, Any]) -> None:
    app = container.get("app")
    if app is None:
        return
    app.router.routes = [
        r for r in app.router.routes if not (getattr(r, "path", "").startswith(f"{_PREFIX}/chat"))
    ]
    container.pop("history_chat.unmount", None)
