from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from osint_agent.pitchdeck import agent_review as ar
from osint_agent.pitchdeck import company_knowledge as kb
from osint_agent.pitchdeck import documents, proof_tools
from osint_agent.pitchdeck.llm import LocalTextClient


def example():
    docs = [
        dict(
            name="test.pdf",
            sha="a",
            pages=[dict(text="Команда заявляет о планах продажи датчиков.", number=1, ocr=False)],
        )
    ]
    check = dict(
        company="Компания",
        ogrn="000",
        profile=dict(inn="0000000000"),
        registry="https://registry.example/",
        years=[dict(revenue=12000, year=2024, url="https://accounts.example/")],
    )
    report = dict(
        version=1,
        revision="v",
        intelligence={
            "supply": {
                "items": [dict(stage="prices", subject="Датчики", url="https://buyer.example/")]
            }
        },
    )
    return docs, check, report


def test_read_only_tools_are_scoped():
    rows = proof_tools.collect(*example())
    tools = proof_tools.Tools(rows)
    assert tools.list_tools("other") == []
    [spec] = tools.list_tools("writer")
    assert spec["name"] == "evidence.read" and spec["annotations"]["readOnlyHint"]
    assert spec["inputSchema"]["additionalProperties"] is False
    assert "items" in spec["outputSchema"]["properties"]
    with pytest.raises(PermissionError):
        tools.search("writer", "any")
    with pytest.raises(ValidationError):
        tools.call("analyst", "evidence.search", {"query": "a", "project": "other"})
    with pytest.raises(ValidationError):
        tools.read("analyst", [True])
    with pytest.raises(ValueError):
        tools.read("verifier", [999])
    hit = tools.search("researcher", "deck", "датчик")[0]
    hit["sources"][0]["quote"] = "altered"
    assert "altered" not in str(tools.read("writer", [1]))
    assert "датчик" not in str(tools.calls)


def test_previous_inference_and_unlinked_records_are_not_evidence():
    docs, check, r = example()
    r["investment"] = dict(memo=dict(lead=dict(text="invented", url="https://x.example")))
    r["agent_review"] = dict(lines={"finance": dict(quote="invented", url="https://x.example")})
    r["intelligence"]["supply"]["items"].append(
        dict(subject="invented", stage="prices", url="javascript:alert(1)")
    )
    r["claim_check"] = dict(
        items=[dict(status="insufficient", claim="Планы", refs=[dict(file="test.pdf", part=1)])]
    )
    rows = proof_tools.collect(docs, check, r)
    assert [x["kind"] for x in rows] == ["deck", "registry", "accounts", "supply", "claim"]
    assert rows[-1]["status"] == "insufficient"
    assert "invented" not in str(rows)


def test_never_infer_payment_or_reassign_a_number():
    t = proof_tools.Tools(proof_tools.collect(*example()))
    text = "Выручка юрлица за 2024 год — 12 000 руб. Команда заявляет о планах продаж."
    assert ar.checked(t, "finance", dict(text=text, refs=[1, 3]), [1, 3])
    for change in (
        text.replace("12 000", "15 000"),
        text.replace("2024", "2023"),
        text + " https://fake.example/",
    ):
        assert not ar.checked(t, "finance", dict(text=change, refs=[1, 3]), [1, 3])
    assert not ar.checked(t, "finance", dict(text=text, refs=[1, 3]), [3])
    assert not ar.checked(t, "finance", dict(text=text, refs=[3, 3]), [1, 3])
    for wrong in ("Команда продала датчики.", "Компания направила запрос цен на датчики проекта."):
        assert not ar.checked(t, "traction", dict(text=wrong, refs=[1, 4]), [1, 4])


@pytest.mark.parametrize("decision", ["conflict", "unclear", "error"])
async def test_verifier_fails_closed(decision, monkeypatch):
    t = proof_tools.Tools(proof_tools.collect(*example()))

    async def verify(*a):
        if decision == "error":
            raise TimeoutError
        return dict(result=decision)

    monkeypatch.setattr(ar, "request", verify)
    drafts = dict(
        traction=dict(text="Запрос цен на датчики не подтверждает продажи проекта.", refs=[4, 1])
    )
    assert not await ar.Verifier({}).run(None, t, {"traction": [1, 4]}, drafts)


