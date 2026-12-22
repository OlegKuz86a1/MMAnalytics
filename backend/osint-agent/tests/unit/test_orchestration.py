import sqlite3
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

import httpx
import pytest

from osint_agent.pitchdeck import (
    agent_review,
    discovery,
    evidence_mcp,
    llm,
    orchestrator,
    owner_search,
    team_search,
    workflow,
)
from osint_agent.pitchdeck import automatic as auto
from osint_agent.pitchdeck import checkpoints as cp


async def test_resume_only_identical_inputs_and_current_worker(tmp_path):
    def begin(revision="a"):
        return cp.Journal(tmp_path, 1, revision, "qwen4")

    run = begin()
    query = AsyncMock(return_value={"items": [3]})
    with run.activate():
        await cp.checkpoint("source", "market", query)
    newer = begin()
    with pytest.raises(cp.Superseded):
        run.publish(lambda: pytest.fail("late publish"))
    with newer.activate():
        assert await cp.checkpoint("source", "market", query) == {"items": [3]}
        await cp.checkpoint("source", "different", query)
    assert query.await_count == 2
    with begin("b").activate():
        await cp.checkpoint("source", "different", query)
    assert query.await_count == 3
    assert (tmp_path / cp.DB).stat().st_mode & 0o777 == 0o600


async def test_partial_corrupt_and_failed_steps_repeat(tmp_path):
    journal = cp.Journal(tmp_path, 2, "snapshot", "qwen4")
    query = AsyncMock(side_effect=[TimeoutError(), {}, {"value": 3}, {"value": 4}])
    with journal.activate():
        with pytest.raises(TimeoutError):
            await cp.checkpoint("x", {}, query)
        await cp.checkpoint("x", {}, query, usable=bool)
        await cp.checkpoint("x", {}, query)
        with sqlite3.connect(tmp_path / cp.DB) as db:
            db.execute("UPDATE steps SET payload='tampered' WHERE state='done'")
        assert await cp.checkpoint("x", {}, query) == {"value": 4}
        assert cp.status(tmp_path)["completed"] == 1
        with pytest.raises(cp.Superseded):
            orchestrator.publish(journal, tmp_path, dict(version=1), None, check=lambda: False)
        assert not (tmp_path / "summary.json").exists()


async def test_five_roles_share_qwen4_only(tmp_path):
    client = Mock(spec=llm.LocalTextClient, model="other")
    with pytest.raises(ValueError, match="qwen4"):
        await agent_review.run(client, [], {}, {}, None, print)
    assert len(evidence_mcp.ROLES) == 5


async def test_progress_without_internal_inputs(tmp_path):
    workflow.request_report(tmp_path)
    j = cp.Journal(tmp_path, 1, "private", "qwen4")
    j.update("Сверяем сведения")
    await j.step("secret query", "private", AsyncMock(return_value={"data": "secret"}))
    status = workflow.status({"status": "done"}, tmp_path)
    assert status["progress"]["completed"] == 1 and status["stage"] == "report"
    assert "private" not in str(status) and "secret" not in str(status)


def test_late_contact_and_no_copyright_or_partner_site():
    report = {
        "slides": [
            dict(text="Copyright © 2018 ACME\nSonda", number=1),
            dict(text="Конкуренты www.rival.ru, директор по продажам", number=12),
            dict(text="Для связи www.sonda-inc.ru", number=17),
        ]
    }
    assert auto.domains(report) == {"sonda-inc.ru": {17}}
    assert team_search.signals(report)[0].casefold() != "copyright"


def test_grounding_rejects_unrelated_terms_and_client_brand():
    pages = {"1": "Sonda. Промышленные датчики давления для мониторинга скважин."}
    x = dict(ru="датчики давления", en="pressure sensors", brand="Sonda", slide=1)
    assert discovery.grounded_choice(x, pages)["quote"] in pages["1"]
    for change in (
        dict(ru="датчики влажности"),
        dict(en="sonda pressure"),
        dict(slide=9),
        dict(en="phone 71234"),
        dict(ru="датчики для платформы"),
    ):
        assert not discovery.grounded_choice(dict(x, **change), pages)


