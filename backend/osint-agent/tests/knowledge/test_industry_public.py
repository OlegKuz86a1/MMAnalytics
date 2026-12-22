"""Only run on the temporary cluster created by checks/test_pg.sh."""

import os
from uuid import uuid4

import pytest

from osint_agent.research import industry_knowledge as kb


def test_public_search_isolated_idempotent_and_withdrawable(monkeypatch):
    url = os.getenv("KNOWLEDGE_DATABASE_URL", "")
    if not url.endswith("/mma_test"):
        pytest.skip("Needs isolated mma_test")
    monkeypatch.setenv("MMA_INDUSTRY_DATABASE_URL", url)
    db = kb.repo()
    term = "тест" + uuid4().hex
    try:

        def add(url):
            return kb.store_document(
                db, "industry_analysis", url, "Публикация", "c" * 64, {}, [(term, "Обзор", 7)]
            )

        with monkeypatch.context() as m:
            m.setattr(kb, "SPACE", "foreign-" + term)
            assert add("https://other.example/") == 1
        assert kb.search(db, term) == []
        assert add("https://public.example/") == 1
        assert add("https://public.example/") == 0
        found = kb.search(db, term)
        assert (
            len(found) == 1
            and found[0]["page"] == 7
            and found[0]["url"] == "https://public.example/"
        )
        with db.tx() as c:
            c.execute(
                "UPDATE documents SET withdrawn_at=now() WHERE workspace_id=%s AND url=%s",
                (kb.SPACE, found[0]["url"]),
            )
        assert not kb.search(db, term)
    finally:
        db.close()


def test_automatic_market_separated_and_reused(monkeypatch):
    from osint_agent.research.service import Topic

    url = os.getenv("KNOWLEDGE_DATABASE_URL", "")
    if not url.endswith("/mma_test"):
        pytest.skip("Needs isolated mma_test")
    monkeypatch.setenv("MMA_INDUSTRY_DATABASE_URL", url)
    db = kb.repo()
    topic = Topic(ru="Тест датчики", en="Test sensors")
    row = dict(
        kind="offer",
        url="https://supplier.example/",
        title="Датчики",
        quotes=["Промышленные датчики поставляются изготовителем."],
        mode="page",
        private_name="private.pdf",
    )
    try:
        assert kb.save_public(db, topic, [row, dict(row, mode="index")]) == 1
        assert kb.save_public(db, topic, [row]) == 0
        assert not kb.load_public(db, Topic(ru="Разработка ПО", en="Software development"))
        (doc,) = kb.load_public(db, topic)
        assert doc["mode"] == "archive" and "private.pdf" not in str(doc)
        assert not kb.search(db, "Промышленные датчики")
        with db.tx() as c:
            c.execute("UPDATE documents SET withdrawn_at=now() WHERE url=%s", (row["url"],))
        assert not kb.load_public(db, topic)
    finally:
        db.close()