async def test_full_workflow_includes_research_and_single_revision(monkeypatch):
    docs, check, report = example()
    data = ar.scope(report, check)
    result = dict(
        method=ar.u.VERSION, input_hash=ar.u.binding(data), model="qwen4", sections={"team": {}}
    )
    monkeypatch.setattr(ar.u, "evaluate", AsyncMock(return_value=result))
    calls = []

    async def ask(client, role, payload, schema):
        calls.append(role)
        if role == "critic":
            return {k: dict(query="датчики", risk="Проверить", source=1) for k in payload}
        if role == "writer":
            return {}
        if role == "revise":
            return dict(
                traction=dict(
                    text="Запрос цен на датчики не подтверждает продажи проекта.", refs=[1, 4]
                )
            )
        return dict(result="supported")

    monkeypatch.setattr(ar, "request", ask)
    extra = AsyncMock(return_value=({}, {}))
    monkeypatch.setattr(ar.cross_review, "review", extra)
    packet = await ar.run(Mock(spec=LocalTextClient), docs, check, report, None, lambda msg: None)
    extra.assert_awaited_once()
    assert calls == ["critic", "writer", "revise", "verifier"]
    assert set(report["agent_review"]["lines"]) == {"traction"}
    assert {x["role"] for x in packet["trace"]} == {
        "researcher",
        "analyst",
        "critic",
        "writer",
        "verifier",
    }
    data = ar.scope(report, check)
    assert ar.current(data)
    for field in ("version", "revision", "intelligence", "claim_check"):
        assert not ar.current(dict(data, **{field: None if field != "claim_check" else {}}))


def test_private_storage_is_versioned_and_filters_removed_files(tmp_path):
    docs, _, _ = example()
    rows = proof_tools.collect(*example())
    item = dict(
        head=dict(version=1, files=["a"], revision="v"),
        memo=dict(decision="review"),
        audit=dict(drafts="internal"),
        evidence=rows,
    )
    kb.store_version(tmp_path, item)
    assert kb.read(tmp_path, docs) == []
    documents.store(tmp_path / "summary.json", dict(version=1))
    kb.store_version(tmp_path, item)
    assert len(kb.read(tmp_path, docs)) == 1 and kb.read(tmp_path, docs, 1)["evidence"] == rows
    assert (tmp_path / kb.FILE).stat().st_mode & 0o077 == 0
    assert "internal" not in str(kb.read(tmp_path, docs, 1))
    assert kb.read(tmp_path, [], 1) is None and kb.read(tmp_path, docs, 2) is None
    with pytest.raises(ValueError):
        kb.store_version(tmp_path, dict(item, memo=dict(decision="changed")))
    assert kb.read(tmp_path / "other", docs) == []


def test_published_competitors_only_keep_reviewed_excerpts(tmp_path):
    from osint_agent.pitchdeck.peer_review import knowledge_rows

    docs, check, report = example()
    source = dict(quote="Обзор приборов", url="https://example.org/item")
    preliminary = dict(name="Обзор", status="likely", source=source)
    report["intelligence"]["commercial"] = dict(items=[preliminary])
    raw = proof_tools.collect(docs, check, report)
    idx = next(i for i, row in enumerate(raw) if row["kind"] == "competitor")
    assert kb.published_rows(raw, {}) == raw
    market = dict(id="market", title="Рынок", lines=[], alternatives=[])
    memo = dict(chapters=[market])
    assert kb.published_rows(raw, memo)[idx]["kind"] == "web"
    excerpt = dict(source, quote="Датчики для пищевых производств")
    market["alternatives"].append(dict(category="technical", pairs={"product": [{}, excerpt]}))
    rows = raw + list(knowledge_rows({"items": market["alternatives"]}, len(raw)))
    item = dict(head=dict(version=1, files=["a"]), memo=memo, evidence=rows, audit={})
    kb.store_version(tmp_path, item)
    documents.store(tmp_path / "summary.json", dict(version=1))
    visible = kb.read(tmp_path, docs, 1)["evidence"]
    assert visible == kb.published_rows(rows, memo) == kb.published_rows(visible, memo)
    assert visible[idx]["id"] == raw[idx]["id"] and visible[idx]["sources"] == [source]
    assert visible[idx]["status"] == "excerpt" and raw[idx]["status"] == "likely"
    assert proof_tools.Tools(visible).search("analyst", "competitor") == [rows[-1]]
