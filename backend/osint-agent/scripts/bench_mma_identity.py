"""Isolated identity-only benchmark. Inputs are NN/deck.pdf or NN/deck.pptx, never hints."""

import argparse
import asyncio
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path

import httpx

from osint_agent.api import pitchdeck
from osint_agent.pitchdeck import (
    discovery,
    documents,
    identity_probe,
    identity_review,
    ocr,
    orchestrator,
    registry_match,
    verification,
)
from osint_agent.pitchdeck.intro import name_key
from osint_agent.pitchdeck.llm import LocalTextClient
from osint_agent.research import russian


async def one(path, folder, keys, client):
    started = time.monotonic()

    def elapsed():
        return round(time.monotonic() - started, 2)

    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    copy = folder / path.name
    shutil.copyfile(path, copy)
    pages = await asyncio.to_thread(documents.read_original, copy)
    slides = [
        dict(number=p.number, text=p.text, ocr_used=p.ocr_used, has_image=bool(p.image_png))
        for p in pages
    ]
    # The identity module consumes only slide text and images. No report, suggested
    # INN, product, filename, reference labels or previous decisions are provided.
    report = dict(slides=slides, entities=[], facts=[], insights=[])
    if pages[0].image_png:
        (folder / "slide-1.png").write_bytes(pages[0].image_png)
    documents.store(folder / "slides.json", slides)
    state = dict(count=len(slides), read=elapsed())
    await discovery.limited(
        identity_probe.prime, folder, pages, client, keys["CHECKO_API_KEY"], seconds=38
    )
    if hint := identity_probe.cached(folder):
        report["_identity_hint"] = hint
        state.update(preview=elapsed(), preview_inn=hint["binding"]["identity"]["inn"])
    if pages[0].image_png and not pages[0].ocr_used:
        report["_cover_ocr"] = await asyncio.to_thread(ocr.recognize, pages[0].image_png)
    del pages

    async def identify(enriched, creds, model, review):
        return await identity_review.select(enriched, creds, model)

    result = await orchestrator.identify(folder, report, keys, client, None, identify)
    state["seconds"] = elapsed()
    documents.store(folder / "selected.json", result)
    review = result.get("review") or {}
    state.update(
        status="review",
        candidates=len(review.get("candidates", [])),
        hits=review.get("hits"),
        incomplete=review.get("incomplete", False),
        reason=result.get("message", ""),
        historical=review.get("historical"),
        options=[
            {k: item[k] for k in ("company", "inn", "ogrn", "slides", "reasons")}
            for item in review.get("candidates", [])
        ],
    )
    if binding := result.get("binding"):
        identity = binding["identity"]
        inn = identity["inn"]
        status = "unverified"
        async with httpx.AsyncClient(timeout=10, trust_env=False) as http:
            raw = await russian.registry(http, keys["CHECKO_API_KEY"], inn)
            record = registry_match.record(raw["data"], inn)
            if (
                record
                and record["ogrn"] == binding["ogrn"]
                and name_key(record["company"] or "") == name_key(identity["legal_name"])
            ):
                status = "active" if record["active"] else "inactive"
        state.update(
            status=status,
            company=identity["legal_name"],
            inn=inn,
            ogrn=binding["ogrn"],
            reason=binding["basis"],
            slides=binding["slides"],
        )
    return state


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    entries = sorted(
        p
        for p in args.sources.glob("*/deck.*")
        if re.fullmatch(r"[0-9]+", p.parent.name) and p.suffix in (".pdf", ".pptx")
    )
    hashes = [hashlib.sha256(p.read_bytes()).hexdigest() for p in entries]
    if not entries or len(hashes) != len(set(hashes)):
        raise ValueError("Expected unique numbered documents")
    client = pitchdeck.build_client()
    try:
        keys = verification.credentials()
        if not (
            isinstance(client, LocalTextClient)
            and client.model == "qwen4"
            and keys.get("CHECKO_API_KEY")
            and (await client.health())["model_installed"]
        ):
            raise RuntimeError("Local Qwen4 and Checko required")
        args.output.mkdir(mode=0o700, parents=True, exist_ok=False)
        documents.store(args.output / "manifest.json", hashes)
        for path in entries:
            index = path.parent.name
            try:
                result = await one(path, args.output / index, keys, client)
            except Exception as exc:
                result = dict(status="error", error=type(exc).__name__)
            documents.store(args.output / (index + ".json"), result)
            print(index, json.dumps(result, ensure_ascii=False), flush=True)
    finally:
        await client.aclose()


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(main())
