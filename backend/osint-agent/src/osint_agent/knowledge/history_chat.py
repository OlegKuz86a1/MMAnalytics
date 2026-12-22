"""Диалог по накопленной аналитике с проверяемыми источниками (задание Б B3, K5).

Ответ собирается кодом из найденных фрагментов: свободный вопрос не
запускает платную генерацию, модель не получает прямого доступа к SQL.
Каждый проверяемый вывод несёт ссылки на фрагменты и статус опоры:
подтверждено источником / заявление команды / подтверждений недостаточно.
«Почему отказали» опирается только на решение комитета с утверждённым
статусом; без решения — честно сообщается о нехватке оснований.

Правила разговора (K5):
- повторное открытие использует сохранённый выбор документов;
- смена сделки очищает закрытую часть контекста;
- местоимение при двух кандидатах требует уточнения;
- отзыв доступа пересобирает историю без отозванного документа;
- дата среза исключает поздние публикации.

Права (замечания Astra, попытки 1–5):
- неограниченный доступ — только явной служебной роли (is_service is True);
  у обычного пользователя отсутствующее право — пустой набор;
- выбранные документы проверяются по текущим правам при выборе и на каждом
  вопросе и ограничивают ВЕСЬ поиск (включая решения комитета) до LIMIT;
- при отзыве последнего выбранного документа поиск не расширяется.

Диапазон сделки (замечание Astra, раунд 4): выбор документов и ходы
принадлежат диапазону — сделке разговора либо вопросу без сделки. Смена
диапазона обрабатывается и при вопросе, и при выборе, до сохранения нового
выбора: выбор прежнего диапазона не действует в новом, а выбор, сделанный
для нового диапазона, не сбрасывается первым вопросом. При возврате в
диапазон его сохранённый выбор продолжает действовать (K5: повторное
открытие использует сохранённый выбор) и перепроверяется по текущим правам.

Версии глубоких исследований (задание Б B7): вопросы «кого сравнивали», «как
изменились оценки» и «чего не хватает» отвечаются по принятым версиям deep-1
после актуальной проверки сборщика. Подтверждение из страницы, поисковая
подсказка и гипотеза разделяются; карточки разных продуктов не смешиваются;
смена продукта, версии или фонда даёт отказ без чужих данных; перед выдачей
цитат и при загрузке диалога права проверяются заново.
"""

from __future__ import annotations

import calendar
import re
import time
from dataclasses import dataclass, field
from datetime import date as _date
from typing import Any

from osint_agent.knowledge.retrieval import EvidenceRetriever, open_fragment
from osint_agent.knowledge.rights import effective_rights


@dataclass
class SourceLink:
    chunk_id: str | None
    document_id: str | None
    title: str | None
    locator: str | None
    excerpt: str
    verification_status: str
    origin: str


@dataclass
class ChatAnswer:
    conversation_id: str
    turn_id: str
    question: str
    text: str
    # confirmed_by_source | team_claim_only | decision_based
    # | insufficient_confirmations | needs_clarification
    # | page_confirmation | search_hint_only (версии исследований, Б B7)
    support: str
    sufficiency: str  # supported | partially_supported | insufficient_confirmations
    sources: list[SourceLink] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    clarification: str | None = None


@dataclass
class ConversationState:
    id: str
    workspace_id: str
    actor: str  # пользователь-владелец разговора
    deal_id: str | None = None
    selected_document_ids: list[str] = field(default_factory=list)  # выбор документов (K5)
    # Выбор сделан пользователем и не снят: поиск идёт только по выбранным
    # документам. При отзыве последнего документа не сбрасывается — поиск не
    # расширяется на прочие материалы автоматически.
    selection_active: bool = False
    turns: list[dict] = field(default_factory=list)

    @staticmethod
    def make_key(conversation_id: str, workspace_id: str, actor: str, deal_id: str | None) -> tuple:
        """Ключ изоляции: фонд, пользователь, сделка и диалог.

        Одинаковый conversation_id у разных пользователей или фондов —
        разные разговоры (замечание Astra к B3, попытка 1)."""
        return (workspace_id, actor, deal_id or "-", conversation_id)


_PRONOUN_HINTS = ("он ", "она ", "они ", "этот", "эта ", "это ", "тот ", "у него", "у неё")

_SELECTION_EMPTY_TEXT = (
    "Выбранные для разговора документы недоступны: доступ отозван или документы "
    "отозваны. Поиск не расширяется на прочие материалы автоматически. "
    "Выберите документы заново или снимите выбор."
)


def _normalize_company(name: str) -> str:
    """Нормализованное название компании: регистр и пробелы не влияют на
    сопоставление (замечание Astra, B7 попытка 3). Подтверждённый
    идентификатор компании в deep-1 не хранится — ключ identity:
    нормализованное название + домен."""
    return " ".join(str(name or "").split()).casefold()


