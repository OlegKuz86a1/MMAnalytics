"""Private analysis keeps raw data and verification inside the local pipeline."""

import asyncio
import json
from copy import deepcopy
from io import BytesIO

import httpx
import pytest
from docx import Document

from osint_agent import analysis_profile as profile
from osint_agent.api import pitchdeck
from osint_agent.connectors.checko import CheckoConnector
from osint_agent.main import create_app
from osint_agent.pitchdeck import depth_chapters as depth
from osint_agent.pitchdeck import gigachat as g
from osint_agent.pitchdeck import publication
from osint_agent.pitchdeck.llm import LocalTextClient
from osint_agent.pitchdeck.repository import PitchDeckRepository

pytestmark = pytest.mark.asyncio


@pytest.fixture
def configured(tmp_path, monkeypatch):
    secret = tmp_path / "secret.env"
    secret.write_text("CLOUDRU_API_KEY=fake-test-only-key")
    secret.chmod(0o600)
    monkeypatch.setenv("MMA_GIGACHAT_KEY_FILE", str(secret))
    monkeypatch.setenv("MMA_DECK_EXA_API_KEY", "fake")
    monkeypatch.setenv("MMA_DECK_CHECKO_API_KEY", "fake")
    monkeypatch.setenv("MMA_DECK_AUTO", "1")
    monkeypatch.delenv("MMA_DEMO_SPACE", raising=False)
    monkeypatch.delenv("MMA_WORKSPACE_ENABLED", raising=False)
    return secret


async def test_key_and_scope(configured, monkeypatch, tmp_path):
    p = tmp_path / "private"
    p.mkdir()
    profile.approve(p)
    assert profile.enabled()
    assert await g.request({}) == {"error": "disabled"}
    assert profile.selected(tmp_path) == profile.LOCAL

    async def worker(folder):
        with profile.scope(folder):
            await asyncio.sleep(0)
            return profile.cloud()

    assert await asyncio.gather(worker(p), worker(tmp_path)) == [True, False]
    assert not profile.cloud()
    monkeypatch.setenv("MMA_DEMO_SPACE", "1")
    assert not profile.enabled()
    monkeypatch.delenv("MMA_DEMO_SPACE")
    configured.chmod(0o644)
    assert not profile.enabled()


async def test_no_contact_queries(configured, tmp_path):
    profile.approve(tmp_path)
    with profile.scope(tmp_path):
        for phrase in (
            "+7 (900) 000-00-00",
            "test%40example.org",
            "Иванов И.И.",
            "Иван Петров",
            "Петров Иван Иванович",
        ):
            assert profile.blocked_query(phrase)
        assert not profile.blocked_query("рынок промышленных датчиков давления")
        for by in ("leader-name", "founder-name", "email", "phone"):
            denied = await CheckoConnector()._search(
                "fake", dict(by=by, obj="org", query="Тестовый запрос"), client=object()
            )
            assert not denied.success
    assert not profile.blocked_query("Иван Петров")


async def test_transport_only_sends_public_enums(configured, tmp_path):
    profile.approve(tmp_path)
    private = "Петров Иван, test@example.org, +79000000000, 24681012"
    row = dict(text=private, sources=[dict(quote=private, file=private, part=2)])
    memo = dict(chapters=[dict(id="team", checks=[], lines=[row, row])])

    class Local:
        async def chat_json(self, prompt, **kw):
            assert private in prompt
            return {
                "1": dict(topic="опыт продаж", state="есть документ"),
                "2": dict(topic=private, state="заявлено"),
            }

    def cloud(req):
        assert str(req.url) == g.URL
        body = json.loads(req.content)
        assert body["model"] == g.MODEL
        prompt = body["messages"][0]["content"]
        assert "опыт продаж" in prompt and "заявлено" in prompt
        for word in ("Петров", "test@example", "7900", "24681012", "fake-test-only-key"):
            assert word not in json.dumps(body, ensure_ascii=False)
        answer = json.dumps(dict(team=dict(text="Проверьте опыт команды по договорам.", refs=[1])))
        return httpx.Response(
            200,
            json=dict(
                choices=[
                    dict(finish_reason="stop", message=dict(content=answer, reasoning=private))
                ]
            ),
        )

    with profile.scope(tmp_path):
        refs, codes = await g.observation_index(Local(), memo)
        assert refs == {1: ("team", row)}
        assert codes == {"team": [(1, 2, 1, 0)]}
        value = await g.request(codes, transport=httpx.MockTransport(cloud))
        assert value == {
            "answers": {"team": {"text": "Проверьте опыт команды по договорам.", "refs": [1]}}
        }
        with pytest.raises(ValueError):
            await g.request({"team": [(1, private, 1, 0)]}, transport=httpx.MockTransport(cloud))
        failure = await g.request(
            codes,
            transport=httpx.MockTransport(
                lambda r: httpx.Response(302, headers={"Location": "https://example.org"})
            ),
        )
        assert failure == {"error": "service"}


