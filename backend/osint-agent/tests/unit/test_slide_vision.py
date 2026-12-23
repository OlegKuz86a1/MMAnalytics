"""Only synthetic slides, no external traffic."""

import io
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from PIL import Image

from osint_agent.pitchdeck import documents, orchestrator, proof_tools
from osint_agent.pitchdeck import slide_vision as v
from osint_agent.pitchdeck import visual_evidence as ve


def png():
    buf = io.BytesIO()
    Image.new("RGB", (42, 20), "white").save(buf, format="PNG")
    return buf.getvalue()


def doc():
    return dict(
        name="source.pdf",
        sha="doc1",
        pages=[dict(number=1, ocr=False, text="Алексей Петров. Испытания. 2025 45% 36%")],
    )


def obs(kind="chart", label="Испытания 2025", value="45%", **kwargs):
    return dict(label=label, value=value, kind=kind, topic="team", **kwargs)


def scanned(*rows):
    return dict(
        total=1,
        sha="doc1",
        rule=v.RULE,
        pages={1: dict(proposed=len(rows), rows=list(rows), route="chart")},
    )


@pytest.mark.asyncio
async def test_loopback_and_extraction_require_positive_second_pass():
    replies = iter(
        [
            {"kind": "chart", "topic": "market"},
            {"items": [{"label": "A", "value": "20%"}, {"label": "B", "value": "95%"}]},
            {"r1": True, "r2": "true"},
        ]
    )

    def respond(request):
        assert str(request.url) == "http://127.0.0.1:18096/v1/chat/completions"
        data = json.loads(request.content)
        assert data["model"] == v.MODEL
        assert data["messages"][0]["content"][0]["image_url"]["url"].startswith(
            "data:image/jpeg;base64,"
        )
        return httpx.Response(
            200,
            json=dict(
                model=v.MODEL,
                choices=[
                    dict(finish_reason="stop", message=dict(content=json.dumps(next(replies))))
                ],
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        page = await v.inspect(http, png())
    assert page["proposed"] == 2
    assert [r["value"] for r in page["rows"]] == ["20%"]


@pytest.mark.asyncio
@pytest.mark.parametrize("model,finish", [(v.MODEL, "length"), ("unexpected", "stop")])
async def test_truncation_and_wrong_model_rejected(model, finish):
    def respond(_):
        return httpx.Response(
            200,
            json=dict(
                model=model, choices=[dict(finish_reason=finish, message=dict(content="{}"))]
            ),
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        with pytest.raises(ValueError):
            await v.request(http, "image", "read", v.ROUTE, 20)


@pytest.mark.asyncio
async def test_resume_only_for_identical_sources_and_success(tmp_path, monkeypatch):
    (tmp_path / "slide-1.png").write_bytes(png())
    page = dict(rows=[], proposed=0, route="text")
    read = AsyncMock(side_effect=[httpx.ConnectError("unavailable"), page, page])
    monkeypatch.setattr(v, "inspect", read)
    monkeypatch.delenv("MMA_SLIDE_VISION", raising=False)
    assert await v.scan(tmp_path, doc(), print) is None
    monkeypatch.setenv("MMA_SLIDE_VISION", "1")
    assert not (await v.scan(tmp_path, doc(), print))["pages"]
    for _ in range(2):
        assert (await v.scan(tmp_path, doc(), print))["pages"] == {1: page}
    assert read.await_count == 2
    await v.scan(tmp_path, dict(doc(), sha="new"), print)
    assert read.await_count == 3


def test_team_requires_name_and_own_column():
    mark = obs("logo", "Алексей Петров", "Марка")
    assert not ve.observations(doc(), scanned(mark))
    assert not ve.observations(doc(), scanned(dict(mark, column=True, label="Другой Участник")))
    assert ve.observations(doc(), scanned(dict(mark, column=True)))
    assert v.matching_marks("Марка, Другая", ["Марка"]) == "Марка"


def test_ambiguous_values_and_unsupported_digits_rejected():
    assert ve.observations(doc(), scanned(obs()))
    assert not ve.observations(doc(), scanned(obs(value="47%")))
    assert not ve.observations(doc(), scanned(obs(value="-45%")))
    assert not ve.observations(doc(), scanned(obs(value="45%"), obs(value="36%")))
    assert not ve.observations(doc(), scanned(obs(label="<script>")))
    with pytest.raises(ValueError):
        ve.observations(dict(doc(), sha="different"), scanned(obs()))


def test_version_and_source_separation(tmp_path):
    r = dict(revision="initial", date="today", version=3)
    docs = [doc()]
    ve.store(tmp_path, r, docs, {"rows": []})
    assert ve.load(tmp_path, r, docs) == {"rows": []}
    assert not ve.load(tmp_path, dict(r, version=4), docs)
    assert not ve.load(tmp_path, r, [dict(doc(), sha="other")])
    file = ve.location(tmp_path, r, docs)
    record = documents.load(file, None)
    record["reading"]["rows"].append({})
    documents.store(file, record)
    assert not ve.load(tmp_path, r, docs)


def test_one_staff_total_is_not_attributed_to_neighbouring_institution():
    rows = [
        dict(obs("logo", "Алексей Петров", "Северный университет"), page=1),
        dict(obs("caption", "Команда", "+17 специалистов"), page=1),
    ]
    text = "В команде 17 специалистов Северного университета."
    line = dict(text=text, sources=[dict(part=1)])
    other = dict(line, sources=[dict(part=2)])
    assert ve.team_conflicts([line, other], rows, set()) == [ve.fingerprint(text)]
    assert not ve.team_conflicts([other], rows, {1})
    assert not ve.team_conflicts([line], rows[:1], {1})


@pytest.mark.asyncio
async def test_new_report_supplies_declared_evidence_to_agents(tmp_path, monkeypatch):
    monkeypatch.setenv("MMA_SLIDE_VISION", "1")
    monkeypatch.setattr(v, "scan", AsyncMock(return_value=scanned(obs())))
    monkeypatch.setattr(v, "extra_cells", AsyncMock())
    q = SimpleNamespace(
        model="qwen4", chat_json=AsyncMock(return_value={"keep": [True, 1, 77], "conflicts": []})
    )
    report = dict(version=1, revision="x", date="now")
    await orchestrator.visual_stage(tmp_path, report, [doc()], {}, q, print)
    reading = ve.load(tmp_path, report, [doc()])
    assert len(reading["rows"]) == 1
    assert reading["reviewer"] == "qwen4"
    duplicate = dict(version=1, revision="x", date="now")
    await orchestrator.visual_stage(tmp_path, duplicate, [doc()], {}, q, print)
    assert duplicate == report
    assert q.chat_json.await_count == 1
    items = proof_tools.collect([doc()], None, report)
    assert len(items) == 2 and items[-1]["status"] == "declared"
    assert items[-1]["kind"] == "deck" and items[-1]["sources"][0]["part"] == 1
    assert len(proof_tools.collect([doc()], None, dict(report, version=2))) == 1
    ve.add_to_report(report, reading)
    assert report["visual"]["rows"] == reading["rows"]


def test_photographs_require_two_matches_and_printed_caption():
    page = {"rows": [obs("image", "Насос модели П-3", "Серый цилиндр с датчиком")]}
    printed = "Продукты\nНасос модели П-3"
    match = dict(label="Насос модели П-3", value="Корпус и белая труба")
    assert not v.pair_captions(page, printed, [])
    assert not v.pair_captions(page, printed, [dict(match, label="Насос модели П-8")])
    assert not v.pair_captions(page, "Другая фотография", [match])
    paired = v.pair_captions(page, printed, [match])
    assert len(paired) == 1 and paired[0]["photo"]
    assert paired[0]["label"] == "Продукты" and paired[0]["value"] == match["label"]
    assert "датчик" not in str(paired) and "труба" not in str(paired)
    assert not ve.observations(doc(), scanned(obs("image", "Испытания", "Прибор")))


@pytest.mark.asyncio
async def test_offline_service_cannot_break_the_report(tmp_path, monkeypatch):
    monkeypatch.setenv("MMA_SLIDE_VISION", "1")
    monkeypatch.setattr(v, "scan", AsyncMock(side_effect=httpx.ConnectError("unavailable")))
    report = dict(version=1, revision="x", date="now")
    q = SimpleNamespace(model="qwen4")
    await orchestrator.visual_stage(tmp_path, report, [doc()], {}, q, print)
    assert "slide_reading" not in report