def _iso_day(value: str | None) -> str | None:
    """Дата среза вопроса: полный календарный день ISO «ГГГГ-ММ-ДД» либо
    «ГГГГ-ММ» (последний день месяца, как в SQL-отборе list_deep_versions).
    Иное — None: некорректная дата не игнорируется молча, это отказ
    invalid_date (поведение B7 зафиксировано тестом, замечание Astra)."""
    text = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        year, month, day = int(text[:4]), int(text[5:7]), int(text[8:10])
        try:
            _date(year, month, day)
        except ValueError:
            return None
        return text
    if re.fullmatch(r"\d{4}-\d{2}", text):
        year, month = int(text[:4]), int(text[5:7])
        if 1 <= month <= 12:
            try:
                # Нулевого года в календаре нет: «0000-02» не превращается
                # в «0000-02-29» и не доходит до SQL (замечание Astra, B7).
                return _date(year, month, calendar.monthrange(year, month)[1]).isoformat()
            except ValueError:
                return None
    return None


class HistoryChatService:
    def __init__(self, repo: Any, retriever: EvidenceRetriever | None = None) -> None:
        self.repo = repo
        self.retriever = retriever or EvidenceRetriever(repo)
        self._conversations: dict[tuple, ConversationState] = {}
        # Текущий диапазон сделки разговора: (фонд, пользователь, диалог) ->
        # сделка или None (вопрос без сделки). Состояния диапазонов изолированы:
        # смена диапазона не переносит в новый ни выбор, ни ходы (K5).
        self._conversation_deals: dict[tuple, str | None] = {}

    # --- разговор -------------------------------------------------------------------

    def open_conversation(
        self,
        conversation_id: str,
        workspace_id: str,
        deal_id: str | None = None,
        *,
        actor: str = "anonymous",
    ) -> ConversationState:
        """Повторное открытие: сохранённая версия и выбор документов (K5).

        Состояние изолировано по (фонд, пользователь, сделка, диалог)."""
        if not workspace_id:
            raise ValueError("workspace_required")
        key = ConversationState.make_key(conversation_id, workspace_id, actor, deal_id)
        st = self._conversations.get(key)
        if st is None:
            st = ConversationState(
                id=conversation_id, workspace_id=workspace_id, actor=actor, deal_id=deal_id
            )
            self._conversations[key] = st
        return st

    def selected_documents(
        self,
        conversation_id: str,
        *,
        workspace_id: str,
        actor: str = "anonymous",
        deal_id: str | None = None,
    ) -> list[str]:
        if not workspace_id:
            return []
        st = self._conversations.get(
            ConversationState.make_key(conversation_id, workspace_id, actor, deal_id)
        )
        return list(st.selected_document_ids) if st else []

    def ask(
        self,
        conversation_id: str,
        question: str,
        *,
        workspace_id: str,
        deal_id: str | None = None,
        allowed_workspaces: list[str] | None = None,
        allowed_deals: list[str] | None = None,
        allowed_stages: list[str] | None = None,
        actor: str = "anonymous",
        as_of: str | None = None,
        is_service: bool = False,
        product: str | None = None,
    ) -> ChatAnswer:
        # Права проверяются ДО создания или выборки состояния: чужой вызов
        # не должен ни видеть, ни создавать разговор (замечание Astra, B3).
        # Неограниченный доступ — только явной служебной роли; у обычного
        # пользователя отсутствующие права — пустой набор (попытка 4).
        if not workspace_id:
            return self._revoked_answer(conversation_id, question, ["workspace_required"])
        allowed_workspaces, allowed_deals, allowed_stages = effective_rights(
            is_service=is_service,
            allowed_workspaces=allowed_workspaces,
            allowed_deals=allowed_deals,
            allowed_stages=allowed_stages,
        )
        if allowed_workspaces is not None and workspace_id not in allowed_workspaces:
            return self._revoked_answer(conversation_id, question, ["workspace_access_revoked"])

        st = self.open_conversation(conversation_id, workspace_id, deal_id, actor=actor)

        # Смена или снятие сделки: закрытая часть контекста прежнего диапазона
        # (выбор и ходы) в новый диапазон не переносится (K5). Состояния
        # диапазонов изолированы ключом; здесь фиксируется только сам факт смены.
        limitations: list[str] = []
        current_deal = deal_id or None
        if self._sync_deal_scope(st, current_deal):
            limitations.append("deal_switch_context_cleared")

        low = (question or "").lower()
        deep_intent = self._deep_intent(low)
        if deep_intent:
            return self._answer_deep(
                st,
                question,
                deep_intent,
                product=product,
                as_of=as_of,
                allowed_workspaces=allowed_workspaces or [workspace_id],
                allowed_deals=allowed_deals,
                allowed_stages=allowed_stages,
                limitations=limitations,
            )

        # Уточнение: местоимение без выбранного документа при нескольких
        # кандидатах в разговоре (K5: если местоимение допускает две компании).
        if (
            not st.selected_document_ids
            and any(h in f" {low}" for h in _PRONOUN_HINTS)
            and len(st.turns) >= 1
        ):
            return self._answer(
                st,
                question,
                text=(
                    "Уточните, о какой компании или сделке идёт речь: в разговоре было несколько "
                    "кандидатов."
                ),
                support="needs_clarification",
                sufficiency="insufficient_confirmations",
                sources=[],
                limitations=limitations,
                clarification="which_company",
            )

        # Выбранные документы действуют только в пределах ТЕКУЩИХ прав: на
        # каждом вопросе выбор перепроверяется (замечание Astra, попытки 3–4).
        selection: list[str] | None = None  # None — выбора нет, ищем по всей разрешённой области
        if st.selection_active:
            selection = self._accessible_selection(
                st.selected_document_ids,
                workspace_id=workspace_id,
                deal_id=current_deal,
                allowed_workspaces=allowed_workspaces or [workspace_id],
                allowed_deals=allowed_deals,
                allowed_stages=allowed_stages,
            )
            if len(selection) != len(st.selected_document_ids):
                limitations.append("selection_access_changed")
            limitations.append(f"document_selection:{len(selection)}")
            if not selection:
                # Последний выбранный документ отозван: поиск не расширяется.
                return self._answer(
                    st,
                    question,
                    text=_SELECTION_EMPTY_TEXT,
                    support="insufficient_confirmations",
                    sufficiency="insufficient_confirmations",
                    sources=[],
                    limitations=limitations + ["selection_empty"],
                )

        # Поиск по истории: точный + текстовый; векторы подключает retriever.
        # Выбранные документы ограничивают выдачу в SQL, до LIMIT.
        res = self.retriever.retrieve(
            question,
            mode="hybrid",
            workspace_id=workspace_id,
            deal_id=deal_id,
            until=as_of,
            allowed_deals=allowed_deals,
            allowed_stages=allowed_stages,
            document_ids=selection,
            limit=8,
        )
        limitations.extend(res.limitations or [])
        if as_of:
            limitations.append(f"as_of_cutoff:{as_of}")

        # Повторная проверка прав при открытии каждого фрагмента (K4).
        chosen = set(selection or ())
        verified: list[tuple[Any, SourceLink]] = []
        for it in res.items:
            if chosen and it.document_id not in chosen:
                # Прочие документы в ответ при выбранном диапазоне не попадают.
                limitations.append("outside_selection_dropped")
                continue
            row = open_fragment(
                self.repo,
                it.chunk_id,
                allowed_workspaces=allowed_workspaces or [workspace_id],
                allowed_deals=allowed_deals,
                allowed_stages=allowed_stages,
            )
            if row is None:
                limitations.append("fragment_access_revoked")
                continue
            verified.append((it, self._to_link(it, row)))

        intent = self._intent(low)
        if intent == "decision":
            return self._answer_decision(
                st,
                question,
                verified,
                limitations,
                as_of=as_of,
                allowed_deals=allowed_deals,
                allowed_stages=allowed_stages,
                document_ids=selection,
            )
        if intent == "confirm_resource":
            return self._answer_confirmation(
                st,
                question,
                verified,
                limitations,
                as_of=as_of,
                allowed_deals=allowed_deals,
                allowed_stages=allowed_stages,
                document_ids=selection,
            )
        return self._answer_general(st, question, verified, limitations)

    def select_documents(
        self,
        conversation_id: str,
        document_ids: list[str],
        *,
        workspace_id: str,
        deal_id: str | None = None,
        allowed_workspaces: list[str] | None = None,
        allowed_deals: list[str] | None = None,
        allowed_stages: list[str] | None = None,
        actor: str = "anonymous",
        is_service: bool = False,
    ) -> dict:
        """Отдельный выбор документов для диалога (K5).

        Без области или без прав выбор запрещён: состояние разговора не
        создаётся. Каждый документ проверяется по текущим правам, фонду и
        сделке разговора: несуществующий или недоступный документ не
        выбирается (замечание Astra, попытка 4). Пустой список — явное
        снятие выбора."""
        requested = list(dict.fromkeys(document_ids or ()))
        if not workspace_id:
            return {"error": "workspace_required", "selected": [], "rejected": requested}
        spaces, deals, stages = effective_rights(
            is_service=is_service,
            allowed_workspaces=allowed_workspaces,
            allowed_deals=allowed_deals,
            allowed_stages=allowed_stages,
        )
        if spaces is not None and workspace_id not in spaces:
            return {"error": "workspace_access_revoked", "selected": [], "rejected": requested}
        accepted: list[str] = []
        rejected: list[str] = []
        for document_id in requested:
            ok = self._document_allowed(
                document_id,
                workspace_id=workspace_id,
                deal_id=deal_id,
                allowed_workspaces=spaces or [workspace_id],
                allowed_deals=deals,
                allowed_stages=stages,
            )
            (accepted if ok else rejected).append(document_id)
        st = self.open_conversation(conversation_id, workspace_id, deal_id, actor=actor)
        # Смена диапазона обрабатывается здесь, а не откладывается до первого
        # вопроса: иначе первый вопрос по новой сделке сбрасывал свежий выбор
        # (замечание Astra, раунд 4). Выбор относится к диапазону запроса.
        switched = self._sync_deal_scope(st, deal_id or None)
        st.selected_document_ids = accepted
        st.selection_active = bool(requested)
        return {
            "conversation_id": conversation_id,
            "selected": accepted,
            "rejected": rejected,
            "selection_active": st.selection_active,
            # выбор относится к другому диапазону сделки, чем предыдущий ход:
            # выбор и ходы прежнего диапазона в этот не переносятся
            "deal_switched": switched,
        }

    _NO_SCOPE = object()

    def _sync_deal_scope(self, st: ConversationState, deal_id: str | None) -> bool:
        """Фиксирует текущий диапазон сделки разговора. True — диапазон сменился.

        Выбор документов и ходы хранятся в состоянии своего диапазона. При
        смене они не переносятся и не удаляются: при возврате в диапазон
        сохранённый выбор продолжает действовать и перепроверяется правами."""
        conv_key = (st.workspace_id, st.actor, st.id)
        known = self._conversation_deals.get(conv_key, self._NO_SCOPE)
        self._conversation_deals[conv_key] = deal_id
        return known is not self._NO_SCOPE and known != deal_id

    def _document_allowed(
        self,
        document_id: str,
        *,
        workspace_id: str,
        deal_id: str | None,
        allowed_workspaces: list[str] | None,
        allowed_deals: list[str] | None,
        allowed_stages: list[str] | None,
    ) -> bool:
        """Документ доступен по текущим правам и лежит в фонде и сделке
        разговора. Несуществующий идентификатор недоступен так же, как
        чужой: наличие документа не раскрывается."""
        doc = self.repo.get_document_by_id(
            document_id,
            allowed_workspaces=allowed_workspaces,
            allowed_deals=allowed_deals,
            allowed_stages=allowed_stages,
        )
        if not doc:
            return False
        if (doc.get("workspace_id") or "") != (workspace_id or ""):
            return False
        return not deal_id or (doc.get("deal_id") or None) == deal_id

    def _accessible_selection(
        self,
        document_ids: list[str],
        *,
        workspace_id: str,
        deal_id: str | None,
        allowed_workspaces: list[str] | None,
        allowed_deals: list[str] | None,
        allowed_stages: list[str] | None,
    ) -> list[str]:
        """Выбранные документы, доступные по ТЕКУЩИМ правам и области вопроса."""
        seen: set[str] = set()
        out: list[str] = []
        for document_id in document_ids:
            if document_id in seen:
                continue
            seen.add(document_id)
            if self._document_allowed(
                document_id,
                workspace_id=workspace_id,
                deal_id=deal_id,
                allowed_workspaces=allowed_workspaces,
                allowed_deals=allowed_deals,
                allowed_stages=allowed_stages,
            ):
                out.append(document_id)
        return out

    @staticmethod
    def _revoked_answer(conversation_id: str, question: str, limitations: list[str]) -> ChatAnswer:
        return ChatAnswer(
            conversation_id=conversation_id,
            turn_id=f"t{int(time.time() * 1000)}",
            question=question,
            text="Доступ к пространству отозван.",
            support="insufficient_confirmations",
            sufficiency="insufficient_confirmations",
            limitations=list(limitations),
        )

    # --- распознавание намерения -------------------------------------------------------

    _DEEP_INTENTS = (
        (
            "deep_estimates",
            (
                "как изменились оценк",
                "изменилась оценк",
                "изменились оценк",
                "сравни оценк",
                "оценки рынка",
            ),
        ),
        (
            "deep_gaps",
            (
                "чего не хватает",
                "каких данных не хватает",
                "что ещё нужно",
                "что еще нужно",
                "пробелы",
            ),
        ),
        (
            "deep_comparison",
            (
                "кого сравнивали",
                "с кем сравнивал",
                "какие аналоги",
                "конкурент",
                "лидер рынка",
                "лидера рынка",
                "лидерств",
                "долю рынка",
                "доля рынка",
                "доле рынка",
                "доли рынка",
                "кандидаты для сравнения",
            ),
        ),
    )

    @classmethod
    def _deep_intent(cls, low: str) -> str | None:
        """Вопрос по версиям глубоких исследований (задание Б B7)."""
        for name, words in cls._DEEP_INTENTS:
            if any(w in low for w in words):
                return name
        return None

    def _open_deep_document(
        self, document_id: str, *, allowed_workspaces, allowed_deals, allowed_stages
    ) -> dict | None:
        """Документ версии с повторной проверкой текущих прав (K4)."""
        from osint_agent.knowledge.deep_research import DEEP_SOURCE_TYPE

        document = self.repo.get_document_by_id(
            document_id,
            allowed_workspaces=allowed_workspaces,
            allowed_deals=allowed_deals,
            allowed_stages=allowed_stages,
        )
        if document is None or document.get("source_type") != DEEP_SOURCE_TYPE:
            return None
        return document

    def _deep_versions(
        self,
        *,
        workspace_id: str,
        deal_id: str | None,
        product: str | None,
        as_of: str | None,
        document_ids: list[str] | None,
        allowed_workspaces,
        allowed_deals,
        allowed_stages,
        limit: int | None = None,
    ) -> list[dict]:
        """Версии deep-1 фонда: отбор по правам в SQL до LIMIT, затем повторная
        проверка при открытии каждого документа — от позднего среза к раннему.

        limit=None — без ограничения: неоднозначность компаний проверяется на
        всём разрешённом пересечении (замечание Astra, B7 попытка 3).
        Возвращает словари вида {document_id, report_id, cutoff, created_at,
        ru, en, company, company_norm, domain, package, deep}; `deep` — после
        актуальной проверки сборщика."""
        import json

        from osint_agent.knowledge.deep_research import presented

        rows = self.repo.list_deep_versions(
            workspace_id=workspace_id,
            deal_id=deal_id,
            allowed_deals=allowed_deals,
            allowed_stages=allowed_stages,
            product=product,
            until=as_of,
            document_ids=document_ids,
            limit=limit,
        )
        out: list[dict] = []
        for row in rows:
            document_id = str(row["document_id"])
            if (
                self._open_deep_document(
                    document_id,
                    allowed_workspaces=allowed_workspaces,
                    allowed_deals=allowed_deals,
                    allowed_stages=allowed_stages,
                )
                is None
            ):
                continue  # отозван или права сняты: в ответ не попадает
            payload = row.get("summary_json")
            if isinstance(payload, str):
                payload = json.loads(payload)
            company = payload["deep"]["company"]
            out.append(
                {
                    "document_id": document_id,
                    "report_id": str(row["report_id"]),
                    "cutoff": payload["cutoff"],
                    "created_at": payload["created_at"],
                    "ru": payload["ru"],
                    "en": payload["en"],
                    "company": company,
                    "company_norm": _normalize_company(company),
                    "domain": payload["deep"]["domain"],
                    "package": payload,
                    "deep": presented(payload)["deep"],
                }
            )
        return out

    @staticmethod
    def _same_product(version: dict, product: str) -> bool:
        wanted = product.strip().casefold()
        return wanted in (version["ru"].casefold(), version["en"].casefold())

    @staticmethod
    def _same_identity(left: dict, right: dict) -> bool:
        """Единый критерий одной компании: нормализованное название + домен
        (+ оба названия продукта). Сходство названий само по себе
        недостаточно (замечание Astra, B7 попытка 3)."""
        return (
            left["company_norm"],
            left["domain"],
            left["ru"].casefold(),
            left["en"].casefold(),
        ) == (
            right["company_norm"],
            right["domain"],
            right["ru"].casefold(),
            right["en"].casefold(),
        )

    @staticmethod
    def _identity_of(version: dict) -> tuple[str, str]:
        return (version["company_norm"], version["domain"])

    def _answer_deep(
        self,
        st,
        question,
        intent: str,
        *,
        product: str | None,
        as_of: str | None,
        allowed_workspaces,
        allowed_deals,
        allowed_stages,
        limitations: list[str],
    ) -> ChatAnswer:
        """Ответ по версиям глубоких исследований (задание Б B7).

        Выбранные документы ограничивают отбор до поиска. Смена продукта,
        версии или фонда — отказ без источников. Карточки берутся после
        актуальной проверки сборщика; уровни разделены в тексте и ссылках."""
        from osint_agent.knowledge.deep_answers import (
            answer_comparison,
            answer_estimates,
            answer_gaps,
            answer_rejection,
        )

        scope = dict(
            workspace_id=st.workspace_id,
            deal_id=st.deal_id,
            allowed_workspaces=allowed_workspaces,
            allowed_deals=allowed_deals,
            allowed_stages=allowed_stages,
        )

        def reject(reason: str) -> ChatAnswer:
            draft = answer_rejection(reason)
            return self._answer(
                st,
                question,
                text=draft.text,
                support=draft.support,
                sufficiency=draft.sufficiency,
                sources=[],
                limitations=limitations + draft.limitations,
            )

        selected: list[str] | None = None
        if st.selection_active:
            selected = self._accessible_selection(
                st.selected_document_ids,
                workspace_id=st.workspace_id,
                deal_id=st.deal_id,
                allowed_workspaces=allowed_workspaces,
                allowed_deals=allowed_deals,
                allowed_stages=allowed_stages,
            )
            if len(selected) != len(st.selected_document_ids):
                limitations.append("selection_access_changed")
            limitations.append(f"document_selection:{len(selected)}")
            if not selected:
                return self._answer(
                    st,
                    question,
                    text=_SELECTION_EMPTY_TEXT,
                    support="insufficient_confirmations",
                    sufficiency="insufficient_confirmations",
                    sources=[],
                    limitations=limitations + ["selection_empty"],
                )

        if _iso_day(as_of) is None and as_of:
            # Некорректная дата: дата среза обязана быть полным календарным
            # днём ISO (ГГГГ-ММ-ДД). Нечислимую дату молча игнорировать
            # нельзя — отказ без источников и без поиска (поведение B7
            # зафиксировано тестом, замечание Astra: «уточните поведение»).
            return reject("invalid_date")

        if selected is not None:
            # Пересечение (замечание Astra, B7 попытка 1 → 2): выбранные
            # документы ∩ продукт ∩ дата. Права применены дважды — в
            # _accessible_selection и в SQL. Область на весь фонд при пустом
            # пересечении не расширяется.
            versions = self._deep_versions(
                product=product, as_of=as_of, document_ids=selected, **scope
            )
            if not versions:
                # Диагноз без расширения области.
                all_selected = self._deep_versions(
                    product=None, as_of=None, document_ids=selected, **scope
                )
                if not all_selected:
                    return reject("selection_has_no_research_versions")
                day = _iso_day(as_of)
                if day and all(v["cutoff"] > day for v in all_selected):
                    return reject("version_after_cutoff")
                if product and not any(self._same_product(v, product) for v in all_selected):
                    return reject("product_mismatch")
                return reject("selection_intersection_empty")
        else:
            versions = self._deep_versions(product=product, as_of=as_of, document_ids=None, **scope)
            if not versions:
                known = self._deep_versions(product=None, as_of=None, document_ids=None, **scope)
                if not known:
                    return reject("no_deep_versions")
                if product and not any(self._same_product(v, product) for v in known):
                    return reject("product_not_found")
                return reject("no_version_at_cutoff")

        if not product:
            names = sorted({v["ru"] for v in versions})
            if len(names) > 1:
                # Разные продукты в пересечении без указания продукта: запросить
                # выбор, карточки не смешиваются (замечание Astra, B7).
                return self._answer(
                    st,
                    question,
                    text=(
                        "В выбранном есть версии по нескольким продуктам. Укажите продукт: "
                        + ", ".join(f"«{name}»" for name in names)
                        + ". Карточки разных продуктов не смешиваются."
                    ),
                    support="needs_clarification",
                    sufficiency="insufficient_confirmations",
                    sources=[],
                    limitations=limitations + ["which_product"],
                    clarification="which_product",
                )
        # Неоднозначность компаний — на всём разрешённом пересечении
        # (list_deep_versions вызывается без LIMIT): разные компании с общим
        # сайтом и одинаковыми названиями продукта не смешиваются (замечание
        # Astra, B7 попытка 3). В явном выборе — остановка сравнения, вне
        # выбора — запрос компании; цифры и ссылки в оба ответа не включаются.
        identities = sorted({self._identity_of(v) for v in versions})
        if len(identities) > 1:
            if selected is not None:
                return reject("company_domain_mismatch")
            companies = sorted({v["company"] for v in versions})
            return self._answer(
                st,
                question,
                text=(
                    "Одинаковые названия продукта относятся к разным компаниям. "
                    "Укажите компанию: "
                    + ", ".join(f"«{name}»" for name in companies)
                    + ". Карточки разных компаний не смешиваются; "
                    + "выберите документы нужной компании."
                ),
                support="needs_clarification",
                sufficiency="insufficient_confirmations",
                sources=[],
                limitations=limitations + ["which_company"],
                clarification="which_company",
            )

        limitations.append(f"research_versions:{len(versions)}")
        builder = {
            "deep_comparison": answer_comparison,
            "deep_estimates": answer_estimates,
            "deep_gaps": answer_gaps,
        }[intent]
        draft = builder(versions)
        sources = [
            SourceLink(
                chunk_id=None,
                document_id=note.document_id,
                title=note.title,
                locator=note.locator(),
                excerpt=note.quote,
                verification_status=note.level,
                origin="deep_research",
            )
            for note in draft.sources
        ]
        return self._answer(
            st,
            question,
            text=draft.text,
            support=draft.support,
            sufficiency=draft.sufficiency,
            sources=sources,
            limitations=limitations + draft.limitations,
        )

    def load_conversation(
        self,
        conversation_id: str,
        *,
        workspace_id: str,
        deal_id: str | None = None,
        actor: str = "anonymous",
        allowed_workspaces: list[str] | None = None,
        allowed_deals: list[str] | None = None,
        allowed_stages: list[str] | None = None,
        is_service: bool = False,
    ) -> dict | None:
        """Загрузка диалога с повторной проверкой прав (задание Б B7).

        Тексты источников не выдаются: для каждого хода считается, сколько
        документов источников доступны по текущим правам. Чужой фонд,
        пользователь или отозванное пространство дают None."""
        if not workspace_id:
            return None
        spaces, deals, stages = effective_rights(
            is_service=is_service,
            allowed_workspaces=allowed_workspaces,
            allowed_deals=allowed_deals,
            allowed_stages=allowed_stages,
        )
        if spaces is not None and workspace_id not in spaces:
            return None
        key = ConversationState.make_key(conversation_id, workspace_id, actor, deal_id)
        st = self._conversations.get(key)
        if st is None:
            return None

        def accessible(document_id: str) -> bool:
            return self._document_allowed(
                document_id,
                workspace_id=st.workspace_id,
                deal_id=st.deal_id,
                allowed_workspaces=spaces or [workspace_id],
                allowed_deals=deals,
                allowed_stages=stages,
            )

        turns = []
        for turn in st.turns:
            documents = list(dict.fromkeys(turn.get("source_document_ids") or []))
            available = sum(1 for document_id in documents if accessible(document_id))
            turns.append(
                {
                    "turn_id": turn["turn_id"],
                    "question": turn["question"],
                    "support": turn["support"],
                    "sufficiency": turn["sufficiency"],
                    "sources_total": len(documents),
                    "sources_available": available,
                    "sources_revoked": len(documents) - available,
                }
            )
        selection = (
            self._accessible_selection(
                st.selected_document_ids,
                workspace_id=st.workspace_id,
                deal_id=st.deal_id,
                allowed_workspaces=spaces or [workspace_id],
                allowed_deals=deals,
                allowed_stages=stages,
            )
            if st.selection_active
            else []
        )
        return {
            "conversation_id": st.id,
            "workspace_id": st.workspace_id,
            "deal_id": st.deal_id,
            "turns": turns,
            "selection_active": st.selection_active,
            "selected_document_ids": selection,
            "selection_revoked": len(st.selected_document_ids) - len(selection),
        }

    @staticmethod
    def _intent(low: str) -> str:
        decision_words = ("почему отказал", "почему отклон", "причина отказа", "почему мы отказали")
        if any(w in low for w in decision_words):
            return "decision"
        confirm_words = (
            "подтверждён",
            "подтвержден",
            "подтверждено ли",
            "правда ли",
            "достаточно ли",
        )
        if any(w in low for w in confirm_words):
            return "confirm_resource"
        return "general"

    # --- сборка ответов ------------------------------------------------------------------

    @staticmethod
    def _scope_kwargs(
        st: ConversationState,
        as_of: str | None,
        allowed_deals: list[str] | None = None,
        allowed_stages: list[str] | None = None,
        document_ids: list[str] | None = None,
    ) -> dict:
        """Область, ТЕКУЩИЕ права и выбранные документы для любого пути поиска
        тезисов (замечания Astra, попытки 3–4: решения комитета, факты и
        заявления команды подчиняются тем же правам сделок и этапов, что и
        поиск, и не выходят за выбранные документы)."""
        return {
            "deal_id": st.deal_id,
            "until": as_of,
            "allowed_deals": allowed_deals,
            "allowed_stages": allowed_stages,
            "document_ids": document_ids,
        }

    _DECISION_STOPWORDS = {
        "почему",
        "отказ",
        "отказали",
        "отклонили",
        "причина",
        "комитет",
        "комитета",
        "сделка",
        "сделке",
        "вопрос",
        "какой",
        "какова",
        "объясните",
        "расскажите",
    }

    @staticmethod
    def _subject_stems(question: str) -> list[str]:
        """Существительные субъекта вопроса (для соотнесения с решением)."""
        import re as _re

        words = [w for w in _re.findall(r"\w+", question.lower()) if len(w) >= 4]
        return [w[:5] for w in words if w not in HistoryChatService._DECISION_STOPWORDS]

    def _answer_decision(
        self,
        st,
        question,
        verified,
        limitations,
        *,
        as_of=None,
        allowed_deals=None,
        allowed_stages=None,
        document_ids=None,
    ) -> ChatAnswer:
        """«Почему отказали»: только решение комитета с утверждённым статусом (K5),
        соотнесённое с субъектом вопроса: решение по другой компании причины не даёт.
        Права сделок/этапов и выбранные документы применяются к поиску решений."""
        rows = self.repo.search_claims(
            st.workspace_id,
            claim_type="decision",
            verification="confirmed",
            **self._scope_kwargs(st, as_of, allowed_deals, allowed_stages, document_ids),
        )
        stems = self._subject_stems(question)
        if stems:

            def _matches(r: dict) -> bool:
                blob = ((r.get("statement") or "") + " " + (r.get("quote") or "")).lower()
                return any(s in blob for s in stems)

            rows = [r for r in rows if _matches(r)]
            # Субъект вопроса назван, но решения о нём нет: честный отказ,
            # даже если в контексте есть решение по другому объекту.
        elif len(rows) > 1:
            # Субъект не назван и решений несколько — нужно уточнение.
            rows = []
        links = [self._row_to_link(r) for r in rows]
        if not links:
            # Без решения причину не выводим из риска или статуса сделки (приёмка B3)
            # и не прикладываем посторонние фрагменты: вывода нет — ссылок нет.
            return self._answer(
                st,
                question,
                text=(
                    "Доступных подтверждений недостаточно: утверждённого решения комитета "
                    "по этому вопросу в разрешённых материалах не найдено. Причину отказа "
                    "нельзя вывести из статуса сделки или оценки риска."
                ),
                support="insufficient_confirmations",
                sufficiency="insufficient_confirmations",
                sources=[],
                limitations=limitations + ["no_confirmed_decision"],
            )
        text = "Причина отказа — по решению комитета: " + " ".join(
            (r["quote"] or r["statement"])[:200] for r in rows[:2]
        )
        return self._answer(
            st,
            question,
            text=text,
            support="decision_based",
            sufficiency="supported",
            sources=links,
            limitations=limitations,
        )

    def _answer_confirmation(
        self,
        st,
        question,
        verified,
        limitations,
        *,
        as_of=None,
        allowed_deals=None,
        allowed_stages=None,
        document_ids=None,
    ) -> ChatAnswer:
        """«Ресурс датчика подтверждён?» — подтверждение только фактом с
        протоколом; заявление команды подтверждением не является (K5).

        Ищем по типу тезиса и статусу проверки в области разговора
        с текущими правами сделок/этапов и в выбранных документах."""
        scope = self._scope_kwargs(st, as_of, allowed_deals, allowed_stages, document_ids)
        facts = self.repo.search_claims(
            st.workspace_id, claim_type="fact", verification="confirmed", **scope
        )
        team_claims = self.repo.search_claims(st.workspace_id, claim_type="team_claim", **scope)
        if facts:
            links = [self._row_to_link(r) for r in facts]
            text = "Подтверждено протоколом: " + (facts[0]["quote"] or facts[0]["statement"])[:220]
            if team_claims:
                text += " Заявление команды о ресурсе 1 000 часов подтверждением не является."
            lim = limitations + (["team_claim_unconfirmed"] if team_claims else [])
            return self._answer(
                st,
                question,
                text=text,
                support="confirmed_by_source",
                sufficiency="supported",
                sources=links,
                limitations=lim,
            )
        if team_claims:
            links = [self._row_to_link(r) for r in team_claims]
            return self._answer(
                st,
                question,
                text=(
                    "Подтверждений в источниках недостаточно. Встречается только заявление команды "
                    "("
                    + (team_claims[0]["statement"] or "")[:160]
                    + "). Протокол, подтверждающий ресурс, не найден."
                ),
                support="team_claim_only",
                sufficiency="insufficient_confirmations",
                sources=links,
                limitations=limitations + ["only_team_claim"],
            )
        return self._answer(
            st,
            question,
            text=(
                "Доступных подтверждений недостаточно: по вопросу не найдено ни протокола, ни "
                "подтверждённого факта."
            ),
            support="insufficient_confirmations",
            sufficiency="insufficient_confirmations",
            sources=[],
            limitations=limitations,
        )

    def _row_to_link(self, r: dict) -> SourceLink:
        """Ссылка на источник: тезис + цитата документа (проверяемый вывод)."""
        statement = (r.get("statement") or "").strip()
        quote = (r.get("quote") or "").strip()
        excerpt = statement
        if quote:
            excerpt = f"{statement} [{quote}]" if statement else quote
        return SourceLink(
            chunk_id=None,
            document_id=str(r["document_id"]) if r.get("document_id") else None,
            title=r.get("title"),
            locator=r.get("locator"),
            excerpt=excerpt[:300],
            verification_status=r.get("verification_status") or "unreviewed",
            origin="claims",
        )

    def _answer_general(self, st, question, verified, limitations) -> ChatAnswer:
        if not verified:
            return self._answer(
                st,
                question,
                text="В разрешённых материалах ответ не найден; содержательный ответ не даётся.",
                support="insufficient_confirmations",
                sufficiency="insufficient_confirmations",
                sources=[],
                limitations=limitations + ["no_evidence_in_allowed_corpus"],
            )
        links = [link for _it, link in verified[:5]]
        text = "Найдено в материалах: " + " | ".join(link.excerpt[:120] for link in links[:3])
        supported = any(link.verification_status == "confirmed" for link in links)
        return self._answer(
            st,
            question,
            text=text,
            support="confirmed_by_source" if supported else "insufficient_confirmations",
            sufficiency="supported" if supported else "partially_supported",
            sources=links,
            limitations=limitations,
        )

    # --- служебное ------------------------------------------------------------------------

    def _to_link(self, it: Any, row: dict) -> SourceLink:
        return SourceLink(
            chunk_id=it.chunk_id,
            document_id=it.document_id,
            title=row.get("doc_title") or it.title,
            locator=(it.locator if isinstance(it.locator, str) else json_dumps_or_none(it.locator)),
            excerpt=it.excerpt,
            verification_status=row.get("verification_status") or it.verification_status,
            origin=it.origin,
        )

    @staticmethod
    def _claim_type_of(it: Any) -> str | None:
        """Тип тезиса фрагмента из заголовка чанка (claim:<тип>)."""
        heading = getattr(it, "heading", None)
        if heading and heading.startswith("claim:"):
            return heading.split(":", 1)[1]
        return None

    def _answer(
        self, st, question, *, text, support, sufficiency, sources, limitations, clarification=None
    ) -> ChatAnswer:
        turn_id = f"t{int(time.time() * 1000)}"
        st.turns.append(
            {
                "turn_id": turn_id,
                "question": question,
                "support": support,
                "sufficiency": sufficiency,
                "source_chunk_ids": [s.chunk_id for s in sources],
                "source_document_ids": list(
                    dict.fromkeys(s.document_id for s in sources if s.document_id)
                ),
            }
        )
        return ChatAnswer(
            conversation_id=st.id,
            turn_id=turn_id,
            question=question,
            text=text,
            support=support,
            sufficiency=sufficiency,
            sources=sources,
            limitations=list(dict.fromkeys(limitations)),
            clarification=clarification,
        )


def json_dumps_or_none(value: Any) -> str | None:
    import json

    if value is None:
        return None
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)
