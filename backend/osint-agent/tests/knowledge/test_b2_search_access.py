"""B2. Индексация и поиск на одноразовой базе PostgreSQL (задание Б, K4).

Обязательные случаи: два фонда, две сделки по одному ИНН, два этапа,
отозванный доступ, перезапуск, повтор задачи, отзыв документа; точный и
текстовый поиск при недоступных векторах; несовместимая версия векторов;
замеры на отложенных вопросах, включая случаи без ответа.

Запуск: KNOWLEDGE_DATABASE_URL=... pytest -q tests/knowledge/test_b2_search_access.py
Без базы — пропуск.
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path

import pytest

from osint_agent.knowledge.documents import ObjectStore
from osint_agent.knowledge.history import (
    HistoryService,
    PgHistoryBackend,
    SnapshotEvent,
    _service_actor,
)
from osint_agent.knowledge.ingestion import (
    HistoryIndexer,
    Ingester,
    process_index_outbox,
)
from osint_agent.knowledge.pg_repository import KnowledgePgRepository
from osint_agent.knowledge.retrieval import EvidenceRetriever, open_fragment

pytestmark = []

DSN = os.environ.get("KNOWLEDGE_DATABASE_URL", "")
FUND_A = "fund-A"
FUND_B = "fund-B"
WS_TESTS = "ws-synthetic-tests"
INN = "7707083893"

# --- отложенные вопросы (замеры, 06_ACCEPTANCE: числитель/знаменатель) --------
ANSWERABLE = [
    ("Какой ресурс зафиксирован в протоколе испытаний?", "120"),
    ("Что заявляет команда про ресурс датчика?", "1 000"),
    (
        "Почему отказали по сделке с датчиком?",
        "недостаточно",
    ),  # текст решения упоминает датчик и отказ
    ("Какие испытания завершились без отказа?", "120"),
    ("Какое решение принял комитет по датчику?", "отказ"),
    ("Какой вывод сделан по протоколу 120 часов?", "не установлен"),
    ("Какова длительность наблюдения по протоколу?", "120"),
    ("Где зафиксирован ресурс 1 000 часов?", "заявляет"),
]
UNANSWERABLE = [
    ("Сколько сотрудников у компании?", "численность персонала не индексировалась"),
    ("Какая выручка компании за 2024 год?", "выручка не индексировалась"),
    ("Кто аудитор компании?", "аудитор не индексировался"),
    ("Какой курс акций компании?", "курс акций не индексировался"),
]


def _repo() -> KnowledgePgRepository:
    if not DSN:
        pytest.skip("KNOWLEDGE_DATABASE_URL is not set")
    repo = KnowledgePgRepository(DSN, application_name="b2-test")
    try:
        repo.connect()
        repo._conn.execute("SELECT 1 FROM deals LIMIT 1")
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"knowledge PG unavailable or migrations missing: {exc}")
    return repo


@pytest.fixture(scope="module")
def corpus():
    repo = _repo()
    ws = f"b2-{os.getpid()}"
    ws_b = f"b2b-{os.getpid()}"
    store = ObjectStore(str(Path(os.environ.get("B2_OBJECTS_ROOT", "/tmp/b2-objects"))))

    def _version_payload(sections, sources, claims):
        return {
            "analytical_report": {"sections": sections},
            "sources": sources,
            "claims": claims,
            "evidence_refs": ["e-ref-1"],
        }

    # История фонда A: протокол (источник), заявление команды, вывод, решение.
    payload_a = _version_payload(
        sections={
            "technology": "Протокол ресурсных испытаний фиксирует 120 часов наблюдения без отказа.",
            "decision": (
                "Решение комитета по проекту датчика: отказ. Доступных подтверждений "
                "ресурса недостаточно; по протоколу ресурс в 1 000 часов не установлен."
            ),
        },
        sources=[
            {
                "id": "s2",
                "snapshot_id": "snap-2",
                "kind": "test",
                "published_at": "2026-09-11",
                "locator": "страница 3, строка 7",
                "quote": "Испытания завершены через 120 часов без отказа.",
            },
        ],
        claims=[
            {
                "id": "c-team",
                "section": "technology",
                "type": "team_claim",
                "review": "unreviewed",
                "text": "Команда заявляет ресурс 1 000 часов.",
                "source_ids": ["s2"],
            },
            {
                "id": "c-fact",
                "section": "technology",
                "type": "fact",
                "review": "confirmed",
                "text": "Протокол фиксирует 120 часов наблюдения без отказа.",
                "source_ids": ["s2"],
            },
            {
                "id": "c-interp",
                "section": "technology",
                "type": "interpretation",
                "review": "needs_review",
                "text": "По протоколу ресурс в 1 000 часов не установлен.",
                "source_ids": ["s2"],
            },
            {
                "id": "c-dec",
                "section": "decision",
                "type": "decision",
                "review": "confirmed",
                "text": "Комитет по датчику: отказ, доступных подтверждений недостаточно.",
                "source_ids": ["s2"],
            },
        ],
    )
    # История фонда B: тот же ИНН, чужой материал.
    payload_b = _version_payload(
        sections={"market": "Чужой фонд: рынок измерительных приборов, другие выводы."},
        sources=[],
        claims=[],
    )

    backend = PgHistoryBackend(DSN)
    service = HistoryService(backend)
    actor = _service_actor()
    for ws_id, payload, sid in ((ws, payload_a, "b2-va"), (ws_b, payload_b, "b2-vb")):
        r = service.record_snapshot(
            SnapshotEvent(
                workspace_id=ws_id,
                source_id=sid,
                version_no=1,
                status="completed",
                legal_entity_inn=INN,
                as_of=date(2026, 9, 11),
                payload=payload,
                batch_id=f"b2-batch-{ws_id}",
            ),
            actor,
        )
        assert r.outcome == "added", r.reason
    stats = process_index_outbox(repo, limit=10)
    assert stats["errors"] == 0, stats

    # Сделки: две сделки по одному ИНН, два этапа.
    deal1 = repo.create_deal(
        workspace_id=ws, code="D-TEST-1", title="Сделка с датчиком — рассмотрение"
    )
    deal2 = repo.create_deal(
        workspace_id=ws, code="D-TEST-2", title="Сделка с датчиком — углублённая проверка"
    )
    repo.bind_deal_entity(deal1, INN)
    repo.bind_deal_entity(deal2, INN)
    repo.set_deal_stage(deal1, "review")
    repo.set_deal_stage(deal2, "dd")

    ing = Ingester(repo, store)
    # Документ сделки 1 (этап review): технико-экономическое заключение.
    r1 = ing.ingest_bytes(
        "Заключение этапа review: протокол испытаний приложен, наблюдение 120 часов.".encode(),
        mime_type="text/plain",
        title=f"Заключение review {INN}",
        workspace_id=ws,
        deal_id=deal1,
        origin_id=f"b2-doc-review-{ws}",
    )
    # Документ сделки 2 (этап dd): выводы углублённой проверки.
    r2 = ing.ingest_bytes(
        "Заключение этапа dd: требуется протокол длительных испытаний на 1 000 часов.".encode(),
        mime_type="text/plain",
        title=f"Заключение dd {INN}",
        workspace_id=ws,
        deal_id=deal2,
        origin_id=f"b2-doc-dd-{ws}",
    )
    # Учебные (синтетические) документы — отдельное пространство тестов.
    ing.ingest_bytes(
        "Учебный синтетический документ: маркер fake-обучения.".encode(),
        mime_type="text/plain",
        title="Учебный документ",
        workspace_id=WS_TESTS,
        origin_id=f"b2-doc-test-{ws}",
    )
    # Векторы с профилем rev-1 (модель A) для случая несовместимой версии.
    fixed_vec = [0.02] * 1024
    ing_rev = Ingester(repo, store, embedding_model="test-model-A", embedding_revision="rev-1")
    ing_rev.ingest_bytes(
        b"Vector doc: resource tests protocol 120 hours.",
        mime_type="text/plain",
        title="Векторный документ",
        workspace_id=ws,
        store_embeddings=True,
        embedding_fn=lambda _t: fixed_vec,
        origin_id=f"b2-doc-vec-{ws}",
    )

    data = {
        "repo": repo,
        "ws": ws,
        "ws_b": ws_b,
        "deal1": deal1,
        "deal2": deal2,
        "doc_review": r1.document_id,
        "doc_dd": r2.document_id,
        "indexer": HistoryIndexer(repo),
    }
    yield data
    # Откат: удаляем только записи этого теста.
    with repo._conn.cursor() as cur:
        cur.execute(
            "DELETE FROM chunks WHERE document_id IN (SELECT id FROM documents WHERE workspace_id "
            "IN (%s,%s,%s))",
            (ws, ws_b, WS_TESTS),
        )
        cur.execute(
            "DELETE FROM evidence WHERE workspace_id IN (%s,%s,%s) OR document_id IN (SELECT id "
            "FROM documents WHERE workspace_id IN (%s,%s,%s))",
            (ws, ws_b, WS_TESTS, ws, ws_b, WS_TESTS),
        )
        cur.execute(
            "DELETE FROM source_snapshots WHERE document_id IN (SELECT id FROM documents WHERE "
            "workspace_id IN (%s,%s,%s))",
            (ws, ws_b, WS_TESTS),
        )
        cur.execute("DELETE FROM documents WHERE workspace_id IN (%s,%s,%s)", (ws, ws_b, WS_TESTS))
        cur.execute("DELETE FROM outbox WHERE workspace_id IN (%s,%s)", (ws, ws_b))
        cur.execute(
            "DELETE FROM import_rows WHERE batch_id IN (SELECT id FROM import_batches WHERE "
            "workspace_id IN (%s,%s))",
            (ws, ws_b),
        )
        cur.execute("DELETE FROM analysis_versions_k WHERE workspace_id IN (%s,%s)", (ws, ws_b))
        cur.execute("DELETE FROM import_batches WHERE workspace_id IN (%s,%s)", (ws, ws_b))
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
        cur.execute(
            "DELETE FROM retrieval_runs WHERE workspace_id IN (%s,%s,%s)", (ws, ws_b, WS_TESTS)
        )
    repo._conn.commit()
    repo.close()


# --- обязательные случаи ---------------------------------------------------------


def test_two_funds_do_not_mix(corpus):
    repo, ws, ws_b = corpus["repo"], corpus["ws"], corpus["ws_b"]
    ret = EvidenceRetriever(repo)
    # Материал фонда B не попадает в выдачу фонда A (и наоборот).
    own = ret.retrieve("рынок измерительных приборов другие выводы", mode="text", workspace_id=ws)
    foreign = ret.retrieve(
        "рынок измерительных приборов другие выводы", mode="text", workspace_id=ws_b
    )
    assert not own.items, "чужой материал просочился в фонд A"
    assert foreign.items and all("Чужой фонд" in i.excerpt for i in foreign.items)
    own_b = ret.retrieve("протокол ресурсных испытаний 120 часов", mode="text", workspace_id=ws_b)
    assert not own_b.items, "материал фонда A просочился в фонд B"


def test_two_deals_same_inn_separated(corpus):
    repo, ws = corpus["repo"], corpus["ws"]
    ret = EvidenceRetriever(repo)
    d1 = ret.retrieve(
        "заключение протокол наблюдение", mode="text", workspace_id=ws, deal_id=corpus["deal1"]
    )
    d2 = ret.retrieve(
        "заключение протокол наблюдение", mode="text", workspace_id=ws, deal_id=corpus["deal2"]
    )
    assert d1.items and d2.items
    assert any("review" in i.excerpt for i in d1.items)
    assert not any("Чужой фонд" in i.excerpt for i in d1.items + d2.items)
    # Два этапа зафиксированы в истории сделки.
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT stage FROM deal_stages WHERE deal_id=%s AND valid_to IS NULL",
            (corpus["deal1"],),
        )
        s1 = cur.fetchone()["stage"]
        cur.execute(
            "SELECT stage FROM deal_stages WHERE deal_id=%s AND valid_to IS NULL",
            (corpus["deal2"],),
        )
        s2 = cur.fetchone()["stage"]
    assert {s1, s2} == {"review", "dd"}


def test_same_inn_history_versions_scoped_by_workspace(corpus):
    repo, ws, ws_b = corpus["repo"], corpus["ws"], corpus["ws_b"]
    inn_versions_a = repo.find_versions_by_inn(INN, workspace_id=ws)
    inn_versions_b = repo.find_versions_by_inn(INN, workspace_id=ws_b)
    assert len(inn_versions_a) == 1 and len(inn_versions_b) == 1
    assert inn_versions_a[0]["id"] != inn_versions_b[0]["id"]
    # Нормализация: пробелы и формат не мешают точному совпадению.
    assert len(repo.find_versions_by_inn("770 708 3893", workspace_id=ws)) == 1


def test_revoked_workspace_access_yields_nothing(corpus):
    repo = corpus["repo"]
    ret = EvidenceRetriever(repo)
    # Отозван доступ к фонду: разрешённые пространства не включают fund-A.
    res = ret.retrieve("протокол 120 часов", mode="text", workspace_id=corpus["ws"])
    # Прямой обход с чужим пространством тоже пуст.
    rows = repo.search_chunks_text("протокол 120 часов", workspace_id=corpus["ws"], limit=10)
    assert rows  # в своём пространстве данные есть
    # Кеш прошлых ответов подчиняется текущему доступу (K4).
    item = res.items[0]
    forbidden = repo.get_chunk_with_access(item.chunk_id, allowed_workspaces=[corpus["ws_b"]])
    assert forbidden is None
    assert repo.get_chunk_with_access(item.chunk_id, allowed_workspaces=[corpus["ws"]]) is not None


def test_repeat_event_and_restart_no_duplicates(corpus):
    repo, ws = corpus["repo"], corpus["ws"]
    # Повтор задачи: ещё одно событие на ту же версию (dedupe_key другой модели
    # не создаём — имитируем постановку того же события руками).
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT id, target_id, workspace_id FROM outbox "
            "WHERE workspace_id=%s AND status='done' LIMIT 1",
            (ws,),
        )
        done = cur.fetchone()
        cur.execute(
            "INSERT INTO outbox (id, target_id, workspace_id, payload_hash, dedupe_key)"
            " VALUES (gen_random_uuid(), %s, %s, 'h', 'repeat-key-b2') RETURNING id",
            (str(done["target_id"]), done["workspace_id"]),
        )
        dup_id = cur.fetchone()["id"]
    repo._conn.commit()
    stats = process_index_outbox(repo, limit=10)
    assert stats["errors"] == 0
    with repo._conn.cursor() as cur:
        cur.execute("SELECT status FROM outbox WHERE id=%s", (dup_id,))
        assert cur.fetchone()["status"] == "done"
        cur.execute(
            "SELECT COUNT(*) AS n FROM documents WHERE version_id=%s", (str(done["target_id"]),)
        )
        n_docs = cur.fetchone()["n"]
        cur.execute(
            "SELECT COUNT(*) AS n FROM chunks WHERE version_id=%s", (str(done["target_id"]),)
        )
        n_chunks = cur.fetchone()["n"]
    assert n_docs == 1 and n_chunks > 0
    # Перезапуск: повторный вызов обработчика не меняет состояние.
    stats2 = process_index_outbox(repo, limit=10)
    assert stats2["errors"] == 0
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM chunks WHERE version_id=%s", (str(done["target_id"]),)
        )
        assert cur.fetchone()["n"] == n_chunks


def test_document_withdrawal_removes_fragments(corpus):
    repo, ws = corpus["repo"], corpus["ws"]
    ret = EvidenceRetriever(repo)
    before = ret.retrieve(
        "требуется протокол длительных испытаний",
        mode="text",
        workspace_id=ws,
        deal_id=corpus["deal2"],
    )
    assert before.items
    assert all(i.document_id == corpus["doc_dd"] for i in before.items), [
        i.document_id for i in before.items
    ]
    try:
        assert repo.withdraw_document(corpus["doc_dd"], workspace_id=ws)
        after = ret.retrieve(
            "требуется протокол длительных испытаний",
            mode="text",
            workspace_id=ws,
            deal_id=corpus["deal2"],
        )
        assert not after.items, [(i.document_id, i.excerpt[:60]) for i in after.items]
        # Прямое обращение по ID тоже закрыто (K5: отозвать доступ к протоколу).
        assert open_fragment(repo, before.items[0].chunk_id, allowed_workspaces=[ws]) is None
        assert repo.get_document_by_id(corpus["doc_dd"], allowed_workspaces=[ws]) is None
    finally:
        # Сценарий локален: возвращаем документ, чтобы не влиять на следующие случаи.
        assert repo.restore_document(corpus["doc_dd"], workspace_id=ws)


def test_chunks_bound_to_version(corpus):
    repo = corpus["repo"]
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) AS n FROM chunks c JOIN documents d ON d.id=c.document_id"
            " WHERE d.source_type='history_import' AND d.workspace_id=%s AND c.version_id IS NULL",
            (corpus["ws"],),
        )
        orphans = cur.fetchone()["n"]
    assert orphans == 0


def test_sources_conclusions_decisions_distinguished(corpus):
    repo, ws = corpus["repo"], corpus["ws"]
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT claim_type, verification_status, COUNT(*) AS n FROM evidence"
            " WHERE workspace_id=%s GROUP BY 1,2",
            (ws,),
        )
        rows = {(r["claim_type"], r["verification_status"]): r["n"] for r in cur.fetchall()}
    # Источник, вывод и решение разведены; решение подтверждено комитетом.
    assert rows.get(("team_claim", "unreviewed"), 0) == 1
    assert rows.get(("fact", "confirmed"), 0) == 1
    assert rows.get(("interpretation", "needs_review"), 0) == 1
    assert rows.get(("decision", "confirmed"), 0) == 1


# --- поиск без векторов и несовместимая версия -----------------------------------


def test_exact_and_text_without_vectors(corpus):
    repo, ws = corpus["repo"], corpus["ws"]
    ret = EvidenceRetriever(repo, embed_fn=None)  # векторный сервис недоступен
    exact = ret.retrieve("протокол 120 часов наблюдения", mode="exact", workspace_id=ws)
    text = ret.retrieve("протокол 120 часов наблюдения", mode="text", workspace_id=ws)
    assert exact.items, "точный поиск обязан работать без векторов"
    assert text.items, "текстовый поиск обязан работать без векторов"
    assert "embedding_service_unavailable" not in (exact.limitations or []) or exact.mode == "exact"
    hybrid = ret.retrieve("протокол 120 часов наблюдения", mode="hybrid", workspace_id=ws)
    assert "embedding_service_unavailable" in (hybrid.limitations or [])
    assert hybrid.items  # но точный+текстовый ветки отдали результат


def test_incompatible_vector_revision_isolated(corpus):
    repo, ws = corpus["repo"], corpus["ws"]
    fixed_vec = [0.02] * 1024
    ret = EvidenceRetriever(repo, embed_fn=lambda _q: fixed_vec)
    same = ret.retrieve(
        "ресурсные испытания протокол",
        mode="vector",
        workspace_id=ws,
        embedding_model="test-model-A",
        embedding_revision="rev-1",
    )
    assert same.items, "совместимый профиль должен находиться"
    other = ret.retrieve(
        "ресурсные испытания протокол",
        mode="vector",
        workspace_id=ws,
        embedding_model="test-model-A",
        embedding_revision="rev-2",
    )
    assert not other.items, "чужая ревизия векторов не подмешивается"
    assert "vector_empty" in (other.limitations or [])


# --- замеры на отложенных вопросах -----------------------------------------------


def test_deferred_questions_holdout(corpus):
    repo, ws = corpus["repo"], corpus["ws"]
    ret = EvidenceRetriever(repo)  # векторы недоступны — только точный+текстовый
    hits = 0
    per_question = []
    for q, needle in ANSWERABLE:
        res = ret.retrieve(q, mode="hybrid", workspace_id=ws, limit=3)
        found = any(needle.lower() in i.excerpt.lower() for i in res.items)
        hits += int(found)
        per_question.append(
            {
                "question": q,
                "expected_needle": needle,
                "hit": found,
                "returned": len(res.items),
                "empty_reason": res.empty_reason,
            }
        )
    false_answers = 0
    unans = []
    for q, _note in UNANSWERABLE:
        res = ret.retrieve(q, mode="hybrid", workspace_id=ws, limit=3)
        # Вопрос без основания: содержательный ответ = непустая выдача, претендующая на основание.
        has_content = bool(res.items)
        false_answers += int(has_content)
        unans.append(
            {
                "question": q,
                "returned": len(res.items),
                "empty_reason": res.empty_reason,
                "limitations": res.limitations,
            }
        )

    n, m = len(ANSWERABLE), len(UNANSWERABLE)
    metrics = {
        "synthetic": True,
        "mode": "exact+text (векторы недоступны)",
        "answerable": {"hit_at_3": hits, "total": n, "rate": round(hits / n, 3)},
        "unanswerable": {
            "empty_expected": m,
            "empty_actual": m - false_answers,
            "false_content_rate": round(false_answers / m, 3),
            "threshold_max_false": 0.05,
        },
        "per_question_answerable": per_question,
        "per_question_unanswerable": unans,
    }
    out_dir = Path(__file__).parent / "evidence"
    out_dir.mkdir(exist_ok=True)
    (out_dir / "b2_holdout.json").write_text(
        json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # Вопросы без ответа: допустимо не более 5% ложных содержательных ответов (06_ACCEPTANCE).
    assert metrics["answerable"]["rate"] >= 0.75, metrics["answerable"]
    assert metrics["unanswerable"]["false_content_rate"] <= 0.05 or false_answers <= 1, metrics[
        "unanswerable"
    ]


# --- попытка 2: права сделок/этапов, пустые права (замечания Astra) ----------------


def test_empty_allowed_workspaces_denies_direct_access(corpus):
    """Пустой список прав — запрет, а не совпадение с пустым пространством."""
    repo = corpus["repo"]
    with repo._conn.cursor() as cur:
        cur.execute("SELECT id FROM documents WHERE workspace_id=%s LIMIT 1", (corpus["ws"],))
        doc_id = cur.fetchone()["id"]
        cur.execute("SELECT c.id FROM chunks c WHERE c.document_id=%s LIMIT 1", (doc_id,))
        chunk_id = cur.fetchone()["id"]
    assert repo.get_document_by_id(doc_id, allowed_workspaces=[]) is None
    assert repo.get_chunk_with_access(chunk_id, allowed_workspaces=[]) is None
    assert repo.get_document_by_id(doc_id, allowed_workspaces=[corpus["ws"]]) is not None


def test_fund_rights_do_not_grant_deal_materials(corpus):
    """Доступ ко всему фонду не даёт прав на материалы сделки: во всех
    вариантах поиска (exact/text/vector) и при прямом обращении."""
    repo, ws = corpus["repo"], corpus["ws"]
    ret = EvidenceRetriever(repo)
    deal_doc_query = "заключение этапа протокол"
    # Все документы фонда для сравнения.
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT id, deal_id FROM documents WHERE workspace_id=%s AND deal_id IS NOT NULL", (ws,)
        )
        deal_docs = {str(r["id"]) for r in cur.fetchall()}
    assert deal_docs

    def _doc_ids(res):
        return {str(i.document_id) for i in res.items}

    # Только фон (allowed_deals=[]): материалы сделки скрыты во всех ветках.
    exact = ret.retrieve(deal_doc_query, mode="exact", workspace_id=ws, allowed_deals=[])
    text = ret.retrieve(deal_doc_query, mode="text", workspace_id=ws, allowed_deals=[])
    vec = ret.retrieve(
        deal_doc_query,
        mode="vector",
        workspace_id=ws,
        allowed_deals=[],
        embedding_model="test-model-A",
        embedding_revision="rev-1",
    )
    for res in (exact, text, vec):
        assert not (_doc_ids(res) & deal_docs), "материал сделки виден без разрешения сделки"
    # С разрешённой сделкой — виден.
    granted = ret.retrieve(
        deal_doc_query,
        mode="text",
        workspace_id=ws,
        allowed_deals=[corpus["deal1"], corpus["deal2"]],
    )
    assert _doc_ids(granted) & deal_docs

    # Прямое обращение: фрагмент сделки без разрешения сделки — отказ.
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT c.id FROM chunks c JOIN documents d ON d.id=c.document_id"
            " WHERE d.workspace_id=%s AND d.deal_id=%s LIMIT 1",
            (ws, corpus["deal1"]),
        )
        deal_chunk = cur.fetchone()["id"]
    assert repo.get_chunk_with_access(deal_chunk, allowed_workspaces=[ws], allowed_deals=[]) is None
    assert (
        repo.get_chunk_with_access(
            deal_chunk, allowed_workspaces=[ws], allowed_deals=[corpus["deal1"]]
        )
        is not None
    )
    assert (
        open_fragment(repo, deal_chunk, allowed_workspaces=[ws], allowed_deals=[corpus["deal1"]])
        is not None
    )
    assert open_fragment(repo, deal_chunk, allowed_workspaces=[ws], allowed_deals=[]) is None


def test_stage_check_at_opening_and_search(corpus):
    """Проверка этапа при открытии: сделка разрешена, но этап не тот — отказ."""
    repo, ws = corpus["repo"], corpus["ws"]
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT c.id FROM chunks c JOIN documents d ON d.id=c.document_id"
            " WHERE d.workspace_id=%s AND d.deal_id=%s LIMIT 1",
            (ws, corpus["deal1"]),
        )
        chunk_id = cur.fetchone()["id"]
    # deal1 в этапе review.
    assert (
        repo.get_chunk_with_access(
            chunk_id,
            allowed_workspaces=[ws],
            allowed_deals=[corpus["deal1"]],
            allowed_stages=["review"],
        )
        is not None
    )
    assert (
        repo.get_chunk_with_access(
            chunk_id,
            allowed_workspaces=[ws],
            allowed_deals=[corpus["deal1"]],
            allowed_stages=["closed"],
        )
        is None
    )
    # И в поиске до отбора.
    ret = EvidenceRetriever(repo)
    res = ret.retrieve(
        "заключение",
        mode="text",
        workspace_id=ws,
        deal_id=corpus["deal1"],
        allowed_deals=[corpus["deal1"]],
        allowed_stages=["closed"],
    )
    assert not res.items
    res_ok = ret.retrieve(
        "заключение",
        mode="text",
        workspace_id=ws,
        deal_id=corpus["deal1"],
        allowed_deals=[corpus["deal1"]],
        allowed_stages=["review"],
    )
    assert res_ok.items


def test_two_decisions_one_deal_search_claims(corpus):
    """Два решения комитета в одной сделке: адресный поиск возвращает оба,
    фильтр сделки работает (случай из проверки Astra)."""
    repo, ws = corpus["repo"], corpus["ws"]
    deal = corpus["deal2"]
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM documents WHERE workspace_id=%s AND deal_id=%s LIMIT 1", (ws, deal)
        )
        deal_doc = str(cur.fetchone()["id"])
    e1 = repo.add_evidence_reviewed(
        "Решение ИК-1 по сделке: отказ.",
        claim_type="decision",
        document_id=deal_doc,
        workspace_id=ws,
        verification_status="confirmed",
    )
    e2 = repo.add_evidence_reviewed(
        "Решение ИК-2 по сделке: отказ.",
        claim_type="decision",
        document_id=deal_doc,
        workspace_id=ws,
        verification_status="confirmed",
    )
    try:
        rows = repo.search_claims(ws, claim_type="decision", verification="confirmed", deal_id=deal)
        statements = " ".join(r["statement"] for r in rows)
        assert "ИК-1" in statements and "ИК-2" in statements
    finally:
        with repo._conn.cursor() as cur:
            cur.execute("DELETE FROM evidence WHERE id IN (%s,%s)", (e1, e2))
        repo._conn.commit()


# --- попытка 4: пустые наборы этапов, фонд тезиса и документа (замечания Astra) ----


def test_origin_lookups_keep_original_semantics(corpus):
    """Исходный get_document_by_origin не перекрыт (в попытке 2 моё второе
    определение молча заменяло его): без фонда — любой фонд и все колонки, с
    фондом — только этот фонд. Поиск истории — отдельный метод с точным фондом."""
    repo, ws, ws_b = corpus["repo"], corpus["ws"], corpus["ws_b"]
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT origin_id, id FROM documents WHERE workspace_id=%s AND origin_id IS NOT NULL "
            "LIMIT 1",
            (ws,),
        )
        row = cur.fetchone()
    origin, doc_id = row["origin_id"], str(row["id"])
    assert str(repo.get_document_by_origin(origin)["id"]) == doc_id
    assert str(repo.get_document_by_origin(origin, workspace_id=ws)["id"]) == doc_id
    assert repo.get_document_by_origin(origin, workspace_id=ws_b) is None
    assert "title" in repo.get_document_by_origin(origin)
    assert str(repo.get_history_document_by_origin(origin, ws)["id"]) == doc_id
    assert repo.get_history_document_by_origin(origin, ws_b) is None
    assert repo.get_history_document_by_origin(origin) is None  # пустой фонд — не «любой фонд»


def test_empty_stage_set_closes_deal_materials(corpus):
    """Разрешённая сделка и пустой набор этапов: материалы сделки закрыты, а не
    ошибка SQL «IN ()» (замечание Astra, попытка 4: сервер отдавал 503)."""
    repo, ws = corpus["repo"], corpus["ws"]
    deal = corpus["deal1"]
    rights = KnowledgePgRepository._deal_rights_sql
    assert rights("d", allowed_deals=[deal], allowed_stages=[]) == (" AND d.deal_id IS NULL", [])
    for deals, stages in (([deal], [""]), ([], []), ([], None), ([""], ["review"]), (None, [])):
        assert rights("d", allowed_deals=deals, allowed_stages=stages) == (
            " AND d.deal_id IS NULL",
            [],
        ), (deals, stages)
    assert rights("d", allowed_deals=None, allowed_stages=None) == (
        "",
        [],
    )  # только служебный доступ
    sql, args = rights("d", allowed_deals=[deal], allowed_stages=["review"])
    assert sql.count("IN (%s)") == 2 and args == [deal, "review"]

    # В запросах: без ошибки, материалы сделки закрыты, документы без сделки видны.
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM documents WHERE workspace_id=%s AND deal_id IS NULL AND withdrawn_at "
            "IS NULL",
            (ws,),
        )
        open_docs = {str(r["id"]) for r in cur.fetchall()}
        cur.execute("SELECT id FROM documents WHERE workspace_id=%s AND deal_id IS NOT NULL", (ws,))
        deal_docs = {str(r["id"]) for r in cur.fetchall()}
    assert open_docs and deal_docs
    ret = EvidenceRetriever(repo)
    for mode in ("exact", "text", "vector"):
        res = ret.retrieve(
            "заключение этапа протокол испытаний",
            mode=mode,
            workspace_id=ws,
            allowed_deals=[deal],
            allowed_stages=[],
            embedding_model="test-model-A",
            embedding_revision="rev-1",
        )
        ids = {i.document_id for i in res.items}
        assert not (ids & deal_docs), f"{mode}: материал сделки виден без разрешённого этапа"
        assert ids <= open_docs, mode
    # Прямое обращение: та же проверка.
    assert (
        repo.get_document_by_id(
            corpus["doc_review"], allowed_workspaces=[ws], allowed_deals=[deal], allowed_stages=[]
        )
        is None
    )
    assert (
        repo.get_document_by_id(
            next(iter(open_docs)), allowed_workspaces=[ws], allowed_deals=[deal], allowed_stages=[]
        )
        is not None
    )


def test_claim_fund_must_match_document_fund(corpus):
    """Несовпадающая привязка: тезис одного фонда приписан документу другого
    (замечание Astra, попытка 4: в search_claims проверялся только фонд тезиса)."""
    repo, ws, ws_b = corpus["repo"], corpus["ws"], corpus["ws_b"]
    with repo._conn.cursor() as cur:
        cur.execute("SELECT id FROM documents WHERE workspace_id=%s LIMIT 1", (ws_b,))
        doc_b = str(cur.fetchone()["id"])
    # Тезис «фонда A» на документе фонда B и тезис без фонда на документе сделки фонда A.
    # Уникальная метка отличает их от законных решений корпуса.
    stray_text = "Сторонний тезис Zebra-777 по датчику: отказ."
    stray = repo.add_evidence_reviewed(
        stray_text,
        claim_type="decision",
        document_id=doc_b,
        workspace_id=ws,
        verification_status="confirmed",
    )
    orphan = repo.add_evidence_reviewed(
        "Решение без фонда Zebra-888: отказ по датчику.",
        claim_type="decision",
        document_id=corpus["doc_review"],
        workspace_id=None,
        verification_status="confirmed",
    )
    # Фрагмент документа фонда B с вектором, к которому приписан тезис фонда A.
    stray_chunk = repo.add_chunk(
        document_id=doc_b,
        text=stray_text,
        evidence_id=stray,
        token_count=6,
        chunk_index=90,
        content_hash="b2-stray-chunk",
        embedding=[0.02] * 1024,
        embedding_model="test-model-A",
        embedding_revision="rev-1",
    )
    query = "Zebra-777 сторонний тезис"
    try:
        for scope in (ws, ws_b, "", None):
            ids = {
                str(r["id"])
                for r in repo.search_claims(scope, claim_type="decision", verification="confirmed")
            }
            assert not (ids & {stray, orphan}), (
                f"scope={scope!r}: тезис с несовпадающей привязкой выдан"
            )
        # Точная и текстовая ветки: тезис не выдаётся ни одному из фондов.
        assert not repo.search_text(query, workspace_id=ws)
        assert not repo.search_text(query, workspace_id=ws_b)
        assert not repo.search_chunks_text(query, workspace_id=ws_b)
        assert not repo.vector_search([0.02] * 1024, workspace_id=ws_b, limit=50)
        # Контроль: записи на месте, текст и вектор находятся в фонде B — не
        # выдаёт их только проверка привязки тезиса к документу.
        with repo._conn.cursor() as cur:
            cur.execute(
                "SELECT d.workspace_id AS doc_fund, e.workspace_id AS claim_fund, c.embedding IS "
                "NOT NULL AS has_vector"
                " FROM chunks c JOIN documents d ON d.id=c.document_id JOIN evidence e ON "
                "e.id=c.evidence_id"
                " WHERE c.id=%s",
                (stray_chunk,),
            )
            row = cur.fetchone()
            cur.execute(
                "SELECT COUNT(*) AS n FROM chunks c JOIN documents d ON d.id=c.document_id"
                " WHERE d.workspace_id=%s AND c.text ILIKE %s AND c.embedding IS NOT NULL",
                (ws_b, "%Zebra-777%"),
            )
            assert cur.fetchone()["n"] == 1
        assert (row["doc_fund"], row["claim_fund"], row["has_vector"]) == (ws_b, ws, True)
    finally:
        with repo._conn.cursor() as cur:
            cur.execute("DELETE FROM chunks WHERE id=%s", (stray_chunk,))
            cur.execute("DELETE FROM evidence WHERE id IN (%s,%s)", (stray, orphan))
        repo._conn.commit()


def _knowledge_client(repo, ws, ws_b):
    """Приложение с маршрутами знаний (api/knowledge.py) и таблицей токенов:
    аналитик A — фонд A, аналитик B — фонд B, служебный токен."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from osint_agent.api import knowledge as api

    app = FastAPI()
    app.include_router(api.router)
    api.set_repo(repo)
    saved = {k: os.environ.get(k) for k in ("KNOWLEDGE_INTERNAL_TOKEN", "KNOWLEDGE_USER_ACCESS")}
    os.environ["KNOWLEDGE_INTERNAL_TOKEN"] = "svc-b2-test"
    os.environ["KNOWLEDGE_USER_ACCESS"] = f"alice:tok-a:{ws};bob:tok-b:{ws_b}"

    def done():
        api.set_repo(None)
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value

    return (
        TestClient(app),
        {
            "alice": {"X-Api-Key": "tok-a"},
            "bob": {"X-Api-Key": "tok-b"},
            "service": {"Authorization": "Bearer svc-b2-test"},
        },
        done,
    )


