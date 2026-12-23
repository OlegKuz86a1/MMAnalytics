import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from expert.worker.analysis import load_documents
from expert.worker.research import candidates, decision

from .schemas import Document
from .research import GLINER_SHA, NLI_SHA, LocalResearch


def verify(gliner, nli):
    if not (gliner or nli):
        raise ValueError("Укажите хотя бы один каталог весов.")
    documents = [
        Document(text=text, candidates=[{"value": c.value, "context": c.context} for c in candidates(i, text)])
        for i, text in load_documents().items()
    ]
    start = monotonic()
    with TemporaryDirectory() as dirname:
        folder = Path(dirname)
        for key, path in (("gliner", gliner), ("nli", nli)):
            if path:
                (folder / key).symlink_to(path.resolve(strict=True), target_is_directory=True)
        research = LocalResearch(bool(gliner), bool(nli), folder)
        loaded = monotonic()
        entities, scores = research.prepare(documents)
        labels = [decision(p) if p is not None else None for row in scores.values() for p in row]
    return {
        "documents": len(documents),
        "gliner_sha256": GLINER_SHA if gliner else None,
        "nli_sha256": NLI_SHA if nli else None,
        "documents_with_entities": len(entities),
        "numeric_candidates": len(labels),
        "routed_to_llm": sum(x is None for x in labels),
        "llm_calls": 0,
        "load_seconds": round(loaded - start, 3),
        "cpu_inference_seconds": round(monotonic() - loaded, 3),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--gliner", type=Path)
    parser.add_argument("--nli", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.gliner, args.nli), indent=2))