def test_owner_only_if_named_with_product():
    for text in [
        "ООО «Меридиан» — партнёр Sonda",
        "Бывший правообладатель ООО «Меридиан» Sonda",
        "Правообладатель ООО «Меридиан» Комплекс",
    ]:
        assert not list(owner_search.rightsholders({"pages": [text]}, "Sonda"))
    assert list(
        owner_search.rightsholders({"pages": ["Правообладатель ООО «Меридиан» Sonda"]}, "Sonda")
    ) == ["ооо меридиан"]


async def test_owner_matches_license_and_registry_and_never_just_domain(monkeypatch):
    site = "sonda-inc.ru"
    root = "https://" + site
    slides = [{"text": "Sonda"}, {"text": "Разработка Sonda"}]
    home = {
        "links": [
            ("Sonda", root + "/product"),
            ("ООО «Меридиан»", root + "/firm"),
            ("Sonda", "https://other.ru/"),
        ]
    }

    async def read(url, domain):
        assert domain == site and url.startswith(root + "/")
        text = (
            "Правообладатель ООО «Меридиан» Sonda"
            if url.endswith("/product")
            else ("ООО «Меридиан» Sonda ИНН 7707083893")
        )
        return dict(url=url, pages=[text])

    monkeypatch.setattr(owner_search.reader, "read", read)
    lookup = AsyncMock(return_value=({"legal_name": "ООО «Меридиан»", "inn": "7707083893"}, "ogrn"))
    monkeypatch.setattr(auto, "lookup", lookup)
    args = (None, None, dict(slides=slides), site, [9], home)
    binding = await owner_search.product_owner(*args)
    assert (
        binding.slides == [1, 9] and binding.identity["product_owner"]["details"] == root + "/firm"
    )
    assert "Получатель инвестиций не установлен" in binding.basis
    lookup.return_value = ({"legal_name": "ООО «Альфа»"}, "ogrn")
    with pytest.raises(auto.UnresolvedError):
        await owner_search.product_owner(*args)