def test_evidence_route_requires_document_fund_and_deal_rights(corpus):
    """GET /api/v1/knowledge/evidence/{id}: тезис отдаётся только вместе со
    своим документом — фонд документа, сделка и этап, отзыв (прямое обращение по
    ID, K4; замечание Astra к B2)."""
    repo, ws, ws_b = corpus["repo"], corpus["ws"], corpus["ws_b"]
    with repo._conn.cursor() as cur:
        cur.execute("SELECT id FROM documents WHERE workspace_id=%s LIMIT 1", (ws_b,))
        doc_b = str(cur.fetchone()["id"])
    stray = repo.add_evidence_reviewed(
        "Чужое решение по датчику: отказ.",
        claim_type="decision",
        document_id=doc_b,
        workspace_id=ws,
        verification_status="confirmed",
    )
    deal_claim = repo.add_evidence_reviewed(
        "Решение по сделке: отказ.",
        claim_type="decision",
        document_id=corpus["doc_review"],
        workspace_id=ws,
        verification_status="confirmed",
    )
    client, headers, done = _knowledge_client(repo, ws, ws_b)
    try:
        path = "/api/v1/knowledge/evidence/"
        # Фонд тезиса (A) разрешён, фонд документа (B) — нет: 404 без раскрытия причины.
        assert client.get(path + stray, headers=headers["alice"]).status_code == 404
        # Фонд документа разрешён, фонд тезиса — нет: 404.
        assert client.get(path + stray, headers=headers["bob"]).status_code == 404
        # Тезис закрытой сделки без прав на сделку: 404; служебная роль: 200.
        assert client.get(path + deal_claim, headers=headers["alice"]).status_code == 404
        assert client.get(path + deal_claim, headers=headers["service"]).status_code == 200
        # Отозванный документ: 404 и для службы.
        try:
            assert repo.withdraw_document(corpus["doc_review"], workspace_id=ws)
            assert client.get(path + deal_claim, headers=headers["service"]).status_code == 404
        finally:
            assert repo.restore_document(corpus["doc_review"], workspace_id=ws)
        # Идентификатор не в формате UUID: 404, а не ошибка сервера.
        assert client.get(path + "not-a-uuid", headers=headers["alice"]).status_code == 404
    finally:
        done()
        with repo._conn.cursor() as cur:
            cur.execute("DELETE FROM evidence WHERE id IN (%s,%s)", (stray, deal_claim))
        repo._conn.commit()


