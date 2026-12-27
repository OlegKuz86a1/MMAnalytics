"""Fund isolation and migration invariants. Use only synthetic documents."""

import asyncio
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest

from osint_agent import fund_scope
from osint_agent.api import pitchdeck
from osint_agent.main import create_app
from osint_agent.pitchdeck.repository import PitchDeckRepository

from .test_committee import word
from .test_quarter import URL

ORG = "/api/v1/organization"
MANAGER = dict(name="Учебная организация", role="Управляющий товарищ", version=0)


def data(n, version=0):
    return dict(
        profile=dict(
            name=f"Фонд {n}",
            version=version,
            signature=f"Секретарь {n}",
            reply="Верните бюллетень.",
            members=[dict(name=f"Участник {n}")],
        ),
        accounts=[f"staff{n}"],
    )


@pytest.fixture
def client(tmp_path, monkeypatch):
    legacy = tmp_path / "existing"
    monkeypatch.setattr(pitchdeck, "_repository", PitchDeckRepository(legacy))
    monkeypatch.setattr(pitchdeck.settings, "pitchdeck_data_dir", str(legacy))
    monkeypatch.setenv("MMA_DOCUMENTS_PRIVATE_ROOT", str(legacy))
    monkeypatch.setenv("MMA_FUND_DIRECTORY", str(tmp_path / "funds"))
    monkeypatch.delenv("MMA_WORKSPACE_ENABLED", raising=False)

    def start(actor="owner"):
        monkeypatch.setenv("MMA_FUND_PRINCIPAL", actor)
        app = create_app()
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ), app.state.funds

    return start


async def seed(web):
    (await web.put(ORG, json=MANAGER)).raise_for_status()
    return [
        (await web.post(ORG + "/funds", json=data(i))).raise_for_status().json()["id"]
        for i in range(1, 4)
    ]


@pytest.mark.asyncio
async def test_three_funds_originals_and_versions(client):
    owner, directory = client()
    async with owner as w:
        legacy = (await w.post(URL, json={"name": "Исходная сделка"})).raise_for_status().json()
        keys = await seed(w)
        assert (await w.put(ORG, json=MANAGER)).status_code == 409
        assert (await w.post(ORG + "/funds", json=data(1))).status_code == 409

        async def submit(n, key):
            base = f"/funds/{key}" + URL
            r = (
                (await w.post(base, json={"name": "Общий проект", "stage": "monitoring"}))
                .raise_for_status()
                .json()
            )
            assert r["document_preparation"]
            path = base + "/" + r["id"]
            r = (
                (
                    await w.post(
                        path + "/files/ic1?revision=1",
                        files={"file": ("Уведомление.docx", word(f"Материалы {n}"))},
                    )
                )
                .raise_for_status()
                .json()
            )
            file = r["files"][0]["id"]
            body = dict(
                revision=r["revision"],
                profile_version=1,
                number="4",
                purpose=f"Вопрос {n}",
                files=[dict(id=file, role="notice")],
                agenda=["Выбор исполнителя"],
            )
            item = (await w.post(path + "/committee", json=body)).raise_for_status().json()
            assert item["profile"]["name"] == f"Фонд {n}"
            assert f"Секретарь {n}" in item["letter"]["text"]
            assert item["manager"]["role"] == MANAGER["role"]
            assert (
                await w.post(path + "/committee/profile", json=data(n, 1)["profile"])
            ).status_code == 403
            saved = path + "/committee/" + item["id"]
            with ZipFile(BytesIO((await w.get(saved + "/bundle")).raise_for_status().content)) as z:
                assert len([p for p in z.namelist() if "Бюллетени/" in p]) == 1
            return r["id"], file, saved

        rows = await asyncio.gather(*(submit(i, k) for i, k in enumerate(keys, 1)))
        assert fund_scope.current.get() is None
        assert (await w.get(URL)).json() == [legacy]
        for i, k in enumerate(keys):
            base = f"/funds/{k}" + URL
            assert len((await w.get(base)).json()) == 1
            other = rows[(i + 1) % 3]
            assert (await w.get(base + "/" + other[0] + "/files/" + other[1])).status_code == 404
            assert (await w.get(base + "/" + legacy["id"])).status_code == 404
        assert [x["counts"] for x in (await w.get(ORG + "?counts=true")).json()["funds"]] == [
            dict(deals=1, portfolio=1, meetings=1, projects=0)
        ] * 3
        path = ORG + "/funds/" + keys[0]
        update = data(1, 1)
        update["profile"]["name"] = "Первый фонд"
        assert (await w.put(path, json=update)).status_code == 200
        assert (await w.put(path, json=update)).status_code == 409
        assert (await w.get(path)).json()["profile"]["name"] == "Первый фонд"
        assert (await w.get(rows[0][2])).json()["profile"]["name"] == "Фонд 1"
    restarted, _ = client()
    async with restarted as w:
        assert (await w.get(URL)).json() == [legacy]
        assert (await w.get(rows[0][2])).json()["profile"]["name"] == "Фонд 1"
        assert (await w.get(ORG + "/funds/" + keys[1])).json() == data_with_defaults(data(2, 1))


