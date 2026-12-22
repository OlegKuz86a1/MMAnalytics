import asyncio
import hashlib
import json
from pathlib import Path

import pytest
from docx import Document
from pptx import Presentation
from pptx.util import Inches

from osint_agent.pitchdeck import automatic, claim_sources, discovery
from osint_agent.pitchdeck.llm import LocalLLMError, LocalTextClient
from osint_agent.pitchdeck.reader import ANSWERS
from scripts.astra_codex import MODEL, AstraClient, strict_schema
from scripts.astra_deck_test import probe, run_deck

COUNT = {"type": "object", "properties": {"count": {"type": "integer"}}}


def ok(result):
    return [
        {"type": "item.completed", "item": {"type": "agent_message", "text": json.dumps(result)}},
        {"type": "turn.completed", "usage": {"input_tokens": 40, "output_tokens": 15}},
    ]


def test_isolated_profile():
    with pytest.raises(ValueError):
        AstraClient(max_calls=0)
    with pytest.raises(LocalLLMError):
        LocalTextClient("http://127.0.0.1:8090/v1", MODEL)
    new = strict_schema(ANSWERS)
    assert new["additionalProperties"] is False
    assert new["properties"]["items"]["items"]["additionalProperties"] is False
    assert "additionalProperties" not in ANSWERS


