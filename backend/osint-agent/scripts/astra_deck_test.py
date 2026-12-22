"""One-off test. Never changes the model or the project store of the running site."""

import argparse
import asyncio
import hashlib
import json
import os
import tempfile
from pathlib import Path

from osint_agent.pitchdeck import automatic, documents, project, verification
from osint_agent.pitchdeck.llm import LocalLLMError
from osint_agent.pitchdeck.pipeline import analyze_deck
from osint_agent.pitchdeck.project_export import export
from scripts.astra_codex import MODEL, AstraClient

DEMO = "Вымышленный проект Тестовый датчик. В 2025 году изготовлено 17 датчиков давления."


async def probe(client):
    result = await client.chat_json(
        DEMO + " Верни количество изготовленных датчиков в поле count.",
        schema={"type": "object", "properties": {"count": {"type": "integer"}}},
        max_tokens=60,
    )
    if result != {"count": 17}:
        raise LocalLLMError("probe_failed", "Не пройден контрольный пример.")


async def run_deck(client, path, sha, root):
    if path.suffix.lower() not in (".pdf", ".pptx") or path.stat().st_size > documents.MAX_FILE:
        raise ValueError("Нужен PDF или PPTX до 25 МБ.")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != sha:
        raise ValueError("Документ изменился. Передача запрещена.")
    keys = verification.credentials()
    if os.getenv("MMA_DECK_AUTO") != "1" or not all(keys.values()):
        raise ValueError("Для полной проверки нужны Чеко, Exa, Tavily и MMA_DECK_AUTO=1.")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix="astra-", dir=root))
    name = "deck" + path.suffix.lower()
    docs, slides = documents.prepare([], [(name, content)])
    source = folder / name
    source.write_bytes(content)
    result = await analyze_deck(source, client, input_mode="text", raw_slides=slides)
    rec = dict(filename=name, result=result.model_dump(mode="json"), verification=None)
    try:
        rec["verification"] = await asyncio.wait_for(
            automatic.automatic(rec["result"], keys, client), timeout=585
        )
    except automatic.UnresolvedError:
        print("Юрлицо не подтверждено. Исследуем продукт отдельно.")
    report = await project.build(folder, rec, docs, client, lambda _: None)
    if client.stopped:
        raise client.stopped
    documents.store(folder / "analysis.json", rec)
    project.save_report(folder, report)
    (folder / "report.docx").write_bytes(export(report))
    fields = [f for s in report["sections"] for f in s["fields"]]
    return dict(
        folder=str(folder),
        slides=len(slides),
        fields=len(fields),
        answered=sum(bool(f["answers"]) for f in fields),
        registry=bool(rec["verification"]),
        claims_error=bool(report.get("claim_check", {}).get("error")),
    )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--probe", action="store_true", help="Один запрос на вымышленных данных")
    mode.add_argument("--public-deck", type=Path, help="Только проверенный публичный документ")
    parser.add_argument("--approved-sha256")
    parser.add_argument("--max-calls", type=int)
    args = parser.parse_args()
    if args.public_deck and not (args.approved_sha256 and args.max_calls):
        parser.error("Укажите --approved-sha256 и --max-calls для одного разрешённого файла.")
    client = AstraClient(max_calls=args.max_calls if args.public_deck else 1)
    try:
        if args.probe:
            await probe(client)
            print("Контрольный пример пройден.")
        elif args.public_deck:
            print(
                json.dumps(
                    await run_deck(
                        client, args.public_deck, args.approved_sha256, Path("data/astra-tests")
                    )
                )
            )
    finally:
        print(
            json.dumps(
                dict(
                    model=MODEL,
                    requests=client.calls,
                    completed=client.completed,
                    input_tokens=client.input_tokens,
                    output_tokens=client.output_tokens,
                )
            )
        )


if __name__ == "__main__":
    os.umask(0o077)
    try:
        asyncio.run(main())
    except (LocalLLMError, ValueError) as exc:
        raise SystemExit(str(exc)) from None
