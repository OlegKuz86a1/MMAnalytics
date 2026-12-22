from io import BytesIO

import httpx
import pytest
from docx import Document

from osint_agent.api import pitchdeck
from osint_agent.main import create_app
from osint_agent.pitchdeck.repository import PitchDeckRepository

URL = "/api/v1/pitchdeck/projects/deals"


@pytest.fixture
async def web(tmp_path, monkeypatch):
    repo = PitchDeckRepository(tmp_path)
    monkeypatch.setattr(pitchdeck, "_repository", repo)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    ) as client:
        yield client


def word(value):
    out = BytesIO()
    doc = Document()
    doc.add_paragraph(value)
    doc.save(out)
    return out.getvalue()


async def test_manual_deal_plan_actual_and_conflict(web):
    initial = {"name": "Фонд, пример", "stage": "ic1"}
    row = (await web.post(URL, json=initial)).json()
    path = URL + "/" + row["id"]
    assert row["project_id"] is None and not row["metrics"]
    assert (await web.put(path + "?revision=1", json={**initial, "stage": "monitoring"})).is_success
    assert (await web.put(path + "?revision=1", json=initial)).status_code == 409
    metric = dict(
        period="2026-Q3",
        indicator="Продажи",
        plan="100",
        actual="120",
        unit="руб.",
        source="Книга, лист 2",
    )
    url = path + "/metrics?revision="
    for wrong in ({"period": "2026-Q5"}, {"source": " "}, {"actual": "nan"}, {"actual": "1e9"}):
        assert (await web.put(url + "2", json=metric | wrong)).status_code == 422
    data = (await web.put(url + "2", json=metric)).json()
    assert data["metrics"][0]["percent"] == "20.00"
    await web.put(url + "3", json=metric | {"plan": "0", "indicator": "продажи"})
    latest = (await web.get(URL)).json()[0]
    assert latest["stage"] == "monitoring" and len(latest["metrics"]) == 1
    assert latest["metrics"][0]["change"] == "120" and "percent" not in latest["metrics"][0]
    assert len(latest["history"]) == 4


async def test_room_is_independent_and_scoped(web):
    a, b = [(await web.post(URL, json={"name": name})).json()["id"] for name in ("А", "Б")]
    base = URL + "/" + a + "/files/"
    original = word("Первая редакция")
    second = word("Вторая редакция")

    async def put(stage, revision, content):
        return await web.post(
            base + stage, params=dict(revision=revision), files={"file": ("Условия.docx", content)}
        )

    assert (await put("ic3", 1, original)).status_code == 422
    assert (await put("ic1", 1, b"wrong type")).status_code == 422
    one = (await put("ic1", 1, original)).json()["files"][0]
    assert (await put("ic1", 2, original)).status_code == 409
    two = (await put("ic2", 2, original)).json()["files"][0]
    current = (await put("ic1", 3, second)).json()["files"][0]
    assert (one["version"], two["version"], current["version"]) == (1, 1, 2)
    assert (await web.get(base + one["id"])).content == original
    assert (await web.get(base + current["id"])).content == second
    other = URL + "/" + b + "/files/" + one["id"]
    assert (await web.get(other)).status_code == 404
    assert (await web.delete(other + "?revision=1")).status_code == 404
    assert (await web.delete(base + one["id"] + "?revision=4")).is_success
    assert (await web.get(base + one["id"])).status_code == 404
    assert (await web.get(base + two["id"])).content == original
    assert (await web.delete(base + current["id"] + "?revision=5")).is_success
    assert (await put("ic1", 6, second)).json()["files"][0]["version"] == 3
    assert not (await web.get("/api/v1/pitchdeck/projects")).json()


async def test_only_one_deal_per_linked_analysis(web):
    repo = pitchdeck.get_repository()
    project = repo.create("Проверка.docx", ".docx", word("Анализ"))
    data = dict(name="Аналитик", project_id=project)
    created = (await web.post(URL, json=data)).json()
    assert created["project_id"] == project
    assert (await web.post(URL, json=data)).status_code == 409
    path = URL + "/" + created["id"] + "?revision=1"
    assert (await web.put(path, json={"name": "Другая"})).status_code == 409
    assert (await web.get(URL)).json()[0]["project_id"] == project
    assert (await web.get("/api/v1/pitchdeck/projects/settings")).is_success


async def test_selected_draft_uses_only_this_deal_and_verbatim_lines(web, monkeypatch):
    from osint_agent.api import documents

    class Model:
        async def chat_json(self, prompt, **kwargs):
            assert "Куплено три насоса" in prompt and "Скрытый текст" not in prompt
            return {
                "items": [
                    {"field": "agenda", "line": 2, "text": "Подмена"},
                    {"field": "decisions", "line": 2},
                    {"field": "tasks", "line": 900},
                ]
            }

        async def aclose(self):
            pass

    monkeypatch.setattr(documents, "local", Model)
    paths = []
    for name in ("Альфа", "Бета"):
        row = (await web.post(URL, json={"name": name, "stage": "ic1"})).json()
        paths.append(URL + "/" + row["id"])
    path, other = paths
    for rev, value in enumerate(["Куплено три насоса", "Скрытый текст"], 1):
        row = (
            await web.post(
                path + f"/files/ic1?revision={rev}",
                files={"file": (f"Текст{rev}.docx", word(value))},
            )
        ).json()
    pick = next(x["id"] for x in row["files"] if x["version"] == 1 and "1.docx" in x["name"])
    body = {"files": [pick], "kind": "minutes"}
    assert (await web.post(other + "/draft?revision=1", json=body)).status_code == 404
    assert (await web.post(path + "/draft?revision=2", json=body)).status_code == 409
    draft = (await web.post(path + "/draft?revision=3", json=body)).json()
    assert "Куплено три насоса" in draft["fields"]["agenda"]
    assert "Текст1.docx" in draft["fields"]["agenda"]
    assert "Подмена" not in str(draft) and "decisions" not in draft["fields"]
    assert (
        await web.post(path + "/draft?revision=3", json=dict(body, files=[]))
    ).status_code == 422
    export = await web.post(
        URL[:-6] + "/fund/export",
        json=dict(subject="Заседание", period="2026-12-19", kind="minutes", fields=draft["fields"]),
    )
    assert export.is_success
    assert "Куплено три насоса" in " ".join(
        p.text for p in Document(BytesIO(export.content)).paragraphs
    )
