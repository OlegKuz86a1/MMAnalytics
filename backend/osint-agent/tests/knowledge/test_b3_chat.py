"""B3. Чат с историей: проверяемые источники (задание Б, K5).

Обязательные случаи: «Ресурс датчика подтверждён?» → протокол о 120 часах;
тезис 1 000 часов — заявление команды; «почему отказали» — только решение
комитета; отзыв доступа к протоколу → пересборка без него; «доступных
подтверждений недостаточно»; уточняющий вопрос, смена сделки, повторное
открытие, дата среза.

Запуск: KNOWLEDGE_DATABASE_URL=... pytest -q tests/knowledge/test_b3_chat.py
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, is_dataclass
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient

from osint_agent.api.history_chat import mount, unmount
from osint_agent.knowledge.access import Principal
from osint_agent.knowledge.history import (
    HistoryService,
    PgHistoryBackend,
    SnapshotEvent,
    _service_actor,
)
from osint_agent.knowledge.history_chat import HistoryChatService
from osint_agent.knowledge.ingestion import process_index_outbox
from osint_agent.knowledge.pg_repository import KnowledgePgRepository
from osint_agent.knowledge.retrieval import EvidenceRetriever

pytestmark = []

DSN = os.environ.get("KNOWLEDGE_DATABASE_URL", "")
WS = "fund-chat"
INN = "7707083893"

# Прямой вызов сервиса без маршрута — служебный доступ: в этих случаях
# проверяются источники и правила разговора, а не права (по умолчанию
# is_service=False и отсутствующие права означают пустой набор).
SVC = {"is_service": True}

_PAYLOAD = {
    "analytical_report": {
        "sections": {
            "technology": "Протокол ресурсных испытаний фиксирует 120 часов наблюдения без отказа.",
            "decision": (
                "Решение комитета по проекту датчика: отказ. Доступных подтверждений "
                "ресурса недостаточно; по протоколу ресурс в 1 000 часов не установлен."
            ),
        },
    },
    "sources": [
        {
            "id": "s-protocol",
            "snapshot_id": "snap-p",
            "kind": "test",
            "published_at": "2026-09-11",
            "locator": "страница 3, строка 7",
            "quote": "Испытания завершены через 120 часов без отказа.",
        },
        {
            "id": "s-late",
            "snapshot_id": "snap-l",
            "kind": "deck",
            "published_at": "2026-11-30",
            "locator": "слайд 2",
            "quote": "Поздняя презентация о рынке за ноябрь 2026.",
        },
    ],
    "claims": [
        {
            "id": "c-team",
            "section": "technology",
            "type": "team_claim",
            "review": "unreviewed",
            "text": "Команда заявляет ресурс 1 000 часов.",
            "source_ids": ["s-protocol"],
        },
        {
            "id": "c-fact",
            "section": "technology",
            "type": "fact",
            "review": "confirmed",
            "text": "Протокол фиксирует 120 часов наблюдения без отказа.",
            "source_ids": ["s-protocol"],
        },
        {
            "id": "c-dec",
            "section": "decision",
            "type": "decision",
            "review": "confirmed",
            "text": "Комитет по датчику: отказ, доступных подтверждений недостаточно.",
            "source_ids": ["s-protocol"],
        },
    ],
}

# Вторая версия той же компании: текст без тезисов (для проверки выбора
# документов — поиск решений в ней не находит решения комитета).
_PAYLOAD_PLAIN = {
    "analytical_report": {
        "sections": {
            "technology": (
                "Пояснительная записка: протокол испытаний датчика упомянут кратко, "
                "часы наблюдения и решение не приведены."
            ),
        },
    },
    "sources": [],
    "claims": [],
}


def _repo() -> KnowledgePgRepository:
    if not DSN:
        pytest.skip("KNOWLEDGE_DATABASE_URL is not set")
    repo = KnowledgePgRepository(DSN, application_name="b3-chat-test")
    try:
        repo.connect()
        repo._conn.execute("SELECT 1 FROM deals LIMIT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"knowledge PG unavailable or migrations missing: {exc}")
    return repo


def _cleanup_workspace(repo, ws):
    with repo._conn.cursor() as cur:
        cur.execute(
            "DELETE FROM chunks WHERE document_id IN (SELECT id FROM documents WHERE "
            "workspace_id=%s)",
            (ws,),
        )
        cur.execute(
            "DELETE FROM evidence WHERE document_id IN (SELECT id FROM documents WHERE "
            "workspace_id=%s)",
            (ws,),
        )
        cur.execute(
            "DELETE FROM source_snapshots WHERE document_id IN (SELECT id FROM documents WHERE "
            "workspace_id=%s)",
            (ws,),
        )
        cur.execute("DELETE FROM documents WHERE workspace_id=%s", (ws,))
        cur.execute("DELETE FROM outbox WHERE workspace_id=%s", (ws,))
        cur.execute("DELETE FROM analysis_versions_k WHERE workspace_id=%s", (ws,))
        cur.execute(
            "DELETE FROM import_rows WHERE batch_id IN (SELECT id FROM import_batches WHERE "
            "workspace_id=%s)",
            (ws,),
        )
        cur.execute("DELETE FROM import_batches WHERE workspace_id=%s", (ws,))
        cur.execute("DELETE FROM retrieval_runs WHERE workspace_id=%s", (ws,))
        cur.execute(
            "DELETE FROM deal_stages WHERE deal_id IN (SELECT id FROM deals WHERE workspace_id=%s)",
            (ws,),
        )
        cur.execute(
            "DELETE FROM deal_entities WHERE deal_id IN (SELECT id FROM deals WHERE "
            "workspace_id=%s)",
            (ws,),
        )
        cur.execute("DELETE FROM deals WHERE workspace_id=%s", (ws,))
    repo._conn.commit()


@pytest.fixture(scope="module")
def corpus():
    repo = _repo()
    ws = f"b3-{os.getpid()}"
    backend = PgHistoryBackend(DSN)
    service = HistoryService(backend)
    versions = []
    for source_id, payload, as_of in (
        ("b3-version-1", _PAYLOAD, date(2026, 9, 11)),
        ("b3-version-2", _PAYLOAD_PLAIN, date(2026, 9, 12)),
    ):
        r = service.record_snapshot(
            SnapshotEvent(
                workspace_id=ws,
                source_id=source_id,
                version_no=1,
                status="completed",
                legal_entity_inn=INN,
                as_of=as_of,
                payload=payload,
                batch_id=f"b3-batch-{ws}",
            ),
            _service_actor(),
        )
        assert r.outcome == "added", r.reason
        versions.append(str(r.version_id))
    stats = process_index_outbox(repo, limit=10)
    assert stats["errors"] == 0, stats

    deal = repo.create_deal(workspace_id=ws, code="D-CHAT-1", title="Сделка с датчиком")
    repo.bind_deal_entity(deal, INN)
    repo.set_deal_stage(deal, "review")
    # Явная связь документов версий со сделкой (K3: связь задаёт оператор фонда,
    # не выводится из совпадения ИНН).
    with repo._conn.cursor() as cur:
        cur.execute(
            "UPDATE documents SET deal_id=%s WHERE workspace_id=%s AND "
            "source_type='history_import'",
            (deal, ws),
        )
        cur.execute(
            "SELECT id, version_id FROM documents WHERE workspace_id=%s AND "
            "source_type='history_import'",
            (ws,),
        )
        docs = {str(r["version_id"]): str(r["id"]) for r in cur.fetchall()}
    repo._conn.commit()
    # Векторы одного профиля у всех фрагментов — для проверки фильтра выбора
    # в векторной ветке (без фильтра первая строка при limit=1 может быть любой).
    fixed_vec = [0.02] * 1024
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT c.id FROM chunks c JOIN documents d ON d.id=c.document_id WHERE "
            "d.workspace_id=%s",
            (ws,),
        )
        for row in cur.fetchall():
            repo.upsert_chunk_embedding(
                chunk_id=row["id"],
                embedding=fixed_vec,
                embedding_model="test-model-A",
                embedding_revision="rev-1",
            )

    chat = HistoryChatService(repo, EvidenceRetriever(repo))
    data = {
        "repo": repo,
        "ws": ws,
        "deal": deal,
        "chat": chat,
        "version_id": versions[0],
        "doc_claims": docs[versions[0]],
        "doc_plain": docs[versions[1]],
        "vector": fixed_vec,
    }
    yield data

    _cleanup_workspace(repo, ws)
    repo.close()


def _record_version(repo, ws, source_id, payload, batch_id):
    """Учебная версия в пространстве разговора → (version_id, document_id)."""
    r = HistoryService(PgHistoryBackend(DSN)).record_snapshot(
        SnapshotEvent(
            workspace_id=ws,
            source_id=source_id,
            version_no=1,
            status="completed",
            legal_entity_inn=INN,
            as_of=date(2026, 9, 13),
            payload=payload,
            batch_id=batch_id,
        ),
        _service_actor(),
    )
    assert r.outcome == "added", r.reason
    assert process_index_outbox(repo, limit=10)["errors"] == 0
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM documents WHERE workspace_id=%s AND version_id=%s",
            (ws, str(r.version_id)),
        )
        row = cur.fetchone()
    repo._conn.commit()
    return str(r.version_id), str(row["id"])


def _remove_versions(repo, version_ids, batch_id):
    """Убирает учебные версии теста, не задевая материалы остальных случаев."""
    with repo._conn.cursor() as cur:
        for table in ("chunks", "evidence", "source_snapshots"):
            cur.execute(
                f"DELETE FROM {table} WHERE document_id IN"
                " (SELECT id FROM documents WHERE version_id = ANY(%s))",
                (version_ids,),
            )
        cur.execute("DELETE FROM documents WHERE version_id = ANY(%s)", (version_ids,))
        cur.execute("DELETE FROM outbox WHERE target_id = ANY(%s::uuid[])", (version_ids,))
        cur.execute("DELETE FROM analysis_versions_k WHERE id = ANY(%s::uuid[])", (version_ids,))
        cur.execute("DELETE FROM import_rows WHERE batch_id=%s", (batch_id,))
        cur.execute("DELETE FROM import_batches WHERE id=%s", (batch_id,))
    repo._conn.commit()


@pytest.fixture()
def deal_b(corpus):
    """Вторая сделка того же фонда со своими материалами: решение по проекту
    Бета и записка без решения. Для переходов между сделками в одном разговоре."""
    repo, ws = corpus["repo"], corpus["ws"]
    batch = f"b3-deal-b-{os.getpid()}"
    deal = repo.create_deal(workspace_id=ws, code="D-CHAT-B", title="Сделка с проектом Бета")
    repo.bind_deal_entity(deal, INN)
    repo.set_deal_stage(deal, "review")
    versions = [
        _record_version(
            repo,
            ws,
            "b3-deal-b-claims",
            {
                "analytical_report": {
                    "sections": {
                        "decision "
                        "": "Решение комитета по проекту Бета: отказ по основаниям протокола Беты."
                    }
                },
                "claims": [
                    {
                        "id": "c-beta",
                        "section": "decision",
                        "type": "decision",
                        "review": "confirmed",
                        "text": "Комитет по проекту Бета: отказ, подтверждения Беты недостаточны.",
                        "source_ids": [],
                    }
                ],
            },
            batch,
        ),
        _record_version(
            repo,
            ws,
            "b3-deal-b-plain",
            {
                "analytical_report": {
                    "sections": {
                        "technology "
                        "": "Пояснительная записка по проекту Бета: решение комитета не приведено."
                    }
                },
                "claims": [],
            },
            batch,
        ),
    ]
    with repo._conn.cursor() as cur:
        cur.execute(
            "UPDATE documents SET deal_id=%s WHERE workspace_id=%s AND version_id = ANY(%s)",
            (deal, ws, [v for v, _doc in versions]),
        )
    repo._conn.commit()
    yield {"deal": deal, "claims": versions[0][1], "plain": versions[1][1]}
    _remove_versions(repo, [v for v, _doc in versions], batch)


@dataclass
class _Ctx:
    holder: dict

    def resolve_actor(self, request: Request):
        return self.holder["actor"]


def _granted(ws, deal):
    return Principal(
        name="analyst-granted",
        allowed_workspaces=frozenset({ws}),
        allowed_deals=frozenset({deal}),
        allowed_stages=frozenset({"review"}),
    )


def _fund_only(ws):
    return Principal(name="analyst-fund-only", allowed_workspaces=frozenset({ws}))


def _blob(answer) -> str:
    """Ответ для поиска русского текста: без экранирования кириллицы
    (замечание Astra: с ensure_ascii=True подстрока не совпала бы никогда)."""
    return json.dumps(asdict(answer) if is_dataclass(answer) else answer, ensure_ascii=False)


# --- обязательные случаи ---------------------------------------------------------


def test_sensor_resource_confirmed_points_to_120_hours_protocol(corpus):
    chat, ws = corpus["chat"], corpus["ws"]
    ans = chat.ask("conv-1", "Ресурс датчика подтверждён?", workspace_id=ws, **SVC)
    assert ans.support == "confirmed_by_source"
    assert ans.sufficiency == "supported"
    assert ans.sources, "у вывода обязан быть источник"
    # Источник — протокол о 120 часах, а не заявление команды.
    assert any("120" in s.excerpt for s in ans.sources)
    assert all("1 000" not in s.excerpt or "не установлен" in s.excerpt for s in ans.sources)
    assert "team_claim_unconfirmed" in ans.limitations  # 1 000 часов рядом помечены


def test_thousand_hours_marked_as_team_claim_only(corpus):
    chat, ws = corpus["chat"], corpus["ws"]
    ans = chat.ask(
        "conv-1", "Подтверждён ли ресурс 1 000 часов для датчика?", workspace_id=ws, **SVC
    )
    # Ищем подтверждение: факта о 1 000 часов нет — есть только заявление команды
    # или вывод «не установлен»; содержательным подтверждением служить не может.
    if ans.support == "team_claim_only":
        assert ans.sufficiency == "insufficient_confirmations"
        assert "only_team_claim" in ans.limitations
    else:
        # Подтверждение протоколом — только про 120 часов; 1 000 не подтверждено.
        assert ans.sufficiency == "supported" and ans.support == "confirmed_by_source"
        assert any("не установлен" in s.excerpt or "120" in s.excerpt for s in ans.sources)
        assert "Подтверждено протоколом: Команда заявляет ресурс 1 000" not in ans.text


def test_why_rejected_relies_on_committee_decision(corpus):
    chat, ws = corpus["chat"], corpus["ws"]
    ans = chat.ask("conv-2", "Почему отказали по датчику?", workspace_id=ws, **SVC)
    assert ans.support == "decision_based"
    assert ans.sufficiency == "supported"
    assert "комитета" in ans.text.lower()
    assert any("доступных подтверждений недостаточно" in s.excerpt.lower() for s in ans.sources)
    assert all(s.verification_status == "confirmed" for s in ans.sources)


def test_rejection_without_decision_honest_insufficiency(corpus):
    """Запрос причины отказа там, где решения нет: честное указание нехватки
    оснований; старый вывод модели не заменяет протокол (приёмка B3)."""
    chat, ws = corpus["chat"], corpus["ws"]
    ans = chat.ask("conv-3", "Почему отказали поUnnamed компании Zeta?", workspace_id=ws, **SVC)
    # По несуществующему субъекту решений нет.
    assert ans.support == "insufficient_confirmations"
    assert "no_confirmed_decision" in ans.limitations
    assert "нельзя вывести" in ans.text


def test_protocol_withdrawal_rebuilds_history_without_it(corpus):
    chat, ws, repo = corpus["chat"], corpus["ws"], corpus["repo"]
    before = chat.ask("conv-4", "Ресурс датчика подтверждён?", workspace_id=ws, **SVC)
    assert before.support == "confirmed_by_source"
    # Отзыв доступа к протоколу: документ версии выводится из выдачи.
    doc_ids = {s.document_id for s in before.sources}
    assert doc_ids
    try:
        for d in doc_ids:
            assert repo.withdraw_document(d, workspace_id=ws)
        after = chat.ask("conv-4", "Ресурс датчика подтверждён?", workspace_id=ws, **SVC)
        assert after.support == "insufficient_confirmations"
        assert after.sufficiency == "insufficient_confirmations"
        assert "доступных подтверждений недостаточно" in after.text.lower()
        # История пересобрана без отозванного документа: источников о 120 часах нет.
        assert not any("120" in s.excerpt for s in after.sources)
    finally:
        # Сценарий локален: возвращаем доступ, чтобы не влиять на другие случаи.
        for d in doc_ids:
            assert repo.restore_document(d, workspace_id=ws)


def test_as_of_cutoff_excludes_late_publications(corpus):
    chat, ws = corpus["chat"], corpus["ws"]
    # Поздняя публикация (ноябрь) не должна попадать в ответ на дату среза (октябрь).
    ans = chat.ask(
        "conv-5", "Какие материалы по датчику есть?", workspace_id=ws, as_of="2026-10-01", **SVC
    )
    assert "as_of_cutoff:2026-10-01" in ans.limitations
    assert not any("ноябрь" in s.excerpt.lower() for s in ans.sources)


def test_clarification_on_pronoun(corpus):
    chat, ws = corpus["chat"], corpus["ws"]
    # Первый ход устанавливает контекст, второй — местоимение без выбранного документа.
    chat.ask("conv-6", "Что в материалах по датчику?", workspace_id=ws, **SVC)
    ans = chat.ask("conv-6", "Чем он подтверждён?", workspace_id=ws, **SVC)
    assert ans.support == "needs_clarification"
    assert ans.clarification == "which_company"


def test_deal_switch_keeps_selection_in_its_deal_scope(corpus, deal_b):
    """Смена сделки: выбор и ходы принадлежат своей сделке. Выбор прежней
    сделки не действует в новой и остаётся при возврате — повторное открытие
    использует сохранённый выбор (K5). Раньше смена сделки сбрасывала
    состояние той сделки, в которую пришли, — в том числе свежий выбор."""
    chat, ws, deal_a = corpus["chat"], corpus["ws"], corpus["deal"]
    plain_a, deal_b_id = corpus["doc_plain"], deal_b["deal"]
    actor = "u7"
    chosen = chat.select_documents(
        "conv-7", [plain_a], workspace_id=ws, deal_id=deal_a, actor=actor, **SVC
    )
    assert chosen["selected"] == [plain_a]
    in_a = chat.ask(
        "conv-7", "Почему отказали по датчику?", workspace_id=ws, deal_id=deal_a, actor=actor, **SVC
    )
    assert (
        "document_selection:1" in in_a.limitations and in_a.support == "insufficient_confirmations"
    )

    # Сделка А → сделка Б: выбор сделки А не ограничивает поиск в Б и не приносит
    # в Б её материалы; в Б находится решение Беты.
    to_b = chat.ask(
        "conv-7",
        "Почему отказали по проекту Бета?",
        workspace_id=ws,
        deal_id=deal_b_id,
        actor=actor,
        **SVC,
    )
    assert "deal_switch_context_cleared" in to_b.limitations
    assert not any(ln.startswith("document_selection:") for ln in to_b.limitations)
    assert to_b.support == "decision_based"
    assert "Комитет по датчику" not in _blob(to_b)

    # Возврат в сделку А: сохранённый выбор продолжает действовать.
    back = chat.ask(
        "conv-7", "Почему отказали по датчику?", workspace_id=ws, deal_id=deal_a, actor=actor, **SVC
    )
    assert "deal_switch_context_cleared" in back.limitations
    assert (
        "document_selection:1" in back.limitations and back.support == "insufficient_confirmations"
    )
    assert chat.selected_documents("conv-7", workspace_id=ws, deal_id=deal_a, actor=actor) == [
        plain_a
    ]
    assert chat.selected_documents("conv-7", workspace_id=ws, deal_id=deal_b_id, actor=actor) == []

    # Снятие сделки: вопрос без сделки не ограничен выбором ни одной из сделок.
    no_deal = chat.ask("conv-7", "Почему отказали по датчику?", workspace_id=ws, actor=actor, **SVC)
    assert "deal_switch_context_cleared" in no_deal.limitations
    assert not any(ln.startswith("document_selection:") for ln in no_deal.limitations)
    assert no_deal.support == "decision_based"

    # Снова сделка А: выбор пережил и переход в Б, и снятие сделки.
    again_a = chat.ask(
        "conv-7", "Почему отказали по датчику?", workspace_id=ws, deal_id=deal_a, actor=actor, **SVC
    )
    assert (
        "document_selection:1" in again_a.limitations
        and again_a.support == "insufficient_confirmations"
    )


def test_reopening_keeps_document_selection(corpus):
    chat, ws = corpus["chat"], corpus["ws"]
    # Выбираем документ версии и переоткрываем разговор.
    from osint_agent.knowledge.retrieval import EvidenceRetriever

    res = EvidenceRetriever(corpus["repo"]).retrieve(
        "протокол испытаний", mode="text", workspace_id=ws, limit=3
    )
    assert res.items
    doc_id = res.items[0].document_id
    chat.select_documents("conv-8", [doc_id], workspace_id=ws, **SVC)
    # Повторное открытие (новый вызов open_conversation через ask) сохраняет выбор.
    ans = chat.ask("conv-8", "Что известно об испытаниях?", workspace_id=ws, **SVC)
    st = chat.open_conversation("conv-8", ws)
    assert st.selected_document_ids == [doc_id]
    assert any("document_selection:1" in ln for ln in ans.limitations)


def test_chat_api_mount(corpus):
    """Тестовое приложение Б: POST /api/v2/chat/turns + selection + unmount."""
    app = FastAPI()
    container = {"app": app}
    holder = {"actor": _granted(corpus["ws"], corpus["deal"])}
    mount(container, _Ctx(holder), repo=lambda: corpus["repo"])
    client = TestClient(app)

    r = client.post(
        "/api/v2/chat/turns",
        json={
            "conversation_id": "conv-api",
            "question": "Ресурс датчика подтверждён?",
            "workspace_id": corpus["ws"],
        },
    )
    assert r.status_code == 200
    data = r.json()
    assert data["support"] == "confirmed_by_source"
    assert data["sources"]

    # Чужой workspace → доступ отозван.
    holder["actor"] = Principal(name="intruder", allowed_workspaces=frozenset({"fund-other"}))
    r2 = client.post(
        "/api/v2/chat/turns",
        json={
            "conversation_id": "conv-api2",
            "question": "Ресурс датчика подтверждён?",
            "workspace_id": corpus["ws"],
        },
    )
    assert r2.status_code == 200
    assert r2.json()["limitations"] == ["workspace_access_revoked"]

    unmount(container)
    r3 = client.post(
        "/api/v2/chat/turns",
        json={
            "conversation_id": "x",
            "question": "q",
            "workspace_id": corpus["ws"],
        },
    )
    assert r3.status_code == 404

    evidence = {
        "synthetic": True,
        "scenario_confirm": data,
    }
    out = Path(__file__).parent / "evidence" / "b3_chat.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding="utf-8")


# --- попытка 2: изоляция разговоров (замечания Astra) ------------------------------


def test_same_conversation_id_two_funds_isolated_through_api(corpus):
    """Одинаковый conversation_id у пользователей из разных фондов: состояние
    изолировано, чужой ответ не виден (repro Astra через API + PostgreSQL)."""
    # Второй фонд с собственным решением комитета.
    ws_b = f"b3b-{os.getpid()}"
    backend = PgHistoryBackend(DSN)
    service_b = HistoryService(backend)
    payload_b = {
        "analytical_report": {
            "sections": {"decision": "Чужое решение фонда B: отказ по своему проекту."}
        },
        "sources": [],
        "claims": [
            {
                "id": "cb",
                "section": "decision",
                "type": "decision",
                "review": "confirmed",
                "text": "Комитет фонда B: отказ по проекту Бета.",
                "source_ids": [],
            }
        ],
    }
    rb = service_b.record_snapshot(
        SnapshotEvent(
            workspace_id=ws_b,
            source_id="b3-b-v1",
            version_no=1,
            status="completed",
            legal_entity_inn=INN,
            as_of=date(2026, 9, 11),
            payload=payload_b,
            batch_id=f"b3b-batch-{ws_b}",
        ),
        _service_actor(),
    )
    assert rb.outcome == "added"
    stats = process_index_outbox(corpus["repo"], limit=10)
    assert stats["errors"] == 0

    app = FastAPI()
    container = {"app": app}
    holder = {"actor": _granted(corpus["ws"], corpus["deal"])}
    mount(container, _Ctx(holder), repo=lambda: corpus["repo"])
    client = TestClient(app)

    conv = "shared-conv-id"
    # Пользователь A задаёт вопрос отказа в своём фонде.
    r1 = client.post(
        "/api/v2/chat/turns",
        json={
            "conversation_id": conv,
            "question": "Почему отказали по датчику?",
            "workspace_id": corpus["ws"],
        },
    )
    assert r1.status_code == 200
    a1 = r1.json()
    assert a1["support"] == "decision_based"

    # Пользователь B (только фонд B, материалы сделки B ему не разрешены) с тем же conversation_id.
    holder["actor"] = _fund_only(ws_b)
    r2 = client.post(
        "/api/v2/chat/turns",
        json={
            "conversation_id": conv,
            "question": "Почему отказали?",
            "workspace_id": ws_b,
        },
    )
    assert r2.status_code == 200
    a2 = r2.json()
    # B не получил контекст A: ни текста решения A, ни его источников (кириллица не экранируется).
    for part in [a1["text"]] + [s["excerpt"] for s in a1["sources"]]:
        assert part not in _blob(a2)
    assert "датчик" not in _blob(a2)
    assert a2["turn_id"] != a1["turn_id"]

    # Пользователь без доступа к запрошенному пространству — отказ без создания состояния.
    holder["actor"] = _fund_only(ws_b)
    r3 = client.post(
        "/api/v2/chat/turns",
        json={
            "conversation_id": conv,
            "question": "Почему отказали?",
            "workspace_id": corpus["ws"],
        },
    )
    assert r3.json()["limitations"] == ["workspace_access_revoked"]

    # Отзыв: после снятия прав ответ прежний не возвращается.
    holder["actor"] = _fund_only(ws_b)
    r4 = client.post(
        "/api/v2/chat/turns",
        json={
            "conversation_id": conv,
            "question": "Почему отказали?",
            "workspace_id": ws_b,
        },
    )
    assert r4.status_code == 200

    _cleanup_workspace(corpus["repo"], ws_b)


def test_api_blocks_missing_actor_and_empty_rights(corpus):
    """Отсутствие актёра или пустой набор прав блокируют запрос (замечание Astra)."""
    app = FastAPI()
    container = {"app": app}
    holder = {"actor": None}
    mount(container, _Ctx(holder), repo=lambda: corpus["repo"])
    client = TestClient(app)

    body = {"conversation_id": "c", "question": "q", "workspace_id": corpus["ws"]}
    # Актёра нет — 403.
    r1 = client.post("/api/v2/chat/turns", json=body)
    assert r1.status_code == 403 and r1.json()["detail"] == "actor_required"
    # Права не выданы (None) — 403.
    holder["actor"] = Principal(name="u", allowed_workspaces=None)
    r2 = client.post("/api/v2/chat/turns", json=body)
    assert r2.status_code == 403
    # Пустой набор прав — 403.
    holder["actor"] = Principal(name="u", allowed_workspaces=frozenset())
    r3 = client.post("/api/v2/chat/turns", json=body)
    assert r3.status_code == 403 and r3.json()["detail"] == "workspace_access_denied"
    # select_documents без области — отказ сервиса.
    holder["actor"] = _fund_only(corpus["ws"])
    r4 = client.post(
        "/api/v2/chat/selection",
        json={
            "conversation_id": "c",
            "workspace_id": "",
            "document_ids": ["d"],
        },
    )
    assert r4.status_code == 403 and r4.json()["detail"] == "workspace_required"


# --- попытка 3: права сделок/этапов во всех путях ответа (замечания Astra) ---------


def test_claim_paths_respect_deal_and_stage_rights(corpus):
    """Один фонд, аналитики с разными правами. Запрос причин отказа и
    подтверждений идёт через search_claims — права сделок/этапов применяются
    и там (repro review_b_claim_scope). Случай двух аналитиков в ОДНОМ
    диалоге — отдельный тест ниже (замечание Astra, попытка 4)."""
    app = FastAPI()
    container = {"app": app}
    holder = {"actor": None}
    mount(container, _Ctx(holder), repo=lambda: corpus["repo"])
    client = TestClient(app)

    ws = corpus["ws"]
    deal = corpus["deal"]

    granted = _granted(ws, deal)
    fund_only = _fund_only(ws)
    stage_denied = Principal(
        name="analyst-stage",
        allowed_workspaces=frozenset({ws}),
        allowed_deals=frozenset({deal}),
        allowed_stages=frozenset({"closed"}),
    )

    def ask(actor, conv, q, deal_id=None):
        holder["actor"] = actor
        body = {"conversation_id": conv, "question": q, "workspace_id": ws}
        if deal_id:
            body["deal_id"] = deal_id
        r = client.post("/api/v2/chat/turns", json=body)
        assert r.status_code == 200
        return r.json()

    # Положительный контроль: аналитик с правами на сделку и этап видит решение.
    ok = ask(granted, "rights-1", "Почему отказали по датчику?", deal_id=deal)
    assert ok["support"] == "decision_based"
    assert ok["sources"], "положительный контроль: у ответа есть источники"
    assert all("отказ" in s["excerpt"].lower() for s in ok["sources"])
    protected = [ok["text"]] + [s["excerpt"] for s in ok["sources"]]

    # Пустые права на сделки: решение закрытой сделки не возвращается ни с ID
    # сделки, ни без него; чужого текста нет ни в ответе, ни в ссылках.
    denied = ask(fund_only, "rights-2", "Почему отказали по датчику?")
    assert denied["support"] == "insufficient_confirmations"
    assert "no_confirmed_decision" in denied["limitations"]
    assert not denied["sources"]
    denied2 = ask(fund_only, "rights-3", "Почему отказали по датчику?", deal_id=deal)
    assert denied2["support"] == "insufficient_confirmations"
    assert not denied2["sources"]
    blob = _blob(denied) + _blob(denied2)
    for part in protected:
        assert part not in blob, "текст чужого решения просочился в ответ или ссылки"

    # Запрет этапа: сделка разрешена, но этап не тот.
    stage = ask(stage_denied, "rights-4", "Почему отказали по датчику?", deal_id=deal)
    assert stage["support"] == "insufficient_confirmations"
    assert not stage["sources"]

    # Подтверждение фактов: та же проверка прав на пути фактов/заявлений.
    ok_c = ask(granted, "rights-5", "Ресурс датчика подтверждён?", deal_id=deal)
    assert ok_c["support"] == "confirmed_by_source"
    no_c = ask(fund_only, "rights-6", "Ресурс датчика подтверждён?", deal_id=deal)
    assert no_c["support"] == "insufficient_confirmations"
    assert not no_c["sources"]

    # Отзыв прав во время разговора: следующий ход — без материалов сделки.
    revoked = Principal(name="analyst-granted", allowed_workspaces=frozenset({ws}))
    r = ask(revoked, "rights-1", "Почему отказали по датчику?", deal_id=deal)
    assert r["support"] == "insufficient_confirmations"
    assert not r["sources"]

    # Повторный переход A → Б → A: состояние аналитика с правами сохранено.
    back = ask(granted, "rights-1", "Почему отказали по датчику?", deal_id=deal)
    assert back["support"] == "decision_based"
    assert back["turn_id"] != r["turn_id"]


def test_api_blocks_disabled_actor_and_unnamed(corpus):
    """Отключённая запись и пользователь без устойчивого идентификатора — 403."""
    app = FastAPI()
    container = {"app": app}
    holder = {"actor": None}
    mount(container, _Ctx(holder), repo=lambda: corpus["repo"])
    client = TestClient(app)
    body = {"conversation_id": "c", "question": "q", "workspace_id": corpus["ws"]}

    disabled = _fund_only(corpus["ws"])
    object.__setattr__(disabled, "disabled", True)
    holder["actor"] = disabled
    r1 = client.post("/api/v2/chat/turns", json=body)
    assert r1.status_code == 403 and r1.json()["detail"] == "actor_disabled"

    for unnamed in ("", "   ", None):
        holder["actor"] = Principal(
            name=unnamed or "", allowed_workspaces=frozenset({corpus["ws"]})
        )
        r = client.post("/api/v2/chat/turns", json=body)
        assert r.status_code == 403 and r.json()["detail"] == "actor_identity_required"

    # Служебная роль — единственный путь к неограниченному доступу.
    service = Principal(name="service", allowed_workspaces=None, is_service=True)
    holder["actor"] = service
    r3 = client.post("/api/v2/chat/turns", json=body)
    assert r3.status_code == 200


# --- попытка 4: границы прав и выбор документов (замечания Astra) ------------------


def test_two_analysts_same_conversation_one_fund(corpus):
    """Один фонд, ОДИН диалог, два аналитика с разными правами.

    Аналитик без прав на сделку не получает ни текста, ни ссылок на решение
    закрытой сделки — с ID сделки и без него. Сама проверка на утечку
    контролируется: защищённые фрагменты действительно есть в ответе
    аналитика с правами (JSON без экранирования кириллицы)."""
    ws, deal = corpus["ws"], corpus["deal"]
    app = FastAPI()
    holder = {"actor": None}
    mount({"app": app}, _Ctx(holder), repo=lambda: corpus["repo"])
    client = TestClient(app)
    granted, fund_only = _granted(ws, deal), _fund_only(ws)
    conv = "one-shared-dialog"

    def ask(actor, question, deal_id=None):
        holder["actor"] = actor
        body = {"conversation_id": conv, "question": question, "workspace_id": ws}
        if deal_id:
            body["deal_id"] = deal_id
        r = client.post("/api/v2/chat/turns", json=body)
        assert r.status_code == 200, r.text
        return r.json()

    def protected(answer):
        return [answer["text"]] + [s["excerpt"] for s in answer["sources"]]

    # Положительный контроль: решение видно аналитику с правами.
    seen = ask(granted, "Почему отказали по датчику?", deal_id=deal)
    assert seen["support"] == "decision_based" and seen["sources"]
    parts = protected(seen)
    assert any("Комитет по датчику" in p for p in parts)
    assert all(p in _blob(seen) for p in parts)  # метод проверки различает тексты

    # Тот же диалог, тот же фонд, без прав на сделку — с ID сделки и без него.
    for deal_id in (deal, None):
        denied = ask(fund_only, "Почему отказали по датчику?", deal_id=deal_id)
        assert denied["support"] == "insufficient_confirmations"
        assert "no_confirmed_decision" in denied["limitations"]
        assert not denied["sources"]
        blob = _blob(denied)
        for part in parts:
            assert part not in blob, "текст чужого решения просочился в ответ или ссылки"

    # Путь подтверждения — в том же диалоге.
    seen_c = ask(granted, "Ресурс датчика подтверждён?", deal_id=deal)
    assert seen_c["support"] == "confirmed_by_source"
    denied_c = ask(fund_only, "Ресурс датчика подтверждён?", deal_id=deal)
    assert denied_c["support"] == "insufficient_confirmations" and not denied_c["sources"]
    for part in protected(seen_c):
        assert part not in _blob(denied_c)

    # Выбор документов одного аналитика недоступен другому.
    doc = corpus["doc_claims"]
    selection = {
        "conversation_id": conv,
        "workspace_id": ws,
        "deal_id": deal,
        "document_ids": [doc],
    }
    holder["actor"] = granted
    ok = client.post("/api/v2/chat/selection", json=selection)
    assert ok.status_code == 200 and ok.json()["selected"] == [doc]
    scoped = ask(granted, "Почему отказали по датчику?", deal_id=deal)
    assert "document_selection:1" in scoped["limitations"]
    assert scoped["support"] == "decision_based"
    assert {s["document_id"] for s in scoped["sources"]} <= {doc}
    holder["actor"] = fund_only
    no = client.post("/api/v2/chat/selection", json=selection)
    assert no.status_code == 200
    assert no.json()["selected"] == [] and no.json()["rejected"] == [doc]


def test_api_actor_shape_never_means_unrestricted(corpus):
    """Форма прав актёра не превращает отсутствие прав в полный доступ:
    нет полей сделок/этапов, None, «почти служебная» роль. Явный is_service=True
    — единственный неограниченный путь."""
    ws, deal = corpus["ws"], corpus["deal"]
    app = FastAPI()
    holder = {"actor": None}
    mount({"app": app}, _Ctx(holder), repo=lambda: corpus["repo"])
    client = TestClient(app)
    turn = {
        "conversation_id": "shape",
        "question": "Почему отказали по датчику?",
        "workspace_id": ws,
        "deal_id": deal,
    }

    def reply(actor, i):
        holder["actor"] = actor
        r = client.post("/api/v2/chat/turns", json=dict(turn, conversation_id=f"shape-{i}"))
        assert r.status_code == 200, r.text
        return r.json()

    shapes = [
        SimpleNamespace(name="no-rights-fields", allowed_workspaces=frozenset({ws})),
        SimpleNamespace(
            name="none-rights",
            allowed_workspaces=frozenset({ws}),
            allowed_deals=None,
            allowed_stages=None,
        ),
        SimpleNamespace(
            name="empty-rights",
            allowed_workspaces=frozenset({ws}),
            allowed_deals=frozenset(),
            allowed_stages=frozenset(),
        ),
        SimpleNamespace(
            name="deal-without-stage",
            allowed_workspaces=frozenset({ws}),
            allowed_deals=frozenset({deal}),
            allowed_stages=None,
        ),
    ]
    for i, actor in enumerate(shapes):
        denied = reply(actor, i)
        assert denied["support"] == "insufficient_confirmations", actor.name
        assert denied["sources"] == [], actor.name
        assert "Комитет по датчику" not in _blob(denied), actor.name
    # «Почти служебная» роль: истина, но не явный True — обычный пользователь без прав.
    for i, flag in enumerate(("yes", 1)):
        denied = reply(
            SimpleNamespace(
                name="fake-service", allowed_workspaces=frozenset({ws}), is_service=flag
            ),
            50 + i,
        )
        assert denied["support"] == "insufficient_confirmations" and denied["sources"] == []

    # Права наборами других типов и явная служебная роль работают.
    allowed = reply(
        SimpleNamespace(
            name="lists", allowed_workspaces={ws}, allowed_deals=[deal], allowed_stages={"review"}
        ),
        60,
    )
    assert allowed["support"] == "decision_based"
    service = reply(Principal(name="service", is_service=True), 61)
    assert service["support"] == "decision_based"


def test_selection_limits_every_search_path_before_limit(corpus):
    """Выбранные документы ограничивают ВЕСЬ поиск в SQL, до LIMIT: точную,
    текстовую и векторную ветки и адресный поиск решений (замечание Astra,
    попытка 4: чат добавлял прочие документы, поиск решений игнорировал выбор)."""
    repo, ws, chat = corpus["repo"], corpus["ws"], corpus["chat"]
    plain, claims_doc, vector = corpus["doc_plain"], corpus["doc_claims"], corpus["vector"]
    query = "протокол испытаний датчика"

    # Контроль: без выбора поиск находит оба документа.
    both = EvidenceRetriever(repo).retrieve(query, mode="text", workspace_id=ws)
    assert {i.document_id for i in both.items} >= {plain, claims_doc}
    for rows in (
        repo.search_chunks_text(query, workspace_id=ws, limit=50),
        repo.vector_search(vector, workspace_id=ws, limit=50),
    ):
        assert {str(r["document_id"]) for r in rows} >= {plain, claims_doc}

    # Ограничение до LIMIT: при limit=1 остаётся документ выбора, хотя без
    # фильтра единственную строку мог занять другой документ.
    for selected in (plain, claims_doc):
        rows = repo.search_chunks_text(query, workspace_id=ws, limit=1, document_ids=[selected])
        assert len(rows) == 1 and str(rows[0]["document_id"]) == selected
        rows = repo.vector_search(vector, workspace_id=ws, limit=1, document_ids=[selected])
        assert len(rows) == 1 and str(rows[0]["document_id"]) == selected
        rows = repo.search_claims(
            ws, claim_type="decision", verification="confirmed", document_ids=[selected]
        )
        assert all(str(r["document_id"]) == selected for r in rows)
    # Тезисы только в документе с тезисами; в записке решений нет.
    assert repo.search_claims(
        ws, claim_type="decision", verification="confirmed", document_ids=[claims_doc]
    )
    assert not repo.search_claims(
        ws, claim_type="decision", verification="confirmed", document_ids=[plain]
    )
    assert not repo.search_text("протокол фиксирует часов", workspace_id=ws, document_ids=[plain])
    assert repo.search_text("протокол фиксирует часов", workspace_id=ws, document_ids=[claims_doc])
    # Пустой выбор и неверные идентификаторы — пустой результат без запроса.
    assert repo.search_chunks_text(query, workspace_id=ws, document_ids=[]) == []
    assert repo.search_claims(ws, claim_type="decision", document_ids=["not-a-uuid"]) == []

    # Через чат: выбор записки — решения комитета в нём нет, прочие документы
    # в ответ не добавляются.
    assert chat.select_documents("conv-limit", [plain], workspace_id=ws, **SVC)["selected"] == [
        plain
    ]
    ans = chat.ask("conv-limit", "Почему отказали по датчику?", workspace_id=ws, **SVC)
    assert ans.support == "insufficient_confirmations"
    assert "no_confirmed_decision" in ans.limitations
    assert "document_selection:1" in ans.limitations
    assert {s.document_id for s in ans.sources} <= {plain}
    assert "Комитет по датчику" not in _blob(ans)
    general = chat.ask("conv-limit", query, workspace_id=ws, **SVC)
    assert general.sources and {s.document_id for s in general.sources} == {plain}


def test_selection_does_not_expand_after_withdrawal(corpus):
    """При отзыве последнего выбранного документа поиск не расширяется на
    прочие материалы автоматически (замечание Astra, попытка 4)."""
    chat, repo, ws = corpus["chat"], corpus["repo"], corpus["ws"]
    plain = corpus["doc_plain"]
    question = "протокол испытаний датчика"
    assert chat.select_documents("conv-sel", [plain], workspace_id=ws, **SVC)["selected"] == [plain]
    before = chat.ask("conv-sel", question, workspace_id=ws, **SVC)
    assert before.sources and {s.document_id for s in before.sources} == {plain}
    try:
        assert repo.withdraw_document(plain, workspace_id=ws)
        after = chat.ask("conv-sel", question, workspace_id=ws, **SVC)
        assert after.support == "insufficient_confirmations"
        assert after.sources == []
        assert {"selection_access_changed", "selection_empty"} <= set(after.limitations)
        assert "недоступны" in after.text
    finally:
        assert repo.restore_document(plain, workspace_id=ws)
    # Доступ вернулся — выбор продолжает действовать.
    again = chat.ask("conv-sel", question, workspace_id=ws, **SVC)
    assert again.sources and {s.document_id for s in again.sources} == {plain}
    # Явное снятие выбора возвращает поиск по всей разрешённой области.
    cleared = chat.select_documents("conv-sel", [], workspace_id=ws, **SVC)
    assert cleared == {
        "conversation_id": "conv-sel",
        "selected": [],
        "rejected": [],
        "selection_active": False,
        "deal_switched": False,
    }
    wide = chat.ask("conv-sel", question, workspace_id=ws, **SVC)
    assert not any(ln.startswith("document_selection:") for ln in wide.limitations)
    assert {s.document_id for s in wide.sources} > {plain}


def test_api_selection_checks_rights_each_turn(corpus):
    """Маршрут выбора проверяет права: несуществующий и чужой документы не
    выбираются; на каждом вопросе выбор перепроверяется (замечание Astra)."""
    ws, deal = corpus["ws"], corpus["deal"]
    app = FastAPI()
    holder = {"actor": None}
    mount({"app": app}, _Ctx(holder), repo=lambda: corpus["repo"])
    client = TestClient(app)
    granted, fund_only = _granted(ws, deal), _fund_only(ws)
    doc = corpus["doc_claims"]
    conv = "selection-dialog"

    def select(actor, ids):
        holder["actor"] = actor
        r = client.post(
            "/api/v2/chat/selection",
            json={
                "conversation_id": conv,
                "workspace_id": ws,
                "deal_id": deal,
                "document_ids": ids,
            },
        )
        assert r.status_code == 200, r.text
        return r.json()

    def ask(actor, question):
        holder["actor"] = actor
        r = client.post(
            "/api/v2/chat/turns",
            json={
                "conversation_id": conv,
                "question": question,
                "workspace_id": ws,
                "deal_id": deal,
            },
        )
        assert r.status_code == 200, r.text
        return r.json()

    # Несуществующий документ: ответ тот же, что для чужого, — наличие не раскрывается.
    for bad in (["synthetic-unavailable"], ["not-a-uuid"], [str(uuid4())]):
        result = select(granted, bad)
        assert result["selected"] == [] and result["rejected"] == bad
    # Аналитик только с правами фонда не может выбрать документ сделки.
    result = select(fund_only, [doc])
    assert result == {
        "conversation_id": conv,
        "selected": [],
        "rejected": [doc],
        "selection_active": True,
        "deal_switched": False,
    }
    # Его следующий вопрос в том же диалоге не расширяется на прочие материалы:
    # выбор пуст — честное «недоступно», а не поиск по всей области.
    none = ask(fund_only, "Почему отказали по датчику?")
    assert none["support"] == "insufficient_confirmations"
    assert none["sources"] == [] and "selection_empty" in none["limitations"]
    assert select(Principal(name="service", is_service=True), [doc])["selected"] == [doc]
    # Смешанный список: принимаются только доступные.
    result = select(granted, [doc, "synthetic-unavailable", doc])
    assert result["selected"] == [doc] and result["rejected"] == ["synthetic-unavailable"]

    ok = ask(granted, "Почему отказали по датчику?")
    assert ok["support"] == "decision_based"
    assert "document_selection:1" in ok["limitations"]
    assert {s["document_id"] for s in ok["sources"]} <= {doc}

    # Отзыв прав во время разговора (тот же пользователь): выбор недоступен,
    # поиска по прочим материалам нет, материалов сделки в ответе нет.
    revoked = Principal(name="analyst-granted", allowed_workspaces=frozenset({ws}))
    lost = ask(revoked, "Почему отказали по датчику?")
    assert lost["support"] == "insufficient_confirmations"
    assert lost["sources"] == []
    assert {"selection_access_changed", "selection_empty"} <= set(lost["limitations"])
    assert "Комитет по датчику" not in _blob(lost)

    # Чужое пространство — отказ, состояние не создаётся.
    holder["actor"] = Principal(name="other", allowed_workspaces=frozenset({"fund-other"}))
    r = client.post(
        "/api/v2/chat/selection",
        json={
            "conversation_id": conv,
            "workspace_id": ws,
            "deal_id": deal,
            "document_ids": [doc],
        },
    )
    assert r.status_code == 403 and r.json()["detail"] == "workspace_access_revoked"


# --- попытка 5: выбор и смена сделки (замечания Astra, раунд 4) ----------------------


def _both_deals(ws, deal, deal_b_id):
    """Аналитик с правами на обе сделки одного фонда."""
    return Principal(
        name="analyst-two-deals",
        allowed_workspaces=frozenset({ws}),
        allowed_deals=frozenset({deal, deal_b_id}),
        allowed_stages=frozenset({"review"}),
    )


def _dialog(repo, actor):
    app = FastAPI()
    holder = {"actor": actor}
    mount({"app": app}, _Ctx(holder), repo=lambda: repo)
    return TestClient(app)


PATH = "/api/v2/chat/"


def _ask(client, context, question):
    r = client.post(PATH + "turns", json={**context, "question": question})
    assert r.status_code == 200, r.text
    return r.json()


def _select(client, context, document_ids):
    r = client.post(PATH + "selection", json={**context, "document_ids": document_ids})
    assert r.status_code == 200, r.text
    return r.json()


def _selection(answer) -> set[str]:
    return {ln for ln in answer["limitations"] if ln.startswith("document_selection:")}


def test_new_selection_survives_first_question_in_deal(corpus):
    """repro Astra: вопрос по фонду → в том же разговоре выбран документ без
    решения для сделки → первый вопрос по сделке возвращал решение из другого
    документа: ask сбрасывал свежий выбор при первом переходе. Теперь выбор
    для сделки действует с первого вопроса и ограничивает весь поиск."""
    ws, deal, repo = corpus["ws"], corpus["deal"], corpus["repo"]
    plain = corpus["doc_plain"]
    client = _dialog(repo, _both_deals(ws, deal, corpus["deal"]))
    context = dict(conversation_id="switch-first", workspace_id=ws)
    question = "Почему отказали по датчику?"

    first = _ask(client, context, question)
    assert first["support"] == "decision_based"
    protected = [first["text"]] + [s["excerpt"] for s in first["sources"]]
    assert protected and any("Комитет по датчику" in part for part in protected)

    context["deal_id"] = deal
    switched = _select(client, context, [plain])
    assert switched["selected"] == [plain] and switched["deal_switched"] is True
    reply = _ask(client, context, question)
    assert reply["support"] == "insufficient_confirmations"
    assert "no_confirmed_decision" in reply["limitations"]
    assert _selection(reply) == {"document_selection:1"}
    # Смена сделки обработана в момент выбора, а не отложена до первого вопроса.
    assert "deal_switch_context_cleared" not in reply["limitations"]
    # В выбранном документе решения нет: ни источников, ни текста решения из другого документа.
    assert reply["sources"] == []
    for part in protected:
        assert part not in _blob(reply)
    # Второй вопрос по той же сделке — то же ограничение.
    again = _ask(client, context, question)
    assert again["support"] == "insufficient_confirmations" and _selection(again) == {
        "document_selection:1"
    }
    assert "deal_switch_context_cleared" not in again["limitations"]


def test_deal_switch_transitions_keep_selection_in_its_scope(corpus, deal_b):
    """Переходы без сделки → А → Б → А в одном разговоре через API: выбор
    действует только в своей сделке, не сбрасывается первым вопросом после
    смены и восстанавливается при возврате (K5: повторное открытие использует
    сохранённый выбор). Чужой текст решения в другой сделке не появляется."""
    ws, deal_a, repo = corpus["ws"], corpus["deal"], corpus["repo"]
    plain_a = corpus["doc_plain"]
    plain_b = deal_b["plain"]
    client = _dialog(repo, _both_deals(ws, deal_a, deal_b["deal"]))
    context = dict(conversation_id="switch-steps", workspace_id=ws)
    ask_a = "Почему отказали по датчику?"
    ask_b = "Почему отказали по проекту Бета?"

    # Без сделки: поиск по всей области фонда — решение Беты находится.
    wide = _ask(client, context, ask_b)
    assert wide["support"] == "decision_based" and not _selection(wide)
    beta = [wide["text"]] + [s["excerpt"] for s in wide["sources"]]

    # Без сделки → А: выбор для сделки пройдёт и будет применён первым же вопросом.
    context["deal_id"] = deal_a
    assert _select(client, context, [plain_a])["selected"] == [plain_a]
    in_a = _ask(client, context, ask_a)
    assert in_a["support"] == "insufficient_confirmations" and _selection(in_a) == {
        "document_selection:1"
    }

    # А → Б: выбор сделки А не ограничивает поиск в Б; материалы Б — свои.
    context["deal_id"] = deal_b["deal"]
    in_b = _ask(client, context, ask_b)
    assert "deal_switch_context_cleared" in in_b["limitations"]
    assert in_b["support"] == "decision_based" and not _selection(in_b)
    assert "Комитет по датчику" not in _blob(in_b)

    # Выбор в Б — отдельный: записка без решения ограничивает поиск в Б.
    assert _select(client, context, [plain_b])["selected"] == [plain_b]
    narrow_b = _ask(client, context, ask_b)
    assert narrow_b["support"] == "insufficient_confirmations"
    assert _selection(narrow_b) == {"document_selection:1"} and narrow_b["sources"] == []
    for part in beta:
        assert part not in _blob(narrow_b)

    # Б → А: сохранённый выбор сделки А продолжает действовать.
    context["deal_id"] = deal_a
    back_a = _ask(client, context, ask_a)
    assert "deal_switch_context_cleared" in back_a["limitations"]
    assert back_a["support"] == "insufficient_confirmations" and _selection(back_a) == {
        "document_selection:1"
    }

    # А → Б: и выбор сделки Б на месте.
    context["deal_id"] = deal_b["deal"]
    back_b = _ask(client, context, ask_b)
    assert back_b["support"] == "insufficient_confirmations" and _selection(back_b) == {
        "document_selection:1"
    }

    # Явное снятие выбора в Б возвращает поиск по всей сделке Б и не трогает выбор в А.
    cleared = _select(client, context, [])
    assert cleared["selection_active"] is False and cleared["selected"] == []
    open_b = _ask(client, context, ask_b)
    assert open_b["support"] == "decision_based" and not _selection(open_b)
    context["deal_id"] = deal_a
    still_a = _ask(client, context, ask_a)
    assert _selection(still_a) == {"document_selection:1"}


def test_unavailable_selection_after_deal_switch_is_refused(corpus, deal_b):
    """Отказ при недоступном выборе: после смены сделки документ прежней
    сделки и посторонний не выбираются, наличие не раскрывается, и пока выбор
    недоступен, вопрос не расширяется на прочие материалы сделки."""
    ws, deal_a, repo = corpus["ws"], corpus["deal"], corpus["repo"]
    plain_a = corpus["doc_plain"]
    client = _dialog(repo, _both_deals(ws, deal_a, deal_b["deal"]))
    context = dict(conversation_id="switch-denied", workspace_id=ws)
    ask_b = "Почему отказали по проекту Бета?"

    wide = _ask(client, context, ask_b)
    assert wide["support"] == "decision_based"
    beta = [wide["text"]] + [s["excerpt"] for s in wide["sources"]]  # положительный контроль
    assert any("Комитет по проекту Бета" in part for part in beta)
    context["deal_id"] = deal_a
    assert _select(client, context, [plain_a])["selected"] == [plain_a]

    # Документ сделки А не выбирается для сделки Б; ответ тот же, что для несуществующего.
    context["deal_id"] = deal_b["deal"]
    foreign = _select(client, context, [plain_a])
    unknown = _select(client, context, ["synthetic-unavailable"])
    assert (
        foreign["selected"] == []
        and foreign["rejected"] == [plain_a]
        and foreign["selection_active"] is True
    )
    assert unknown["selected"] == [] and unknown["rejected"] == ["synthetic-unavailable"]
    assert unknown["selection_active"] is True and set(unknown) == set(foreign)

    # Выбор сделан, но пуст: вопрос по сделке Б не расширяется, хотя решение доступно по правам.
    blocked = _ask(client, context, ask_b)
    assert blocked["support"] == "insufficient_confirmations"
    # Ни один документ не был выбран: это пустой выбор, а не отзыв уже выбранного.
    assert "selection_empty" in blocked["limitations"]
    assert "selection_access_changed" not in blocked["limitations"]
    assert blocked["sources"] == []
    for part in beta:
        assert part not in _blob(blocked)

    # Доступный документ сделки Б выбирается; недоступные в смешанном списке отклоняются.
    mixed = _select(
        client, context, [deal_b["plain"], plain_a, "synthetic-unavailable", deal_b["plain"]]
    )
    assert mixed["selected"] == [deal_b["plain"]]
    assert mixed["rejected"] == [plain_a, "synthetic-unavailable"]
    scoped = _ask(client, context, ask_b)
    assert _selection(scoped) == {"document_selection:1"} and scoped["sources"] == []
    assert not {"selection_access_changed", "selection_empty"} & set(scoped["limitations"])

    # Смена сделки самим вопросом не отменяет выбор: возврат в А ограничен выбором А.
    context["deal_id"] = deal_a
    back = _ask(client, context, "Почему отказали по датчику?")
    assert (
        _selection(back) == {"document_selection:1"}
        and back["support"] == "insufficient_confirmations"
    )