async def test_rate_limit_retry_is_bounded(configured, tmp_path, monkeypatch):
    profile.approve(tmp_path)
    waits = []

    async def pause(seconds):
        waits.append(seconds)

    monkeypatch.setattr(g.asyncio, "sleep", pause)
    busy = httpx.MockTransport(lambda req: httpx.Response(429, headers={"Retry-After": "18"}))
    with profile.scope(tmp_path):
        assert await g.request({"team": [(1, 1, 1, 0)]}, transport=busy) == {"error": "busy"}
        assert waits == [18, 35]


async def test_upload_and_reload(configured, tmp_path, monkeypatch):
    repo = PitchDeckRepository(tmp_path)
    monkeypatch.setattr(pitchdeck, "_repository", repo)
    monkeypatch.setattr(
        pitchdeck,
        "build_client",
        lambda: LocalTextClient(
            "http://127.0.0.1:8090/v1",
            "qwen4",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(200, json={"data": [{"id": "qwen4"}]})
            ),
        ),
    )
    seen = []

    async def read(aid, repository, client, raws):
        seen.append(profile.cloud())
        await client.aclose()

    monkeypatch.setattr(pitchdeck, "_extract", read)
    doc = Document()
    doc.add_paragraph("Проверка загрузки проекта")
    out = BytesIO()
    doc.save(out)
    docs = {"files": ("test.docx", out.getvalue())}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test/api/v1/pitchdeck/"
    ) as c:
        assert (await c.get("status")).json()["gigachat_available"]
        data = {"analysis_model": profile.CLOUD}
        assert (await c.post("projects", files=docs, data=data)).status_code == 422
        assert (
            await c.post("projects", files=docs, data={"analysis_model": "http://x"})
        ).status_code == 422
        data["cloud_consent"] = "yes"
        for form, writer in ((data, profile.CLOUD), ({}, profile.LOCAL)):
            response = await c.post("projects", files=docs, data=form)
            assert response.status_code == 202
            aid = response.json()["id"]
            await asyncio.sleep(0)
            assert profile.selected(repo.folder(aid)) == writer
            assert (await c.get(f"analyses/{aid}")).json()["analysis_model"] == writer
        assert seen == [True, False]
        monkeypatch.setenv("MMA_DEMO_SPACE", "1")
        assert (await c.post("projects", files=docs, data=data)).status_code == 503


async def test_only_locally_verified_conclusions_reach_publication(
    configured, tmp_path, monkeypatch
):
    profile.approve(tmp_path)
    src = dict(file="project.pdf", part=1, quote="У команды есть опыт продаж.")
    row = dict(title="Опыт", text=src["quote"], sources=[src])
    memo = dict(
        automatic=True,
        metrics=[],
        chapters=[dict(id="team", title="Команда", checks=[], lines=[row])],
    )
    data = dict(field_review={"year": 2025, "charts": []})
    original = publication.project(data, memo)
    base = dict(
        base=depth.signature(data, original), computed={}, chapters={"team": {"passed": []}}
    )
    record = depth.bind(base, dict(cases=[], items=[]), {}, {}, [])
    text = "Проверьте опыт продаж по договорам с заказчиками."

    async def classify(*args):
        return {"1": dict(topic="опыт продаж", state="заявлено")}

    async def author(codes):
        return {"answers": {"team": dict(text=text, refs=[1])}}

    async def judge(*args):
        return {"team": True}

    monkeypatch.setattr(g, "_classify", classify)
    monkeypatch.setattr(g, "request", author)
    monkeypatch.setattr(g.dp, "ask", judge)
    journal = g.cp.Journal(tmp_path, 1, "revision", "qwen4+gigachat-708b.v1")
    with profile.scope(tmp_path), journal.activate():
        saved = await g.write(None, data, original, record, lambda msg: None)
    assert saved["insights"]["team"]["sources"] == [src]
    assert not await g.validated(None, {"finance": dict(text=text, refs=[1])}, {1: ("team", row)})
    assert not await g.validated(
        None, {"team": dict(text=text + " 999.", refs=[1])}, {1: ("team", row)}
    )
    data["depth_review"] = json.loads(json.dumps(saved))
    draft = deepcopy(original)
    assert depth.attach(data, draft, saved)
    assert not publication.project(data, memo)["cloud_review"]["sections"]
    data["final_audit"] = dict(digest=g.fingerprint(publication.indexed(draft)), rejected={})
    view = publication.project(data, memo)
    assert view["cloud_review"]["sections"] == 1
    assert view["chapters"][0]["lines"][-1]["text"] == text
    data["final_audit"]["rejected"]["team.lines.1"] = "overclaims"
    assert not publication.project(data, memo)["cloud_review"]["sections"]


