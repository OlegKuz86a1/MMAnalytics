"""Financial previews become complete project reports through the existing queue."""

import asyncio
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException, UploadFile
from reportlab.pdfgen.canvas import Canvas

from osint_agent import pitchdeck
from osint_agent.api import documents as api
from osint_agent.api import pitchdeck as deck
from osint_agent.api import workspace
from osint_agent.pitchdeck import documents as d
from osint_agent.pitchdeck import eis_index, workflow
from osint_agent.pitchdeck.models import DeckAnalysis, Slide
from osint_agent.pitchdeck.repository import PitchDeckRepository


def _pdf(text):
    stream = BytesIO()
    canvas = Canvas(stream, pagesize=(460, 110))
    canvas.drawString(10, 60, text)
    canvas.save()
    return stream.getvalue()


async def _drain():
    for _ in range(5):
        if not deck._tasks:
            return
        await asyncio.gather(*deck._tasks)
    pytest.fail("The project queue did not terminate")


@pytest.fixture
def project(tmp_path, monkeypatch):
    repo = PitchDeckRepository(tmp_path)
    name = "plan.pdf"
    data = _pdf("First document with a full synthetic financial projection")
    docs, raw = d.prepare([], [(name, data)])
    key = repo.create(name, ".pdf", data)
    folder = repo.folder(key)
    seeded = DeckAnalysis(
        filename=name,
        input_mode="text",
        slides=[Slide(number=1, text=raw[0].text)],
        slide_count=1,
        report_version=1,
    )
    repo.set_done(key, seeded)
    preview = dict(
        finance_only=True,
        version=1,
        revision=api.p.revision(docs, None),
        investment=dict(title="Финансовая сводка", finance={"summary": "Первая версия"}),
        sections=[],
    )
    api.p.save_report(folder, preview)
    monkeypatch.setattr(deck, "_repository", repo)
    monkeypatch.setattr(deck, "_tasks", set())
    monkeypatch.setattr(deck, "_verifying", set())
    monkeypatch.setattr(api, "busy", {})
    monkeypatch.setattr(eis_index, "coverage", lambda: {})
    monkeypatch.setattr(deck.v, "credentials", lambda: {"CHECKO_API_KEY": "test"})
    monkeypatch.setattr(deck, "auto_enabled", lambda: True)
    monkeypatch.setattr(deck, "build_client", lambda: SimpleNamespace(aclose=AsyncMock()))
    monkeypatch.setattr(api, "local", deck.build_client)

    async def read(path, client, *, filename, input_mode, progress, raw_slides):
        assert input_mode == "text" and path == repo.deck_path(key) and filename == name
        assert raw_slides[0].text == raw[0].text
        await progress(1, 1)
        return seeded.model_copy(update={"report_version": 2})

    async def check(result, credentials, client, review):
        assert result["report_version"] == 2
        return dict(company="Тест", digest=deck.v.digest(result), alerts=[])

    async def build(folder, rec, docs, client, progress):
        return dict(
            name=name,
            sections=[],
            version=d.load(folder / "summary.json", {})["version"] + 1,
            revision=api.p.revision(docs, rec.get("verification")),
        )

    monkeypatch.setattr(deck, "analyze_deck", AsyncMock(side_effect=read))
    monkeypatch.setattr(deck.auto, "automatic", AsyncMock(side_effect=check))
    monkeypatch.setattr(api.p, "build", AsyncMock(side_effect=build))
    monkeypatch.setattr(api.investment, "prepare", AsyncMock())
    monkeypatch.setattr(api.investment_sections, "prepare", AsyncMock())
    monkeypatch.setattr(api.investment, "compose", Mock(return_value=dict(title="Полный отчёт")))
    finance = AsyncMock(return_value=dict(summary="Новые данные"))
    monkeypatch.setattr(pitchdeck, "finance", SimpleNamespace(prepare=finance), raising=False)
    return SimpleNamespace(
        key=key, folder=folder, repo=repo, docs=docs, preview=preview, finance=finance
    )


