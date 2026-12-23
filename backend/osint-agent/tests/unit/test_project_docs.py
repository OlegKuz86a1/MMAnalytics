import time
from io import BytesIO

import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import Workbook

from osint_agent.api import pitchdeck
from osint_agent.main import app
from osint_agent.pitchdeck import documents as d
from osint_agent.pitchdeck import project as p
from osint_agent.pitchdeck.models import DeckAnalysis, Slide
from osint_agent.pitchdeck.project_form import FORM, GROUPS, QUESTIONS
from osint_agent.pitchdeck.repository import PitchDeckRepository

BASE = "/api/v1/pitchdeck/projects"


def save(x):
    out = BytesIO()
    x.save(out)
    return out.getvalue()


def word(name):
    x = Document()
    x.add_paragraph(name)
    t = x.add_table(1, 2)
    t.cell(0, 0).text = "Этап"
    t.cell(0, 1).text = "Прототип"
    return save(x)


def book():
    wb = Workbook()
    wb.active.title = "План"
    wb.active.append(["Продажи", "2027"])
    wb.active.append(["Прогноз выручки", 275])
    wb.active.append(["Формула", "=B2*4"])
    return save(wb)


def test_source_scope():
    assert not p.verified_text("выручка 25 млн", "выручка 125 млн")
    assert not p.verified_text("рост 25%", "рост 25")
    assert not p.verified_text("выручка 25 млрд", "выручка 25 млн")
    assert not p.verified_text("выручка 25 млн https://fake", "выручка 25 млн")
    assert p.verified_text("рост 25%", "рост 25 %")
    assert not p.link("javascript:alert(1)")
    assert len(QUESTIONS) == sum(map(len, FORM.values()))
    v = {
        "company": "Тест",
        "ogrn": "1",
        "profile": {"inn": "1"},
        "registry": "https://checko.ru/company/1",
        "market": [{"url": "https://site.test/a", "quote": "Уточнить"}],
        "competitor": [{"label": "A", "url": "data:x"}],
    }
    assert [(k, x["public"]) for k, x in p.public_rows(v)] == [
        ("legal", True),
        ("marketSources", True),
    ]


def test_limits():
    files = [(f"test{i}.docx", word(str(i))) for i in range(6)]
    docs, raw = d.prepare([], files)
    assert len(docs) == 6 and "Прототип" in raw[0].text
    with pytest.raises(d.DeckReadError):
        d.prepare([], files + [("more.docx", word("another"))])
    with pytest.raises(d.DeckReadError):
        d.prepare([], files[:1] * 2)
    with pytest.raises(d.DeckReadError):
        d.prepare([], [("bad.docx", book())])
    with pytest.raises(d.DeckReadError):
        d.check_limits([dict(size=1, pages=[dict(text="1")] * 101)])


class Client:
    count = 0

    async def health(self):
        return {"model_installed": True}

    async def aclose(self):
        pass

    async def chat_json(self, prompt, **kw):
        if "missing" in kw["schema"]["properties"]:
            return {"missing": []}
        if "title" in kw["schema"]["properties"]:
            return {"title": "", "source": 0}
        if "accepted" in kw["schema"]["properties"]:
            return {"accepted": [1]}
        if "1" in kw["schema"]["properties"]:
            return dict.fromkeys(kw["schema"]["properties"], "supported")
        Client.count += 1
        keys = kw["schema"]["properties"]["items"]["items"]["properties"]["field"]["enum"]
        val = "Прогноз выручки 275" if "B=275" in prompt else "Прототип"
        return {
            "items": [
                {
                    "source": 1,
                    "text": val,
                    "field": "reply" if "reply" in keys else "plan" if "275" in val else "stage",
                },
                {"source": 1, "text": "Продажи 10000", "field": "actual"},
            ]
        }


async def fake(path, client, **kw):
    return DeckAnalysis(
        filename=kw["filename"],
        slide_count=1,
        slides=[Slide(number=1, text=kw["raw_slides"][0].text)],
        model="test",
    )


def wait(client, url, version):
    for _ in range(100):
        r = client.get(url)
        if r.status_code == 200:
            data = r.json()
            # A version is visible during publication, before the editing lock is released.
            if not version or (
                (data["report"] or {}).get("version") == version and not data["state"]
            ):
                return data
        time.sleep(0.03)
    raise AssertionError(r.text[:200])


