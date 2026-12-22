"""Public archive tools must never query providers or inspect a project directory."""

import json

import httpx
import pytest
from fastapi import FastAPI

from osint_agent.api import research
from osint_agent.research.standalone import archive


def snapshot(folder, i, publications=None, papers=None):
    item = {
        "id": f"{i:032x}",
        "cutoff": "2026-02-01",
        "created_at": f"2026-02-0{i}T00:00:00Z",
        "ru": "насос",
        "en": "pump",
        "sections": {
            "patents": [{"publications": publications}] if publications else [],
            "technology": papers or [],
        },
    }
    path = folder / (item["id"] + ".json")
    path.write_text(json.dumps(item))
    return path


def test_patents_only_number_matched_pre_cutoff_with_best_copy(tmp_path):
    p = {
        "number": "US123456B2",
        "url": "https://patents.google.com/patent/US123456B2/en",
        "status": "claim_candidates",
        "published": "2025-01-01",
        "claims": [{"number": 1, "excerpt": "An electric pump"}],
    }
    earlier = snapshot(tmp_path, 1, [p])
    newer = snapshot(
        tmp_path,
        2,
        [
            dict(p, status="unread"),
            dict(p, number="US789123B2"),
            dict(
                p,
                number="US23456B1",
                url="https://patents.google.com/patent/US23456B1/en",
                published="2026-02-05",
            ),
            dict(p, url="https://internal.invalid/"),
        ],
    )
    result = archive("patents", [[earlier, newer]])
    assert result["skipped"] == 0
    assert len(result["rows"]) == 1
    assert result["rows"][0]["version"] == earlier.stem
    assert result["rows"][0]["claims"] == p["claims"]


def test_signal_selection_new_in_archive_not_first_snapshot(tmp_path):
    paper = dict(
        url="https://example.org/study",
        title="Pump study",
        level="Аннотация",
        label="Опыты",
        date="2025-05-01",
        excerpt="Performance of pump",
    )
    first = snapshot(tmp_path, 1, papers=[paper])
    last = snapshot(
        tmp_path,
        2,
        papers=[
            paper,
            dict(
                paper,
                title="Second pump",
                url="https://example.org/2",
                excerpt="Performance of another pump",
            ),
        ],
    )
    assert not archive("radar", [[first]])["rows"][0]["added"]
    result = archive("radar", [[first, last]])
    assert result["skipped"] == 0
    assert all(r["baseline"] == first.stem for r in result["rows"])
    assert [r["url"] for r in result["rows"] if r["added"]] == ["https://example.org/2"]


@pytest.mark.asyncio
async def test_archive_reads_only_approved_topics(monkeypatch, tmp_path):
    monkeypatch.setenv("MMA_PUBLIC_RESEARCH_DIR", str(tmp_path))
    monkeypatch.delenv("MMA_PUBLIC_FUND", raising=False)
    (tmp_path / "topics.json").write_text(json.dumps({"approved": {"ru": "насос", "en": "pump"}}))
    for folder in ("approved", "other", "private"):
        (tmp_path / folder).mkdir()
        snapshot(tmp_path / folder, 1)
    (tmp_path / "approved" / ("0" * 32 + ".json")).write_text("bad")
    app = FastAPI()
    app.include_router(research.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as c:
        url = "/api/v2/research/archive/"
        reply = await c.get(url + "patents")
        assert reply.status_code == 200
        assert reply.json()["snapshots"] == reply.json()["skipped"] == 1
        assert (await c.get(url + "private")).status_code == 422
        assert (
            await c.get(url + "radar", headers={"Origin": "http://example.org"})
        ).status_code == 403