def data_with_defaults(body):
    from osint_agent.api.organization import Fund

    return Fund.model_validate(body).model_dump()


@pytest.mark.asyncio
async def test_membership_rechecked_for_search_files_chat_and_requests(client):
    web, registry = client()
    async with web as admin:
        one, two, _ = await seed(admin)
        other = registry.repo(two).create("Защищённый.pdf", ".pdf", b"example")
        staff, _ = client("staff1")
        async with staff as w:
            assert [r["id"] for r in (await w.get(ORG)).json()["funds"]] == [one]
            assert (await w.get(URL)).status_code == 404
            assert (await w.get(f"/funds/{one}" + URL)).json() == []
            assert (
                await w.get(f"/funds/{one}/api/v1/pitchdeck/analyses/{other}")
            ).status_code == 404
            assert (
                await w.post(f"/funds/{one}" + URL, json={"name": "Запрос", "project_id": other})
            ).status_code == 404
            assert (await w.get(ORG + "/funds/" + two)).status_code == 403
            assert (await w.put(ORG, json=MANAGER)).status_code == 403
            for suffix in ("", f"/{other}/knowledge", "/deals", f"/{other}/progress"):
                assert (
                    await w.get(
                        f"/funds/{two}/api/v1/pitchdeck/projects" + suffix,
                        headers={"X-User": "owner"},
                    )
                ).status_code == 404
            assert (
                await w.post(
                    f"/funds/{two}/api/v1/pitchdeck/projects/{other}/ask",
                    json={"question": "Какие условия?"},
                )
            ).status_code == 404
            await admin.put(ORG + "/funds/" + one, json={**data(1, 1), "accounts": []})
            assert not (await w.get(ORG)).json()["funds"]
            assert (await w.get(f"/funds/{one}" + URL)).status_code == 404


@pytest.mark.asyncio
async def test_research_scope_including_background_jobs(client):
    from uuid import uuid4

    from osint_agent.api import research
    from osint_agent.research.service import root, topics

    web, registry = client()
    async with web as admin:
        one, two, _ = await seed(admin)
        token = uuid4().hex

        async def late():
            await asyncio.sleep(0.01)
            root().mkdir()
            (root() / "topics.json").write_text('{"local":{"ru":"Тест","en":"Test"}}')
            research.active_jobs()[token] = {"key": "local", "state": "done"}
            return pitchdeck.get_repository().root

        with fund_scope.activate(registry.select(one)):
            task = asyncio.create_task(late())
        with fund_scope.activate(registry.select(two)):
            assert await task == registry.folder(one)
            assert not topics()
            assert token not in research.active_jobs()
        with fund_scope.activate(registry.select(one)):
            assert "local" in topics()
            research.active_jobs().pop(token)
        for key, n in [(one, 1), (two, 0)]:
            answer = await admin.get(f"/funds/{key}/api/v2/research", headers={"Host": "localhost"})
            assert len(answer.raise_for_status().json()) == n
