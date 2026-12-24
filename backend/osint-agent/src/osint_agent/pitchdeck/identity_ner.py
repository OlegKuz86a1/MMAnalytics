"""Offline GLiNER 2.1 worker. Only slide numbers and text cross the local pipe."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

WEIGHTS = "2100142f31627531497850659dcb3821c99d5e71c08a8e01a98e4b11ef32a199"
LABELS = ["organization", "person"]


def load():
    # Keep PyTorch and transformers out of the web worker, even during import.
    os.environ.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        TOKENIZERS_PARALLELISM="false",
        CUDA_VISIBLE_DEVICES="",
    )
    directory = Path(os.environ["MMA_GLINER_DIR"]).resolve(strict=True)
    checksum = hashlib.sha256()
    with (directory / "model.safetensors").open("rb") as src:
        for chunk in iter(lambda: src.read(1048576), b""):
            checksum.update(chunk)
    if checksum.hexdigest() != WEIGHTS:
        raise ValueError("Unexpected GLiNER 2.1 weights")
    import torch
    from gliner import GLiNER
    from transformers import AutoTokenizer

    torch.set_num_threads(min(5, os.cpu_count() or 1))
    torch.set_num_interop_threads(1)
    torch.set_grad_enabled(False)
    model = GLiNER.from_pretrained(str(directory), local_files_only=True, map_location="cpu")
    model.eval()
    tok = AutoTokenizer.from_pretrained("microsoft/mdeberta-v3-base", local_files_only=True)
    return model, tok


def windows(text, tokenizer):
    words = list(re.finditer(r"\S+", text))
    start = 0
    while start < len(words):
        end = min(len(words), start + 118)
        while True:
            a = words[start].start()
            piece = text[a : words[end - 1].end()]
            tokens = tokenizer.tokenize(" ".join(re.findall(r"\w+(?:[-_]\w+)*|[^\s\w]", piece)))
            if len(tokens) < 350 or end == start + 1:
                break
            end = start + max(1, int((end - start) * 326 / len(tokens)))
        if len(tokens) < 350:
            yield len(tokens), a, piece
        if end == len(words):
            break
        start = max(start + 1, end - 16)


def recognize(pages, model, tokenizer):
    pieces = sorted(
        (
            (length, page, offset, piece)
            for page, text in pages.items()
            for length, offset, piece in windows(text, tokenizer)
        ),
        key=lambda row: row[0],
    )
    found = {}
    for i in range(0, len(pieces), 4):
        block = pieces[i : i + 4]
        rows = model.inference([x[3] for x in block], LABELS, threshold=0.25, batch_size=4)
        for (_, page, base, text), spans in zip(block, rows, strict=True):
            for item in spans:
                a, b = item["start"], item["end"]
                kind = item["label"]
                if (
                    kind not in LABELS
                    or not 0 <= a < b <= len(text)
                    or text[a:b] != item["text"]
                    or item["score"] < 0.50
                ):
                    continue
                found[page, base + a, base + b, kind] = dict(
                    slide=int(page), start=base + a, end=base + b, kind=kind
                )
    return list(found.values())


if __name__ == "__main__":
    data = json.load(sys.stdin)
    json.dump(recognize(data, *load()), sys.stdout)