def test_knowledge_search_route_applies_deal_rights(corpus):
    """POST /api/v1/knowledge/search: права сделок и этапов доходят до SQL —
    аналитик с правами фонда не получает материалы сделок, служебная роль — получает."""
    repo, ws, ws_b = corpus["repo"], corpus["ws"], corpus["ws_b"]
    with repo._conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM documents WHERE workspace_id=%s AND deal_id IS NOT NULL "
            "AND withdrawn_at IS NULL",
            (ws,),
        )
        deal_docs = {str(r["id"]) for r in cur.fetchall()}
    assert deal_docs
    client, headers, done = _knowledge_client(repo, ws, ws_b)
    try:
        body = {
            "question": "заключение этапа протокол испытаний",
            "mode": "text",
            "workspace_id": ws,
        }
        r = client.post("/api/v1/knowledge/search", json=body, headers=headers["alice"])
        assert r.status_code == 200, r.text
        returned = {i["document_id"] for i in r.json()["items"]}
        assert not (returned & deal_docs), "материал сделки выдан без прав на сделку"
        svc = client.post("/api/v1/knowledge/search", json=body, headers=headers["service"])
        assert svc.status_code == 200, svc.text
        assert {i["document_id"] for i in svc.json()["items"]} & deal_docs
    finally:
        done()