async def test_mcp_scope_rechecks_attachment_and_denies_widening():
    key = uuid4()
    scope = evidence_mcp.Scope(key, 1, "analyst")
    row = dict(
        id=1,
        text="Оборудование",
        kind="deck",
        sources=[dict(part=3)],
        digest="d",
        status="declared",
    )
    reads = []

    def handler(request):
        reads.append(request)
        assert request.url.path.endswith(f"/{key}/knowledge") and request.url.query == b"version=1"
        return (
            httpx.Response(200, json=dict(version=1, evidence=[row]))
            if len(reads) == 1
            else httpx.Response(404)
        )

    async with httpx.AsyncClient(
        base_url="http://local", transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(PermissionError):
            await evidence_mcp.Scope(key, 1, "writer").call(client, "registry.company", {})
        with pytest.raises(ValueError):
            await scope.call(client, "documents.read", {"project": "other"})
        assert (await scope.call(client, "documents.read", {})) == {"items": [row]}
        with pytest.raises(httpx.HTTPStatusError):
            await scope.call(client, "evidence.read", {"ids": [1]})


async def test_identity_survives_restart(tmp_path):
    report = dict(slides=[{"text": "Стенд"}])
    check = AsyncMock(return_value=dict(company="Компания"))
    for _ in range(2):
        result = await orchestrator.identify(tmp_path, report, {}, None, None, check)
        assert result["company"] == "Компания"
    assert check.await_count == 1
    assert cp.status(tmp_path)["state"] == "verified"


async def test_transient_site_failure_is_retried_but_denial_is_not(monkeypatch):
    site = AsyncMock(
        side_effect=[{"status": "unavailable"}, {"status": "read"}, {"status": "http_403"}]
    )
    monkeypatch.setattr(auto.industry_reader, "read", site)
    assert (await auto.read_site("https://example.test/", "example.test"))["status"] == "read"
    assert (await auto.read_site("https://example.test/", "example.test"))["status"] == "http_403"
    assert site.await_count == 3


async def test_unavailable_registry_does_not_spoil_product_context(tmp_path):
    check = AsyncMock(side_effect=auto.UnresolvedError("multiple"))
    with pytest.raises(auto.UnresolvedError):
        await orchestrator.identify(tmp_path, {"slides": []}, {}, None, None, check)
    assert cp.status(tmp_path)["state"] == "partial"
    rec = {
        "filename": "demo.pdf",
        "_sector": {"profile": {"ru": "датчики давления", "slide": 3, "quote": "датчики давления"}},
    }
    report = {}
    orchestrator.add_category(report, rec)
    assert report["sector"]["anchor"]["part"] == 3


async def test_interrupted_model_cannot_replace_reviewed_edition(monkeypatch):
    from osint_agent.pitchdeck import market_lens

    monkeypatch.setattr(agent_review, "run", AsyncMock(return_value=None))
    monkeypatch.setattr(market_lens, "prepare", AsyncMock())
    with pytest.raises(orchestrator.IncompleteResearch):
        await orchestrator.investigate(
            Mock(model="qwen4"), {"result": {"slides": [1]}}, [], {}, [None], lambda _: None
        )


async def test_private_project_restart_continues_after_saved_phase(tmp_path):
    from osint_agent.pitchdeck import documents as d

    client = Mock(model="qwen4")
    d.store(tmp_path / "summary.json", dict(version=3))
    docs = [{"name": "in.pdf"}]
    probe = AsyncMock(return_value={"confirmed": True})

    async def work():
        async with orchestrator.session(tmp_path, {}, docs, client, lambda _: None) as (
            job,
            progress,
        ):
            progress("Проверяем")
            await cp.checkpoint("first", {"input": 1}, probe)
            return job

    async with orchestrator.session(tmp_path, {}, docs, client, lambda _: None) as (old, _):
        await cp.checkpoint("first", {"input": 1}, probe)
        newer = await work()
        assert old.key == newer.key
        with pytest.raises(cp.Superseded):
            old.publish(lambda: pytest.fail("wrong worker"))
    assert probe.await_count == 1 and cp.status(tmp_path)["version"] == 4


def test_reuse_only_identical_chapter_evidence(monkeypatch):
    from osint_agent.pitchdeck import chapter_research as study

    prior = dict(revision="a", underwriting={"sections": {}})
    selected = {
        "ids": [2],
        "accepted": {"p0": True},
        "draft": {"p0": {"text": "Вывод"}},
        "contrast": {},
    }
    first = dict(
        policy=study.POLICY, digest=study.fingerprint([]), chapters={"market": selected}, search={}
    )
    monkeypatch.setattr(study, "current", lambda data: first)
    monkeypatch.setattr(study, "approved", lambda *args: True)
    monkeypatch.setattr(
        study, "sources", lambda key, data, rows, search: {2: search.get("word", "a")}
    )
    kept = study.reusable_chapters(prior, prior, [], [], {})
    assert "market" in kept and "contrast" not in kept["market"]
    assert study.reusable_chapters(prior, prior, [], [], {"word": "b"}) == {}
    assert study.reusable_chapters(prior, dict(prior, revision="b"), [], [], {}) == {}


def test_investor_link_cannot_be_used_as_website():
    assert auto.domains({"slides": [{"number": 7, "text": "Контакты инвестора www.foo.org"}]}) == {}


async def test_selected_industry_sources_remain_visible_to_mcp():
    key = uuid4()
    scope = evidence_mcp.Scope(key, 1, "researcher")
    row = dict(
        id=1,
        text="Обзор",
        kind="web",
        sources=[dict(url="https://foo.test")],
        digest="d",
        status="publication",
    )
    other = dict(row, id=2, status="record")
    client = Mock(
        get=AsyncMock(
            return_value=httpx.Response(
                200,
                request=httpx.Request("GET", "https://local"),
                json={"version": 1, "evidence": [row, other]},
            )
        )
    )
    assert (await scope.call(client, "market.sources", {})) == {"items": [row]}


def test_missing_search_is_not_a_negative_market_verdict():
    assessment = orchestrator.quality(
        {
            "chapter_research": {
                "search": {"market": {"attempts": [{"status": "error"}], "refs": []}},
                "cross": {"conflicts": []},
            }
        }
    )
    assert "не ответили" in assessment["issue"] and assessment["requests"] == 1
    assert "нет рынка" not in assessment["issue"]


async def test_contradictory_licence_evidence_never_picks_first(monkeypatch):
    site = "sonda-inc.ru"
    root = "https://" + site
    slides = [{"text": "Sonda"}, {"text": "Разработка Sonda"}]
    home = {"links": [("Sonda", root + "/one"), ("Sonda", root + "/two")]}
    read = AsyncMock(
        side_effect=[
            dict(url=root + "/one", pages=["Правообладатель ООО «Меридиан» Sonda"]),
            dict(url=root + "/two", pages=["Правообладатель ООО «Вершина» Sonda"]),
        ]
    )
    monkeypatch.setattr(owner_search.reader, "read", read)
    with pytest.raises(auto.UnresolvedError, match="разные правообладатели"):
        await owner_search.product_owner(None, None, dict(slides=slides), site, [8], home)


async def test_resume_reconciliation_without_rewriting_chapter(tmp_path, monkeypatch):
    from osint_agent.pitchdeck import chapter_research as study
    from osint_agent.pitchdeck import research_context as context

    monkeypatch.setattr(study, "TOPICS", {"market": {}})
    monkeypatch.setattr(study, "sources", lambda *args: {1: {"kind": "deck", "text": "source"}})
    work = AsyncMock(return_value={"ids": [1]})
    monkeypatch.setattr(study, "study", work)
    monkeypatch.setattr(study, "recover", AsyncMock())
    counts = []

    def stage(name):
        async def apply(client, studies, *args):
            counts.append(name)
            studies["chapters"]["market"][name] = {"accepted": True}

        return apply

    monkeypatch.setattr(context, "compare", stage("contrast"))
    monkeypatch.setattr(context, "context", stage("context"))
    monkeypatch.setattr(context, "conclusions", stage("conclusion"))

    async def finish(client, data, studies, rows):
        studies["cross"] = dict(conflicts=[], duplicates=[])

    async def attempt():
        current = dict(binding="input", search={}, chapters={})
        with cp.Journal(tmp_path, 2, "revision", "qwen4").activate():
            await study.develop(None, {}, [], current, lambda _: None)
        return current

    monkeypatch.setattr(study, "reconcile", AsyncMock(side_effect=TimeoutError()))
    with pytest.raises(TimeoutError):
        await attempt()
    monkeypatch.setattr(study, "reconcile", finish)
    final = await attempt()
    assert final["cross"]["conflicts"] == [] and final["chapters"]["market"]["context"]
    assert counts == ["contrast", "context", "conclusion"]
    assert work.await_count == 1


async def test_sparse_criteria_use_only_primary_documents_without_overriding_checked_claims(
    monkeypatch,
):
    from osint_agent.pitchdeck import chapter_research as study

    def row(kind):
        return dict(kind=kind, text="Задача клиента", sources=[{"part": 3}])

    pool = {3: row("deck"), 9: row("web")}
    monkeypatch.setattr(study, "sources", lambda *args: pool)
    monkeypatch.setattr(
        study,
        "validate",
        lambda item, allowed: item if item and set(item["refs"]) <= set(allowed) else None,
    )

    def item(ref, text):
        return {"text": text, "refs": [ref]}

    original = {"ids": [3, 9], "accepted": {"c0": True}, "draft": {"c0": item(3, "Сохранить")}}
    data = {"chapters": {"problem": original}, "search": {}, "binding": "test"}

    async def independent(client, key, ctx, deck, missing):
        assert set(deck) == {3} and "c0" not in missing
        return dict(
            ids=[3],
            accepted=dict(c0=True, c1=True, c2=True),
            draft={
                "c0": item(3, "Замена"),
                "c1": item(3, "По документу"),
                "c2": item(9, "Чужая ссылка"),
            },
        )

    monkeypatch.setattr(study, "study", independent)
    await study.recover_documents(None, {}, [], data, lambda msg: None)
    result = study.approved("problem", pool, original)
    assert result["c0"]["text"] == "Сохранить"
    assert result["c1"]["text"] == "По документу"
    assert "c2" not in result


async def test_primary_criteria_ask_only_for_a_fact_and_keep_critic(monkeypatch):
    from osint_agent.pitchdeck import chapter_research as study

    prompts = []

    async def answer(client, prompt, *args):
        prompts.append(prompt)
        return (
            {"c1": {"text": "Датчик проверяет давление.", "refs": [7]}}
            if len(prompts) == 1
            else {"c1": False}
        )

    monkeypatch.setattr(study.u, "query", answer)
    row = {
        "text": "Датчик проверяет давление.",
        "kind": "deck",
        "status": "declared",
        "sources": [{"part": 7}],
    }
    pool = {7: row}
    result = await study.study(None, "problem", {"underwriting": {"sections": {}}}, pool, ["c1"])
    assert "один конкретный факт" in prompts[0]
    assert len(prompts) == 2 and not study.approved("problem", pool, result)