async def test_probe(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setenv("MMA_DECK_CHECKO_API_KEY", "private")

    class Fake:
        returncode = 0

        async def communicate(self, payload):
            assert b"17" in payload
            return ("\n".join(map(json.dumps, ok({"count": 17}))).encode(), b"")

    async def spawn(*args, **kwargs):
        assert args[0:2] == ("codex", "exec")
        assert args[args.index("--model") + 1] == "gpt-6.3-astra"
        assert "read-only" in args and "--ephemeral" in args and args[-1] == "-"
        assert not any("KEY" in k for k in kwargs["env"])
        spec = Path(args[args.index("--output-schema") + 1])
        assert json.loads(spec.read_text())["required"] == ["count"]
        assert spec.parent == Path(kwargs["cwd"])
        return Fake()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    client = AstraClient(max_calls=1)
    await probe(client)
    with pytest.raises(LocalLLMError, match="лимит"):
        await probe(client)
    assert (client.calls, client.completed, client.input_tokens, client.output_tokens) == (
        1,
        1,
        40,
        15,
    )


async def test_no_images_or_contacts():
    async def handle(value, schema):
        for term in ("Иванов", "example.com", "900", "secret123", "123456789012"):
            assert term not in value
        assert "100 руб." in value
        return ok({"count": 1})

    client = AstraClient(max_calls=1, invoke=handle)
    with pytest.raises(LocalLLMError):
        await client.chat_json("x", schema=COUNT, image=b"private")
    await client.chat_json(
        "Директор Иванов Иван Иванович. Телефон +7 900 000 00 01, почта test@example.com. "
        "Цена 100 руб. api_key=secret123 ИНН 123456789012",
        schema=COUNT,
    )


@pytest.mark.parametrize(
    "events",
    [
        [{"type": "turn.failed"}],
        [{"type": "item.started", "item": {"type": "command_execution"}}, *ok({"count": 17})],
        [{"type": "error", "message": "private"}, *ok({"count": 17})],
        [],
    ],
)
async def test_no_retry_or_fallback(events):
    async def handle(*args):
        return events

    client = AstraClient(max_calls=10, invoke=handle)
    for _ in range(2):
        with pytest.raises(LocalLLMError) as failure:
            await probe(client)
        assert "private" not in str(failure.value)
    assert client.calls == 1 and client.completed == 0


async def test_incomplete():
    async def handle(*args):
        return ok({})

    client = AstraClient(max_calls=1, invoke=handle)
    with pytest.raises(LocalLLMError, match="полный"):
        await probe(client)
    assert client.completed == 0


async def test_synthetic_deck(tmp_path, monkeypatch):
    file = tmp_path / "confidential-name.pptx"
    pres = Presentation()
    page = pres.slides.add_slide(pres.slide_layouts[6])
    page.shapes.add_textbox(
        Inches(1), Inches(1), Inches(6), Inches(3)
    ).text = "Тестовый датчик. Вымышленный проект производит датчики давления для заводов."
    pres.save(file)
    for service in ("CHECKO", "EXA", "TAVILY"):
        monkeypatch.setenv(f"MMA_DECK_{service}_API_KEY", "dummy")
    monkeypatch.setenv("MMA_DECK_AUTO", "1")
    steps = []

    async def unresolved(*args):
        steps.append("registry")
        raise automatic.UnresolvedError("Нет ИНН")

    async def research(*args):
        steps.append("search")
        return {}

    async def sources(*args):
        steps.append("claims")
        return {}

    monkeypatch.setattr(automatic, "automatic", unresolved)
    monkeypatch.setattr(discovery, "run", research)
    monkeypatch.setattr(claim_sources, "collect", sources)

    async def handle(text, schema):
        assert "confidential-name" not in text
        props = schema["properties"]
        if "title" in props:
            return ok({"title": "Тестовый датчик", "source": 1})
        if "items" in props:
            fields = props["items"]["items"]["properties"].get("field", {}).get("enum", [])
            return ok(
                {
                    "items": [
                        {
                            "field": "product",
                            "source": 1,
                            "text": "Проект производит датчики давления для заводов.",
                        }
                    ]
                    if "product" in fields
                    else []
                }
            )
        if "accepted" in props:
            return ok({"accepted": [1]})
        if all(key.isdigit() for key in props):
            return ok(dict.fromkeys(props, "supported"))
        assert all(x["type"] == "array" for x in props.values()), props.keys()
        return ok({key: [] for key in props})

    client = AstraClient(max_calls=100, invoke=handle)
    with pytest.raises(ValueError, match="изменился"):
        await run_deck(client, file, "wrong", tmp_path)
    assert client.calls == 0
    meta = await run_deck(client, file, hashlib.sha256(file.read_bytes()).hexdigest(), tmp_path)
    folder = Path(meta["folder"])
    report = json.loads((folder / "summary.json").read_text())
    assert len(report["sections"]) == 18 and meta["fields"] == 89
    doc = Document(folder / "report.docx")
    assert "Тестовый датчик" in " ".join(
        paragraph.text for paragraph in doc.paragraphs
    )
    assert steps == ["registry", "search", "claims"]
    assert meta["answered"] >= 1 and client.calls == client.completed


async def test_bridge_check_never_launches_model():
    from scripts.astra_datapuls import exchange, frame

    incoming = asyncio.StreamReader()
    incoming.feed_data(frame(dict(event="ready", configured=True, model=MODEL)))
    incoming.feed_data(frame(dict(event="inference", prompt="ignored", schema={})))
    sent = []

    class Writer:
        def write(self, data):
            sent.append(json.loads(data))

        async def drain(self):
            pass

    async def reject(*args):
        pytest.fail("Запуск модели при проверке связи")

    await exchange(incoming, Writer(), {"action": "check"}, invoke=reject)
    assert sent == [{"action": "check"}]


async def test_bridge_call_limit():
    from scripts.astra_datapuls import exchange, frame

    incoming = asyncio.StreamReader()
    incoming.feed_data(frame(dict(event="ready", configured=True, model=MODEL)))
    incoming.feed_data(frame(dict(event="inference", prompt="dummy", schema=COUNT)) * 2)
    sent = []

    class Writer:
        def write(self, data):
            sent.append(json.loads(data))

        async def drain(self):
            pass

    async def fake(prompt, schema):
        assert prompt == "dummy" and schema == COUNT
        return ok({"count": 17})

    with pytest.raises(ValueError, match="Недопустимый"):
        await exchange(incoming, Writer(), {"action": "analyze", "limit": 1}, invoke=fake)
    assert len(sent) == 2
