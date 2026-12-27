"""Meeting tests use synthetic sources only."""

import json
from io import BytesIO
from zipfile import ZipFile

import httpx
import pytest
from docx import Document

from osint_agent.api import pitchdeck
from osint_agent.fund_docs.committee_checks import amounts, differences, extract
from osint_agent.main import create_app
from osint_agent.pitchdeck.repository import PitchDeckRepository

from .test_quarter import URL, content, upload


async def project(web, name="Команда"):
    return (await web.post(URL, json={"name": name})).raise_for_status().json()


def word(*lines):
    doc = Document()
    for line in lines:
        doc.add_paragraph(line)
    return content(doc)


@pytest.fixture
async def web(tmp_path, monkeypatch):
    folder = tmp_path / "fund-a"
    folder.mkdir()
    monkeypatch.setattr(pitchdeck, "_repository", PitchDeckRepository(folder))
    monkeypatch.setenv("MMA_DOCUMENTS_PRIVATE_ROOT", str(folder))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app()), base_url="http://test"
    ) as c:
        yield c


profile = dict(
    name="Фонд",
    version=0,
    signature="Секретарь",
    reply="Верните бланк секретарю.",
    members=[{"name": "А", "email": "a@example.test"}, {"name": "Б"}],
)
body = dict(profile_version=1, number="28", purpose="Согласование", revision=1)


def url(deal):
    return URL + "/" + deal["id"] + "/committee"


@pytest.mark.asyncio
async def test_profile_version_and_private_boundary(web, monkeypatch):
    deal = await project(web)
    path = url(deal)
    assert (
        await web.post(path + "/profile", json={**profile, "cc": ["A@example.test"]})
    ).status_code == 422
    assert (await web.post(path + "/profile", json=profile)).json()["version"] == 1
    assert (await web.post(path + "/profile", json=profile)).status_code == 409
    draft = (await web.post(path, json=body)).raise_for_status().json()
    new = {**profile, "version": 1, "name": "Новая редакция"}
    assert (await web.post(path + "/profile", json=new)).status_code == 200
    assert (await web.post(path, json=body)).status_code == 409
    assert (await web.get(path + "/" + draft["id"])).json()["profile"]["name"] == "Фонд"
    another = await project(web, "Другая сделка")
    assert (await web.get(url(another) + "/" + draft["id"] + "/bundle")).status_code == 404
    monkeypatch.setenv("MMA_DOCUMENTS_PRIVATE_ROOT", "/bad/location")
    assert (await web.get(path)).status_code == 404


@pytest.mark.asyncio
async def test_revisions_votes_and_sources(web):
    deal = await project(web)
    path = url(deal)
    await web.post(path + "/profile", json=profile)
    deal = await upload(
        web,
        deal,
        [
            (
                "old.docx",
                word(
                    "Инвестиционного комитета № 24",
                    "Повестка дня:",
                    "О финансировании.",
                    "Заполненные бюллетени до 17:00 10 мая 2028 г.",
                    "Гарантия 300 000 рублей.",
                    "Выплаты не ограничены.",
                    "ПРИНЯТО единогласно",
                ),
            ),
            (
                "new.docx",
                word(
                    "Инвестиционного комитета № 28",
                    "Повестка дня:",
                    "О финансировании.",
                    "Заполненные бюллетени до 17:00 12 мая 2028 г.",
                    "Гарантия 500 000 рублей.",
                    "Выплаты ограничены.",
                ),
            ),
            ("shift.docx", word("ИК № 28", "Заполненные бюллетени до 16:00 13.05.2028")),
            ("memo.docx", word("Гарантия 300 000 рублей.")),
        ],
    )
    files = {r["name"]: r["id"] for r in deal["files"]}

    def ref(name, role):
        return dict(id=files[name + ".docx"], role=role)

    first = {
        **body,
        "revision": deal["revision"],
        "files": [ref("old", "notice"), ref("memo", "memo")],
    }
    prev = (await web.post(path, json=first)).raise_for_status().json()
    assert prev["conflicts"] and prev["deadline"] == "2028-05-10T17:00"
    assert prev["agenda"] == ["О финансировании."]
    second = {
        **first,
        "previous": prev["id"],
        "action": "update",
        "files": [ref("new", "notice"), ref("memo", "memo"), ref("shift", "shift")],
    }
    result = (await web.post(path, json=second)).raise_for_status().json()
    assert result["edition"] == 2 and result["deadline"] == "" and result["conflicts"]
    change = result["changes"][0]
    assert any("Отрицание" in row["tags"] for row in change["items"])
    assert any(
        row["check"] and row["check"][0]["id"] == files["memo.docx"] for row in change["items"]
    )
    assert (await web.post(path, json=second)).status_code == 409
    path2 = path + "/" + result["id"]
    archive = (await web.get(path2 + "/bundle")).raise_for_status()
    with ZipFile(BytesIO(archive.content)) as z:
        ballots = [k for k in z.namelist() if "Бюллетени/" in k]
        assert len(ballots) == 2 and len(z.namelist()) == 6
        for file in ballots:
            doc = Document(BytesIO(z.read(file)))
            text = "\n".join(p.text for p in doc.paragraphs)
            assert "☐ За" in text and "ПРИНЯТО" not in text and "example.test" not in text
    assert "example.test" not in json.dumps(result["letter"])
    other = await project(web, "Конфиденциально")
    assert (await web.post(url(other), json={**first, "revision": 1})).status_code == 404
    assert (
        await web.delete(
            URL + "/" + deal["id"] + "/files/" + files["old.docx"],
            params={"revision": deal["revision"]},
        )
    ).is_success
    assert (await web.get(path2)).status_code == 409
    assert (await web.get(path2 + "/bundle")).status_code == 409


def test_identical_and_invalid_date():
    assert not list(differences(["Один абзац"], ["Один абзац"]))
    assert not extract(["Срок голосования до 15:00 31.02.2028"])["deadlines"]


def test_rubles_do_not_include_date_or_paragraph_number():
    assert amounts("Редакция 2025 года. Платёж 45 000 (сорок пять тысяч) руб.") == {"45000"}
    assert amounts("По п. 2.4 в 2026 г. заплатили 500 ₽.") == {"500"}
    assert amounts("Сумма по акту 15,25 ₽") == set()