async def test_report_upgrades_once_and_keeps_financial_preview_visible(project):
    key, folder = project.key, project.folder
    compact = workspace.compact(project.repo, project.repo.get(key), "")
    assert compact["finance_only"] and compact["investment_title"] == "Финансовая сводка"
    before = await api.session(key)
    assert before["report"]["investment"] == project.preview["investment"]
    api.investment.compose.assert_not_called()
    deck.analyze_deck.assert_not_called()
    project.finance.assert_not_called()

    entered, finish = asyncio.Event(), asyncio.Event()
    real_read = deck.analyze_deck.side_effect

    async def pause(*args, **kwargs):
        entered.set()
        await finish.wait()
        return await real_read(*args, **kwargs)

    deck.analyze_deck.side_effect = pause
    await api.report(key)
    await asyncio.wait_for(entered.wait(), 2)
    try:
        assert (await api.session(key))["report"] == before["report"]
        assert workflow.pending(folder)["version"] == 2
        with pytest.raises(HTTPException) as exc:
            await api.report(key)
        assert exc.value.status_code == 409
    finally:
        finish.set()
        await _drain()

    assert project.repo.get(key)["verification_state"] == "complete"
    assert api.p.build.await_args.args[1]["verification"]["company"] == "Тест"
    assert d.load(folder / "summary-v1.json", {}) == project.preview
    updated = d.load(folder / "summary.json", {})
    assert updated == d.load(folder / "summary-v2.json", {})
    assert updated["finance"] == project.finance.return_value
    assert "finance_only" not in updated
    after = await api.session(key)
    assert after["report"]["investment"]["finance"] == updated["finance"]
    assert not after["stale"] and not after["error"] and not workflow.pending(folder)
    compact = workspace.compact(project.repo, project.repo.get(key), "")
    assert not compact["finance_only"] and not compact["investment_title"]
    await api.report(key)
    await _drain()
    deck.analyze_deck.assert_awaited_once()
    deck.auto.automatic.assert_awaited_once()
    assert project.finance.await_count == 2
    assert (await api.session(key))["report"]["version"] == 3


async def test_attachment_also_triggers_full_read_and_passes_files_in_order(project, monkeypatch):
    monkeypatch.setattr(deck, "auto_enabled", lambda: False)
    key = project.key
    file = UploadFile(BytesIO(_pdf("Supplement with updated projection figures")), filename="b.pdf")
    response = await api.attach(key, [file])
    assert response["refresh"]
    await _drain()
    deck.analyze_deck.assert_awaited_once()
    deck.auto.automatic.assert_not_called()
    folder, docs, _, paths = project.finance.await_args.args
    assert paths == [folder / "deck.pdf", folder / (docs[1]["sha"] + ".pdf")]
    assert [doc["name"] for doc in docs] == ["plan.pdf", "b.pdf"]
    await api.detach(key, 2, docs[1]["sha"])
    await _drain()
    assert project.finance.await_args.args[3] == [folder / "deck.pdf"]
    deck.analyze_deck.assert_awaited_once()
    assert not (await api.session(key))["stale"]


async def test_interrupted_upgrade_resumes_and_failure_keeps_preview(project):
    key, folder = project.key, project.folder
    read = deck.analyze_deck.side_effect
    deck.analyze_deck.side_effect = RuntimeError("model not available")
    workflow.request_report(folder)
    deck.resume_reports()
    await _drain()
    assert (await api.session(key))["error"] and not workflow.pending(folder)
    assert project.repo.get(key)["result"]["report_version"] == 1
    assert d.load(folder / "summary.json", {}) == project.preview
    api.p.build.assert_not_called()
    deck.analyze_deck.side_effect = read
    await api.report(key)
    await _drain()
    assert (await api.session(key))["report"]["version"] == 2
    assert not (await api.session(key))["error"]


async def test_restart_after_deck_read_only_resumes_check_and_report(project):
    key, folder = project.key, project.folder
    workflow.request_report(folder)
    result = DeckAnalysis.model_validate(project.repo.get(key)["result"])
    result.report_version = 2
    project.repo.set_done(key, result, verify=True)
    deck.resume_checks()
    deck.resume_reports()
    await _drain()
    deck.analyze_deck.assert_not_called()
    deck.auto.automatic.assert_awaited_once()
    api.p.build.assert_awaited_once()
    assert not workflow.pending(folder)


@pytest.mark.parametrize(
    "response", [None, RuntimeError("financial read failed"), {"x": float("nan")}]
)
async def test_optional_finance_cannot_block_a_regular_project(project, response):
    key, folder = project.key, project.folder
    api.p.save_report(folder, {**project.preview, "finance_only": False})
    project.finance.side_effect = [response]
    await api.report(key)
    await _drain()
    deck.analyze_deck.assert_not_called()
    session = await api.session(key)
    assert not session["error"] and not workflow.pending(folder)
    assert session["report"]["version"] == 2 and "finance" not in session["report"]


async def test_missing_original_and_stale_or_comparison_report(project):
    key, folder = project.key, project.folder
    extra = {**project.docs[0], "sha": "a" * 64, "name": "missing.pdf"}
    await api._add_finance(key, folder, {}, [*project.docs, extra], None)
    assert project.finance.await_args.args[-1] == [folder / "deck.pdf", None]
    for fields in [dict(comparison={"title": "Сравнение"}), dict(revision="other")]:
        api.p.save_report(folder, {**project.preview, "finance_only": False, **fields})
        await api.session(key)
    api.investment.compose.assert_not_called()