def test_flow(tmp_path, monkeypatch):
    monkeypatch.setattr(pitchdeck, "_repository", PitchDeckRepository(tmp_path))
    monkeypatch.setattr(pitchdeck, "build_client", Client)
    monkeypatch.setattr(pitchdeck, "analyze_deck", fake)
    with TestClient(app) as c:
        assert c.post(BASE, files={"files": ("a.docx", b"bad")}).status_code == 422
        file = word("Первый")
        url = BASE + "/" + c.post(BASE, files={"files": ("a.docx", file)}).json()["id"]
        assert wait(c, url, 0)["messages"] == []
        assert (
            c.post(url + "/ask", json={"question": "Что создано?"}).json()["answers"][0]["text"]
            == "Прототип"
        )
        assert c.get(url + "/files/1").content == file
        assert c.post(url + "/report").status_code == 202
        r = wait(c, url, 1)["report"]
        assert r["methodology"] == p.methodology().version
        assert p.methodology().prompts["focus"] not in str(r)
        assert r["sections"][0]["fields"][1]["answers"][0]["text"] == "Прототип"
        assert (
            c.put(url + "/report/stage", json={"version": 1, "text": "Комментарий"}).status_code
            == 200
        )
        assert (
            c.put(url + "/report/stage", json={"version": 1, "text": "устарело"}).status_code == 409
        )
        n = Client.count
        assert c.post(url + "/files", files={"files": ("plan.xlsx", book())}).json()["refresh"]
        s = wait(c, url, 3)
        assert s["report"]["methodology"] == r["methodology"]
        assert Client.count == n + len(GROUPS) + 2
        assert len(s["messages"]) == 1
        assert len(s["files"]) == 2
        fields = {f["id"]: f for sec in s["report"]["sections"] for f in sec["fields"]}
        assert fields["stage"]["note"] == "Комментарий" and not fields["stage"]["changed"]
        assert fields["plan"]["changed"] and not fields["actual"]["answers"]
        assert "План" in fields["plan"]["answers"][0]["place"]
        assert "=B2" not in str(s)
        assert c.get(url + "/docx?version=1").status_code == 409
        doc = Document(BytesIO(c.get(url + "/docx?version=3").content))
        assert len(doc.tables) < len(FORM)
        assert any("Комментарий" in p.text for p in doc.paragraphs)
        files = [("files", ("a.docx", word("Второй"))), ("files", ("b.xlsx", book()))]
        other = BASE + "/" + c.post(BASE, files=files).json()["id"]
        fresh = wait(c, other, 0)
        assert len(fresh["files"]) == 2 and not fresh["messages"] and not fresh["report"]
        assert c.get(url + "/files/3").status_code == 404


@pytest.mark.parametrize(
    "key,claim,quote",
    [
        ("patents", "У компании есть патент", "Партнёры. В 2025 году партнёр получил патент."),
        ("buyers", "Клиенты — А и Б", "Рынок и целевые сегменты. Объём продаж компаний А и Б."),
        ("actual", "Получено 25 млн", "План выручки на 2027 год 25 млн рублей"),
    ],
)
async def test_final_audit_rejects_bad_attribution(key, claim, quote):
    from unittest.mock import AsyncMock

    from osint_agent.pitchdeck.project_form import methodology
    from osint_agent.pitchdeck.reader import audit

    c = AsyncMock()
    c.chat_json.return_value = {"1": "unsupported", "2": "supported"}
    evidence = [(key, dict(text=claim, quote=quote))]
    assert not await audit(c, evidence, QUESTIONS, methodology(), "Заявитель")
    prompt = c.chat_json.await_args.args[0]
    assert claim in prompt and quote in prompt and QUESTIONS[key] in prompt


async def test_excel_and_decision():
    from unittest.mock import AsyncMock

    model = Workbook()
    sheet = model.active
    sheet.append(["Показатель", "2025 факт", "2026 прогноз", "2027 прогноз"])
    sheet.append(["Выручка, тыс. руб.", 0, 123, 375])
    docs, _ = d.prepare(
        [],
        [
            ("model.xlsx", save(model)),
            ("act.docx", word("Акт испытаний № 25. В июле завершены испытания в цехе.")),
        ],
    )
    batch = [item for doc in docs for item in p.passages(doc)]
    assert "B=0" in batch[0]["quote"] and "D=375" in batch[0]["quote"]
    items = [
        dict(field="actual", source=1, text="2025 факт — 0"),
        dict(field="plan", source=1, text="2027 прогноз — 375"),
        dict(field="acts", source=2, text="Акт испытаний № 25"),
        dict(field="tests", source=2, text="В июле испытали в цехе."),
        dict(field="plan", source=2, text="2027 прогноз — 375"),
    ]
    c = AsyncMock()
    c.chat_json.side_effect = [dict(items=items), dict(accepted=[1, 2, 3, 4, 5])]
    rows = await p.accepted(c, "Проверка", batch, QUESTIONS)
    assert [k for k, _ in rows] == ["actual", "plan", "acts", "tests"]
    assert rows[-1][1]["file"] == "act.docx"


