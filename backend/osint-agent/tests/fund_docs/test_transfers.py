"""Only synthetic data. Exercise routes with the same repositories as the private app."""

import json
from uuid import uuid4

import pytest

from osint_agent import fund_scope
from osint_agent.api import pitchdeck, transfers

from . import test_organization
from .test_committee import word
from .test_organization import ORG, seed
from .test_quarter import URL

client = test_organization.client
MOVE = ORG + "/transfers"


async def plan(w, body):
    result = await w.post(MOVE + "/preview", json=body)
    assert result.status_code == 200, result.text
    return dict(body, fingerprint=result.json()["fingerprint"])


async def move(w, body):
    response = await w.post(MOVE, json=await plan(w, body))
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_whole_bundle_and_drafts(client, tmp_path, monkeypatch):
    web, registry = client()
    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path / "sources"))
    async with web as w:
        a, b, _ = await seed(w)
        repo = pitchdeck.get_repository()
        pid = repo.create("Example.pdf", ".pdf", b"Example")
        repo.set_failed(pid, "missing", "test")
        rid = uuid4().hex
        topic = transfers.service.root() / "test"
        topic.mkdir(parents=True)
        (topic / (rid + ".json")).write_text('{"marker": 1}')
        (repo.folder(pid) / "selected-research.json").write_text(json.dumps([{"version": rid}]))
        deal = (
            (await w.post(URL, json={"name": "Test", "project_id": pid})).raise_for_status().json()
        )
        path = URL + "/" + deal["id"]
        attached = word("Example")
        before = (
            (await w.post(path + "/files/ic1?revision=1", files={"file": ("a.docx", attached)}))
            .raise_for_status()
            .json()
        )
        fid = before["files"][0]["id"]
        res = await move(w, dict(kind="project", key=pid, source=None, destination=a))
        assert res["deal"] == deal["id"] and res["counts"]["research"] == 1
        assert (await w.get(path)).status_code == 404
        assert repo.get(pid) is None and not repo.folder(pid).exists()
        with fund_scope.activate(registry.select(a)):
            assert transfers.snapshot(rid) == {"marker": 1}
        first = f"/funds/{a}" + path
        row = (await w.get(first)).raise_for_status().json()
        assert row["history"][1:] == before["history"]
        meeting = dict(
            revision=row["revision"],
            profile_version=1,
            number="4",
            purpose="Вопрос",
            files=[dict(id=fid, role="notice")],
            agenda=["Выбор исполнителя"],
        )
        saved = (await w.post(first + "/committee", json=meeting)).raise_for_status().json()
        second = f"/funds/{b}" + path
        change = dict(kind="deal", key=deal["id"], source=a, destination=b)
        res = await move(w, change)
        assert res["counts"]["meetings"] == 1
        view = "/committee/" + saved["id"]
        assert (await w.get(first + view)).status_code == 404
        assert (await w.get(second + view)).raise_for_status().json() == saved
        assert (await w.get(second + "/committee")).json()["profile"]["name"] == "Фонд 2"
        assert (await w.get(second + "/files/" + fid)).content == attached
        await move(w, dict(change, source=b, destination=None))
        assert (await w.get(path + view)).json() == saved
        assert (await w.get(path + "/files/" + fid)).content == attached
        assert (await w.get(path)).json()["history"][3:] == before["history"]
        assert repo.deck_path(pid).read_bytes() == b"Example"
        assert transfers.snapshot(rid) == {"marker": 1}
        assert len((await w.get(MOVE)).json()) == 3


