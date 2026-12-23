import math
import re
from dataclasses import dataclass

ACHIEVED_THRESHOLD = 0.30
ROUTING_THRESHOLD = 0.90
QUANTITY = re.compile(r"\b\d+(?:[ \u00a0]\d{3})*(?:[,.]\d+)?\s+(?:прибор\w*|руб\w*)", re.IGNORECASE)


def decision(probability):
    if not math.isfinite(probability) or not 0 <= probability <= 1:
        raise ValueError("Недопустимая вероятность")
    achieved = probability >= ACHIEVED_THRESHOLD
    confidence = probability if achieved else 1 - probability
    if confidence < ROUTING_THRESHOLD:
        return None
    return "achieved" if achieved else "not_confirmed"


@dataclass(frozen=True)
class Candidate:
    source: int
    context: str
    value: str


def candidates(source, text):
    for line in re.split(r"(?<=[.!?])\s+", text):
        for match in QUANTITY.finditer(line):
            yield Candidate(source, line, match[0])


def inputs(documents):
    groups = {i: list(candidates(i, text)) for i, text in documents.items()}
    data = [
        {
            "text": text,
            "candidates": [{"value": c.value, "context": c.context} for c in groups[i]],
        }
        for i, text in documents.items()
    ]
    return {"documents": data}, groups


def predictions(result, documents, groups, nli):
    entities = {}
    labels = {}
    for key, items in result["entities"].items():
        source = int(key)
        for label, values in items.items():
            if label not in {"company", "client", "contract"} or not isinstance(values, list):
                raise ValueError("Invalid entities")
            if any(not isinstance(v, str) or not 1 < len(v) <= 120 or v not in documents[source] for v in values):
                raise ValueError("Invalid entity span")
        entities[source] = items
    scores = result["scores"]
    if set(scores) != ({str(i) for i in groups} if nli else set()):
        raise ValueError("Incomplete scores")
    if nli:
        for i, row in groups.items():
            for candidate, p in zip(row, scores[str(i)], strict=True):
                if p is not None and type(p) not in (float, int):
                    raise ValueError("Invalid score")
                labels[candidate] = decision(p) if p is not None else None
    return entities, labels
