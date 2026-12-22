"""One arm of a comparison, frozen text and per-model response cache."""

import argparse
import asyncio
import hashlib
import json
import os
import time
from pathlib import Path

from osint_agent.pitchdeck import documents, project
from osint_agent.pitchdeck.ingest import RawSlide
from osint_agent.pitchdeck.llm import LocalTextClient
from osint_agent.pitchdeck.pipeline import analyze_deck
from scripts.astra_codex import MODEL, AstraClient, filtered_text
from scripts.astra_visuals import describe


def freeze(file, visuals, omit, output):
    content = file.read_bytes()
    if hashlib.sha256(content).hexdigest() != visuals["sha"]:
        raise ValueError("Slide image mismatch")
    docs, _ = documents.prepare([], [("deck.pdf", content)])
    for page in docs[0]["pages"]:
        n = str(page["number"])
        lines = page["text"].splitlines()
        for fragment in omit:
            lines = [line.replace(fragment, "[участник]") for line in lines]
        if n in visuals["pages"]:
            vis = visuals["pages"][n]
            if vis["tables"]:
                lines = [line for line in lines if line.strip()][:3]
            lines.append(describe(vis))
        page["text"] = "\n".join(
            line.strip() for line in lines if line.strip() and not line.strip().isdigit()
        )
    documents.check_limits(docs)
    documents.store(output, dict(doc=docs[0], visuals=visuals))


class Arm:
    def __init__(self, folder, model):
        self.model = model
        self.folder = folder
        self.base = (
            AstraClient(max_calls=95)
            if model == MODEL
            else LocalTextClient("http://127.0.0.1:8090/v1", model)
        )
        self.calls = 0
        self.semaphore = asyncio.Semaphore(2 if model == MODEL else 1)

    async def chat_json(self, prompt, *, schema, image=None, max_tokens=1500):
        if image is not None:
            raise ValueError("Use the shared transcription")
        key = hashlib.sha256(
            json.dumps([self.model, prompt, schema, max_tokens], sort_keys=True).encode()
        ).hexdigest()
        path = self.folder / (key + ".json")
        if path.exists():
            return documents.load(path, None)
        async with self.semaphore:
            self.calls += 1
            n = self.calls
            print("request", n, list(schema["properties"])[:3], flush=True)
            start = time.monotonic()
            if self.model != MODEL:
                prompt = filtered_text(prompt)
            response = await self.base.chat_json(prompt, schema=schema, max_tokens=max_tokens)
            documents.store(path, response)
            print("done", n, round(time.monotonic() - start, 1), flush=True)
            return response

    async def close(self):
        if self.model != MODEL:
            await self.base.aclose()
        else:
            print("usage", self.base.input_tokens, self.base.output_tokens, flush=True)


async def read(root, model):
    inp = documents.load(root / "shared.json", None)
    doc = inp["doc"]
    folder = root / model
    folder.mkdir(mode=0o700, exist_ok=True)
    client = Arm(folder, model)
    start = time.monotonic()
    try:
        # Keep the default extraction, citation and three-pass review. The common external
        # evidence is assessed in a separate pass and must never leak across the two arms.
        os.environ["MMA_DECK_AUTO"] = "0"
        raws = [RawSlide(p["number"], p["text"], ocr_used=p["ocr"]) for p in doc["pages"]]
        result = await analyze_deck(Path(doc["name"]), client, raw_slides=raws, input_mode="text")
        if getattr(client.base, "stopped", None):
            raise client.base.stopped
        rec = dict(filename=doc["name"], result=result.model_dump(mode="json"), verification=None)
        documents.store(folder / "result.json", rec)
        report = await project.build(folder, rec, [doc], client, lambda x: print(x, flush=True))
        if getattr(client.base, "stopped", None):
            raise client.base.stopped
        documents.store(folder / "draft.json", report)
        documents.store(
            folder / "read_stats.json",
            dict(
                seconds=time.monotonic() - start, requests=client.calls, sha=inp["visuals"]["sha"]
            ),
        )
        print(
            "Read",
            len(result.facts),
            len(result.insights),
            sum(bool(f["answers"]) for s in report["sections"] for f in s["fields"]),
        )
    finally:
        await client.close()


if __name__ == "__main__":
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("model", choices=["qwen4", MODEL])
    args = parser.parse_args()
    asyncio.run(read(args.folder, args.model))
