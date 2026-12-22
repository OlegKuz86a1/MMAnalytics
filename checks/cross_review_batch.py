"""Run a private PDF benchmark outside the catalogue. Invoke with the backend venv and src on PYTHONPATH."""

import argparse
import asyncio
import hashlib
import os
import time
from collections import Counter
from pathlib import Path

import pypdfium2 as pdf
from osint_agent.api import pitchdeck as api
from osint_agent.pitchdeck import agent_review as ar
from osint_agent.pitchdeck import cross_review as cr
from osint_agent.pitchdeck import discovery as disc
from osint_agent.pitchdeck import documents as d
from osint_agent.pitchdeck import verification


def read_pdf(path):
    with pdf.PdfDocument(path) as deck:
        pages = [
            {
                "number": j + 1,
                "text": deck[j]
                .get_textpage()
                .get_text_bounded()
                .replace("\r\n", "\n")
                .strip(),
                "ocr": False,
            }
            for j in range(len(deck))
        ]
    return {
        "name": path.name,
        "size": path.stat().st_size,
        "sha": hashlib.sha256(path.read_bytes()).hexdigest(),
        "pages": pages,
    }


async def gather(path, model, search):
    doc = read_pdf(path)
    intel = {}
    providers = []
    if search:
        rec = {"filename": doc["name"], "result": {"slides": doc["pages"]}}
        profile = await disc.limited(disc.focus, rec, model, seconds=75)
        if profile:
            topic = disc.Topic(ru=profile["ru"], en=profile["en"])
            pages = await disc.limited(
                disc.lookup, topic, verification.credentials(), seconds=46, default=[]
            )
            providers = [
                (kind, page.get("provider"), page.get("status")) for kind, page in pages
            ]
            docs = await disc.limited(
                disc.read_public, topic, profile, pages, [], seconds=53, default=[]
            )
            intel = {
                "topic": topic.ru,
                "topic_en": topic.en,
                "review_sources": disc.review_sources(docs),
            }
    return {"document": doc, "report": {"intelligence": intel}, "providers": providers}


async def process(data, model):
    start = time.monotonic()
    research = ar.Researcher([data["document"]], None, data["report"])
    try:
        lines, audit = await asyncio.wait_for(
            cr.review(model, research, lambda _: None), cr.REVIEW_SECONDS
        )
    except TimeoutError:
        lines, audit = (
            {},
            {"outcomes": dict.fromkeys(cr.TOPICS, "unavailable"), "attempts": []},
        )
    return {
        "lines": lines,
        "audit": audit,
        "trace": research.tools.calls,
        "elapsed": round(time.monotonic() - start, 1),
        "sha": data["document"]["sha"],
        "model": model.model,
    }


def validate(data, run):
    doc = data["document"]
    assert doc["sha"] == run["sha"] and run["model"] == "qwen4"
    assert set(run["audit"]["outcomes"]) == set(cr.TOPICS)
    tools = ar.Researcher([doc], None, data["report"]).tools
    audit = run["audit"]
    expected = {
        k for k, v in audit["outcomes"].items() if v in ("compared", "documents")
    }
    assert set(run["lines"]) == expected and len(audit["attempts"]) <= 2
    if "policy" in audit:
        assert audit["policy"] == cr.VERSION
    for key, line in run["lines"].items():
        assert audit["logic"][key] == {"result": "ok", "fragment": ""}
        ruling = audit["scope"][key]
        assert ruling["result"] == "ok" and ruling["fragment"] == ""
        if ruling["absence"]:
            assert ruling["absence"] in line["text"]
            assert len(cr.flatten(ruling["proof"])) >= 12 and any(
                cr.flatten(ruling["proof"]) in cr.view(r)["text"]
                for r in tools.read("verifier", line["refs"])
            )
        assert not cr.publication_issue(
            key, line["text"], tools.read("verifier", line["refs"])
        )
        attempts = [a for a in audit["attempts"] if key in a["audit"]]
        last = attempts[-1]
        assert last["audit"][key]["result"] == "supported"
        pair = audit["tasks"][key]["pair"]
        assert cr.checked(tools, key, last["drafts"][key], pair) == line
        assert line["basis"] == audit["outcomes"][key]
        for s in line["sources"]:
            if s.get("file"):
                assert s["file"] == doc["name"]
                assert 1 <= s["part"] <= len(doc["pages"])
                assert s["quote"] in doc["pages"][s["part"] - 1]["text"]
            else:
                assert s["url"].startswith(("https://", "http://"))
                assert any(
                    s["url"] == x["url"] and s["quote"] == " ".join(x["quotes"])
                    for x in data["report"]["intelligence"]["review_sources"]
                )
        # The same verifier must refuse a fabricated number and a foreign reference.
        assert not cr.checked(
            tools, key, dict(line, text=line["text"] + " 997341259 руб."), pair
        )
        assert not cr.checked(tools, key, dict(line, refs=[999999]), pair)


def compact(i, data, run):
    intel = data["report"]["intelligence"]
    audit = run["audit"]
    sources = Counter(x["kind"] for x in intel.get("review_sources", []))
    lines = {
        key: {
            "text": value["text"],
            "refs": [
                {k: s[k] for k in ("url", "part") if k in s} for s in value["sources"]
            ],
        }
        for key, value in run["lines"].items()
    }
    first = audit["attempts"][0]["audit"] if audit["attempts"] else {}
    return {
        "number": i,
        "pages": len(data["document"]["pages"]),
        "sha": run["sha"],
        "category": intel.get("topic", ""),
        "sources": dict(sources),
        "providers": sorted(
            {
                provider
                for _, provider, status in data["providers"]
                if status == "ok" and provider
            }
        ),
        "seconds": run["elapsed"],
        "paired": run.get("paired", []),
        "scope_seconds": run.get("scope_seconds", 0),
        "withheld": audit.get("withheld", {}),
        "outcomes": audit["outcomes"],
        "lines": lines,
        "first": sum(x["result"] == "supported" for x in first.values()),
    }


async def run_batch(folder, public_search, verify):
    os.umask(0o077)
    decks = sorted((folder / "decks").glob("*.pdf"))
    if not decks:
        raise ValueError("Нет PDF в подкаталоге decks")
    summary = []
    seen = set()
    model = api.build_client() if not verify else None
    if model and (
        not isinstance(model, ar.u.LocalTextClient) or model.model != "qwen4"
    ):
        await model.aclose()
        raise ValueError("Проверка допускает только локальную Qwen4")
    try:
        for i, path in enumerate(decks, 1):
            source = folder / f"input-{i}.json"
            target = folder / f"audit-{i}.json"
            if not verify and not source.exists():
                d.store(source, await gather(path, model, public_search))
            data = d.load(source, None)
            assert (
                data
                and data["document"]["sha"]
                == hashlib.sha256(path.read_bytes()).hexdigest()
            )
            assert data["document"]["sha"] not in seen
            seen.add(data["document"]["sha"])
            if not verify and not target.exists():
                d.store(target, await process(data, model))
            audit = d.load(target, None)
            validate(data, audit)
            summary.append(compact(i, data, audit))
            print(i, summary[-1]["outcomes"], flush=True)
        d.store(folder / "verified-results.json", summary)
        print(dict(Counter(s for x in summary for s in x["outcomes"].values())))
    finally:
        if model:
            await model.aclose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument(
        "--public-search",
        action="store_true",
        help="Search only the validated anonymous category.",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Offline validation. Do not query the model or search providers.",
    )
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Run without -O so validation is enabled")
    asyncio.run(run_batch(args.folder, args.public_search, args.verify_only))