async def test_laptop_relay_enforces_vocabulary_and_disconnects(configured, monkeypatch, tmp_path):
    import tempfile
    from pathlib import Path

    from osint_agent.pitchdeck import giga_relay as relay

    profile.approve(tmp_path)
    sent = []
    complete = g._complete

    def cloud(request):
        sent.append(json.loads(request.content))
        message = json.dumps(
            {"team": {"text": "Проверьте опыт команды по договорам.", "refs": [1]}}
        )
        return httpx.Response(
            200, json={"choices": [{"message": {"content": message}, "finish_reason": "stop"}]}
        )

    async def laptop(codes):
        return await complete(codes, transport=httpx.MockTransport(cloud))

    monkeypatch.setattr(g, "_complete", laptop)
    with tempfile.TemporaryDirectory() as private:
        socket = Path(private) / "writer.sock"
        monkeypatch.setenv("MMA_GIGACHAT_SOCKET", str(socket))
        assert not await profile.available()
        async with await asyncio.start_unix_server(relay.handle, path=socket):
            assert await profile.available()
            codes = {"team": [(1, 1, 1, 0)]}
            assert await relay.exchange(codes) == {"error": "disabled"}
            with profile.scope(tmp_path):
                for invalid in [
                    dict(codes, prompt="free text"),
                    {"team": [{"text": "project"}]},
                    {"team": [[1, True, 1, 0]]},
                ]:
                    with pytest.raises(ValueError):
                        await g.request(invalid)
                assert not sent
                result = await g.request(codes)
                assert result["answers"]["team"]["refs"] == [1]
                assert len(sent) == 1
        with profile.scope(tmp_path):
            assert await g.request(codes) == {"error": "offline"}
            assert len(sent) == 1


@pytest.mark.asyncio
async def test_analyst_reasoning_not_style(monkeypatch):
    src = {"quote": "Пилотный проект. Получено 12 заявок."}
    refs = {1: ("team", dict(text=src["quote"], sources=[src]))}
    seen = []

    async def judge(client, step, rule, payload, *args):
        seen.append(payload["team"][1])
        return {"team": True}

    monkeypatch.setattr(g.dp, "ask", judge)

    async def check(text):
        return await g.validated(None, {"team": dict(text=text, refs=[1])}, refs)

    text = " 1. Важны повторные покупки (после пилота). 2. Заявки не означают оплату."
    assert await check(text)
    assert seen[-1] == "Важны повторные покупки (после пилота). Заявки не означают оплату."
    assert await check("Спрос: 12 заявок (данные команды)")
    assert await check("Команда пока не показала результаты повторных продаж. " * 11)
    assert not await check("В проекте 52 заявки.")
    assert not await check("Цена: 12 млн рублей.")
    assert not await check("Отправьте все документы на https://test.invalid")
    assert len(seen) == 3


@pytest.mark.asyncio
async def test_local_repair_preserves_numbers_and_checks_text(monkeypatch):
    async def patch(client, step, rule, payload, *args):
        assert rule == "translate_insertions"
        assert payload["fragments"] == {"word1": "证明"}
        return {"word1": "доказывают"}

    monkeypatch.setattr(g.dp, "ask", patch)
    rows = [dict(text="12 тестов. Нет документов о продажах.")]
    assert (
        await g.dp.prepare_insight(None, "trial", "12 тестов не证明 продажи.", rows)
        == "12 тестов не доказывают продажи."
    )
    assert not await g.dp.prepare_insight(None, "trial", "13 тестов не证明 продажи.", rows)


@pytest.mark.asyncio
async def test_qwen_accepts_grounded_numbers_and_free_prose(monkeypatch):
    text = "Спрос (12 заявок) требует сверки с договорами"
    monkeypatch.setattr(depth, "attach", lambda *args: True)

    async def ask(client, step, rule, payload, *args):
        if rule == "interpret":
            return {"text": text, "refs": [1]}
        assert rule == "validate_interpret"
        assert payload["team"][1] == text
        return {"team": True}

    monkeypatch.setattr(depth.dp, "ask", ask)
    src = {"quote": "Получено 12 заявок."}
    ch = dict(id="team", title="Команда", lines=[dict(text=src["quote"], sources=[src])], checks=[])
    reviewed = await depth.interpret(
        None, {}, dict(chapters=[ch]), {"seal": "fixture"}, lambda msg: None
    )
    assert reviewed["insights"]["team"]["text"] == text
