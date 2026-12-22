"""Exercise the private home-server profile without any real keys or model calls."""

import json

import httpx
import pytest
from PIL import Image

from osint_agent.pitchdeck import ingest, pipeline
from osint_agent.pitchdeck.llm import LocalLLMError, LocalTextClient
from osint_agent.pitchdeck.models import DeckFact, Metric, Verdict


@pytest.mark.asyncio
async def test_scan_is_always_flagged(tmp_path, monkeypatch):
    file = tmp_path / "synthetic.pdf"
    Image.new("RGB", (150, 80), "white").save(file)
    monkeypatch.setenv("MMA_LOCAL_TOOLS", str(tmp_path))
    monkeypatch.setattr(
        ingest, "recognize", lambda png: "Выручка за 2025 год составила 125 млн рублей."
    )
    (slide,) = ingest.read_deck(file)
    assert slide.ocr_used and slide.number == 1 and "125" in slide.text

    async def extract(*args):
        return [
            DeckFact(
                id="s1",
                slide=1,
                value_raw="125",
                unit_raw="млн рублей",
                metric=Metric.revenue,
                period_raw="2025",
                quote=slide.text,
            )
        ]

    async def verify(*args):
        return Verdict.correct

    monkeypatch.setattr(pipeline, "extract_slide", extract)
    monkeypatch.setattr(pipeline, "verify_fact", verify)
    facts = await pipeline.analyze_slide(None, slide, input_mode="text")
    assert facts[0].needs_review
    monkeypatch.delenv("MMA_LOCAL_TOOLS")
    assert not ingest.read_deck(file)[0].ocr_used


@pytest.mark.asyncio
async def test_text_profile_refuses_image_and_remote_endpoint():
    with pytest.raises(LocalLLMError):
        LocalTextClient("https://remote.example/v1", "qwen4")

    def reply(request):
        assert request.url.host == "127.0.0.1"
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen4"}]})
        assert json.loads(request.content)["model"] == "qwen4"
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    client = LocalTextClient(
        "http://127.0.0.1:8090/v1", "qwen4", transport=httpx.MockTransport(reply)
    )
    try:
        assert (await client.health())["model_installed"]
        assert await client.chat_json("text", schema={}) == {}
        with pytest.raises(LocalLLMError):
            await client.chat_json("text", schema={}, image=b"test")
    finally:
        await client.aclose()