def test_methodology_is_server_only(tmp_path, monkeypatch):
    from osint_agent.pitchdeck.project_form import methodology, profile_path

    monkeypatch.setenv("PITCHDECK_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("MMA_DOCUMENT_PROMPTS", raising=False)
    monkeypatch.setenv("MMA_DOCUMENT_EDITOR", "1")  # Old deployments must stay read-only.
    default = methodology()
    d.store(profile_path(), dict(overview="Ищи детали и сроки поставки оборудования."))
    fund = methodology()
    assert fund.version != default.version
    url = BASE + "/methodology"
    with TestClient(app) as c:
        assert c.get(url).status_code == 404
        change = dict(version=fund.version, prompts=dict(overview="Измени критерии оценки."))
        assert c.put(url, json=change).status_code in (404, 405)
        assert methodology() == fund


def test_legacy_report_hides_instructions_but_keeps_analyst_notes():
    from osint_agent.api.documents import analyst_report

    section = dict(note="Инструкция модели", fields=[dict(id="focus", note="Уточнение аналитика")])
    result = analyst_report(dict(sections=[section]))
    assert result["sections"][0]["note"] == ""
    assert result["sections"][0]["fields"][0]["note"] == "Уточнение аналитика"
    assert section["note"] == "Инструкция модели"


async def test_selective_cache_and_missed_questions(tmp_path):
    from osint_agent.pitchdeck.project_form import methodology
    from osint_agent.pitchdeck.reader import LocalLLMError

    docs, _ = d.prepare([], [("a.docx", word("Первый"))])
    c = Client()

    def read(custom):
        return p.read_document(tmp_path, docs[0], c, methodology(custom), "Test", lambda _: None)

    await read({})
    n = c.count
    await read({})
    assert c.count == n
    await read({"commercial": "Проверяй бизнес и каждую цену."})
    assert c.count == n + 1
    from unittest.mock import AsyncMock

    broken = AsyncMock()
    broken.chat_json.side_effect = LocalLLMError("llm_bad_json", "test")
    with pytest.raises(LocalLLMError):
        await p.accepted(broken, "?", list(p.passages(docs[0])), QUESTIONS)
    assert broken.chat_json.await_count == 2


async def test_title_literal_only_and_exact_locator():
    from unittest.mock import AsyncMock

    from osint_agent.pitchdeck.project_form import methodology
    from osint_agent.pitchdeck.reader import read_title

    c = AsyncMock()
    source = [
        dict(quote="Название на скане не читается", part=1),
        dict(quote="Проект Vector42", part=2),
    ]
    for response in [
        dict(title="Vector", source=2),
        dict(title="Vector42", source=True),
        dict(title="Постороннее название", source=1),
    ]:
        c.chat_json.return_value = response
        assert not await read_title(c, methodology(), source)
    c.chat_json.return_value = dict(title="VECTOR42", source=1)
    ((_, row),) = await read_title(c, methodology(), source)
    assert row["text"] == "Vector42" and row["part"] == 2


async def test_no_partial_review_no_wrong_label(tmp_path):
    from unittest.mock import AsyncMock

    from osint_agent.pitchdeck.project_form import methodology
    from osint_agent.pitchdeck.reader import LocalLLMError, audit

    c = AsyncMock()
    rows = [("buyers", dict(quote="a", text="A")), ("deal", dict(quote="b", text="B"))]
    for response in [{"1": "supported"}, {"1": True, "2": "supported"}]:
        c.chat_json.return_value = response
        with pytest.raises(LocalLLMError):
            await audit(c, rows, QUESTIONS, methodology(), "")
    c.chat_json.return_value = {"1": "supported", "2": "wrong_topic"}
    assert await audit(c, rows, QUESTIONS, methodology(), "") == rows[:1]


async def test_report_does_not_adopt_unverified_facts_or_chats():
    result = dict(
        facts=[
            dict(verdict="wrong", slide=1, value_raw="1000"),
            dict(verdict="correct", slide=2, value_raw="1", needs_review=True),
        ]
    )
    appendix = p.appendix(dict(result=result, filename="abc"), [])
    assert len(appendix) == 1 and "проверить" in appendix[0]["text"]


def test_new_profile_requires_a_report_refresh(monkeypatch, tmp_path):
    from osint_agent.pitchdeck.project_form import methodology, profile_path

    monkeypatch.setenv("PITCHDECK_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("MMA_DOCUMENT_PROMPTS", raising=False)
    first = p.revision([dict(sha="abc")], None)
    d.store(profile_path(), dict(read="Ответь без предположений, найди цитаты."))
    assert first != p.revision([dict(sha="abc")], None)
    for invalid in [
        dict(read=""),
        dict(unknown="Неизвестный промпт"),
        dict(extract="{text} {note.attr}"),
    ]:
        with pytest.raises(ValueError):
            methodology(invalid)


def test_amounts_from_flattened_chart_are_not_safe():
    from osint_agent.pitchdeck.reader import uncertain_order

    assert uncertain_order("Подписано на 41 млн руб.", "41 млн руб. 65 млн руб. Расходы Доходы")
    assert uncertain_order("Проект A — $4,2 млрд", "$8 млрд $4.2 млрд A Б")
    assert not uncertain_order("$4 млрд", "Рынок А $4 млрд. Рынок Б $6 млрд.")


async def test_literal_must_be_contiguous():
    from unittest.mock import AsyncMock

    from osint_agent.pitchdeck.project_form import methodology
    from osint_agent.pitchdeck.reader import literal

    c = AsyncMock()
    c.chat_json.side_effect = [
        dict(
            items=[
                dict(field="demand", source=1, text="Подписали заказ на оборудование"),
                dict(field="demand", source=1, text="Подписали заказ на весь объём оборудования"),
            ]
        ),
        {"1": "supported"},
    ]
    original = "Вчера подписали заявку. Подписали заказ на оборудование."
    result = await literal(c, [dict(quote=original)], methodology(), "")
    assert len(result) == 1 and result[0][1]["text"] in original


def test_temporary_preview_and_detach(tmp_path, monkeypatch):
    from osint_agent.api import documents as api

    repo = PitchDeckRepository(tmp_path)
    monkeypatch.setattr(pitchdeck, "_repository", repo)
    monkeypatch.setattr(pitchdeck, "build_client", Client)
    monkeypatch.setattr(pitchdeck, "analyze_deck", fake)
    monkeypatch.setattr(api, "busy", {})
    doc = word("Стартап")
    sheet = book()
    with TestClient(app) as c:
        preview = c.post(BASE + "/preview", files={"files": ("A.docx", doc)})
        assert "Стартап" in preview.json()["pages"][0]["text"] and not repo.list()
        assert c.post(BASE + "/preview", files={"files": ("A.docx", b"?")}).status_code == 422
        files = [
            ("files", ("A.docx", doc)),
            ("files", ("B.xlsx", sheet)),
            ("files", ("C.docx", word("Третий"))),
        ]
        aid = c.post(BASE, files=files).json()["id"]
        url = BASE + "/" + aid
        main, second, third = wait(c, url, 0)["files"]
        file = url + "/files/2"
        params = dict(sha=second["sha"])
        assert "275" in c.get(file + "/preview", params=params).text
        assert c.get(file, params=params).content == sheet
        assert c.delete(url + "/files/1", params=dict(sha=main["sha"])).status_code == 409
        assert c.delete(file).status_code == 422
        api.busy[aid] = "Занято"
        assert c.delete(file, params=params).status_code == 409
        api.busy.clear()
        assert c.post(url + "/report").status_code == 202
        assert "275" in str(wait(c, url, 1)["report"]["sections"])
        changed = c.delete(file, params=params).json()
        assert changed["refresh"] and changed["files"] == [main, third]
        assert not (repo.folder(aid) / (second["sha"] + ".xlsx")).exists()
        assert c.delete(file, params=params).status_code == 409
        assert c.get(file, params=params).status_code == 409
        assert c.get(file + "/preview", params=params).status_code == 409
        assert c.get(file, params=dict(sha=third["sha"])).status_code == 200
        fresh = wait(c, url, 2)
        assert not fresh["stale"] and fresh["files"] == [main, third]
        assert "Прогноз выручки 275" not in str(fresh["report"]["sections"])
        assert (repo.folder(aid) / "summary-v1.json").is_file()


@pytest.mark.parametrize("lookup", [True, False])
def test_new_workspace_runs_all_steps_once(tmp_path, monkeypatch, lookup):
    from osint_agent.main import create_app
    from osint_agent.pitchdeck import workflow

    repo = PitchDeckRepository(tmp_path)
    monkeypatch.setattr(pitchdeck, "_repository", repo)
    monkeypatch.setattr(pitchdeck, "build_client", Client)
    monkeypatch.setattr(pitchdeck, "auto_enabled", lambda: lookup)
    monkeypatch.setenv("MMA_DECK_CHECKO_API_KEY", "never-public")
    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path / "archive"))
    monkeypatch.delenv("MMA_PUBLIC_FUND", raising=False)
    calls = []

    async def read(*args, **kw):
        result = await fake(*args, **kw)
        result.report_version = 2
        return result

    async def ambiguous(*args):
        calls.append(1)
        raise pitchdeck.auto.UnresolvedError("Выберите юрлицо.")

    monkeypatch.setattr(pitchdeck, "analyze_deck", read)
    monkeypatch.setattr(pitchdeck.auto, "automatic", ambiguous)
    with TestClient(create_app()) as c:
        assert c.get(BASE).json() == []
        cfg = c.get(BASE + "/settings").json()
        assert "never-public" not in str(cfg) and cfg["questions"] == len(QUESTIONS)
        response = c.post(BASE, files=[("files", ("a.docx", word("Проект"))),
                                       ("files", ("f.xlsx", book()))])
        assert response.status_code == 202
        key = response.json()["id"]
        url = BASE + "/" + key
        snapshot = wait(c, url, 1)
        assert not snapshot["stale"] and len(snapshot["files"]) == 2
        assert len(snapshot["report"]["sections"]) == len(FORM)
        assert not (repo.folder(key) / "report-pending.json").exists()
        before = Client.count
        for _ in range(3):
            brief = c.get(BASE).json()[0]
            assert brief == c.get(url + "/progress").json()
            assert brief["workflow"]["stage"] == "review"
            assert brief["brief_version"] == 1 and not brief["inn"]
            assert "result" not in brief and "sections" not in brief
        assert calls == ([1] if lookup else []) and Client.count == before
        assert c.get(url + "/docx?version=1").status_code == 200
        version = "a" * 32
        link = url + "/research/" + version
        assert c.put(link).status_code == 404
        folder = tmp_path / "archive"
        (folder / "test").mkdir(parents=True)
        d.store(folder / "topics.json", {"test": {"ru": "Датчики", "en": "Sensors"}})
        d.store(folder / "test" / (version + ".json"), {"id": version})
        assert c.put(link).json() == c.put(link).json() == [
            {"title": "Датчики", "version": version}
        ]
        assert c.get(url).json()["report"] == snapshot["report"]
        assert c.delete(link).json() == []
        # Interrupted after the snapshot was published. Resume must not create version two.
        d.store(repo.folder(key) / "report-pending.json", {"version": 1})
    with TestClient(create_app()) as c:
        assert c.get(url + "/progress").json()["brief_version"] == 1
        assert not workflow.pending(repo.folder(key))
        assert Client.count == before
        workflow.request_report(repo.folder(key))
        repo.job(key, "checking")
    monkeypatch.setattr(pitchdeck, "auto_enabled", lambda: False)
    with TestClient(create_app()) as c:
        assert wait(c, url, 2)["report"]["version"] == 2
        assert repo.pending() == []
        assert c.get(url + "/progress").json()["workflow"]["stage"] == "review"
        assert not workflow.pending(repo.folder(key))