@pytest.mark.asyncio
async def test_abort_and_access(client, monkeypatch):
    web, registry = client()
    async with web as w:
        a, b, _ = await seed(w)
        repo = pitchdeck.get_repository()
        pid = repo.create("Example.pdf", ".pdf", b"Example")
        body = dict(kind="project", key=pid, source=None, destination=a)
        assert (await w.post(MOVE + "/preview", json=body)).status_code == 409
        repo.set_failed(pid, "missing", "test")
        old = await plan(w, body)
        (repo.folder(pid) / "added").write_text("new")
        assert (await w.post(MOVE, json=old)).status_code == 409
        step = await plan(w, body)
        with transfers.lock(registry.root, False):
            assert (await w.post(MOVE, json=step)).status_code == 409
        with monkeypatch.context() as patch:
            real = transfers.relocate

            def interrupted(src, dst):
                real(src, dst)
                if dst.parent == registry.folder(a):
                    raise OSError("test")

            patch.setattr(transfers, "relocate", interrupted)
            assert (await w.post(MOVE, json=step)).status_code == 409
        assert repo.deck_path(pid).read_bytes() == b"Example"
        assert repo.get(pid) and not registry.repo(a).get(pid)
        assert not transfers.marker(registry).exists()
        assert (await w.get(MOVE)).json() == []
        assert (await w.post(MOVE, json=step)).status_code == 200
        assert (await w.post(MOVE, json=step)).status_code == 404
        assert (await w.post(MOVE + "/preview", json=dict(body, source=a))).status_code == 422
        account, _ = client("staff1")
        async with account as limited:
            action = dict(body, source=a, destination=b)
            assert (await limited.get(MOVE)).status_code == 403
            assert (await limited.post(MOVE + "/preview", json=action)).status_code == 403
            assert (await limited.post(MOVE, json=dict(step, **action))).status_code == 403


@pytest.mark.asyncio
async def test_single_deal(client):
    web, _ = client()
    async with web as w:
        a, b, _ = await seed(w)
        deal = (await w.post(URL, json={"name": "Unlinked"})).json()
        step = dict(kind="deal", key=deal["id"], source=None, destination=a)
        assert (await move(w, step))["project"] is None
        await move(w, dict(step, source=a, destination=b))
        assert (await w.get(f"/funds/{b}" + URL)).json()[0]["id"] == deal["id"]


@pytest.mark.asyncio
async def test_recover_after_process_restart(client):
    web, registry = client()
    async with web as w:
        a, _, _ = await seed(w)
        repo = pitchdeck.get_repository()
        pid = repo.create("test.pdf", ".pdf", b"sample")
        repo.set_failed(pid, "missing", "test")
        src, dst = repo.folder(pid), registry.repo(a).folder(pid)
        record = dict(id=str(uuid4()), src=None, dst=a, project=pid)
        transfers.journal(registry, record)
        transfers.relocate(src, dst)
        transfers.initialize(registry)
        assert src.exists() and not dst.exists()
        done = await move(w, dict(kind="project", key=pid, source=None, destination=a))
        transfers.journal(registry, dict(record, id=done["id"]))
        transfers.initialize(registry)
        assert dst.exists() and not src.exists()
        assert not transfers.marker(registry).exists()


@pytest.mark.asyncio
async def test_shared_template_stays_private_and_only_while_used(client):
    from osint_agent.api import deals

    web, registry = client()
    async with web as w:
        a, _, _ = await seed(w)
        did = (await w.post(URL, json={"name": "Test"})).json()["id"]
        path = f"/funds/{a}" + URL
        other = (await w.post(path, json={"name": "Other"})).json()["id"]
        uid = str(uuid4())
        body = dict(kind="deal", key=did, source=None, destination=a)
        await plan(w, body)
        with deals.connection(write=True) as db:
            db.execute(
                "INSERT INTO form_library VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (uid, uid, 1, None, "Sample", "docx", "published", "test", None, "{}", b"test"),
            )
            db.execute(
                "INSERT INTO form_runs VALUES(?,?,?,?,?,NULL)",
                (str(uuid4()), did, uid, "token", "{}"),
            )
        await move(w, body)
        library = "/forms/library/" + uid
        assert (await w.get(path + "/" + did + library)).status_code == 200
        assert (await w.get(path + "/" + other + library)).status_code == 404
        assert (await w.post(path + "/" + did + library + "/archive")).status_code == 409
        await move(w, dict(body, source=a, destination=None))
        with fund_scope.activate(registry.select(a)), deals.connection() as db:
            assert not db.execute("SELECT id FROM form_library").fetchall()
        assert (await w.get(URL + "/" + did + library)).json()["status"] == "published"