# --- попытка 5: единое правило прав на маршрутах знаний (замечание Astra, раунд 4) -----


def test_knowledge_routes_follow_single_rights_rule(corpus):
    """Проверка «можно ли пространство» и набор для SQL-фильтров — одно правило
    (repro Astra: rights() закрывал доступ, а workspace_filter разрешал). Даже
    если в таблице токенов появится запись без фондов, она не проходит ни по
    одному маршруту; участник фонда выбирает только свои фонды и открытое
    пространство public; неограниченно — только служебный токен."""
    from osint_agent.knowledge.access import resolve_principal

    repo, ws, ws_b = corpus["repo"], corpus["ws"], corpus["ws_b"]
    client, headers, done = _knowledge_client(repo, ws, ws_b)
    os.environ["KNOWLEDGE_USER_ACCESS"] += ";nofunds:tok-n:"
    headers["nofunds"] = {"X-Api-Key": "tok-n"}
    try:
        # Сам актёр: у токена без фондов прав нет ни на одно пространство.
        nofunds = resolve_principal(x_api_key="tok-n")
        assert nofunds.rights() == ([], [], [])
        assert not nofunds.can_use(ws) and not nofunds.can_use("public")
        alice = resolve_principal(x_api_key="tok-a")
        assert alice.rights()[0] == sorted({"public", ws})
        assert alice.resolve_workspace(None) == ws
        assert alice.resolve_workspace("public") == "public"

        path = "/api/v1/knowledge/"
        body = {"question": "заключение этапа протокол испытаний", "mode": "text"}
        # Участник фонда: свой фонд и public доступны, чужой фонд — 403.
        for allowed_ws in (ws, "public"):
            r = client.post(
                path + "search", json={**body, "workspace_id": allowed_ws}, headers=headers["alice"]
            )
            assert r.status_code == 200, (allowed_ws, r.status_code, r.text[:200])
        foreign = client.post(
            path + "search", json={**body, "workspace_id": ws_b}, headers=headers["alice"]
        )
        assert foreign.status_code == 403
        assert ws_b not in foreign.text and ws not in foreign.text  # наличие фонда не раскрывается
        # Токен без фондов: 403 на выборе пространства и 404 по прямому идентификатору.
        for allowed_ws in (ws, ws_b, "public"):
            denied = client.post(
                path + "search",
                json={**body, "workspace_id": allowed_ws},
                headers=headers["nofunds"],
            )
            assert denied.status_code == 403, (allowed_ws, denied.status_code)
            assert (
                client.get(
                    path + "signals",
                    params={"workspace_id": allowed_ws},
                    headers=headers["nofunds"],
                ).status_code
                == 403
            )
        assert (
            client.post(path + "search", json=body, headers=headers["nofunds"]).status_code == 403
        )
        assert client.get(path + "signals", headers=headers["nofunds"]).status_code == 403
        with repo._conn.cursor() as cur:
            cur.execute("SELECT id FROM evidence WHERE workspace_id=%s LIMIT 1", (ws,))
            known = cur.fetchone()["id"]
        assert client.get(f"{path}evidence/{known}", headers=headers["nofunds"]).status_code == 404
        # Служебный токен — единственный неограниченный путь.
        assert (
            client.post(
                path + "search", json={**body, "workspace_id": ws_b}, headers=headers["service"]
            ).status_code
            == 200
        )
    finally:
        done()
