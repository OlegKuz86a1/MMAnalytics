"""Only with checks/test_pg.sh on a temporary database."""

import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/osint-agent/tests/knowledge"))
from test_b7_deep_research import deep_corpus, HistoryChatService, FUND_A, _ask, _member


@pytest.mark.parametrize(
    "second,query,forbidden",
    [
        ("v2", {"as_of": "2026-04-01", "product": "учебные датчики"}, "2026-09-30"),
        ("product_b", {"product": "учебные манипуляторы"}, "alpha.example"),
        ("product_b", {"product": "учебные датчики"}, "delta.example"),
    ],
)
def test_selected_subset(deep_corpus, second, query, forbidden):
    chat = HistoryChatService(deep_corpus["repo"])
    member = _member(FUND_A)
    ids = [deep_corpus[k]["document_id"] for k in ("v1", second)]
    assert (
        len(
            chat.select_documents(
                "conv", ids, workspace_id=FUND_A, actor=member.name, is_service=True
            )["selected"]
        )
        == 2
    )
    answer = _ask(chat, "Кого сравнивали?", FUND_A, member, **query)
    assert forbidden not in answer.text
    allowed = ids[1] if query["product"] == "учебные манипуляторы" else ids[0]
    assert all(x.document_id == allowed for x in answer.sources)