def test_disputed_identity_never_restored_by_retry_failure(tmp_path, monkeypatch):
    from osint_agent.main import create_app
    from osint_agent.pitchdeck import verification as v

    repo = PitchDeckRepository(tmp_path)
    monkeypatch.setattr(pitchdeck, "_repository", repo)
    monkeypatch.setattr(pitchdeck, "auto_enabled", lambda: False)
    key = repo.create("test.docx", ".docx", word("Тест"))
    repo.set_done(key, DeckAnalysis(filename="test.docx", slide_count=1,
                                   slides=[Slide(number=1, text="Тест")], model="test"))
    v.write_bound(repo.folder(key), {"digest": v.digest(repo.get(key)["result"]),
                                      "company": "Old", "profile": {"inn": "123"}})
    with TestClient(create_app()) as c:
        for state in ("review", "pending", "checking", "failed", "complete"):
            repo.job(key, state)
            brief = c.get(BASE).json()[0]
            record = c.get("/api/v1/pitchdeck/analyses/" + key).json()
            assert bool(record["verification"]) == bool(brief["inn"]) == (state == "complete")


def test_public_report_keeps_evidence_and_excludes_internal_review():
    from osint_agent.api.documents import analyst_report

    finance = {"benchmark": {"internal": True}, "metrics": [17]}
    report = {"finance": finance, "investment": {
        "finance": finance, "analysis": {"benchmark": {"name": "internal"}, "sections": [1]}
    }}
    view = analyst_report(report)
    assert view["investment"]["analysis"] == {"sections": [1]}
    assert view["investment"]["finance"] == view["finance"] == {"metrics": [17]}
    assert "benchmark" in report["finance"] and "benchmark" in report["investment"]["analysis"]
